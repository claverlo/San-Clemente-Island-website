"""Warn the site owner when the hosting account is nearly full.

Run once a day (a PythonAnywhere scheduled task does this). When the account
passes the warning level it rings the bell for every admin and emails
REPORT_ADMIN_EMAIL, at most once a week so it doesn't nag.
"""
import os
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.core.management.base import BaseCommand
from django.utils import timezone

from community.models import Notification


def folder_size(path):
    """Bytes used by everything under path (links are not followed)."""
    total = 0
    stack = [str(path)]
    while stack:
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        elif entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        pass
        except OSError:
            pass
    return total


def storage_report():
    """(used bytes, limit bytes, percent used) for the hosting account."""
    used = folder_size(getattr(settings, "STORAGE_ROOT", Path.home()))
    limit = int(float(getattr(settings, "STORAGE_LIMIT_GB", 5)) * 1024 ** 3)
    return used, limit, round(used * 100 / limit, 1)


def gb(n):
    return f"{n / 1024 ** 3:.2f} GB"


class Command(BaseCommand):
    help = "Check how full the hosting account is and warn the admins at 90%."

    def add_arguments(self, parser):
        parser.add_argument("--warn-at", type=float, default=getattr(settings, "STORAGE_WARN_PERCENT", 90))

    def handle(self, *args, **options):
        used, limit, percent = storage_report()
        self.stdout.write(f"Storage: {gb(used)} of {gb(limit)} used ({percent}%)")
        if percent < options["warn_at"]:
            return

        year, week, _ = timezone.localdate().isocalendar()
        key = f"storage-full-{year}-{week}"
        text = f"Website storage is {percent}% full ({gb(used)} of {gb(limit)}). Delete old photos or get more space."
        admins = get_user_model().objects.filter(is_superuser=True, is_active=True)
        already = Notification.objects.filter(key=key).exists()
        if already:
            self.stdout.write("Already warned this week.")
            return
        for admin in admins:
            Notification.objects.create(user=admin, icon="bi-hdd-fill", text=text, url="/admin/", key=key)
        from community.alerts import admin_emails
        to = admin_emails()
        if to:
            try:
                send_mail("SCI List: website storage is almost full", text + "\n\nReply to Claude to clean up or upgrade.",
                          settings.DEFAULT_FROM_EMAIL, to, fail_silently=False)
            except Exception as exc:  # the bell still went out
                self.stderr.write(f"Email failed: {exc}")
        self.stdout.write(f"Warned {admins.count()} admin(s).")
