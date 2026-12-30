"""Routes used only by tests: the map is switched off on the website, but its upload safety is still checked."""
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("map/api/", include("mapapi.urls")),
]
