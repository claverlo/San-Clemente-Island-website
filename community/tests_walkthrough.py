"""Full walkthrough: acts like real people (visitor, member, second member, admin) clicking through the site."""
import io, json, os, re, tempfile, time
from datetime import date
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from PIL import Image

from .models import ChatMessage, ContactMessage, ContentReport, Listing, LostFound, Profile


def code_from(message):
    return re.search(r"\b(\d{6})\b", message.body).group(1)


def big_photo(name="phone.jpg"):
    """A phone-sized photo bigger than the old 5 MB limit."""
    img = Image.frombytes("RGB", (3000, 2400), os.urandom(3000 * 2400 * 3))
    buf = io.BytesIO(); img.save(buf, "JPEG", quality=95)
    assert buf.tell() > 5 * 1024 * 1024
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/jpeg")


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", OPENAI_API_KEY="",
                   MEDIA_ROOT=tempfile.mkdtemp())
class FullWalkthroughTests(TestCase):
    def crawl(self, client, who):
        """Follow every link on every page; nothing may crash or be missing."""
        seen, queue, problems = set(), ["/"], []
        while queue and len(seen) < 300:
            url = queue.pop(0)
            if url in seen: continue
            seen.add(url)
            r = client.get(url)
            if r.status_code >= 400 and r.status_code != 405: problems.append((url, r.status_code))
            if "html" not in r.get("Content-Type", ""): continue
            for link in re.findall(r'href="([^"#]+)"', r.content.decode()):
                link = link.replace("&amp;", "&")
                if link.startswith("/") and not link.startswith(("/static", "/media", "/map/", "/logout")) \
                        and "delete" not in link and "clear" not in link and link not in seen:
                    queue.append(link)
        self.assertEqual(problems, [], f"{who}: broken pages")
        self.assertGreater(len(seen), 15, who)

    def listing_data(self, **extra):
        data = {"title": "Mountain bike", "category": "For Sale", "price": "50", "location": "Wilson Cove",
                "description": "Good bike, new tires.", "contact_email": "kai@example.com", "contact_phone": "619-555-0100"}
        data.update(extra)
        return data

    def test_everything_like_a_real_user(self):
        c = self.client
        # ---------- visitor ----------
        for name in ["home", "marketplace", "lost_found", "flights", "emergency", "contact_admin", "events",
                     "announcements", "login", "register", "password_reset"]:
            self.assertEqual(c.get(reverse(name)).status_code, 200, name)
        emergency = c.get(reverse("emergency"))
        self.assertContains(emergency, "Federal Fire Department")
        self.assertContains(emergency, "(619) 988-0157")
        self.assertContains(c.get(reverse("chat")), "members only")
        for name in ["dashboard", "listing_create", "notifications"]:
            self.assertTrue(c.get(reverse(name))["Location"].startswith(reverse("login")), name)

        form = c.get(reverse("contact_admin")).content.decode()
        started = re.search(r'name="started" value="([^"]+)"', form).group(1)
        with patch("community.forms.time.time", return_value=time.time() + 10):
            r = c.post(reverse("contact_admin"), {"name": "Visitor", "email": "v@example.com", "message": "Hi, how do I join?",
                                                  "started": started, "website": ""}, follow=True)
        self.assertContains(r, "Your message was sent")
        self.assertTrue(ContactMessage.objects.filter(name="Visitor").exists())

        # ---------- sign up + verify ----------
        r = c.post(reverse("register"), {"email": "Kai@Example.com", "first_name": "Kai", "last_name": "L",
                                         "password1": "StrongPass123!", "password2": "StrongPass123!"})
        self.assertRedirects(r, reverse("verify_code"))
        kai = User.objects.get(email="kai@example.com")
        self.assertIn("kai@example.com", mail.outbox[-1].to)
        c.post(reverse("verify_code"), {"code": "000000"})
        self.assertFalse(Profile.objects.get(user=kai).email_verified)
        c.post(reverse("verify_code"), {"code": code_from(mail.outbox[-1])})
        self.assertTrue(Profile.objects.get(user=kai).email_verified)

        # ---------- log out / log in ----------
        c.post(reverse("logout"))
        self.assertTrue(c.get(reverse("dashboard"))["Location"].startswith(reverse("login")))
        self.assertEqual(c.post(reverse("login"), {"username": "kai@example.com", "password": "wrong-one"}).status_code, 200)
        self.assertEqual(c.post(reverse("login"), {"username": "KAI@example.com", "password": "StrongPass123!"}).status_code, 302)
        self.assertEqual(c.get(reverse("dashboard")).status_code, 200)

        # ---------- dashboard ----------
        self.assertContains(c.post(reverse("dashboard"), {"phone": "619-555-0100", "department": "Ops", "bio": "Hi"}, follow=True), "Profile updated")
        self.assertContains(c.post(reverse("dashboard"), {"form_type": "alerts", "alert_categories": ["Free"]}, follow=True), "Email alerts saved")

        # ---------- marketplace ----------
        r = c.post(reverse("listing_create"), self.listing_data(photos=[big_photo()]))
        self.assertEqual(r.status_code, 302)
        listing = Listing.all_objects.get(title="Mountain bike")
        self.assertEqual(listing.images.count(), 1)
        self.assertLess(listing.images.first().image.size, 5 * 1024 * 1024)  # server shrank the big phone photo
        self.assertContains(c.get(listing.get_absolute_url()), "Mountain bike")

        self.assertEqual(c.post(reverse("listing_edit", args=[listing.pk]), self.listing_data(title="Mountain bike (MTB)", price="45")).status_code, 302)
        self.assertEqual(Listing.all_objects.get(pk=listing.pk).title, "Mountain bike (MTB)")
        c.post(reverse("listing_mark_done", args=[listing.pk]), {"done": "1"})
        self.assertTrue(Listing.all_objects.get(pk=listing.pk).is_sold)
        self.assertContains(c.get(listing.get_absolute_url()), "SOLD")
        c.post(reverse("listing_mark_done", args=[listing.pk]), {"done": "0"})
        self.assertFalse(Listing.all_objects.get(pk=listing.pk).is_sold)

        # Free needs no price and shows FREE; no phone shows "No phone given".
        r = c.post(reverse("listing_create"), self.listing_data(title="Free couch", category="Free", price="", contact_phone=""))
        self.assertEqual(r.status_code, 302)
        couch_page = c.get(Listing.all_objects.get(title="Free couch").get_absolute_url())
        self.assertContains(couch_page, "FREE")
        self.assertContains(couch_page, "No phone given")
        self.assertNotContains(couch_page, 'href="tel:"')

        # Description is optional for every kind of post (no asterisk).
        for cat, extra in [("Community Post", {"contact_email": "", "price": ""}), ("Volunteer Service", {"price": ""}),
                           ("Free", {"price": ""}), ("For Sale", {})]:
            r = c.post(reverse("listing_create"), self.listing_data(title=f"No words {cat}", category=cat, description="", **extra))
            self.assertEqual(r.status_code, 302, cat)
        page = c.get(reverse("listing_create")).content.decode()
        self.assertNotRegex(page, r'<textarea[^>]*name="description"[^>]*required')

        # ---------- lost & found ----------
        lf = {"kind": "Lost", "item": "Keys", "description": "Blue lanyard", "location": "Galley", "date": date.today().isoformat(),
              "contact_name": "Kai", "contact_method": "phone", "contact_phone": "619-555-0100"}
        self.assertEqual(c.post(reverse("lost_found"), {**lf, "image_1": big_photo("keys.jpg")}).status_code, 302)
        item = LostFound.objects.get(item="Keys")
        self.assertLess(item.image_1.size, 5 * 1024 * 1024)
        c.post(reverse("lost_found_edit", args=[item.pk]), {**lf, "item": "Car keys"})
        self.assertEqual(LostFound.objects.get(pk=item.pk).item, "Car keys")
        c.post(reverse("lost_found_mark_done", args=[item.pk]), {"done": "1"})
        self.assertTrue(LostFound.objects.get(pk=item.pk).resolved)

        # ---------- chat ----------
        c.post(reverse("chat"), {"body": "Anyone know when the store opens?"})
        msg = ChatMessage.objects.get(body__startswith="Anyone know")
        c.post(reverse("chat"), {"body": "", "image": big_photo("chat.jpg")})
        self.assertTrue(ChatMessage.objects.filter(user=kai).exclude(image="").exists())
        c.post(reverse("chat_edit", args=[msg.pk]), {"body": "When does the store open?"})
        self.assertEqual(ChatMessage.objects.get(pk=msg.pk).body, "When does the store open?")
        self.assertIn("When does the store open?", c.get(reverse("chat_updates")).json()["html"])

        # ---------- second member ----------
        lee = User.objects.create_user("lee@example.com", "lee@example.com", "LeePass123!!", first_name="Lee")
        Profile.objects.create(user=lee, email_verified=True)
        c2 = self.client_class()
        c2.post(reverse("login"), {"username": "lee@example.com", "password": "LeePass123!!"})
        self.assertContains(c2.get(listing.get_absolute_url()), "kai@example.com")
        self.assertContains(c2.get(reverse("chat")), "When does the store open?")
        c2.post(reverse("listing_edit", args=[listing.pk]), self.listing_data(title="HACKED"))
        c2.post(reverse("listing_delete", args=[listing.pk]))
        c2.post(reverse("chat_edit", args=[msg.pk]), {"body": "HACKED"})
        c2.post(reverse("chat_delete", args=[msg.pk]))
        self.assertEqual(Listing.all_objects.get(pk=listing.pk).title, "Mountain bike (MTB)")
        self.assertIsNone(Listing.all_objects.get(pk=listing.pk).deleted_at)
        self.assertEqual(ChatMessage.objects.get(pk=msg.pk).body, "When does the store open?")
        c2.post(reverse("report_listing", args=[listing.pk]), {"reason": "test"})
        c2.post(reverse("report_chat_message", args=[msg.pk]), {"reason": "test"})
        self.assertGreaterEqual(ContentReport.objects.count(), 2)

        # ---------- visitor: view only ----------
        c3 = self.client_class()
        page = c3.get(listing.get_absolute_url())
        self.assertNotContains(page, "kai@example.com"); self.assertNotContains(page, "619-555-0100")
        self.assertNotContains(c3.get(reverse("lost_found")), "619-555-0100")
        self.assertNotContains(c3.get(reverse("chat")), "store open")
        self.assertNotIn("store open", c3.get(reverse("chat_updates")).content.decode())
        c3.post(reverse("chat"), {"body": "visitor sneaky"})
        self.assertFalse(ChatMessage.objects.filter(body="visitor sneaky").exists())

        # ---------- every link, as each kind of user ----------
        self.crawl(c3, "visitor")
        self.crawl(c, "member")
        boss = User.objects.create_superuser("boss@example.com", "boss@example.com", "BossPass123!!")
        Profile.objects.create(user=boss, email_verified=True)
        c4 = self.client_class(); c4.force_login(boss)
        self.crawl(c4, "admin")
        for url in ["/admin/", "/admin/community/listing/", "/admin/community/chatmessage/", "/admin/community/lostfound/",
                    "/admin/community/contentreport/", "/admin/community/contactmessage/", "/admin/auth/user/"]:
            self.assertEqual(c4.get(url).status_code, 200, url)

        # ---------- forgot password: code first, then the new password ----------
        c.post(reverse("logout"))
        mail.outbox.clear()
        self.assertRedirects(c.post(reverse("password_reset"), {"email": "kai@example.com"}), reverse("password_reset_code"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotContains(c.get(reverse("password_reset_code")), "new_password1")
        self.assertContains(c.post(reverse("password_reset_code"), {"code": "111111"}), "right or has expired")
        self.assertTrue(c.get(reverse("password_reset_new"))["Location"].endswith(reverse("password_reset_code")))
        self.assertRedirects(c.post(reverse("password_reset_code"), {"code": code_from(mail.outbox[0])}), reverse("password_reset_new"))
        self.assertContains(c.get(reverse("password_reset_new")), "Choose a new password")
        self.assertEqual(c.post(reverse("password_reset_new"), {"new_password1": "abc", "new_password2": "abc"}).status_code, 200)
        self.assertRedirects(c.post(reverse("password_reset_new"), {"new_password1": "NewStrong456!", "new_password2": "NewStrong456!"}), reverse("dashboard"))
        c.post(reverse("logout"))
        self.assertEqual(c.post(reverse("login"), {"username": "kai@example.com", "password": "StrongPass123!"}).status_code, 200)
        self.assertEqual(c.post(reverse("login"), {"username": "kai@example.com", "password": "NewStrong456!"}).status_code, 302)

        # ---------- notifications, deleting, closing the account ----------
        self.assertEqual(c.get(reverse("notifications")).status_code, 200)
        c.post(reverse("listing_delete", args=[listing.pk]))
        self.assertIsNotNone(Listing.all_objects.get(pk=listing.pk).deleted_at)
        c.post(reverse("chat_delete", args=[msg.pk]))
        self.assertFalse(ChatMessage.objects.filter(pk=msg.pk).exists())
        c.post(reverse("delete_account"), {"password": "NewStrong456!"})
        self.assertFalse(User.objects.filter(pk=kai.pk).exists())


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend",
                   REPORT_ADMIN_EMAIL="first@example.com, second@example.com")
class OwnerEmailTests(TestCase):
    def test_owner_emails_go_to_every_address(self):
        from .alerts import alert_admins, email_owner
        self.assertTrue(alert_admins("test-key", "Problem", "Something broke"))
        self.assertTrue(email_owner("All good", "Weekly report"))
        for message in mail.outbox:
            self.assertEqual(message.to, ["first@example.com", "second@example.com"])
        self.assertEqual(len(mail.outbox), 2)


@override_settings(OPENAI_API_KEY="", MEDIA_ROOT=tempfile.mkdtemp())
class PhotoSafetyTests(TestCase):
    def photo(self, fmt, name):
        buf = io.BytesIO(); Image.new("RGB", (40, 40), "blue").save(buf, fmt)
        return SimpleUploadedFile(name, buf.getvalue(), content_type="image/" + fmt.lower())

    def setUp(self):
        self.user = User.objects.create_user("p@example.com", "p@example.com", "PhotoPass123!!")
        Profile.objects.create(user=self.user, email_verified=True)
        self.client.force_login(self.user)

    def test_odd_photo_types_are_refused_everywhere(self):
        lf = {"kind": "Found", "item": "Hat", "description": "Red", "location": "Gym", "date": date.today().isoformat(),
              "contact_name": "P", "contact_method": "email", "contact_email": "p@example.com"}
        r = self.client.post(reverse("lost_found"), {**lf, "image_1": self.photo("TIFF", "hat.tif")})
        self.assertContains(r, "Please use a JPG, PNG, GIF or WebP photo.")
        self.client.post(reverse("listing_create"), {"title": "Tiff", "category": "Free", "location": "x", "description": "",
                                                     "contact_email": "p@example.com", "photos": [self.photo("TIFF", "a.tif")]})
        self.assertFalse(Listing.all_objects.filter(title="Tiff").exists())
        self.client.post(reverse("chat"), {"body": "", "image": self.photo("TIFF", "c.tif")})
        self.assertFalse(ChatMessage.objects.exists())
        # Normal photos still work.
        self.assertEqual(self.client.post(reverse("lost_found"), {**lf, "image_1": self.photo("PNG", "hat.png")}).status_code, 302)
        self.client.post(reverse("chat"), {"body": "", "image": self.photo("JPEG", "c.jpg")})
        self.assertTrue(ChatMessage.objects.exists())


class SecurityScanTests(TestCase):
    def scan(self, fix_versions):
        from types import SimpleNamespace
        from community.management.commands import site_checkup
        report = {"dependencies": [{"name": "pillow", "version": "13.0.0", "vulns": [
            {"id": "GHSA-rr9w-vmjp-9cg9", "aliases": ["CVE-2026-137940"], "fix_versions": fix_versions}]}]}
        result = SimpleNamespace(stdout=__import__("json").dumps(report), stderr="")
        with patch.object(site_checkup.subprocess, "run", return_value=result):
            return site_checkup.check_vulnerabilities()

    def test_reviewed_hole_is_quiet_until_a_fix_comes_out(self):
        self.assertEqual(self.scan([])[0], [])
        problems, _ = self.scan(["13.0.1"])
        self.assertIn("fixed in 13.0.1", problems[0])


class BrowserProtectionTests(TestCase):
    """Checks a scanner (Mozilla Observatory, ChatGPT...) would make: CSP, Permissions-Policy, SRI, XSS."""

    def setUp(self):
        self.member = User.objects.create_user("sam", "sam@example.com", "Island-pass-2026!")
        Profile.objects.update_or_create(user=self.member, defaults={"email_verified": True})

    def test_every_page_sends_csp_and_permissions_policy(self):
        for url in ["/", "/marketplace/", "/lost-found/", "/login/", "/emergency/", "/map/"]:
            response = self.client.get(url, follow=True)
            csp = response.headers.get("Content-Security-Policy", "")
            self.assertIn("script-src 'self' https://cdn.jsdelivr.net", csp, url)
            self.assertNotIn("'unsafe-inline'", csp.split("script-src")[1].split(";")[0], url)
            self.assertIn("object-src 'none'", csp)
            self.assertIn("camera=()", response.headers.get("Permissions-Policy", ""), url)

    def test_outside_files_have_integrity_fingerprint(self):
        html = self.client.get("/").content.decode()
        for tag in re.findall(r"<(?:script|link)[^>]+https://cdn\.jsdelivr\.net[^>]*>", html):
            self.assertIn('integrity="sha384-', tag)
            self.assertIn('crossorigin="anonymous"', tag)
        self.assertIn("bootstrap@5.3.9", html)

    def test_no_script_written_inside_pages(self):
        from pathlib import Path
        from django.conf import settings
        for path in Path(settings.BASE_DIR, "templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(re.search(r"\son[a-z]+\s*=\s*\"", text), path)
            self.assertNotIn("<script>", text, path)

    def test_post_with_script_is_shown_as_text(self):
        self.client.force_login(self.member)
        evil = '<script>alert(1)</script><img src=x onerror=alert(2)>'
        listing = Listing.objects.create(seller=self.member, title=evil, description=evil, category="Free",
                                         price=0, condition="Good", location="Base", contact_email="sam@example.com", moderation_status="approved")
        for url in [listing.get_absolute_url(), "/marketplace/"]:
            html = self.client.get(url).content.decode()
            self.assertNotIn(evil, html, url)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html, url)

    def test_search_box_cannot_inject_script_or_sql(self):
        for q in ['"><script>alert(1)</script>', "' OR 1=1 --", "x'; DROP TABLE community_listing; --"]:
            response = self.client.get("/marketplace/", {"q": q})
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("<script>alert(1)</script>", response.content.decode())
        self.assertTrue(Listing.objects.model._meta.db_table)
        self.assertEqual(self.client.get("/lost-found/", {"q": "' OR '1'='1"}).status_code, 200)

    def test_member_cannot_edit_or_delete_someone_elses_post(self):
        other = User.objects.create_user("lee", "lee@example.com", "Island-pass-2026!")
        listing = Listing.objects.create(seller=other, title="Kayak", description="", category="Free", price=0,
                                         condition="Good", location="Base", contact_email="lee@example.com", moderation_status="approved")
        self.client.force_login(self.member)
        self.assertEqual(self.client.get(reverse("listing_edit", args=[listing.pk])).status_code, 404)
        self.client.post(reverse("listing_delete", args=[listing.pk]))
        self.assertTrue(Listing.objects.filter(pk=listing.pk).exists())


class BrowserProtectionCheckupTests(TestCase):
    """The nightly checkup notices when browser protections go missing or Bootstrap gets old."""

    def fake_site(self, headers, html, latest):
        import json as _json

        class Reply(io.BytesIO):
            def __init__(self, body, headers=None):
                super().__init__(body); self.headers = headers or {}
            def __enter__(self): return self
            def __exit__(self, *a): return False

        def opener(request, timeout=0):
            url = request if isinstance(request, str) else request.full_url
            if "data.jsdelivr.com" in url:
                return Reply(_json.dumps({"tags": {"latest": latest[url.rsplit("/", 1)[1]]}}).encode())
            return Reply(html.encode(), headers)
        return patch("urllib.request.urlopen", opener)

    def test_good_site_passes_and_bad_site_is_reported(self):
        from community.management.commands.site_checkup import check_browser_protections, NEEDED_HEADERS
        from community.security_headers import CONTENT_SECURITY_POLICY
        good_headers = {name: "x" for name in NEEDED_HEADERS} | {"Content-Security-Policy": CONTENT_SECURITY_POLICY,
                                                                  "Cache-Control": "no-cache, no-store, private"}
        good_html = ('<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.9/dist/js/bootstrap.bundle.min.js" '
                     'integrity="sha384-abc" crossorigin="anonymous"></script>'
                     '<input type="hidden" name="csrfmiddlewaretoken" value="x">')
        with self.fake_site(good_headers, good_html, {"bootstrap": "5.3.9"}):
            self.assertEqual(check_browser_protections("https://example.test"), [])
        bad_html = '<script src="https://cdn.jsdelivr.net/npm/bootstrap@5.3.3/dist/js/bootstrap.bundle.min.js"></script>'
        with self.fake_site({}, bad_html, {"bootstrap": "5.3.9"}):
            problems = "\n".join(check_browser_protections("https://example.test"))
        self.assertIn("Content-Security-Policy is missing", problems)
        self.assertIn("Permissions-Policy is missing", problems)
        self.assertIn("without an integrity fingerprint", problems)
        self.assertIn("5.3.9 is out", problems)
        self.assertIn("The form on /login/ has no anti-forgery (CSRF) code.", problems)
        self.assertIn("The login page can be saved in the browser cache.", problems)


class MapGeofenceTests(TestCase):
    """The island map only opens on (or just off) San Clemente Island; the rest of the site stays open."""

    def setUp(self):
        from mapapi.models import Spot
        Spot.objects.create(name="Beach", lat=32.9, lng=-118.5)

    def check(self, lat, lng):
        return self.client.post("/map/check-location/", data=json.dumps({"lat": lat, "lng": lng}), content_type="application/json")

    def test_visitor_off_island_sees_island_only_page_and_no_map_data(self):
        page = self.client.get("/map/")
        self.assertContains(page, "only for people on San Clemente Island")
        self.assertNotContains(page, "/map/assets/")
        self.assertEqual(self.client.get("/map/api/spots/").status_code, 403)
        self.assertContains(self.client.get("/"), "Check my location")
        for url in ["/", "/marketplace/", "/lost-found/", "/emergency/"]:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_far_away_location_is_refused(self):
        for lat, lng in [(32.72, -117.16), (33.343, -118.327), (34.05, -118.24)]:  # San Diego, Catalina, LA
            data = self.check(lat, lng).json()
            self.assertFalse(data["ok"])
            self.assertIn("miles from San Clemente Island", data["message"])
        self.assertEqual(self.client.get("/map/api/spots/").status_code, 403)

    def test_on_island_or_just_offshore_opens_the_map(self):
        self.assertTrue(self.check(33.005, -118.553).json()["ok"])  # Wilson Cove
        self.assertNotContains(self.client.get("/map/"), "only for people on San Clemente Island")
        self.assertEqual(self.client.get("/map/api/spots/").status_code, 200)
        self.assertNotContains(self.client.get("/"), "Check my location")
        self.client.logout()
        self.assertTrue(self.check(32.93, -118.43).json()["ok"])  # about 2 miles off the east coast

    def test_bad_or_missing_location_is_refused(self):
        self.assertEqual(self.client.post("/map/check-location/", data="nope", content_type="application/json").status_code, 400)
        self.assertEqual(self.check(999, 0).status_code, 400)
        self.assertEqual(self.client.get("/map/check-location/").status_code, 405)

    def test_location_check_is_rate_limited(self):
        for _ in range(20):
            self.check(32.72, -117.16)
        self.assertEqual(self.check(33.005, -118.553).status_code, 429)

    def test_staff_can_always_open_the_map(self):
        boss = User.objects.create_user("boss", "boss@example.com", "Admin-pass-2026!", is_staff=True)
        self.client.force_login(boss)
        self.assertEqual(self.client.get("/map/api/spots/").status_code, 200)
        self.assertNotContains(self.client.get("/map/"), "only for people on San Clemente Island")

    def test_member_checks_on_phone_then_map_opens_on_laptop(self):
        member = User.objects.create_user("kim", "kim@example.com", "Island-pass-2026!")
        Profile.objects.update_or_create(user=member, defaults={"email_verified": True})
        self.client.force_login(member)  # the phone
        self.assertTrue(self.check(33.005, -118.553).json()["ok"])
        laptop = self.client_class()
        laptop.force_login(member)  # same account on a laptop that can't find its location (Starlink)
        self.assertEqual(laptop.get("/map/api/spots/").status_code, 200)
        self.assertNotContains(laptop.get("/map/"), "only for people on San Clemente Island")
        laptop.logout()
        self.assertEqual(laptop.get("/map/api/spots/").status_code, 403)  # signed out: back to the location check
