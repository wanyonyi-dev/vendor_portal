"""Shared user / token helpers."""
import secrets
from datetime import timedelta

from flask import current_app, render_template, url_for

from .extensions import db
from .models import AuthToken, User, utcnow
from .security import hash_password, new_token, token_hash
from .services.mailer import send_mail
from .services.branding import email_theme


def create_token(user, purpose, hours):
    AuthToken.query.filter_by(user_id=user.id, purpose=purpose, used_at=None).delete()
    raw, h = new_token()
    db.session.add(AuthToken(user_id=user.id, token_hash=h, purpose=purpose, expires_at=utcnow() + timedelta(hours=hours)))
    db.session.commit()
    return raw


def token_link(raw, purpose):
    base = current_app.config["PUBLIC_BASE_URL"]
    return base + url_for("auth.use_token", purpose=purpose, token=raw)


def lookup_token(raw, purpose):
    t = AuthToken.query.filter_by(token_hash=token_hash(raw), purpose=purpose).first()
    if t and t.used_at is None and t.expires_at > utcnow():
        return t
    return None


def send_invite_email(user, vendor=None):
    """Create a fresh 72-hour invite link for user and email it using the themed template."""
    link = token_link(create_token(user, "invite", 72), "invite")
    theme = email_theme()
    portal_name = theme["portal_name"]
    vendor_name = vendor.name if vendor else (user.vendor.name if user.vendor else None)
    role_label = user.role.replace("_", " ").title()
    recipient_name = (f"{user.first_name or ''} {user.last_name or ''}").strip()
    plain_body = (
        f"Hello{' ' + recipient_name if recipient_name else ''},\n\n"
        f"You have been invited to {portal_name}"
        f"{' for ' + vendor_name if vendor_name else ''} as {role_label}.\n"
        f"Set your password here (valid 72 hours):\n{link}\n"
    )
    html_body = render_template(
        "emails/invite.html",
        theme=theme,
        recipient_name=recipient_name,
        recipient_email=user.email,
        vendor_name=vendor_name,
        role_label=role_label,
        invite_url=link,
    )
    emailed = send_mail(user.email, f"You're invited to {portal_name}", plain_body, html_body=html_body)
    return link, emailed


def invite_user(email, role, vendor, first_name="", last_name=""):
    """Create an inactive-password user and an invite link. Returns (user, link, emailed)."""
    user = User(email=email.lower().strip(), role=role, vendor_id=vendor.id if vendor else None,
                first_name=first_name.strip() or None, last_name=last_name.strip() or None,
                password_hash=hash_password(secrets.token_urlsafe(24)))
    db.session.add(user)
    db.session.commit()
    link, emailed = send_invite_email(user, vendor)
    return user, link, emailed


def resend_invite(user, vendor=None):
    """Generate a new 72-hour invite link for an existing user and send the invite email."""
    return send_invite_email(user, vendor)


def send_reset_email(user, hours=24):
    """Generate a password reset link and email it using the themed template."""
    link = token_link(create_token(user, "reset", hours), "reset")
    theme = email_theme()
    portal_name = theme["portal_name"]
    recipient_name = (f"{user.first_name or ''} {user.last_name or ''}").strip()
    valid_for = "1 hour" if hours == 1 else f"{hours} hours"
    plain_body = (
        f"Hello{' ' + recipient_name if recipient_name else ''},\n\n"
        f"A password reset link was generated for your {portal_name} account.\n"
        f"Set a new password here (valid {valid_for}):\n{link}\n"
    )
    html_body = render_template(
        "emails/reset_password.html",
        theme=theme,
        recipient_name=recipient_name,
        recipient_email=user.email,
        expires_in=f"In {valid_for}",
        reset_url=link,
    )
    emailed = send_mail(user.email, f"Reset your {portal_name} password", plain_body, html_body=html_body)
    return link, emailed
