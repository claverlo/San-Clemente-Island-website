"""Automatic website checkup.

    python manage.py site_checkup          quick check, run every hour
    python manage.py site_checkup --deep   full security check, run every night

Hourly: the main pages load, the database answers, no new server crashes in the error log,
nobody is hammering the login page, and no new admin accounts have appeared.
Nightly adds: security settings, https and its certificate, browser protections (CSP and other
safety headers, integrity fingerprints and versions of outside files like Bootstrap), and known
security holes in the software the site uses (pip-audit). On Mondays the owner also gets an "all good" weekly report.

Problems ring the bell for every admin and email REPORT_ADMIN_EMAIL (each problem once a day).
Every run is saved and can be read in the admin under "Site checkups".
"""
import hashlib
import http.client
import json
import re
import socket
import ssl
import subprocess
import sys
import urllib.request
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.checks import run_checks
from django.core.management.base import BaseCommand
from django.db.models import Q
from django.utils import timezone

from community.alerts import alert_admins, email_owner
from community.models import Listing, RateLimitHit, SiteCheckup

PAGES = ["/", "/marketplace/", "/lost-found/", "/chat/", "/login/"]
# Django notes that don't apply here: PythonAnywhere already forces https for the whole site.
HARMLESS_SECURITY_NOTES = {"security.W005", "security.W008", "security.W021"}
LOGIN_ATTACK_PER_HOUR = 30
CERT_WARN_DAYS = 14
KEEP_HISTORY = timedelta(days=60)
LOG_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+: (.*)$")


def site_url():
    return getattr(settings, "SITE_URL", "https://www.sciconnect.net").rstrip("/")


def check_pages(base):
    problems = []
    for path in PAGES:
        request = urllib.request.Request(base + path, headers={"User-Agent": "SCI-List-checkup"})
        try:
            with urllib.request.urlopen(request, timeout=20) as response:
                if response.status != 200:
                    problems.append(f"Page {path} answered {response.status} instead of loading.")
        except Exception as exc:
            problems.append(f"Page {path} did not load ({exc}).")
    return problems


def check_database():
    try:
        get_user_model().objects.count()
        Listing.objects.count()
        return []
    except Exception as exc:
        return [f"The database is not answering ({exc})."]


def server_errors_since(path, since):
    """Crash messages in the site's error log newer than `since` (UTC)."""
    try:
        with open(path, "rb") as log:
            log.seek(0, 2)
            log.seek(max(0, log.tell() - 2_000_000))
            lines = log.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    found = []
    since_naive = since.astimezone(dt_timezone.utc).replace(tzinfo=None)
    for line in lines:
        match = LOG_LINE.match(line)
        if not match:
            continue
        when = datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S")
        message = match.group(2)
        if when >= since_naive and (message.startswith("Internal Server Error") or message.startswith("Traceback")):
            found.append(message[:150])
    return found


def check_login_attacks(since):
    tries = RateLimitHit.objects.filter(key__startswith="login-fail-ip:", created_at__gte=since).count()
    if tries >= LOGIN_ATTACK_PER_HOUR:
        return [f"{tries} wrong-password tries in the last hour. Someone may be trying to break into accounts "
                f"(the site is already slowing them down)."], tries
    return [], tries


def current_admins():
    users = get_user_model().objects.filter(Q(is_staff=True) | Q(is_superuser=True), is_active=True)
    return sorted(users.values_list("username", flat=True))


def check_new_admins(admins):
    last = SiteCheckup.objects.exclude(admins="").first()
    if not last:
        return []
    new = sorted(set(admins) - set(json.loads(last.admins)))
    if new:
        return [f"New admin account(s): {', '.join(new)}. If you didn't do this, tell Claude right away."]
    return []


def check_security_settings():
    problems = []
    if settings.DEBUG:
        problems.append("Debug mode is ON. It shows private details on error pages.")
    if str(settings.SECRET_KEY).startswith("django-insecure"):
        problems.append("The site is using the sample secret key.")
    for note in run_checks(include_deployment_checks=True):
        if note.is_serious() or (note.id.startswith("security.") and note.id not in HARMLESS_SECURITY_NOTES):
            problems.append(f"Security setting {note.id}: {note.msg[:120]}")
    return problems


def check_https(base):
    host = urlsplit(base).hostname
    problems = []
    try:
        conn = http.client.HTTPConnection(host, 80, timeout=20)
        conn.request("GET", "/", headers={"User-Agent": "SCI-List-checkup"})
        response = conn.getresponse()
        if response.status not in (301, 302, 307, 308) or not (response.getheader("Location") or "").startswith("https://"):
            problems.append("Plain http:// is not sent over to the secure https:// site.")
        conn.close()
    except Exception as exc:
        problems.append(f"Could not check the http:// address ({exc}).")
    days = None
    try:
        context = ssl.create_default_context()
        with socket.create_connection((host, 443), timeout=20) as sock:
            with context.wrap_socket(sock, server_hostname=host) as tls:
                not_after = tls.getpeercert()["notAfter"]
        expires = datetime.strptime(not_after, "%b %d %H:%M:%S %Y %Z").replace(tzinfo=dt_timezone.utc)
        days = (expires - datetime.now(dt_timezone.utc)).days
        if days < CERT_WARN_DAYS:
            problems.append(f"The https certificate runs out in {days} days.")
    except Exception as exc:
        problems.append(f"The https certificate could not be checked ({exc}).")
    return problems, days


# Protections every browser should get from the site. A scanner like Mozilla Observatory looks for these.
NEEDED_HEADERS = {
    "Content-Security-Policy": "blocks scripts someone sneaks into a page",
    "Permissions-Policy": "turns off phone features the site doesn't use",
    "Strict-Transport-Security": "makes browsers always use https",
    "X-Frame-Options": "stops other sites from framing this one",
    "X-Content-Type-Options": "stops browsers guessing file types",
    "Referrer-Policy": "keeps page addresses private when leaving the site",
}
CDN_FILE = re.compile(r"<(?:script|link)\b[^>]*https://cdn\.jsdelivr\.net/npm/([a-z-]+)@([\d.]+)[^>]*>")


# Pages an outside scanner looks at, and the forms on them that must carry the anti-forgery (CSRF) code.
SCAN_PAGES = {"/": False, "/marketplace/": False, "/lost-found/": False, "/login/": True,
              "/register/": True, "/password-reset/": True, "/contact/": True}


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "SCI-List-checkup"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.headers, response.read().decode("utf-8", "replace")


def check_browser_protections(base):
    """What an outside scanner (Mozilla Observatory, ChatGPT...) checks with only the web address:
    safety headers on every main page, anti-forgery codes on forms, the login page not cached,
    outside files fingerprinted and up to date."""
    problems, seen, missing = [], {}, {}
    for path, has_form in SCAN_PAGES.items():
        try:
            headers, html = fetch(base + path)
        except Exception as exc:
            problems.append(f"Could not check the browser protections on {path} ({exc}).")
            continue
        for name, why in NEEDED_HEADERS.items():
            if not headers.get(name):
                missing.setdefault(name, []).append(path)
        csp = headers.get("Content-Security-Policy", "")
        script_rule = next((part for part in csp.split(";") if part.strip().startswith("script-src")), "")
        if "'unsafe-inline'" in script_rule or "'unsafe-eval'" in script_rule:
            problems.append(f"The Content-Security-Policy on {path} lets scripts written into pages run.")
        if has_form and "csrfmiddlewaretoken" not in html:
            problems.append(f"The form on {path} has no anti-forgery (CSRF) code.")
        if path == "/login/" and "no-store" not in (headers.get("Cache-Control") or ""):
            problems.append("The login page can be saved in the browser cache.")
        for match in CDN_FILE.finditer(html):
            package, version = match.group(1), match.group(2)
            seen[package] = version
            if 'integrity="sha' not in match.group(0):
                problems.append(f"{package} {version} is loaded from outside without an integrity fingerprint.")
    for name, paths in missing.items():
        where = "every main page" if len(paths) == len(SCAN_PAGES) else ", ".join(paths)
        problems.insert(0, f"Browser protection {name} is missing on {where} (it {NEEDED_HEADERS[name]}).")
    for package, version in seen.items():
        try:
            with urllib.request.urlopen(f"https://data.jsdelivr.com/v1/package/npm/{package}", timeout=20) as response:
                latest = json.load(response)["tags"]["latest"]
        except Exception:
            continue
        if tuple(int(n) for n in latest.split(".")) > tuple(int(n) for n in version.split(".")):
            problems.append(f"{package} {version} is out of date: {latest} is out. Update it in templates/base.html.")
    return list(dict.fromkeys(problems))


# Security holes we looked at and that can't reach this site. They stay quiet only while there is
# no fix; as soon as a fixed version comes out, the check alerts again so it gets installed.
REVIEWED_HOLES = {
    # Pillow ImageMath divide/modulo crash. The site never uses ImageMath, and uploads only accept
    # JPG/PNG/GIF/WebP (the attack needs a TIFF). Reviewed 2026-12-22.
    "CVE-2026-137940": "pillow",
    "GHSA-rr9w-vmjp-9cg9": "pillow",
}


def check_vulnerabilities():
    """Known security holes in installed packages, using pip-audit."""
    try:
        result = subprocess.run([sys.executable, "-m", "pip_audit", "-f", "json", "--progress-spinner", "off"],
                                capture_output=True, text=True, timeout=600)
    except Exception as exc:
        return [], f"security-hole scan could not run ({exc})"
    if "No module named pip_audit" in result.stderr:
        return [], "security-hole scan not installed"
    try:
        report = json.loads(result.stdout)
    except ValueError:
        return [], "security-hole scan gave no answer"
    holes = []
    for dep in report.get("dependencies", []) if isinstance(report, dict) else report:
        for vuln in dep.get("vulns", []):
            ids = {vuln.get("id")} | set(vuln.get("aliases") or [])
            if not vuln.get("fix_versions") and any(REVIEWED_HOLES.get(i) == dep["name"].lower() for i in ids):
                continue  # reviewed, can't reach this site, no fix to install yet
            fix = ", ".join(vuln.get("fix_versions") or []) or "no fix yet"
            holes.append(f"{dep['name']} {dep['version']} has security hole {vuln['id']} (fixed in {fix}).")
    if holes:
        return ["Software update needed: " + " ".join(holes[:8])], f"{len(holes)} security hole(s) found"
    return [], "no known security holes"


class Command(BaseCommand):
    help = "Check that the website works and is secure; alert the admins about problems."

    def add_arguments(self, parser):
        parser.add_argument("--deep", action="store_true", help="Also run the nightly security checks.")

    def handle(self, *args, **options):
        deep = options["deep"]
        now = timezone.now()
        base = site_url()
        problems, details = [], []

        problems += check_pages(base)
        problems += check_database()
        window = timedelta(hours=25) if deep else timedelta(minutes=65)
        crashes = server_errors_since(getattr(settings, "ERROR_LOG_PATH", ""), now - window)
        if crashes:
            problems.append(f"{len(crashes)} server error(s) since the last check, e.g. {crashes[-1]}")
        attack, tries = check_login_attacks(now - timedelta(hours=1))
        problems += attack
        details.append(f"wrong-password tries last hour: {tries}")
        admins = current_admins()
        problems += check_new_admins(admins)
        details.append(f"admins: {', '.join(admins) or 'none'}")

        if deep:
            problems += check_security_settings()
            https_problems, days = check_https(base)
            problems += https_problems
            if days is not None:
                details.append(f"https certificate good for {days} more days")
            problems += check_browser_protections(base)
            holes, note = check_vulnerabilities()
            problems += holes
            details.append(note)

        previous = SiteCheckup.objects.filter(deep=deep).first()
        SiteCheckup.objects.create(deep=deep, ok=not problems, problems="\n".join(problems),
                                   details="\n".join(details), admins=json.dumps(admins))
        SiteCheckup.objects.filter(ran_at__lt=now - KEEP_HISTORY).delete()

        if problems:
            digest = hashlib.sha1("\n".join(sorted(problems)).encode()).hexdigest()[:10]
            text = "The website checkup found:\n- " + "\n- ".join(problems)
            alert_admins(f"checkup-{digest}-{timezone.localdate()}", "website checkup found a problem", text)
        elif previous and not previous.ok:
            email_owner("website is back to normal", "The problem from the last checkup is gone. Everything checks out now.")

        if deep and timezone.localdate().weekday() == 0:
            week = SiteCheckup.objects.filter(ran_at__gte=now - timedelta(days=7))
            bad = week.filter(ok=False).count()
            email_owner("weekly website report",
                        f"Checkups this week: {week.count()}, with problems: {bad}.\n"
                        + ("Everything is working and secure." if not problems else "See the alerts you were sent.")
                        + "\n\n" + "\n".join(details))

        self.stdout.write(("ALL GOOD" if not problems else "PROBLEMS:\n- " + "\n- ".join(problems))
                          + "\n" + "\n".join(details))
