"""Tell the site owner about a problem: a bell message for every admin plus an email.

The same alert is sent at most once per `once_per` key (for example once a day), so a problem that
lasts for hours doesn't flood the inbox.
"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail

from .models import Notification


def admin_emails():
    """Everyone who gets owner emails. REPORT_ADMIN_EMAIL can hold several, split by commas."""
    raw = getattr(settings, "REPORT_ADMIN_EMAIL", "") or ""
    return [email.strip() for email in raw.split(",") if email.strip()]


def alert_admins(key, subject, text, url="/admin/", icon="bi-shield-exclamation"):
    """Ring the bell for every admin and email REPORT_ADMIN_EMAIL. Returns False if already sent for this key."""
    if Notification.objects.filter(key=key).exists():
        return False
    admins = get_user_model().objects.filter(is_superuser=True, is_active=True)
    for admin in admins:
        Notification.objects.create(user=admin, icon=icon, text=text[:255], url=url, key=key)
    to = admin_emails()
    if to:
        try:
            send_mail(f"SCI List: {subject}", text, settings.DEFAULT_FROM_EMAIL, to, fail_silently=False)
        except Exception:
            pass  # the bell message still went out
    return True


def email_owner(subject, text):
    """A plain email to the owner, no bell (used for the weekly all-good report)."""
    to = admin_emails()
    if not to:
        return False
    try:
        send_mail(f"SCI List: {subject}", text, settings.DEFAULT_FROM_EMAIL, to, fail_silently=False)
        return True
    except Exception:
        return False
