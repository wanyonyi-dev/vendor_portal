import hashlib
import re
import secrets
from functools import wraps
from urllib.parse import urlparse

import bcrypt
from cryptography.fernet import Fernet, InvalidToken
from flask import abort, current_app, session
from flask_login import current_user, login_required


# ---------- passwords ----------
def validate_password(pw: str):
    """Return an error message, or None when the password is acceptable."""
    minimum = current_app.config.get("PASSWORD_MIN_LENGTH", 10)
    if len(pw) < minimum:
        return f"Password must be at least {minimum} characters."
    if len(pw.encode()) > 72:
        return "Password is too long (max 72 bytes)."
    if not re.search(r"[A-Za-z]", pw):
        return "Password must contain at least one letter."
    requirements = []
    if current_app.config.get("PASSWORD_REQUIRE_NUMBER", True) and not re.search(r"\d", pw):
        requirements.append("a number")
    if current_app.config.get("PASSWORD_REQUIRE_UPPERCASE", False) and not re.search(r"[A-Z]", pw):
        requirements.append("an uppercase letter")
    if current_app.config.get("PASSWORD_REQUIRE_SPECIAL", False) and not re.search(r"[^A-Za-z0-9]", pw):
        requirements.append("a special character")
    if requirements:
        if len(requirements) == 1:
            required_text = requirements[0]
        else:
            required_text = ", ".join(requirements[:-1]) + " and " + requirements[-1]
        return f"Password must contain {required_text}."
    return None


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode(), bcrypt.gensalt(12)).decode()


def check_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode(), hashed.encode())
    except (ValueError, AttributeError):
        return False


# ---------- one-time tokens (reset / invite): only the hash is stored ----------
def new_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(32)
    return raw, token_hash(raw)


def token_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


# ---------- field encryption ----------
def _fernet() -> Fernet:
    key = current_app.config["FIELD_ENCRYPTION_KEY"]
    if not key:
        raise RuntimeError("FIELD_ENCRYPTION_KEY is not set")
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken:
        raise RuntimeError("Stored secret could not be decrypted - was FIELD_ENCRYPTION_KEY changed?")


# ---------- redirects ----------
def is_safe_next(target) -> bool:
    if not target:
        return False
    p = urlparse(target)
    return not p.scheme and not p.netloc and target.startswith("/") and not target.startswith("//")


# ---------- roles & tenancy ----------
def roles_required(*roles):
    def deco(fn):
        @wraps(fn)
        @login_required
        def wrapper(*a, **kw):
            if current_user.role not in roles:
                abort(403)
            return fn(*a, **kw)
        return wrapper
    return deco


super_admin_required = roles_required("super_admin")
vendor_admin_required = roles_required("super_admin", "vendor_admin")


def current_vendor():
    """The vendor the current user is working in.

    Normal users: their own vendor. Super admins: the vendor they chose with 'Open as admin'."""
    from .models import Vendor
    from .extensions import db
    if not current_user.is_authenticated:
        return None
    if current_user.role == "super_admin":
        cid = session.get("acting_vendor_id")
        return db.session.get(Vendor, cid) if cid else None
    return current_user.vendor


def require_vendor():
    c = current_vendor()
    if c is None:
        abort(404)
    return c
