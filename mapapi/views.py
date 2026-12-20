from community.alerts import admin_emails
import uuid

from django import forms
from django.conf import settings
from django.core.exceptions import ValidationError
from django.contrib.auth import authenticate, login as auth_login, logout
from django.core.mail import send_mail
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import ensure_csrf_cookie
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from .models import Photo, Spot
from .permissions import IsAdminSession
from .serializers import SpotSerializer


MAX_PHOTO_BYTES = 10 * 1024 * 1024
SAFE_EXTENSIONS = {"JPEG": "jpg", "PNG": "png", "GIF": "gif", "WEBP": "webp"}


def checked_photo(upload):
    """Return the upload only if it is a real picture (JPEG, PNG, GIF or WebP) under 10 MB, renamed safely.
    Anything else (web pages, scripts, other files) raises ValidationError."""
    if not upload:
        raise ValidationError("Choose a photo to upload.")
    if upload.size > MAX_PHOTO_BYTES:
        raise ValidationError("That photo is too big. Please use one under 10 MB.")
    image = forms.ImageField().clean(upload)
    kind = getattr(getattr(image, "image", None), "format", None)
    if kind not in SAFE_EXTENSIONS:
        raise ValidationError("Please upload a JPG, PNG, GIF or WebP photo.")
    image.name = f"{uuid.uuid4().hex}.{SAFE_EXTENSIONS[kind]}"
    image.seek(0)
    return image


def spot_context(request):
    is_admin = bool(request.user.is_authenticated and request.user.is_staff)
    return {"request": request, "is_admin": is_admin}


def notify_admin_of_photo_report(request, spot, reporter):
    reporter_label = reporter.username if reporter else "an anonymous visitor"
    admin_url = request.build_absolute_uri(reverse("admin:mapapi_photo_changelist"))
    send_mail(
        f"SCI List: map photo reported - {spot.name}",
        f"{reporter_label} reported a photo at \"{spot.name}\" as inappropriate.\n\n"
        f"Review it here: {admin_url}",
        None,
        admin_emails(),
        fail_silently=True,
    )


class SpotListCreateView(APIView):
    def get_permissions(self):
        if self.request.method == "POST":
            return [IsAdminSession()]
        return [AllowAny()]

    @method_decorator(ensure_csrf_cookie)
    def get(self, request):
        spots = Spot.objects.all()
        data = SpotSerializer(spots, many=True, context=spot_context(request)).data
        return Response(data)

    def post(self, request):
        name = request.data.get("name")
        try:
            lat = float(request.data.get("lat"))
            lng = float(request.data.get("lng"))
        except (TypeError, ValueError):
            return Response({"detail": "name, lat and lng are required."}, status=400)
        if not name:
            return Response({"detail": "name, lat and lng are required."}, status=400)

        spot = Spot.objects.create(name=name, lat=lat, lng=lng)
        data = SpotSerializer(spot, context=spot_context(request)).data
        return Response(data, status=201)


class SpotDetailView(APIView):
    permission_classes = [IsAdminSession]

    def patch(self, request, spot_id):
        spot = get_object_or_404(Spot, id=spot_id)
        update_fields = []

        name = request.data.get("name")
        if name is not None:
            name = name.strip()
            if not name:
                return Response({"detail": "name cannot be empty."}, status=400)
            spot.name = name
            update_fields.append("name")

        lat = request.data.get("lat")
        lng = request.data.get("lng")
        if lat is not None or lng is not None:
            try:
                spot.lat = float(lat)
                spot.lng = float(lng)
            except (TypeError, ValueError):
                return Response({"detail": "lat and lng must both be provided as numbers."}, status=400)
            update_fields.extend(["lat", "lng"])

        if not update_fields:
            return Response({"detail": "Nothing to update."}, status=400)

        spot.save(update_fields=update_fields)
        data = SpotSerializer(spot, context=spot_context(request)).data
        return Response(data)

    def delete(self, request, spot_id):
        spot = get_object_or_404(Spot, id=spot_id)
        spot.delete()
        return Response(status=204)


class SpotMainImageView(APIView):
    permission_classes = [IsAdminSession]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, spot_id):
        spot = get_object_or_404(Spot, id=spot_id)
        try:
            image = checked_photo(request.FILES.get("image"))
        except ValidationError as error:
            return Response({"detail": error.messages[0]}, status=400)

        spot.main_image = image
        spot.save()
        data = SpotSerializer(spot, context=spot_context(request)).data
        return Response(data)


class SpotPhotoUploadView(APIView):
    permission_classes = [AllowAny]
    parser_classes = [MultiPartParser, FormParser]

    def post(self, request, spot_id):
        from community import limits
        from community.models import Profile
        if not request.user.is_authenticated:
            return Response({"detail": "Please log in to SCI Connect to add photos to the map."}, status=403)
        if not request.user.is_staff and not Profile.objects.get_or_create(user=request.user)[0].can_post:
            return Response({"detail": "Please verify your email before adding photos."}, status=403)
        if not limits.allow("map-photo", f"user-{request.user.pk}"):
            return Response({"detail": "You've added a lot of photos. Please wait an hour and try again."}, status=429)
        spot = get_object_or_404(Spot, id=spot_id)
        try:
            image = checked_photo(request.FILES.get("image"))
        except ValidationError as error:
            return Response({"detail": error.messages[0]}, status=400)

        is_admin = bool(request.user.is_authenticated and request.user.is_staff)
        status_value = Photo.STATUS_APPROVED if is_admin else Photo.STATUS_PENDING
        Photo.objects.create(spot=spot, image=image, status=status_value)
        if status_value == Photo.STATUS_PENDING:
            from community import bell
            bell.notify_admins(f"Needs your approval: a map photo at “{bell.short(spot.name, 40)}”",
                               bell.admin_url("mapapi_photo"), "bi-image")

        data = SpotSerializer(spot, context=spot_context(request)).data
        return Response(data, status=201)


class PhotoDetailView(APIView):
    permission_classes = [IsAdminSession]

    def delete(self, request, spot_id, photo_id):
        photo = get_object_or_404(Photo, id=photo_id, spot_id=spot_id)
        spot = photo.spot
        photo.delete()
        data = SpotSerializer(spot, context=spot_context(request)).data
        return Response(data)


class PhotoApproveView(APIView):
    permission_classes = [IsAdminSession]

    def post(self, request, spot_id, photo_id):
        photo = get_object_or_404(Photo, id=photo_id, spot_id=spot_id)
        photo.status = Photo.STATUS_APPROVED
        photo.save()
        data = SpotSerializer(photo.spot, context=spot_context(request)).data
        return Response(data)


class PhotoReportView(APIView):
    permission_classes = [AllowAny]

    def post(self, request, spot_id, photo_id):
        from community import limits
        photo = get_object_or_404(Photo, id=photo_id, spot_id=spot_id)
        if not limits.allow("report", limits.client_ip(request)):
            return Response({"detail": "You've sent a lot of reports. Please wait a bit and try again."}, status=429)
        if photo.status == Photo.STATUS_APPROVED:
            photo.status = Photo.STATUS_PENDING
            photo.save(update_fields=["status"])
            reporter = request.user if request.user.is_authenticated else None
            notify_admin_of_photo_report(request, photo.spot, reporter)
            from community import bell
            bell.notify_admins(f"Someone reported a map photo at “{bell.short(photo.spot.name, 40)}”",
                               bell.admin_url("mapapi_photo"), "bi-flag")
        data = SpotSerializer(photo.spot, context=spot_context(request)).data
        return Response(data)


class AdminLoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        username = request.data.get("username")
        password = request.data.get("password")
        user = authenticate(request, username=username, password=password)
        if user is not None and user.is_staff:
            auth_login(request, user)
            return Response({"isAdmin": True})
        return Response({"detail": "Invalid username or password."}, status=403)


class AdminLogoutView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        logout(request)
        return Response({"isAdmin": False})


class AdminStatusView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        is_admin = bool(request.user.is_authenticated and request.user.is_staff)
        return Response({"isAdmin": is_admin})
