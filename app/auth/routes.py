import hashlib
import hmac
import secrets
from datetime import timedelta

from email_validator import EmailNotValidError, validate_email
from flask import current_app, flash, g, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from ..accounts import lookup_token, send_reset_email
from ..extensions import db, limiter
from ..models import AuthOtpChallenge, User, utcnow
from ..security import check_password, hash_password, is_safe_next, validate_password
from ..services.security_settings import login_rate_limit
from ..services.password_expiry import password_expiry_status, send_password_expiry_reminder
from ..services.sms import normalize_kenyan_phone
from ..services.two_factor import (METHODS, deliver_code, delivery_ready, new_challenge,
                                    policy_for, required_policy_for)
from . import bp

_DUMMY = hash_password("not-a-real-password-1")


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit(login_rate_limit, methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    if session.get("pending_otp_nonce"):
        return redirect(url_for("auth.verify"))

    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        pw = request.form.get("password", "")
        user = User.query.filter_by(email=email).first()
        ok = check_password(pw, user.password_hash if user else _DUMMY) and user is not None
        if not ok:
            flash("Incorrect email or password.", "error")
        elif not user.is_active:
            flash("This account is deactivated. Contact your administrator.", "error")
        elif user.vendor and not user.vendor.is_active:
            flash("Your vendor account is suspended. Contact support.", "error")
        elif (expiry := password_expiry_status(user)) and expiry["expired"]:
            g.audit_action = "Sign-in blocked by expired password"
            g.audit_details = "The account password exceeded the configured expiry period."
            g.audit_actor = user
            g.audit_actor_email = user.email
            flash("Your password has expired. Request a reset link to continue.", "warning")
            return redirect(url_for("auth.forgot"))
        else:
            reminder = send_password_expiry_reminder(user)
            if reminder and reminder["sent"]:
                days = reminder["days_remaining"]
                flash(f"Your password expires in {days} day{'s' if days != 1 else ''}. A reminder was sent to your email.", "info")
            enabled, method = policy_for(user)
            if enabled:
                if method in ("sms", "both") and not user.phone:
                    flash("Your account needs a mobile number before SMS verification can be used. Contact your vendor administrator.", "error")
                    return render_template("auth/login.html")
                nonce, challenge, code = new_challenge(user, method)
                failures = deliver_code(user, method, code)
                if failures:
                    db.session.delete(challenge)
                    db.session.commit()
                    flash("We could not deliver your verification code. " + " ".join(failures), "error")
                else:
                    session.clear()
                    session["pending_otp_nonce"] = nonce
                    session["pending_otp_user"] = user.id
                    session["pending_otp_version"] = user.session_version
                    nxt = request.args.get("next", "")
                    session["pending_otp_next"] = nxt if is_safe_next(nxt) else ""
                    session.permanent = True
                    g.audit_action = "Two-factor challenge sent"
                    g.audit_details = "Password was accepted and a one-time verification challenge was issued."
                    g.audit_actor = user
                    g.audit_actor_email = user.email
                    return redirect(url_for("auth.verify"))
            else:
                _finish_login(user)
                nxt = request.args.get("next")
                return redirect(nxt if is_safe_next(nxt) else url_for("main.dashboard"))
    return render_template("auth/login.html")


def _finish_login(user):
    session.clear()
    session["sv"] = user.session_version
    session.permanent = True
    login_user(user)
    user.last_login = utcnow()
    db.session.commit()


@bp.route("/verify", methods=["GET", "POST"])
@limiter.limit("5/minute", methods=["POST"])
def verify():
    if current_user.is_authenticated:
        return redirect(url_for("main.dashboard"))
    nonce = session.get("pending_otp_nonce")
    user_id = session.get("pending_otp_user")
    version = session.get("pending_otp_version")
    if not nonce or not user_id:
        flash("Sign in with your password before entering a verification code.", "warning")
        return redirect(url_for("auth.login"))

    challenge = AuthOtpChallenge.query.filter_by(challenge_hash=hashlib.sha256(nonce.encode()).hexdigest(),
                                                   user_id=user_id, used_at=None).first()
    user = db.session.get(User, user_id)
    if (not challenge or not user or user.session_version != version or not user.is_active
            or (user.vendor and not user.vendor.is_active)):
        session.clear()
        flash("This verification request has expired. Sign in again.", "error")
        return redirect(url_for("auth.login"))

    if request.method == "POST":
        if challenge.expires_at <= utcnow() or challenge.attempts >= 5:
            g.audit_action = "Two-factor verification expired"
            g.audit_details = "An expired or exhausted sign-in verification challenge was rejected."
            g.audit_actor = user
            g.audit_actor_email = user.email
            challenge.used_at = utcnow()
            db.session.commit()
            session.clear()
            flash("This verification code expired. Sign in again to request a new one.", "error")
            return redirect(url_for("auth.login"))

        action = request.form.get("action", "verify")
        if action == "resend":
            if challenge.resends >= 3:
                challenge.used_at = utcnow()
                db.session.commit()
                session.clear()
                flash("You have requested the maximum number of codes. Sign in again to start a new verification.", "error")
                return redirect(url_for("auth.login"))
            code = f"{secrets.randbelow(1_000_000):06d}"
            challenge.code_hash = hashlib.sha256(f"{nonce}:{code}".encode()).hexdigest()
            challenge.expires_at = utcnow() + timedelta(minutes=5)
            challenge.attempts = 0
            challenge.resends += 1
            db.session.commit()
            failures = deliver_code(user, challenge.method, code)
            if failures:
                challenge.used_at = utcnow()
                db.session.commit()
                session.clear()
                flash("We could not resend your verification code. " + " ".join(failures), "error")
                return redirect(url_for("auth.login"))
            g.audit_action = "Two-factor code resent"
            g.audit_details = "A replacement one-time verification code was sent."
            g.audit_actor = user
            g.audit_actor_email = user.email
            flash("A new verification code has been sent.", "success")
            return redirect(url_for("auth.verify"))

        submitted = request.form.get("code", "").strip()
        g.audit_action = "Two-factor verification failed"
        g.audit_details = "The sign-in verification code was incorrect. Codes are not recorded."
        g.audit_actor = user
        g.audit_actor_email = user.email
        expected = hashlib.sha256(f"{nonce}:{submitted}".encode()).hexdigest()
        if len(submitted) != 6 or not hmac.compare_digest(expected, challenge.code_hash):
            challenge.attempts += 1
            if challenge.attempts >= 5:
                g.audit_details = "Too many incorrect verification codes were submitted. Codes are not recorded."
                challenge.used_at = utcnow()
                db.session.commit()
                session.clear()
                flash("Too many incorrect codes. Sign in again to request a new code.", "error")
                return redirect(url_for("auth.login"))
            db.session.commit()
            flash(f"That code is incorrect. {5 - challenge.attempts} attempts remain.", "error")
            return render_template("auth/verify.html", method=challenge.method, email=user.email[:1] + "***@" + user.email.split("@", 1)[1])

        challenge.used_at = utcnow()
        db.session.commit()
        nxt = session.get("pending_otp_next", "")
        _finish_login(user)
        g.audit_action = "Two-factor sign-in succeeded"
        g.audit_details = "User authenticated with a password and a one-time verification code."
        g.audit_actor = user
        g.audit_actor_email = user.email
        return redirect(nxt if is_safe_next(nxt) else url_for("main.dashboard"))

    return render_template("auth/verify.html", method=challenge.method, email=user.email[:1] + "***@" + user.email.split("@", 1)[1])


@bp.route("/activity", methods=["POST"])
@login_required
@limiter.limit("10/minute")
def activity():
    """Record a lightweight user-activity heartbeat for open pages."""
    return "", 204


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    idle_logout = request.form.get("reason") == "idle"
    if idle_logout:
        g.audit_action = "Automatic sign-out due to inactivity"
        g.audit_details = "The browser idle timer ended the authenticated session."
        g.audit_actor = current_user._get_current_object()
        g.audit_actor_email = current_user.email
    logout_user()
    session.clear()
    flash("You were signed out because your session was inactive." if idle_logout
          else "You have been signed out.", "warning" if idle_logout else "success")
    return redirect(url_for("auth.login"))


@bp.route("/forgot", methods=["GET", "POST"])
@limiter.limit("5/minute", methods=["POST"])
def forgot():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        g.audit_action = "Password reset requested"
        g.audit_details = "A password reset request was submitted; account existence is not recorded."
        user = User.query.filter_by(email=email, is_active_flag=True).first()
        if user:
            send_reset_email(user, hours=1)
        # same answer whether or not the account exists
        flash("If that email is registered, a reset link has been sent.", "info")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot.html")


@bp.route("/<purpose>/<token>", methods=["GET", "POST"])
@limiter.limit("20/minute", methods=["POST"])
def use_token(purpose, token):
    if purpose not in ("reset", "invite"):
        return render_template("error.html", code=404, title="Not found", text="Invalid link."), 404
    t = lookup_token(token, purpose)
    if not t:
        if request.method == "POST" and purpose == "reset":
            g.audit_action = "Password reset failed"
            g.audit_details = "The reset link was invalid or expired."
        flash("This link is invalid or has expired. Request a new one.", "error")
        return redirect(url_for("auth.forgot"))
    if request.method == "POST":
        pw, again = request.form.get("password", ""), request.form.get("confirm", "")
        err = validate_password(pw) or (None if pw == again else "Passwords do not match.")
        if err:
            if purpose == "reset":
                g.audit_action = "Password reset failed"
                g.audit_details = "The reset form was rejected. Password values are not recorded."
            flash(err, "error")
        else:
            u = t.user
            u.password_hash = hash_password(pw)
            u.password_changed_at = utcnow()
            u.password_expiry_reminder_sent_for = None
            u.session_version += 1                              # sign out any other sessions
            t.used_at = utcnow()
            db.session.commit()
            if purpose == "reset":
                g.audit_action = "Password reset completed"
                g.audit_details = "The account password was reset using a valid reset link."
                g.audit_actor = u
                g.audit_actor_email = u.email
            flash("Password saved. You can sign in now.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/set_password.html", purpose=purpose, user=t.user)


@bp.route("/account", methods=["GET", "POST"])
@login_required
def account():
    if request.method == "POST":
        form = request.form.get("form")
        if form == "profile":
            first, last = request.form.get("first_name", "").strip(), request.form.get("last_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            try:
                email = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                flash("Enter a valid email address.", "error")
                return redirect(url_for("auth.account"))
            clash = User.query.filter(User.email == email, User.id != current_user.id).first()
            if clash:
                flash("That email is already used by another account.", "error")
            else:
                raw_phone = request.form.get("phone", "").strip()
                try:
                    phone = "+" + normalize_kenyan_phone(raw_phone) if raw_phone else None
                except ValueError as exc:
                    flash(str(exc), "error")
                    return redirect(url_for("auth.account"))
                current_user.first_name, current_user.last_name, current_user.email = first or None, last or None, email
                current_user.phone = phone
                db.session.commit()
                flash("Profile updated.", "success")
        elif form == "security":
            required, _required_method = required_policy_for(current_user)
            if required:
                flash("Your administrator requires two-factor authentication; this personal setting cannot disable it.", "warning")
                return redirect(url_for("auth.account"))
            enabled = request.form.get("personal_two_factor_enabled") == "1"
            method = request.form.get("personal_two_factor_method", "email")
            if method not in METHODS:
                flash("Choose email, SMS, or both for your personal verification codes.", "error")
                return redirect(url_for("auth.account"))
            if enabled and not delivery_ready(method):
                flash(f"Configure {method} delivery in the admin settings before enabling personal verification.", "error")
                return redirect(url_for("auth.account"))
            if enabled and method in ("sms", "both"):
                try:
                    normalize_kenyan_phone(current_user.phone)
                except ValueError as exc:
                    flash(str(exc) + " Add it under Profile first.", "error")
                    return redirect(url_for("auth.account"))
            current_user.two_factor_personal_enabled = enabled
            current_user.two_factor_personal_method = method
            db.session.commit()
            g.audit_action = "Personal two-factor settings updated"
            g.audit_details = "The user updated their personal sign-in verification preference."
            flash("Personal two-factor settings saved.", "success")
        elif form == "password":
            cur, new, again = (request.form.get(k, "") for k in ("current", "new", "confirm"))
            err = ("Current password is incorrect." if not check_password(cur, current_user.password_hash)
                   else validate_password(new) or (None if new == again else "New passwords do not match."))
            if err:
                flash(err, "error")
            else:
                current_user.password_hash = hash_password(new)
                current_user.password_changed_at = utcnow()
                current_user.password_expiry_reminder_sent_for = None
                current_user.session_version += 1
                db.session.commit()
                session["sv"] = current_user.session_version        # keep *this* session alive
                g.audit_action = "Password changed"
                g.audit_details = "The signed-in user changed their password. Password values are not recorded."
                flash("Password changed. Other devices were signed out.", "success")
        return redirect(url_for("auth.account"))
    mandatory_2fa, mandatory_2fa_method = required_policy_for(current_user)
    return render_template("auth/account.html",
                           mandatory_2fa=mandatory_2fa,
                           mandatory_2fa_method=mandatory_2fa_method)


@bp.route("/logout-all", methods=["POST"])
@login_required
def logout_all():
    current_user.session_version += 1
    db.session.commit()
    logout_user()
    session.clear()
    flash("Signed out on all devices.", "success")
    return redirect(url_for("auth.login"))
