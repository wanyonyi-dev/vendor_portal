import logging
import os
import time
from decimal import Decimal
from logging.handlers import RotatingFileHandler

import click
from flask import Flask, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, logout_user
from werkzeug.middleware.proxy_fix import ProxyFix
from sqlalchemy.exc import SQLAlchemyError

from .config import Config
from .extensions import csrf, db, limiter, login_manager, migrate
from .services.branding import portal_logo_data_url, portal_theme


def create_app(config=None):
    app = Flask(__name__)
    app.config.from_object(config or Config)
    if not app.config.get("TESTING"):
        for k in ("SECRET_KEY", "FIELD_ENCRYPTION_KEY"):
            if not app.config.get(k):
                raise RuntimeError(f"{k} is not set - see .env.example")
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)   # behind nginx
    os.makedirs(app.config["STORAGE_DIR"], exist_ok=True)

    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    _logging(app)

    from .models import AuditEvent, User, utcnow

    @app.before_request
    def remember_audit_context():
        from .security import current_vendor
        g.audit_actor = current_user._get_current_object() if current_user.is_authenticated else None
        g.audit_vendor = current_vendor() if current_user.is_authenticated else None

    @app.before_request
    def load_admin_security_policy():
        from .services.security_settings import apply_security_settings
        apply_security_settings(app)

    @app.before_request
    def enforce_idle_timeout():
        if not current_user.is_authenticated:
            return
        from .services.password_expiry import password_expiry_status
        expiry = password_expiry_status(current_user)
        if expiry and expiry["expired"]:
            actor = current_user._get_current_object()
            g.audit_action = "Signed out due to expired password"
            g.audit_details = "The authenticated account password exceeded the configured expiry period."
            g.audit_actor = actor
            g.audit_actor_email = actor.email
            logout_user()
            session.clear()
            flash("Your password has expired. Request a reset link to continue.", "warning")
            if request.path.startswith("/api/"):
                return jsonify(error="Password expired. Reset your password and sign in again."), 401
            return redirect(url_for("auth.forgot"))
        now = time.time()
        try:
            last_activity = float(session.get("idle_last_activity", now))
        except (TypeError, ValueError):
            last_activity = now
        if now - last_activity >= app.config["SESSION_IDLE_MINUTES"] * 60:
            actor = current_user._get_current_object()
            g.audit_action = "Automatic sign-out due to inactivity"
            g.audit_details = "The authenticated session exceeded the configured idle timeout."
            g.audit_actor = actor
            g.audit_actor_email = actor.email
            logout_user()
            session.clear()
            flash("You were signed out because your session was inactive.", "warning")
            if request.path.startswith("/api/"):
                return jsonify(error="Session expired. Sign in again."), 401
            return redirect(url_for("auth.login"))
        # Notification polling is not human activity and must not keep an idle session alive.
        if not (request.endpoint == "api.notifications" and request.method == "GET"):
            session["idle_last_activity"] = now

    @login_manager.user_loader
    def load_user(uid):
        user = db.session.get(User, int(uid))
        # "log out everywhere" bumps session_version, invalidating every older session
        if user and user.is_active and session.get("sv") == user.session_version:
            return user
        return None

    from .api import bp as api_bp
    from .auth import bp as auth_bp
    from .admin import bp as admin_bp
    from .vendor import bp as vendor_bp
    from .main import bp as main_bp
    for b in (main_bp, auth_bp, vendor_bp, admin_bp, api_bp):
        app.register_blueprint(b)

    @app.context_processor
    def inject():
        from .security import current_vendor
        theme = portal_theme()
        return {"app_name": theme["portal_name"], "portal_theme": theme,
                "vendor": current_vendor() if current_user.is_authenticated else None,
                "portal_logo_url": portal_logo_data_url()}

    @app.template_filter("qty")
    def qty_filter(v):
        d = Decimal(v or 0).normalize()
        return format(d, ",f")

    @app.template_filter("money")
    def money_filter(v):
        if v is None:
            return "—"
        return format(Decimal(v).quantize(Decimal("0.01")), ",.2f")

    @app.after_request
    def capture_audit_event(resp):
        endpoint = request.endpoint or "unknown"
        method = request.method.upper()
        status = resp.status_code
        actor = current_user._get_current_object() if current_user.is_authenticated else g.get("audit_actor")
        vendor = g.get("audit_vendor")
        category = action = details = None
        actor_email = g.get("audit_actor_email", actor.email if actor else None)

        if endpoint == "auth.activity":
            if g.get("audit_action"):
                category, action = "Authentication", g.audit_action[:120]
                details = g.get("audit_details", "The authenticated session expired.")
                actor = g.get("audit_actor", actor)
                actor_email = g.get("audit_actor_email", actor.email if actor else None)
        elif endpoint == "auth.login" and method == "POST" and g.get("audit_action"):
            category, action = "Authentication", g.audit_action[:120]
            details = g.get("audit_details", "Two-factor authentication activity completed.")
            actor = g.get("audit_actor", actor)
            actor_email = g.get("audit_actor_email", actor.email if actor else None)
        elif endpoint == "auth.login" and method == "POST":
            if current_user.is_authenticated:
                category, action, details = "Authentication", "Sign-in succeeded", "User authenticated."
                actor = current_user._get_current_object()
                actor_email = actor.email
            else:
                category, action = "Authentication", "Sign-in failed"
                actor_email = request.form.get("email", "").strip().lower()[:190] or None
                details = "Authentication was rejected. Passwords and form contents are not recorded."
        elif endpoint == "auth.forgot" and method == "POST":
            category, action = "Authentication", "Password reset requested"
            actor_email = request.form.get("email", "").strip().lower()[:190] or None
            details = "A password reset request was submitted; account existence is not recorded."
        elif (endpoint == "auth.use_token" and method == "POST"
              and (request.view_args or {}).get("purpose") == "reset"):
            category = "Authentication"
            action = g.get("audit_action", "Password reset attempted")
            details = g.get("audit_details", "A password reset form was submitted.")
            actor = g.get("audit_actor", actor)
            actor_email = g.get("audit_actor_email", actor.email if actor else None)
        elif endpoint in ("auth.logout", "auth.logout_all"):
            category, action = "Authentication", g.get("audit_action", "Sign-out")
            details = g.get("audit_details", "User signed out.")
            actor = g.get("audit_actor", actor)
            actor_email = g.get("audit_actor_email", actor.email if actor else None)
        elif g.get("audit_action"):
            category = g.get("audit_category") or (
                "Authentication" if endpoint.startswith("auth.")
                else "Security" if endpoint.startswith("admin.")
                else "Activity"
            )
            action = g.audit_action[:120]
            details = g.get("audit_details", "Account security activity completed.")
            actor = g.get("audit_actor", actor)
            actor_email = g.get("audit_actor_email", actor.email if actor else None)
        elif endpoint != "auth.activity" and endpoint.startswith("auth.") and method in ("POST", "PUT", "PATCH", "DELETE"):
            category = "Authentication"
            action = f"{method} {endpoint}"[:120]
            details = "Account security request completed; submitted values are not stored."
        elif status >= 400:
            category = "Error"
            action = f"HTTP {status}"
            error_type = g.get("audit_error_type")
            details = f"{method} {endpoint} returned HTTP {status}"
            if error_type:
                details += f" ({error_type})"
            details += "."
        elif ((method in ("POST", "PUT", "PATCH", "DELETE")
               and (actor or request.path.startswith("/api/integrations/")))
              or (actor and method == "GET" and endpoint in ("main.download", "main.statements"))):
            category = "Activity"
            action = f"{method} {endpoint}"[:120]
            details = f"{method} {request.path} completed with HTTP {status}."

        if category:
            if actor and vendor is None:
                from .security import current_vendor
                vendor = current_vendor()
            event = {
                "occurred_at": utcnow(), "category": category, "action": action,
                "details": details[:500] if details else None,
                "actor_id": actor.id if actor else None,
                "actor_email": actor_email,
                "vendor_id": vendor.id if vendor else None,
                "vendor_name": vendor.name if vendor else None,
                "method": method, "endpoint": endpoint[:120],
                "path": ("/" + "/".join(request.path.strip("/").split("/")[:-1]) + "/[redacted]"
                         if endpoint == "auth.use_token" else request.path)[:255],
                "status_code": status,
                "ip_address": (request.remote_addr or "")[:45] or None,
                "user_agent": request.user_agent.string[:255] or None,
            }
            try:
                with db.engine.begin() as connection:
                    connection.execute(AuditEvent.__table__.insert().values(**event))
                if category == "Authentication" and action in (
                    "Sign-in failed", "Two-factor verification failed", "Two-factor verification expired",
                ):
                    from .services.security_monitoring import alert_repeated_sign_in_failures
                    alert_repeated_sign_in_failures(app, event["ip_address"])
                elif category == "Activity" and action == "Vendor upload batch":
                    from .services.security_monitoring import alert_repeated_upload_batches
                    from .services.security_settings import get_security_settings
                    upload_policy = get_security_settings()
                    alert_repeated_upload_batches(
                        app, event, upload_policy["upload_alert_batch_threshold"],
                        upload_policy["upload_alert_window_minutes"],
                    )
                elif category == "Security" and endpoint.startswith("admin."):
                    from .services.security_monitoring import notify_sensitive_admin_change
                    notify_sensitive_admin_change(app, event)
            except SQLAlchemyError:
                app.logger.exception("Could not persist audit event")
        return resp

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        if request.endpoint and request.endpoint != "static" and not request.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        return resp

    def _err(code, title, text):
        def handler(e):
            if code >= 500:
                original = getattr(e, "original_exception", None) or e
                g.audit_error_type = type(original).__name__
                app.logger.error(
                    "Request failed with %s on %s %s",
                    type(original).__name__, request.method, request.path,
                    exc_info=(type(original), original, original.__traceback__),
                )
            if request.path.startswith("/api/"):
                return jsonify(error=title), code
            return render_template("error.html", code=code, title=title, text=text), code
        return handler
    app.register_error_handler(403, _err(403, "Not allowed", "You do not have access to this page."))
    app.register_error_handler(404, _err(404, "Not found", "We could not find what you were looking for."))
    app.register_error_handler(413, _err(413, "File too large", "The upload is larger than the allowed size."))
    app.register_error_handler(429, _err(429, "Too many attempts", "Please wait a minute and try again."))
    app.register_error_handler(500, _err(500, "Something went wrong", "The problem has been logged. Please try again."))

    from .csrf_handler import register as reg_csrf
    reg_csrf(app)
    _cli(app)
    return app


def _logging(app):
    if app.testing:
        return
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    os.makedirs("logs", exist_ok=True)
    h = RotatingFileHandler("logs/app.log", maxBytes=5_000_000, backupCount=5)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    app.logger.addHandler(h)


def _cli(app):
    @app.cli.command("init-db")
    def init_db():
        """Create all tables (first deployment)."""
        db.create_all()
        click.echo("Tables created.")

    @app.cli.command("create-superadmin")
    @click.option("--email", prompt=True)
    @click.password_option()
    def create_superadmin(email, password):
        from .models import User
        from .security import hash_password, validate_password
        from .services.security_settings import apply_security_settings
        apply_security_settings(app)
        err = validate_password(password)
        if err:
            raise click.ClickException(err)
        if User.query.filter_by(email=email.lower()).first():
            raise click.ClickException("That email already exists.")
        db.session.add(User(email=email.lower(), password_hash=hash_password(password), role="super_admin",
                            first_name="Super", last_name="Admin"))
        db.session.commit()
        click.echo("Super admin created.")

    @app.cli.command("create-demo")
    @click.option("--email", default="admin@demo.test")
    @click.password_option()
    def create_demo(email, password):
        """Create a local demo vendor and administrator."""
        from .models import Vendor, User
        from .security import hash_password, validate_password
        from .services.security_settings import apply_security_settings
        apply_security_settings(app)
        err = validate_password(password)
        if err:
            raise click.ClickException(err)
        if Vendor.query.filter_by(tax_pin="P000000000D").first() or User.query.filter_by(email=email.lower()).first():
            raise click.ClickException("The demo vendor or that email already exists.")
        c = Vendor(name="Demo Vendor", tax_pin="P000000000D")
        db.session.add(c)
        db.session.flush()
        db.session.add(User(email=email.lower(), password_hash=hash_password(password), role="vendor_admin",
                            vendor_id=c.id, first_name="Demo", last_name="Admin"))
        db.session.commit()
        click.echo(f"Demo vendor created. Sign in as {email}. Do NOT use this command on a real server.")

    @app.cli.command("send-password-expiry-reminders")
    def send_password_expiry_reminders():
        """Send configured password-expiry reminders to active users."""
        from .models import User
        from .services.password_expiry import send_password_expiry_reminder
        from .services.security_settings import apply_security_settings

        settings = apply_security_settings(app)
        if not settings["password_expiry_days"] or not settings["password_expiry_reminders_enabled"]:
            click.echo("Password expiry reminders are disabled.")
            return

        users = User.query.filter_by(is_active_flag=True).all()
        sent = 0
        for user in users:
            result = send_password_expiry_reminder(user)
            if result and result["sent"]:
                sent += 1
        click.echo(f"Sent {sent} password-expiry reminder(s).")
