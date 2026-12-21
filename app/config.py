"""Configuration. Everything comes from environment variables (see .env.example)."""
import os
from datetime import timedelta

from dotenv import load_dotenv

load_dotenv()


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "")
    # Fernet key used to encrypt stored integration credentials at rest.
    FIELD_ENCRYPTION_KEY = os.environ.get("FIELD_ENCRYPTION_KEY", "")

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "DATABASE_URL", "mysql+pymysql://vendor_portal:change-me@127.0.0.1:3306/vendor_portal?charset=utf8mb4"
    )
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True, "pool_recycle": 280, "pool_size": 10, "max_overflow": 10}

    PUBLIC_BASE_URL = os.environ.get("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
    DYNAMICS_WEBHOOK_TOKEN = os.environ.get("DYNAMICS_WEBHOOK_TOKEN", "")
    STORAGE_DIR = os.environ.get("STORAGE_DIR", os.path.join(os.getcwd(), "storage"))
    MAX_CONTENT_LENGTH = int(os.environ.get("MAX_UPLOAD_MB", 20)) * 1024 * 1024
    MAX_FILES_PER_UPLOAD = int(os.environ.get("MAX_FILES_PER_UPLOAD", 30))
    UPLOAD_ALLOWED_EXTENSIONS = os.environ.get(
        "UPLOAD_ALLOWED_EXTENSIONS", "pdf,png,jpg,jpeg,mp4,mov,docx,xlsx,txt,csv"
    )

    # Sessions / cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("COOKIE_SECURE", True)
    SESSION_LIFETIME_HOURS = max(1, int(os.environ.get("SESSION_HOURS", 12)))
    PERMANENT_SESSION_LIFETIME = timedelta(hours=SESSION_LIFETIME_HOURS)
    SESSION_IDLE_MINUTES = max(1, int(os.environ.get("SESSION_IDLE_MINUTES", 30)))
    WTF_CSRF_TIME_LIMIT = None

    PASSWORD_MIN_LENGTH = min(64, max(10, int(os.environ.get("PASSWORD_MIN_LENGTH", 10))))
    PASSWORD_REQUIRE_NUMBER = _bool("PASSWORD_REQUIRE_NUMBER", True)
    PASSWORD_REQUIRE_UPPERCASE = _bool("PASSWORD_REQUIRE_UPPERCASE", False)
    PASSWORD_REQUIRE_SPECIAL = _bool("PASSWORD_REQUIRE_SPECIAL", False)
    PASSWORD_EXPIRY_DAYS = max(0, int(os.environ.get("PASSWORD_EXPIRY_DAYS", 0)))
    PASSWORD_EXPIRY_REMINDERS_ENABLED = _bool("PASSWORD_EXPIRY_REMINDERS_ENABLED", True)
    PASSWORD_EXPIRY_REMINDER_DAYS = max(1, int(os.environ.get("PASSWORD_EXPIRY_REMINDER_DAYS", 7)))
    LOGIN_RATE_LIMIT_ATTEMPTS = max(2, int(os.environ.get("LOGIN_RATE_LIMIT_ATTEMPTS", 10)))
    LOGIN_RATE_LIMIT_WINDOW_MINUTES = max(1, int(os.environ.get("LOGIN_RATE_LIMIT_WINDOW_MINUTES", 1)))

    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_HEADERS_ENABLED = True

    # Notify active super admins when one source IP has repeated sign-in failures.
    SECURITY_ALERT_FAILURE_THRESHOLD = max(2, int(os.environ.get("SECURITY_ALERT_FAILURE_THRESHOLD", 5)))
    SECURITY_ALERT_WINDOW_MINUTES = max(1, int(os.environ.get("SECURITY_ALERT_WINDOW_MINUTES", 15)))
    SECURITY_ALERT_COOLDOWN_MINUTES = max(1, int(os.environ.get("SECURITY_ALERT_COOLDOWN_MINUTES", 30)))
    SECURITY_ALERT_UPLOAD_BATCH_THRESHOLD = max(2, int(os.environ.get("SECURITY_ALERT_UPLOAD_BATCH_THRESHOLD", 5)))
    SECURITY_ALERT_UPLOAD_WINDOW_MINUTES = max(1, int(os.environ.get("SECURITY_ALERT_UPLOAD_WINDOW_MINUTES", 10)))

    # Mail (optional). Without SMTP, the UI shows invite / reset links to copy.
    SMTP_HOST = os.environ.get("SMTP_HOST", "")
    SMTP_PORT = int(os.environ.get("SMTP_PORT", 587))
    SMTP_USER = os.environ.get("SMTP_USER", "")
    SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "")
    SMTP_STARTTLS = _bool("SMTP_STARTTLS", True)
    SMTP_SSL = _bool("SMTP_SSL", False)
    MAIL_FROM = os.environ.get("MAIL_FROM", "Supplier Portal <noreply@example.com>")

    # Onfon Media Developer API (JWT v2)
    ONFON_SENDER_ID = os.environ.get("ONFON_SENDER_ID", "")
    ONFON_API_USERNAME = os.environ.get("ONFON_API_USERNAME", "")
    ONFON_API_PASSWORD = os.environ.get("ONFON_API_PASSWORD", "")

    APP_NAME = os.environ.get("APP_NAME", "Supplier Portal")


class TestConfig(Config):
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = "sqlite://"
    SQLALCHEMY_ENGINE_OPTIONS = {}
    SESSION_COOKIE_SECURE = False
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    STORAGE_DIR = "/tmp/vendor-portal-test-storage"
