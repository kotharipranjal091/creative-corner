import os
from pathlib import Path
from dotenv import load_dotenv
BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")
DEBUG = os.getenv("DEBUG", "False").lower() == "true"
ALLOWED_HOSTS = [x.strip() for x in os.getenv("ALLOWED_HOSTS", "127.0.0.1,localhost").split(",") if x.strip()]
CSRF_TRUSTED_ORIGINS = [x.strip() for x in os.getenv("CSRF_TRUSTED_ORIGINS", "").split(",") if x.strip()]

# ---- Vercel: detected automatically (Vercel sets VERCEL=1). The live site never runs in DEBUG,
# and the deployment's own *.vercel.app addresses are trusted without extra configuration.
ON_VERCEL = bool(os.getenv("VERCEL"))
if ON_VERCEL:
    DEBUG = False
    vercel_hosts = {h for h in (os.getenv("VERCEL_URL"), os.getenv("VERCEL_BRANCH_URL"), os.getenv("VERCEL_PROJECT_PRODUCTION_URL")) if h}
    ALLOWED_HOSTS += [".vercel.app", *vercel_hosts]
    CSRF_TRUSTED_ORIGINS += [f"https://{h}" for h in vercel_hosts]
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY.startswith("replace-with"):
    if not DEBUG:
        from django.core.exceptions import ImproperlyConfigured
        raise ImproperlyConfigured("Set DJANGO_SECRET_KEY in backend/.env (sessions are signed with it).")
    SECRET_KEY = "dev-only-insecure-key"
INSTALLED_APPS = ["django_mongodb_backend", "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "store"]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "store.middleware.RequestLoggingMiddleware",
    "store.middleware.ReservationSweepMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR.parent / "frontend" / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.template.context_processors.static",
        "django.contrib.messages.context_processors.messages", "store.context_processors.store_context",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"
SESSION_ENGINE = "django.contrib.sessions.backends.signed_cookies"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 60 * 60 * 24 * 14
CSRF_COOKIE_SAMESITE = "Lax"
LANGUAGE_CODE = "en-in"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR.parent / "frontend" / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# WhiteNoise serves CSS straight from frontend/static, so no collectstatic step is needed (works on Vercel).
import warnings
warnings.filterwarnings("ignore", message="No directory at", module="django.core.handlers.base")  # no collectstatic folder needed
WHITENOISE_USE_FINDERS = True
WHITENOISE_AUTOREFRESH = DEBUG
WHITENOISE_MAX_AGE = 3600
DATA_UPLOAD_MAX_MEMORY_SIZE = 4 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 4 * 1024 * 1024
# Shared secret for /cron/<job>/ URLs. On Vercel, setting CRON_SECRET makes Vercel Cron send it automatically.
CRON_SECRET = os.getenv("CRON_SECRET", "")
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
# Images the admin uploads (products, categories, banners, hero) are saved here and served at /uploads/.
UPLOADS_ROOT = BASE_DIR.parent / "uploads"
UPLOADS_URL = "/uploads/"
DEFAULT_AUTO_FIELD = "django_mongodb_backend.fields.ObjectIdAutoField"
MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017/?replicaSet=rs0")
MONGODB_DATABASE = os.getenv("MONGODB_DATABASE", "creative_corner")
DATABASES = {"default": {"ENGINE": "django_mongodb_backend", "HOST": MONGODB_URI, "NAME": MONGODB_DATABASE}}
DATABASE_ROUTERS = ["django_mongodb_backend.routers.MongoRouter"]
EMAIL_BACKEND = os.getenv("EMAIL_BACKEND", "django.core.mail.backends.smtp.EmailBackend")
EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() == "true"
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", EMAIL_HOST_USER or "noreply@creativecorner.local")
SITE_URL = os.getenv("SITE_URL", "http://127.0.0.1:8000").rstrip("/")
if ON_VERCEL and ("127.0.0.1" in SITE_URL or "localhost" in SITE_URL) and os.getenv("VERCEL_PROJECT_PRODUCTION_URL"):
    SITE_URL = "https://" + os.getenv("VERCEL_PROJECT_PRODUCTION_URL")  # links in emails point at the live site
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", "admin@creativecorner.local").strip().lower()
ADMIN_NAME = os.getenv("ADMIN_NAME", "Creative Corner Admin").strip()
ADMIN_PHONE = os.getenv("ADMIN_PHONE", "").strip()
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
STORE_NAME = os.getenv("STORE_NAME", "Creative Corner")
STORE_GSTIN = os.getenv("STORE_GSTIN", "")
STORE_STATE = os.getenv("STORE_STATE", "Maharashtra").strip()
STORE_STATE_CODE = os.getenv("STORE_STATE_CODE", "27")
STORE_ADDRESS = os.getenv("STORE_ADDRESS", "")
GRIEVANCE_OFFICER_NAME = os.getenv("GRIEVANCE_OFFICER_NAME", "")
GRIEVANCE_OFFICER_EMAIL = os.getenv("GRIEVANCE_OFFICER_EMAIL", "")
FREE_SHIPPING_THRESHOLD = os.getenv("FREE_SHIPPING_THRESHOLD", "999")
STANDARD_SHIPPING_FEE = os.getenv("STANDARD_SHIPPING_FEE", "79")
GIFT_WRAP_FEE = os.getenv("GIFT_WRAP_FEE", "49")
BULKY_RATE_PER_KG = os.getenv("BULKY_RATE_PER_KG", "25")
SECURE_REFERRER_POLICY = "same-origin"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "loggers": {"creative_corner.requests": {"handlers": ["console"], "level": "INFO", "propagate": False}},
}

if not DEBUG:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
