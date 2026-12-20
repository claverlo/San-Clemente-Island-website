import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
SECRET_KEY = os.environ.get("SECRET_KEY", "django-insecure-change-this-for-production")
DEBUG = os.environ.get("DEBUG", "true").lower() == "true"
ALLOWED_HOSTS = [host.strip() for host in os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1").split(",") if host.strip()]
CSRF_TRUSTED_ORIGINS = [origin.strip() for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if origin.strip()]
INSTALLED_APPS = ["django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "rest_framework", "community", "mapapi"]
MIDDLEWARE = ["django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware", "django.contrib.auth.middleware.AuthenticationMiddleware", "django.contrib.messages.middleware.MessageMiddleware", "django.middleware.clickjacking.XFrameOptionsMiddleware"]
ROOT_URLCONF = "sci_list.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True, "OPTIONS": {"context_processors": ["django.template.context_processors.request", "django.contrib.auth.context_processors.auth", "django.contrib.messages.context_processors.messages", "community.context_processors.notification_bell"]}}]
WSGI_APPLICATION = "sci_list.wsgi.application"
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
AUTHENTICATION_BACKENDS = ["community.backends.EmailOrUsernameBackend"]
AUTH_PASSWORD_VALIDATORS = [{"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"}, {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"}, {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"}, {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"}]
LANGUAGE_CODE = "en-us"
TIME_ZONE = "America/Los_Angeles"
USE_I18N = USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "home"
EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = os.environ.get("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() == "true"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "noreply@localhost")
TWILIO_ACCOUNT_SID = os.environ.get("TWILIO_ACCOUNT_SID", "")
TWILIO_AUTH_TOKEN = os.environ.get("TWILIO_AUTH_TOKEN", "")
TWILIO_FROM_NUMBER = os.environ.get("TWILIO_FROM_NUMBER", "")
OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_IMAGE_MODERATION_MODEL = os.environ.get("OPENAI_IMAGE_MODERATION_MODEL", "gpt-4o-mini")
OPENAI_CHAT_SEARCH_MODEL = os.environ.get("OPENAI_CHAT_SEARCH_MODEL", "gpt-4o-mini")
# VA Helper (explains VA letters with Claude). The page shows "not turned on yet" when the key is unset.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY", "")
VA_HELPER_MODEL = os.environ.get("VA_HELPER_MODEL", "claude-opus-5-5")
REPORT_ADMIN_EMAIL = os.environ.get("REPORT_ADMIN_EMAIL", DEFAULT_FROM_EMAIL)

# Storage alert (manage.py check_storage, run daily): warn admins when the hosting account is this full.
STORAGE_ROOT = os.environ.get("STORAGE_ROOT", str(Path.home()))
STORAGE_LIMIT_GB = float(os.environ.get("STORAGE_LIMIT_GB", "5"))
STORAGE_WARN_PERCENT = float(os.environ.get("STORAGE_WARN_PERCENT", "90"))

# Automatic checkup (manage.py site_checkup, hourly; --deep nightly).
SITE_URL = os.environ.get("SITE_URL", "https://www.sciconnect.net")
ERROR_LOG_PATH = os.environ.get("ERROR_LOG_PATH", "/var/log/www.sciconnect.net.error.log")

# Island map (mapapi app + React frontend under map_frontend/), mounted at /map/
# Admin access uses the site's real Django staff accounts (/admin/login/), not a shared password.
MAP_FRONTEND_DIST_DIR = BASE_DIR / "map_frontend" / "dist"
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
}
# Stay logged in for 12 hours, even after closing the browser or turning the phone off.
# Each visit restarts the 12 hours, so people only get logged out after 12 hours of not using the site.
LOGIN_URL = "login"  # where pages that need an account send visitors (Django's default /accounts/login/ does not exist here)
SESSION_COOKIE_AGE = 12 * 60 * 60
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_SAVE_EVERY_REQUEST = True

# Security on the live site (https only). Left off on the local test copy, which runs on plain http.
if not DEBUG:
    SESSION_COOKIE_SECURE = True      # login cookie is never sent over plain http
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 60 * 60 * 24 * 365   # browsers always use https for this site
SESSION_COOKIE_HTTPONLY = True
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
