from django import forms
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.models import User
from django.utils import timezone
from .models import Announcement, ChatMessage, ContactMessage, ContentReport, Event, Listing, ListingImage, LostFound, Profile, ReferralPromo, SellerMessage, SiteCheckup


class UserListingInline(admin.TabularInline):
    model = Listing
    extra = 0
    fields = ("title", "category", "price", "is_sold", "created_at")
    readonly_fields = ("created_at",)
    show_change_link = True
    verbose_name = "User post"
    verbose_name_plural = "User posts (select Delete and save to remove individual posts)"


class UserProfileInline(admin.StackedInline):
    model = Profile
    extra = 0
    max_num = 1


admin.site.unregister(User)


@admin.register(User)
class CommunityUserAdmin(UserAdmin):
    inlines = (UserProfileInline, UserListingInline)


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = ("title", "category", "moderation_status", "price", "seller", "is_sold", "deleted_at", "created_at")
    list_filter = ("category", "condition", "moderation_status", "is_sold", "deleted_at")
    search_fields = ("title", "description", "seller__username", "seller__first_name", "seller__last_name")
    readonly_fields = ("deleted_at",)
    actions = ("approve_posts", "reject_posts", "move_to_trash", "restore_posts")

    def get_queryset(self, request):
        return Listing.all_objects.get_queryset()

    @admin.action(description="Move selected posts to trash")
    def move_to_trash(self, request, queryset):
        count = queryset.filter(deleted_at__isnull=True).update(deleted_at=timezone.now())
        self.message_user(request, f"{count} post(s) moved to trash.")

    @admin.action(description="Approve selected posts")
    def approve_posts(self, request, queryset):
        count = queryset.update(moderation_status="approved", moderation_notes="")
        self.message_user(request, f"{count} post(s) approved.")

    @admin.action(description="Reject selected posts")
    def reject_posts(self, request, queryset):
        count = queryset.update(moderation_status="rejected")
        self.message_user(request, f"{count} post(s) rejected.")

    @admin.action(description="Restore selected deleted posts")
    def restore_posts(self, request, queryset):
        count = queryset.filter(deleted_at__isnull=False).update(deleted_at=None)
        self.message_user(request, f"{count} post(s) restored.")

    def delete_model(self, request, obj):
        obj.delete()

    def delete_queryset(self, request, queryset):
        queryset.update(deleted_at=timezone.now())


@admin.register(LostFound)
class LostFoundAdmin(admin.ModelAdmin):
    list_display = ("item", "kind", "moderation_status", "user", "location", "created_at")
    list_filter = ("kind", "moderation_status", "resolved", "created_at")
    search_fields = ("item", "description", "user__username", "contact_name")
    actions = ("approve_reports", "reject_reports")

    @admin.action(description="Approve selected reports")
    def approve_reports(self, request, queryset):
        count = queryset.update(moderation_status="approved", moderation_notes="")
        self.message_user(request, f"{count} report(s) approved.")

    @admin.action(description="Reject selected reports")
    def reject_reports(self, request, queryset):
        count = queryset.update(moderation_status="rejected")
        self.message_user(request, f"{count} report(s) rejected.")


@admin.register(ContentReport)
class ContentReportAdmin(admin.ModelAdmin):
    list_display = ("id", "reporter", "listing", "lost_found", "chat_message", "reason", "status", "created_at")
    list_filter = ("status", "created_at")
    search_fields = ("reporter__username", "reason", "listing__title", "lost_found__item", "chat_message__body")
    actions = ("approve_reported_post", "reject_reported_post")

    @admin.action(description="Put post back on the website (approve)")
    def approve_reported_post(self, request, queryset):
        count = 0
        for report in queryset:
            target = report.listing or report.lost_found or report.chat_message
            if target:
                target.moderation_status = "approved"
                target.moderation_notes = ""
                target.save(update_fields=["moderation_status", "moderation_notes"])
                count += 1
            report.status = "resolved"
            report.save(update_fields=["status"])
        self.message_user(request, f"{count} post(s) approved and restored to the website.")

    @admin.action(description="Decline post (reject, keep off the website)")
    def reject_reported_post(self, request, queryset):
        count = 0
        for report in queryset:
            target = report.listing or report.lost_found or report.chat_message
            if target:
                target.moderation_status = "rejected"
                target.save(update_fields=["moderation_status"])
                count += 1
            report.status = "resolved"
            report.save(update_fields=["status"])
        self.message_user(request, f"{count} post(s) declined and kept off the website.")


@admin.register(ChatMessage)
class ChatMessageAdmin(admin.ModelAdmin):
    list_display = ("__str__", "user", "moderation_status", "created_at")
    list_filter = ("moderation_status", "created_at")
    search_fields = ("body", "user__username")
    actions = ("approve_messages", "reject_messages")

    @admin.action(description="Approve selected messages")
    def approve_messages(self, request, queryset):
        count = queryset.update(moderation_status="approved", moderation_notes="")
        self.message_user(request, f"{count} message(s) approved.")

    @admin.action(description="Reject selected messages")
    def reject_messages(self, request, queryset):
        count = queryset.update(moderation_status="rejected")
        self.message_user(request, f"{count} message(s) rejected.")


@admin.register(ContactMessage)
class ContactMessageAdmin(admin.ModelAdmin):
    list_display = ("name", "email", "resolved", "created_at")
    list_filter = ("resolved", "created_at")
    search_fields = ("name", "email", "message")
    actions = ("mark_resolved",)

    @admin.action(description="Mark selected messages resolved")
    def mark_resolved(self, request, queryset):
        count = queryset.update(resolved=True)
        self.message_user(request, f"{count} message(s) marked resolved.")


class EventAdminForm(forms.ModelForm):
    date = forms.DateTimeField(
        widget=forms.DateTimeInput(attrs={"placeholder": "e.g. 2026-10-28 6:00 PM"}),
        input_formats=[
            "%Y-%m-%d %I:%M %p",
            "%Y-%m-%d %H:%M",
            "%Y-%m-%d %H:%M:%S",
            "%m/%d/%Y %I:%M %p",
            "%m/%d/%Y %H:%M",
        ],
        help_text="Type the date and time, e.g. 2026-10-28 6:00 PM",
    )

    class Meta:
        model = Event
        fields = "__all__"


@admin.register(Event)
class EventAdmin(admin.ModelAdmin):
    form = EventAdminForm
    list_display = ("title", "date", "category", "location")


admin.site.register([Announcement, ListingImage, SellerMessage])


@admin.register(ReferralPromo)
class ReferralPromoAdmin(admin.ModelAdmin):
    """One row only: change the amount when Starlink changes the offer."""
    list_display = ("__str__", "reward_amount", "updated_at")
    fields = ("reward_amount", "monthly_price", "link")

    def has_add_permission(self, request):
        return not ReferralPromo.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(SiteCheckup)
class SiteCheckupAdmin(admin.ModelAdmin):
    """History of the automatic checkups. Read only: the checkup itself writes these."""
    list_display = ("ran_at", "kind", "status", "first_problem")
    list_filter = ("ok", "deep")
    readonly_fields = ("ran_at", "deep", "ok", "problems", "details", "admins")

    @admin.display(description="Check")
    def kind(self, obj):
        return "Nightly security" if obj.deep else "Hourly"

    @admin.display(description="Result", boolean=True)
    def status(self, obj):
        return obj.ok

    @admin.display(description="Problem")
    def first_problem(self, obj):
        return obj.problems.splitlines()[0][:100] if obj.problems else ""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
