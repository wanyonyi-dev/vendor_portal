"""Two-factor policy resolution and OTP delivery."""
import hashlib
import secrets
from datetime import timedelta

from flask import current_app, render_template

from ..extensions import db
from ..models import AuthOtpChallenge, TwoFactorSettings, utcnow
from ..security import token_hash
from .branding import email_theme
from .mailer import send_mail
from .sms import SmsGatewayError, normalize_kenyan_phone, send_onfon_sms


METHODS = ("email", "sms", "both")


def required_policy_for(user):
    """Return the global/vendor enforced policy, without the user's own opt-in."""
    settings = db.session.get(TwoFactorSettings, 1)
    enabled = bool(settings and settings.enabled)
    method = settings.method if settings and settings.method in METHODS else "email"
    vendor = user.vendor
    if vendor:
        if vendor.two_factor_override == "enabled":
            enabled = True
        elif vendor.two_factor_override == "disabled":
            enabled = False
        if vendor.two_factor_method in METHODS:
            method = vendor.two_factor_method
    return enabled, method


def policy_for(user):
    required, method = required_policy_for(user)
    if required:
        return True, method
    if user.two_factor_personal_enabled:
        personal_method = user.two_factor_personal_method
        return True, personal_method if personal_method in METHODS else "email"
    return False, method


def delivery_ready(method):
    from .mailer import mail_configured
    from .sms import sms_settings_for_admin

    return ((method not in ("email", "both") or mail_configured())
            and (method not in ("sms", "both") or sms_settings_for_admin()["configured"]))


def new_challenge(user, method):
    AuthOtpChallenge.query.filter_by(user_id=user.id, used_at=None).update(
        {"used_at": utcnow()}, synchronize_session=False
    )
    nonce = secrets.token_urlsafe(32)
    code = f"{secrets.randbelow(1_000_000):06d}"
    row = AuthOtpChallenge(
        user_id=user.id,
        challenge_hash=token_hash(nonce),
        code_hash=hashlib.sha256(f"{nonce}:{code}".encode()).hexdigest(),
        method=method,
        expires_at=utcnow() + timedelta(minutes=5),
    )
    db.session.add(row)
    db.session.commit()
    return nonce, row, code


def deliver_code(user, method, code):
    failures = []
    if method in ("sms", "both"):
        try:
            phone = normalize_kenyan_phone(user.phone)
            send_onfon_sms(phone, f"{current_app.config['APP_NAME']} sign-in code: {code}. It expires in 5 minutes. Do not share it.")
        except (ValueError, SmsGatewayError) as exc:
            failures.append(str(exc))
    if method in ("email", "both"):
        theme = email_theme()
        sent = send_mail(
            user.email,
            f"{theme['portal_name']} verification code",
            f"Your sign-in verification code is {code}. It expires in 5 minutes. Do not share this code with anyone.",
            html_body=render_template(
                "emails/two_factor_code.html",
                theme=theme,
                code=code,
                portal_url=current_app.config["PUBLIC_BASE_URL"],
            ),
        )
        if not sent:
            failures.append("Email delivery is unavailable. Contact your administrator.")
    return failures
