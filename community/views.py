from community.alerts import admin_emails
import time
from mapapi.geofence import has_map_pass
from django.contrib import messages
from django.contrib.auth.models import User
from datetime import timedelta

from django.contrib.auth import login, logout, views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.db.models import Q
from django.conf import settings
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.clickjacking import xframe_options_sameorigin
from random import randint
from .chat import ai_answer, matching_messages, shrink_photo, shrink_upload, with_replies
from .backends import find_accounts
from .codes import check_code, seconds_until_resend, send_code, wait_text
from .holidays import month_highlights
from .forms import AlertSettingsForm, ChatMessageForm, DeleteAccountForm, ContactMessageForm, ListingForm, LostFoundForm, NewPasswordForm, ProfileForm, RegistrationForm, ResetCodeForm, ResetRequestForm, VerifyCodeForm
from .models import Announcement, ChatMessage, ContactMessage, ContentReport, EmailCode, Event, Listing, ListingImage, LostFound, Profile, ReferralPromo, LOST_FOUND_ALERT
from .notifications import notify_subscribers
from .moderation import moderate_text_fields, moderate_uploaded_images
from .sms import send_phone_verification_text
from . import limits

TOO_MANY_REPORTS = "You've sent a lot of reports in a short time. Please wait a bit and try again, or use Contact us."

CONTACTS = [
    ("Command Duty Officer", "(619) 571-9512", "Command Duty Officer (CDO)"),
    ("Security", "(619) 572-6930", "Security desk and non-emergency response"),
    ("Air Terminal", "(619) 524-9182", "Flight and passenger information"),
    ("Federal Fire Department", "(619) 988-0157", "Fed Fire: fire and medical emergencies"),
]


def shrink_new_photos(item):
    """Make newly uploaded Lost & Found photos smaller before they're saved."""
    from django.core.files.uploadedfile import UploadedFile
    for field in ("image_1", "image_2"):
        photo = getattr(item, field)
        if photo and isinstance(getattr(photo, "file", None), UploadedFile) and not photo._committed:
            setattr(item, field, shrink_upload(photo.file))

def send_verification_email(request, profile):
    verification_url = request.build_absolute_uri(
        reverse("verify_email", args=[profile.verification_token])
    )
    send_code(profile.user, EmailCode.VERIFY, extra_text=f"\nOr open this link instead:\n{verification_url}\n")
    return verification_url


TRUSTED_DEVICE_AGE = timedelta(days=30)


class LoginView(auth_views.LoginView):
    """Log in with email + password. "Trust this device" keeps them signed in for 30 days instead of 12 hours."""
    template_name = "registration/login.html"

    def get_form_class(self):
        from .forms import StyledAuthenticationForm
        return StyledAuthenticationForm

    def form_valid(self, form):
        response = super().form_valid(form)
        if form.cleaned_data.get("trust_device"):
            self.request.session.set_expiry(int(TRUSTED_DEVICE_AGE.total_seconds()))
        return response


@login_required
def verify_code(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.email_verified:
        messages.info(request, "Your email is already verified.")
        return redirect("dashboard")
    form = VerifyCodeForm(request.POST if request.method == "POST" and "code" in request.POST else None)
    if request.method == "POST" and request.POST.get("action") == "resend":
        wait = seconds_until_resend(request.user, EmailCode.VERIFY)
        if wait:
            messages.warning(request, f"Please wait {wait_text(wait)} before asking for another code.")
        else:
            try:
                send_verification_email(request, profile)
                messages.success(request, f"A new code was sent to {request.user.email}.")
            except Exception:
                messages.error(request, "We couldn't send the email right now. Please try again in a minute.")
        return redirect("verify_code")
    if form.is_bound and form.is_valid():
        if check_code(request.user, EmailCode.VERIFY, form.cleaned_data["code"]):
            profile.email_verified = True
            profile.save(update_fields=["email_verified"])
            messages.success(request, "Your email is verified. You can post now!")
            return redirect("dashboard")
        form.add_error("code", "That code isn't right or has expired. Check the newest email, or send a new code.")
    return render(request, "registration/verify_code.html", {"form": form})


RESET_SESSION_KEY = "reset_email"
RESET_VERIFIED_KEY = "reset_verified"
RESET_VERIFIED_SECONDS = 15 * 60


def password_reset_request(request):
    form = ResetRequestForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not limits.allow("reset-request", limits.client_ip(request)):
            messages.error(request, "Too many password reset requests. Please wait an hour and try again.")
            return redirect("password_reset")
        email = form.cleaned_data["email"].strip().lower()
        request.session[RESET_SESSION_KEY] = email
        accounts = [user for user in find_accounts(email) if user.is_active and user.email]
        if accounts and not seconds_until_resend(accounts[0], EmailCode.RESET):
            try:
                send_code(accounts[0], EmailCode.RESET)
            except Exception:
                messages.error(request, "We couldn't send the email right now. Please try again in a minute.")
                return redirect("password_reset")
        return redirect("password_reset_code")
    return render(request, "registration/password_reset_form.html", {"form": form})


def password_reset_code(request):
    email = request.session.get(RESET_SESSION_KEY)
    if not email:
        return redirect("password_reset")
    accounts = [user for user in find_accounts(email) if user.is_active and user.email]
    user = accounts[0] if accounts else None
    if request.method == "POST" and request.POST.get("action") == "resend":
        if user:
            wait = seconds_until_resend(user, EmailCode.RESET)
            if wait:
                messages.warning(request, f"Please wait {wait_text(wait)} before asking for another code.")
            else:
                send_code(user, EmailCode.RESET)
                messages.success(request, "A new code is on its way.")
        else:
            messages.success(request, "A new code is on its way.")
        return redirect("password_reset_code")
    form = ResetCodeForm(request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        if user and check_code(user, EmailCode.RESET, form.cleaned_data["code"]):
            # Code is good. Remember that for a short while, then ask for the new password.
            request.session[RESET_VERIFIED_KEY] = {"user": user.pk, "until": time.time() + RESET_VERIFIED_SECONDS}
            return redirect("password_reset_new")
        form.add_error("code", "That code isn't right or has expired. Check the newest email, or send a new code.")
    return render(request, "registration/password_reset_code.html", {"form": form, "email": email})


def password_reset_new(request):
    """Step 2 of a reset: only reachable right after a correct code."""
    verified = request.session.get(RESET_VERIFIED_KEY) or {}
    user = User.objects.filter(pk=verified.get("user"), is_active=True).first()
    if not user or verified.get("until", 0) < time.time():
        request.session.pop(RESET_VERIFIED_KEY, None)
        messages.error(request, "Please enter your code first. If it's been more than 15 minutes, ask for a new one.")
        return redirect("password_reset_code" if request.session.get(RESET_SESSION_KEY) else "password_reset")
    form = NewPasswordForm(user, request.POST if request.method == "POST" else None)
    if request.method == "POST" and form.is_valid():
        user.set_password(form.cleaned_data["new_password1"])
        user.save()
        profile, _ = Profile.objects.get_or_create(user=user)
        profile.failed_logins = 0
        profile.login_locked = False
        profile.email_verified = True  # they just proved they can read this inbox
        profile.save(update_fields=["failed_logins", "login_locked", "email_verified"])
        request.session.pop(RESET_SESSION_KEY, None)
        request.session.pop(RESET_VERIFIED_KEY, None)
        login(request, user, backend="community.backends.EmailOrUsernameBackend")
        messages.success(request, "Your password was changed and you're signed in.")
        return redirect("dashboard")
    return render(request, "registration/password_reset_new.html", {"form": form})

def log_form_problem(where, request, form):
    """Write why a post was refused to the server error log (field names and messages only, no personal data)."""
    import logging
    files = {name: f"{f.name} {f.size // 1024} KB {f.content_type}" for name, f in request.FILES.items()}
    logging.getLogger("django.request").warning("Post refused on %s: %s | files: %s", where, form.errors.get_json_data(), files)

def needs_verified_email(request):
    """Return a redirect for signed-in members who haven't verified their email yet, else None."""
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.can_post:
        return None
    messages.error(request, "Please verify your email before posting. Enter the 6-digit code we emailed you.")
    return redirect("verify_code")

def run_moderation(text_values, files):
    status, reason = moderate_text_fields(*text_values)
    if status != "approved":
        return status, reason
    return moderate_uploaded_images(files)

def notify_admin_of_report(request, item_label, reporter, reason):
    reporter_label = reporter.username if reporter else "an anonymous visitor"
    admin_url = request.build_absolute_uri(reverse("admin:community_contentreport_changelist"))
    send_mail(
        f"SCI List: content reported - {item_label}",
        f"{reporter_label} reported \"{item_label}\" as inappropriate.\n\n"
        f"Reason given: {reason or 'No reason given.'}\n\n"
        f"Review it here: {admin_url}",
        None,
        admin_emails(),
        fail_silently=True,
    )

def home(request):
    Event.purge_expired()
    today = timezone.localdate()
    month = today.month
    # Local preview only: /?month=7 shows July's holiday slides. Ignored on the live site.
    if settings.DEBUG and request.GET.get("month", "").isdigit() and 1 <= int(request.GET["month"]) <= 12:
        month = int(request.GET["month"])
    return render(request, "community/home.html", {
        "month_holidays": month_highlights(today.year, month),
        "flights_url": FLIGHTS_PREVIEW_URL,
        "listings": Listing.objects.filter(is_sold=False, moderation_status="approved")[:4],
        "events": Event.objects.upcoming()[:3],
        "contacts": CONTACTS[:3],
        "promo": ReferralPromo.current(),
        "categories": Listing.CATEGORIES,
        "map_allowed": has_map_pass(request),
    })

# Visitors who aren't signed up can look at the marketplace and lost & found (not the chat),
# but only members can post, message, or see sellers' contact details.
def marketplace(request):
    Listing.purge_done()
    listings = Listing.objects.filter(moderation_status__in=["approved", "pending"])
    query, category, condition = request.GET.get("q", "").strip(), request.GET.get("category", ""), request.GET.get("condition", "")
    if query: listings = listings.filter(Q(title__icontains=query) | Q(description__icontains=query) | Q(location__icontains=query))
    if category: listings = listings.filter(category=category)
    if condition: listings = listings.filter(condition=condition)
    if request.GET.get("available") == "1": listings = listings.filter(is_sold=False)

    grouped = None
    if not query and not category and not condition:
        grouped = []
        for value, label in Listing.CATEGORIES:
            category_listings = listings.filter(category=value)
            total = category_listings.count()
            if total:
                grouped.append({"value": value, "label": label, "listings": category_listings[:4], "total": total})

    return render(request, "community/marketplace.html", {"listings": listings, "grouped": grouped, "categories": Listing.CATEGORIES, "conditions": Listing.CONDITIONS, "query": query, "selected_category": category, "selected_condition": condition})

def listing_detail(request, pk):
    if request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser):
        listing = get_object_or_404(Listing.all_objects, pk=pk)
    else:
        listing = get_object_or_404(Listing.all_objects, pk=pk)
        if listing.moderation_status == "rejected" and listing.seller != request.user:
            raise Http404()
    return render(request, "community/listing_detail.html", {"listing": listing, "photos": listing.images.all()})

@login_required
def listing_create(request):
    if blocked := needs_verified_email(request): return blocked
    profile, _ = Profile.objects.get_or_create(user=request.user)
    initial = {}
    if request.method == "GET":
        initial = {"contact_email": request.user.email, "contact_phone": profile.phone}
    form = ListingForm(request.POST or None, request.FILES or None, initial=initial)
    if request.method == "POST" and not form.is_valid():
        log_form_problem("new listing", request, form)
    if request.method == "POST" and form.is_valid():
        listing = form.save(commit=False)
        listing.seller = request.user
        status, reason = run_moderation([listing.title, listing.description], form.cleaned_data["photos"])
        listing.moderation_status = status
        listing.moderation_notes = reason
        listing.save()
        for photo in form.cleaned_data["photos"]:
            ListingImage.objects.create(listing=listing, image=shrink_upload(photo))
        if status == "approved":
            notify_subscribers(request, listing.category, listing.title, listing.get_absolute_url(), request.user, text=listing.description)
            messages.success(request, "Listing published successfully.")
        else:
            messages.success(request, "Listing submitted and sent to admin for review.")
        return redirect(listing)
    if request.method == "POST":
        messages.error(request, "The listing was not posted. Please correct the highlighted fields.")
    return render(request, "community/listing_form.html", {"form": form, "heading": "Create a listing"})

@login_required
def listing_edit(request, pk):
    listing = get_object_or_404(Listing, pk=pk, seller=request.user)
    form = ListingForm(request.POST or None, request.FILES or None, instance=listing)
    if request.method == "POST" and form.is_valid():
        listing = form.save(commit=False)
        status, reason = run_moderation([listing.title, listing.description], form.cleaned_data["photos"])
        listing.moderation_status = status
        listing.moderation_notes = reason
        listing.save()
        new_photos = form.cleaned_data["photos"]
        if new_photos:
            for photo in new_photos:
                ListingImage.objects.create(listing=listing, image=shrink_upload(photo))
        if status == "approved":
            messages.success(request, "Listing updated.")
        else:
            messages.success(request, "Listing updated and sent to admin for review.")
        return redirect("dashboard")
    return render(request, "community/listing_form.html", {"form": form, "heading": "Edit listing"})

@login_required
def listing_delete(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    if listing.seller != request.user and not request.user.is_staff:
        messages.error(request, "You do not have permission to delete this listing.")
        return redirect(listing)
    if request.method == "POST": listing.delete(); messages.success(request, "Listing deleted."); return redirect("dashboard")
    return render(request, "community/confirm_delete.html", {"listing": listing})

def events(request):
    Event.purge_expired()
    return render(request, "community/events.html", {"events": Event.objects.upcoming()})
def announcements(request): return render(request, "community/announcements.html", {"announcements": Announcement.objects.all()})
def emergency(request): return render(request, "community/emergency.html", {"contacts": CONTACTS})

# Live flight map centered on San Clemente Island (ADS-B Exchange).
FLIGHTS_URL = "https://globe.adsbexchange.com/?lat=32.92&lon=-118.50&zoom=9"
# Smaller box on the homepage: same spot, without the side panel.
FLIGHTS_PREVIEW_URL = FLIGHTS_URL + "&hideSidebar"


def flights(request): return render(request, "community/flights.html", {"flights_url": FLIGHTS_URL})

def lost_found(request):
    LostFound.purge_done()
    form = LostFoundForm(request.POST or None, request.FILES or None)
    show_post_form = False
    query = request.GET.get("q", "").strip()
    reported_on = request.GET.get("reported_on", "").strip()
    sort = request.GET.get("sort", "newest")
    if request.user.is_authenticated and (request.user.is_staff or request.user.is_superuser):
        items_query = LostFound.objects.all()
    else:
        items_query = LostFound.objects.filter(moderation_status__in=["approved", "pending"])

    if query:
        items_query = items_query.filter(Q(item__icontains=query) | Q(description__icontains=query) | Q(location__icontains=query))

    if reported_on:
        items_query = items_query.filter(created_at__date=reported_on)

    # Still-missing items first; found / returned ones drop to the bottom.
    if sort == "oldest":
        items_query = items_query.order_by("resolved", "created_at")
    else:
        sort = "newest"
        items_query = items_query.order_by("resolved", "-created_at")

    if request.method == "POST":
        show_post_form = True
        if not request.user.is_authenticated: messages.info(request, "Please log in to post an item."); return redirect("login")
        if blocked := needs_verified_email(request): return blocked
        if not form.is_valid():
            log_form_problem("lost & found", request, form)
        if form.is_valid():
            item = form.save(commit=False)
            item.user = request.user
            status, reason = run_moderation(
                [item.item, item.description],
                [form.cleaned_data.get("image_1"), form.cleaned_data.get("image_2")],
            )
            item.moderation_status = status
            item.moderation_notes = reason
            shrink_new_photos(item)
            item.save()
            if status == "approved":
                notify_subscribers(request, LOST_FOUND_ALERT, f"{item.kind}: {item.item}", reverse("lost_found"), request.user, text=item.description)
                messages.success(request, "Post added.")
            else:
                messages.success(request, "Post submitted and sent to admin for review.")
            return redirect("lost_found")
    return render(request, "community/lost_found.html", {
        "items_found": items_query.filter(kind="Found"),
        "items_lost": items_query.filter(kind="Lost"),
        "form": form,
        "show_post_form": show_post_form,
        "query": query,
        "reported_on": reported_on,
        "current_sort": sort,
    })


@login_required
def lost_found_delete(request, pk):
    item = get_object_or_404(LostFound, pk=pk)
    if item.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        messages.error(request, "You do not have permission to delete this report.")
        return redirect("lost_found")
    if request.method == "POST":
        item.delete()
        messages.success(request, "Report deleted.")
    return redirect("lost_found")


@login_required
def lost_found_mark_done(request, pk):
    """The poster (or an admin) marks a report FOUND / RETURNED, or takes that back."""
    item = get_object_or_404(LostFound, pk=pk)
    if item.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        messages.error(request, "Only the person who posted this can mark it.")
        return redirect("lost_found")
    if request.method == "POST":
        item.resolved = request.POST.get("done") == "1"
        item.save(update_fields=["resolved"])
        if item.resolved:
            messages.success(request, f"Marked {item.done_label}. It stays up for 3 months so people know, then it's removed.")
        else:
            messages.success(request, "Back to open.")
    return redirect("lost_found")


@login_required
def listing_mark_done(request, pk):
    """The seller (or an admin) marks a listing SOLD / TAKEN / CLOSED, or takes that back."""
    listing = get_object_or_404(Listing, pk=pk)
    if listing.seller != request.user and not (request.user.is_staff or request.user.is_superuser):
        messages.error(request, "Only the person who posted this can mark it.")
        return redirect(listing)
    if request.method == "POST":
        listing.is_sold = request.POST.get("done") == "1"
        listing.save(update_fields=["is_sold"])
        if listing.is_sold:
            messages.success(request, f"Marked {listing.done_label}. It stays up for 3 months so people know, then it's removed.")
        else:
            messages.success(request, "Back to available.")
    return redirect(listing)


@login_required
def lost_found_edit(request, pk):
    item = get_object_or_404(LostFound, pk=pk)
    if item.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        messages.error(request, "You do not have permission to edit this report.")
        return redirect("lost_found")
    form = LostFoundForm(request.POST or None, request.FILES or None, instance=item)
    if request.method == "POST" and form.is_valid():
        item = form.save(commit=False)
        status, reason = run_moderation(
            [item.item, item.description],
            [form.cleaned_data.get("image_1"), form.cleaned_data.get("image_2")],
        )
        item.moderation_status = status
        item.moderation_notes = reason
        shrink_new_photos(item)
        item.save()
        if status == "approved":
            messages.success(request, "Report updated.")
        else:
            messages.success(request, "Report updated and sent to admin for review.")
        return redirect("dashboard")
    return render(request, "community/lost_found_form.html", {"form": form, "heading": "Edit report"})


def report_listing(request, pk):
    listing = get_object_or_404(Listing.all_objects, pk=pk)
    if request.method == "POST":
        if not limits.allow("report", limits.client_ip(request)):
            messages.error(request, TOO_MANY_REPORTS)
            return redirect("marketplace")
        reason = request.POST.get("reason", "").strip()[:255]
        reporter = request.user if request.user.is_authenticated else None
        if reporter:
            report, created = ContentReport.objects.get_or_create(
                reporter=reporter,
                listing=listing,
                defaults={"reason": reason},
            )
            if not created and reason:
                report.reason = reason
                report.save(update_fields=["reason"])
        else:
            ContentReport.objects.create(listing=listing, reason=reason)
        listing.moderation_status = "pending"
        listing.moderation_notes = "Flagged by a community report."
        listing.save(update_fields=["moderation_status", "moderation_notes"])
        notify_admin_of_report(request, listing.title, reporter, reason)
        messages.success(request, "Thanks. Your report was sent to admin for review.")
    return redirect("marketplace")


def report_lost_found(request, pk):
    item = get_object_or_404(LostFound, pk=pk)
    if request.method == "POST":
        if not limits.allow("report", limits.client_ip(request)):
            messages.error(request, TOO_MANY_REPORTS)
            return redirect("lost_found")
        reason = request.POST.get("reason", "").strip()[:255]
        reporter = request.user if request.user.is_authenticated else None
        if reporter:
            report, created = ContentReport.objects.get_or_create(
                reporter=reporter,
                lost_found=item,
                defaults={"reason": reason},
            )
            if not created and reason:
                report.reason = reason
                report.save(update_fields=["reason"])
        else:
            ContentReport.objects.create(lost_found=item, reason=reason)
        item.moderation_status = "pending"
        item.moderation_notes = "Flagged by a community report."
        item.save(update_fields=["moderation_status", "moderation_notes"])
        notify_admin_of_report(request, item.item, reporter, reason)
        messages.success(request, "Thanks. Your report was sent to admin for review.")
    return redirect("lost_found")

def app_manifest(request):
    return render(request, "pwa/manifest.webmanifest", content_type="application/manifest+json")

def service_worker(request):
    response = render(request, "pwa/sw.js", content_type="application/javascript")
    response["Cache-Control"] = "no-cache"
    return response

def offline(request): return render(request, "pwa/offline.html")

def visible_chat_messages(user):
    messages_qs = ChatMessage.objects.select_related("user")
    if user.is_authenticated and (user.is_staff or user.is_superuser):
        return messages_qs
    if user.is_authenticated:
        return messages_qs.filter(Q(moderation_status="approved") | Q(user=user))
    return messages_qs.none()  # Island Chat is members only

@xframe_options_sameorigin
def chat(request):
    ChatMessage.purge_old_photos()
    form = ChatMessageForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if not request.user.is_authenticated: messages.info(request, "Please log in to post in the chat."); return redirect("login")
        if not Profile.objects.get_or_create(user=request.user)[0].can_post:
            messages.error(request, "Please verify your email before posting. The link is in your inbox.")
            return redirect("chat")
        if form.is_valid():
            chat_message = form.save(commit=False)
            chat_message.user = request.user
            image = form.cleaned_data.get("image")
            status, reason = run_moderation([chat_message.body], [image])
            chat_message.moderation_status = "approved" if status == "approved" else "pending"
            chat_message.moderation_notes = reason
            if image:
                chat_message.image = shrink_photo(image)
            chat_message.save()
            if chat_message.moderation_status != "approved":
                messages.success(request, "Your message was sent to admin for review before others can see it.")
            return redirect(reverse("chat") + "#chat-bottom")

    visible = visible_chat_messages(request.user)
    query = request.GET.get("q", "").strip()[:200] if request.user.is_authenticated else ""
    answer, cited = None, []
    if query:
        chat_messages = with_replies(visible, list(matching_messages(visible, query).order_by("-created_at")[:15]))[:40]
        recent_photos = list(visible.filter(moderation_status="approved", created_at__gte=timezone.now() - ChatMessage.PHOTO_LIFETIME).exclude(image="").order_by("-created_at")[:4])
        if limits.allow("ai-search", limits.client_ip(request)):
            answer, cited_ids = ai_answer(query, chat_messages, recent_photos)
        else:
            cited_ids = []
        by_id = {m.pk: m for m in chat_messages + recent_photos}
        cited = [by_id[i] for i in cited_ids if i in by_id]
        chat_messages += [m for m in cited if m not in chat_messages]
        chat_messages.sort(key=lambda m: m.created_at, reverse=True)
    else:
        chat_messages = list(visible.order_by("-created_at")[:100])[::-1]
    return render(request, "community/chat.html", {
        "form": form,
        "chat_messages": chat_messages,
        "query": query,
        "answer": answer,
        "cited": cited,
        "can_post": request.user.is_authenticated and Profile.objects.get_or_create(user=request.user)[0].can_post,
        "last_id": max((m.pk for m in chat_messages), default=0),
    })

def chat_updates(request):
    try:
        after = int(request.GET.get("after", 0))
    except ValueError:
        after = 0
    new_messages = list(visible_chat_messages(request.user).filter(pk__gt=after).order_by("created_at")[:50])
    html = "".join(render_to_string("community/_chat_message.html", {"message": m}, request=request) for m in new_messages)
    return JsonResponse({"html": html, "last_id": new_messages[-1].pk if new_messages else after})

@login_required
def chat_delete(request, pk):
    chat_message = get_object_or_404(ChatMessage, pk=pk)
    if chat_message.user != request.user and not (request.user.is_staff or request.user.is_superuser):
        messages.error(request, "You can only delete your own messages.")
    elif request.method == "POST":
        chat_message.image.delete(save=False)
        chat_message.delete()
        messages.success(request, "Message deleted.")
    return redirect("chat")

@login_required
def chat_edit(request, pk):
    chat_message = get_object_or_404(ChatMessage, pk=pk)
    if chat_message.user != request.user:
        messages.error(request, "You can only edit your own messages.")
        return redirect("chat")
    if request.method == "POST":
        body = request.POST.get("body", "").strip()[:1000]
        if not body and not chat_message.image:
            messages.error(request, "A message can't be empty. Use Delete to remove it.")
        elif body != chat_message.body:
            status, reason = run_moderation([body], [])
            chat_message.body = body
            chat_message.edited_at = timezone.now()
            chat_message.moderation_status = "approved" if status == "approved" else "pending"
            chat_message.moderation_notes = reason
            chat_message.save(update_fields=["body", "edited_at", "moderation_status", "moderation_notes"])
            if chat_message.moderation_status != "approved":
                messages.success(request, "Your edit was sent to admin for review before others can see it.")
    return redirect(reverse("chat") + f"#m{chat_message.pk}")

def report_chat_message(request, pk):
    chat_message = get_object_or_404(ChatMessage, pk=pk)
    if request.method == "POST":
        if not limits.allow("report", limits.client_ip(request)):
            messages.error(request, TOO_MANY_REPORTS)
            return redirect("chat")
        reason = request.POST.get("reason", "").strip()[:255]
        reporter = request.user if request.user.is_authenticated else None
        if reporter:
            report, created = ContentReport.objects.get_or_create(
                reporter=reporter,
                chat_message=chat_message,
                defaults={"reason": reason},
            )
            if not created and reason:
                report.reason = reason
                report.save(update_fields=["reason"])
        else:
            ContentReport.objects.create(chat_message=chat_message, reason=reason)
        chat_message.moderation_status = "pending"
        chat_message.moderation_notes = "Flagged by a community report."
        chat_message.save(update_fields=["moderation_status", "moderation_notes"])
        notify_admin_of_report(request, f"chat message by {chat_message.user.username}", reporter, reason)
        messages.success(request, "Thanks. Your report was sent to admin for review.")
    return redirect("chat")

def alerts_off(request, token):
    profile = get_object_or_404(Profile, alerts_token=token)
    if request.method == "POST":
        profile.alert_categories = []
        profile.alert_keywords = ""
        profile.save(update_fields=["alert_categories", "alert_keywords"])
        messages.success(request, "All email alerts are turned off. You can turn them back on from your dashboard.")
        return redirect("home")
    return render(request, "community/alerts_off.html", {"profile": profile})

@login_required
def delete_account(request):
    user = request.user
    if user.is_superuser:
        messages.error(request, "The main admin account can't be deleted from the website.")
        return redirect("dashboard")
    form = DeleteAccountForm(user, request.POST or None)
    if request.method == "POST" and form.is_valid():
        for chat_message in user.chat_messages.all(): chat_message.image.delete(save=False)
        for photo in ListingImage.objects.filter(listing__seller=user): photo.image.delete(save=False)
        for listing in Listing.all_objects.filter(seller=user): listing.image.delete(save=False)
        for item in LostFound.objects.filter(user=user): item.image_1.delete(save=False); item.image_2.delete(save=False)
        logout(request)
        user.delete()
        messages.success(request, "Your account and everything you posted have been deleted.")
        return redirect("home")
    return render(request, "community/delete_account.html", {"form": form})

def register(request):
    form = RegistrationForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        if not limits.allow("signup", limits.client_ip(request)):
            messages.error(request, "Too many new accounts from this connection. Please try again in an hour.")
            return render(request, "registration/register.html", {"form": form})
        user = form.save()
        profile = Profile.objects.create(user=user)
        login(request, user)
        try:
            send_verification_email(request, profile)
            messages.success(request, f"Account created! We emailed a 6-digit code to {user.email}. Enter it below to verify your email.")
        except Exception:
            messages.warning(request, "Account created, but we couldn't send the code. Tap \u201cSend a new code\u201d to try again.")
        return redirect("verify_code")
    return render(request, "registration/register.html", {"form": form})

def verify_email(request, token):
    profile = get_object_or_404(Profile, verification_token=token)
    profile.email_verified = True
    profile.save(update_fields=["email_verified"])
    messages.success(request, "Your email address is verified. You can now post listings.")
    return redirect("dashboard" if request.user.is_authenticated else "login")

@login_required
def resend_verification(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    if profile.email_verified:
        messages.info(request, "Your email is already verified.")
        return redirect("dashboard")
    return redirect("verify_code")

@login_required
def dashboard(request):
    profile, _ = Profile.objects.get_or_create(user=request.user)
    has_phone = bool((profile.phone or "").strip())
    can_post_listing = True
    alerts_post = request.method == "POST" and request.POST.get("form_type") == "alerts"
    form = ProfileForm(request.POST if request.method == "POST" and not alerts_post else None, instance=profile)
    alerts_form = AlertSettingsForm(request.POST if alerts_post else None, initial={
        "alert_categories": profile.alert_categories, "alert_other": bool(profile.alert_keywords), "alert_keywords": profile.alert_keywords,
    })
    if alerts_post and alerts_form.is_valid():
        profile.alert_categories = alerts_form.cleaned_data["alert_categories"]
        profile.alert_keywords = alerts_form.cleaned_data["alert_keywords"]
        profile.save(update_fields=["alert_categories", "alert_keywords"])
        messages.success(request, "Email alerts saved." if profile.alert_categories or profile.alert_keywords else "Email alerts turned off.")
        return redirect(reverse("dashboard") + "#email-alerts")
    if request.method == "POST" and not alerts_post and form.is_valid(): form.save(); messages.success(request, "Profile updated."); return redirect("dashboard")
    report_queryset = LostFound.objects.all() if (request.user.is_staff or request.user.is_superuser) else LostFound.objects.filter(user=request.user)
    return render(request, "community/dashboard.html", {
        "profile": profile,
        "has_phone": has_phone,
        "can_post_listing": can_post_listing,
        "phone_code_sent": bool(profile.phone_verification_sent_at),
        "profile_form": form,
        "alerts_form": alerts_form,
        "passkeys": request.user.passkeys.all(),
        "listings": request.user.listings.all(),
        "inquiries": sum((list(x.messages.all()) for x in request.user.listings.all()), []),
        "lost_found_reports": report_queryset,
    })


@login_required
def send_phone_verification(request):
    if request.method != "POST":
        return redirect("dashboard")

    profile, _ = Profile.objects.get_or_create(user=request.user)
    if not profile.phone:
        messages.error(request, "Add a phone number first, then request a verification code.")
        return redirect("dashboard")

    code = f"{randint(0, 999999):06d}"
    profile.phone_verified = False
    profile.set_phone_verification_code(code)
    profile.save(update_fields=[
        "phone_verified",
        "phone_verification_code",
        "phone_verification_sent_at",
        "phone_verification_expires_at",
    ])

    sent, error = send_phone_verification_text(profile.phone, code)
    if sent:
        messages.success(request, "Verification code sent by text message.")
    else:
        if settings.DEBUG:
            messages.info(request, f"SMS is not configured. Test code: {code}")
        messages.error(request, error or "Could not send verification text.")
    return redirect("dashboard")


def contact_admin(request):
    initial = {}
    if request.user.is_authenticated:
        initial = {"name": request.user.get_full_name() or request.user.username, "email": request.user.email}
    form = ContactMessageForm(request.POST or None, initial=initial, logged_in=request.user.is_authenticated)
    if request.method == "POST" and form.is_valid():
        if form.is_spam():
            # Look like it worked so the bot moves on, but save nothing and email nobody.
            messages.success(request, "Your message was sent. An admin will get back to you soon.")
            return redirect("contact_admin")
        if not limits.allow("contact", limits.client_ip(request)):
            messages.error(request, "You've sent several messages already. Please wait an hour before sending another.")
            return render(request, "community/contact.html", {"form": form})
        contact_message = form.save()
        send_mail(
            f"SCI List contact message from {contact_message.name}",
            f"{contact_message.message}\n\nReply to: {contact_message.email}",
            None,
            admin_emails(),
            fail_silently=True,
        )
        messages.success(request, "Your message was sent. An admin will get back to you soon.")
        return redirect("contact_admin")
    return render(request, "community/contact.html", {"form": form})

@login_required
def verify_phone(request):
    if request.method != "POST":
        return redirect("dashboard")

    profile, _ = Profile.objects.get_or_create(user=request.user)
    submitted_code = (request.POST.get("phone_code") or "").strip()
    if not submitted_code:
        messages.error(request, "Enter the 6-digit verification code from your text message.")
        return redirect("dashboard")

    if profile.is_phone_code_valid(submitted_code):
        profile.phone_verified = True
        profile.clear_phone_verification_code()
        profile.save(update_fields=[
            "phone_verified",
            "phone_verification_code",
            "phone_verification_sent_at",
            "phone_verification_expires_at",
        ])
        messages.success(request, "Phone number verified. You can now post listings.")
    else:
        messages.error(request, "Invalid or expired code. Request a new verification code and try again.")

    return redirect("dashboard")


# --- Notification bell -----------------------------------------------------------------------------
from django.utils.http import url_has_allowed_host_and_scheme  # noqa: E402
from django.views.decorators.http import require_POST  # noqa: E402
from .models import Notification  # noqa: E402
from . import bell  # noqa: E402


@login_required
def notifications(request):
    bell.purge_old()
    items = list(request.user.notifications.all()[:100])
    return render(request, "community/notifications.html", {"items": items})


@login_required
def notification_open(request, pk):
    """Mark one notification read and go to what it's about."""
    item = get_object_or_404(Notification, pk=pk, user=request.user)
    if not item.read:
        item.read = True
        item.save(update_fields=["read"])
    target = item.url or reverse("notifications")
    if not target.startswith("/") or not url_has_allowed_host_and_scheme(target, allowed_hosts={request.get_host()}):
        target = reverse("notifications")
    return redirect(target)


def _back(request):
    back = request.POST.get("next", "")
    if not back.startswith("/") or not url_has_allowed_host_and_scheme(back, allowed_hosts={request.get_host()}):
        back = reverse("notifications")
    return redirect(back)


@login_required
@require_POST
def notification_clear(request, pk):
    """Remove one notification from the bell (only the owner can)."""
    request.user.notifications.filter(pk=pk).delete()
    return _back(request)


@login_required
@require_POST
def notifications_clear_all(request):
    request.user.notifications.all().delete()
    return _back(request)
