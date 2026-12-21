"""Password expiry checks and once per password-cycle reminder email."""
import math
from datetime import timedelta

from flask import current_app, render_template

from ..extensions import db
from ..models import utcnow
from .branding import email_theme
from .mailer import send_mail


def password_expiry_status(user):
    expiry_days = current_app.config.get("PASSWORD_EXPIRY_DAYS", 0)
    changed_at = user.password_changed_at or user.created_at
    if expiry_days <= 0 or changed_at is None:
        return None

    expires_at = changed_at + timedelta(days=expiry_days)
    remaining = expires_at - utcnow()
    return {
        "changed_at": changed_at,
        "expires_at": expires_at,
        "expired": remaining.total_seconds() <= 0,
        "days_remaining": max(0, math.ceil(remaining.total_seconds() / 86400)),
    }


def send_password_expiry_reminder(user):
    """Send a single branded reminder during the configured pre-expiry window."""
    if not current_app.config.get("PASSWORD_EXPIRY_REMINDERS_ENABLED", True):
        return None
    status = password_expiry_status(user)
    if not status or status["expired"]:
        return None
    if status["days_remaining"] > current_app.config.get("PASSWORD_EXPIRY_REMINDER_DAYS", 7):
        return None
    if user.password_expiry_reminder_sent_for == status["changed_at"]:
        return None

    theme = email_theme()
    recipient_name = (f"{user.first_name or ''} {user.last_name or ''}").strip()
    portal_name = theme["portal_name"]
    expires_on = status["expires_at"].strftime("%d %B %Y")
    days_remaining = status["days_remaining"]
    day_label = "day" if days_remaining == 1 else "days"
    login_url = f"{current_app.config['PUBLIC_BASE_URL']}/auth/login"
    plain_body = (
        f"Hello{' ' + recipient_name if recipient_name else ''},\n\n"
        f"Your {portal_name} password expires on {expires_on}. "
        f"It expires in {days_remaining} {day_label}. Sign in and change it before then.\n"
    )
    html_body = render_template(
        "emails/password_expiry_reminder.html",
        theme=theme,
        recipient_name=recipient_name,
        recipient_email=user.email,
        expires_on=expires_on,
        days_remaining=days_remaining,
        day_label=day_label,
        login_url=login_url,
    )
    sent = send_mail(
        user.email,
        f"Your {portal_name} password expires soon",
        plain_body,
        html_body=html_body,
    )
    if sent:
        user.password_expiry_reminder_sent_for = status["changed_at"]
        db.session.commit()
    else:
        current_app.logger.warning("Password expiry reminder was not delivered to %s", user.email)
    return {**status, "sent": sent}
