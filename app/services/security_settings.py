"""Load and apply the portal's admin-managed security policy."""
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from flask import current_app

from ..extensions import db
from ..models import SecuritySettings


def get_security_settings():
    """Return the database policy, falling back to environment defaults."""
    settings = {
        "idle_timeout_minutes": current_app.config["SESSION_IDLE_MINUTES"],
        "session_lifetime_hours": current_app.config["SESSION_LIFETIME_HOURS"],
        "password_min_length": current_app.config["PASSWORD_MIN_LENGTH"],
        "password_require_number": current_app.config["PASSWORD_REQUIRE_NUMBER"],
        "password_require_uppercase": current_app.config["PASSWORD_REQUIRE_UPPERCASE"],
        "password_require_special": current_app.config["PASSWORD_REQUIRE_SPECIAL"],
        "password_expiry_days": current_app.config["PASSWORD_EXPIRY_DAYS"],
        "password_expiry_reminders_enabled": current_app.config["PASSWORD_EXPIRY_REMINDERS_ENABLED"],
        "password_expiry_reminder_days": current_app.config["PASSWORD_EXPIRY_REMINDER_DAYS"],
        "login_attempts": current_app.config["LOGIN_RATE_LIMIT_ATTEMPTS"],
        "login_window_minutes": current_app.config["LOGIN_RATE_LIMIT_WINDOW_MINUTES"],
        "upload_alert_batch_threshold": current_app.config["SECURITY_ALERT_UPLOAD_BATCH_THRESHOLD"],
        "upload_alert_window_minutes": current_app.config["SECURITY_ALERT_UPLOAD_WINDOW_MINUTES"],
    }
    try:
        with db.engine.connect() as connection:
            row = connection.execute(
                select(SecuritySettings.__table__).where(SecuritySettings.id == 1)
            ).mappings().first()
    except SQLAlchemyError:
        # Existing databases keep working with environment defaults until the
        # security-settings schema update has been applied.
        return settings

    if row:
        settings.update({key: row[key] for key in settings})
    return settings


def apply_security_settings(app):
    settings = get_security_settings()
    app.config["SESSION_IDLE_MINUTES"] = settings["idle_timeout_minutes"]
    app.config["SESSION_LIFETIME_HOURS"] = settings["session_lifetime_hours"]
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=settings["session_lifetime_hours"])
    app.config["PASSWORD_MIN_LENGTH"] = settings["password_min_length"]
    app.config["PASSWORD_REQUIRE_NUMBER"] = settings["password_require_number"]
    app.config["PASSWORD_REQUIRE_UPPERCASE"] = settings["password_require_uppercase"]
    app.config["PASSWORD_REQUIRE_SPECIAL"] = settings["password_require_special"]
    app.config["PASSWORD_EXPIRY_DAYS"] = settings["password_expiry_days"]
    app.config["PASSWORD_EXPIRY_REMINDERS_ENABLED"] = settings["password_expiry_reminders_enabled"]
    app.config["PASSWORD_EXPIRY_REMINDER_DAYS"] = settings["password_expiry_reminder_days"]
    app.config["LOGIN_RATE_LIMIT_ATTEMPTS"] = settings["login_attempts"]
    app.config["LOGIN_RATE_LIMIT_WINDOW_MINUTES"] = settings["login_window_minutes"]
    app.config["SECURITY_ALERT_UPLOAD_BATCH_THRESHOLD"] = settings["upload_alert_batch_threshold"]
    app.config["SECURITY_ALERT_UPLOAD_WINDOW_MINUTES"] = settings["upload_alert_window_minutes"]
    return settings


def login_rate_limit():
    settings = get_security_settings()
    return f"{settings['login_attempts']} per {settings['login_window_minutes']} minutes"
