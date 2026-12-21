from email_validator import EmailNotValidError, validate_email
import json
import os
import csv
import io
import tempfile
from datetime import date
from email.utils import formataddr, parseaddr
from decimal import Decimal, InvalidOperation

from flask import current_app, flash, g, redirect, render_template, request, session, url_for
from flask_login import current_user
from sqlalchemy import func, or_
from sqlalchemy.orm import joinedload

from ..accounts import invite_user
from ..extensions import db
from ..models import (AuditEvent, DOCUMENT_STATUSES, DOCUMENT_TYPES, MailSettings, SmsSettings, LPO, LPOItem,
                      Vendor, VendorDocument, VendorDocumentExtraction, VendorExtractionTemplate,
                      VendorPayment, SecuritySettings, TwoFactorSettings, UploadSettings, User, utcnow)
from ..security import encrypt, super_admin_required
from ..services.document_extraction import apply_manual_extraction, process_document, update_document_status
from ..services.notifications import send_notifications_async
from ..services.reconciliation import invoice_payment_summary, lpo_match_summary, record_invoice_payment
from ..services.mailer import mail_configured, mail_settings_for_admin, send_mail
from ..services.sms import (SmsGatewayError, get_onfon_balance, normalize_kenyan_phone, send_onfon_sms,
                            sms_settings_for_admin)
from ..services.two_factor import METHODS, delivery_ready
from ..services.security_settings import apply_security_settings, get_security_settings
from ..services.password_expiry import password_expiry_status
from ..services.upload_settings import UPLOAD_FORMATS, get_upload_extensions, validate_upload_extensions
from ..services.branding import (_adjust_colour_for_contrast, _colour_contrast, _contrasting_colour,
                                 THEME_COLOURS, portal_theme, remove_portal_logo,
                                 save_portal_logo, save_portal_theme, validate_portal_theme)
from ..vendor_fields import VENDOR_FIELD_GROUPS, vendor_details_from_form
from ..services import extraction
from . import bp


@bp.route("/portal-settings", methods=["GET", "POST"])
@super_admin_required
def portal_settings():
    if request.method == "POST":
        try:
            theme = validate_portal_theme(request.form)
            if theme["support_email"]:
                theme["support_email"] = validate_email(theme["support_email"], check_deliverability=False).normalized
            logo = request.files.get("portal_logo")
            if logo and logo.filename:
                save_portal_logo(logo)
            elif request.form.get("remove_portal_logo") == "1":
                remove_portal_logo()
            save_portal_theme(theme)
        except (ValueError, EmailNotValidError) as exc:
            flash(str(exc), "error")
        else:
            flash("Portal settings saved.", "success")
        return redirect(url_for("admin.portal_settings"))
    return render_template("admin/portal_settings.html", theme=portal_theme(), colours=THEME_COLOURS)


@bp.route("/email-settings", methods=["GET", "POST"])
@super_admin_required
def email_settings():
    if request.method == "POST":
        host = request.form.get("smtp_host", "").strip()
        username = request.form.get("smtp_username", "").strip()
        password = request.form.get("smtp_password", "")
        security = request.form.get("smtp_security", "starttls")
        raw_port = request.form.get("smtp_port", "587").strip()
        raw_from = request.form.get("mail_from", "").strip()
        try:
            if len(host) > 255 or len(username) > 190:
                raise ValueError("SMTP host or username is too long.")
            try:
                port = int(raw_port)
            except ValueError:
                raise ValueError("Enter a valid SMTP port from 1 to 65535.") from None
            if not 1 <= port <= 65535:
                raise ValueError("Enter a valid SMTP port from 1 to 65535.")
            if security not in ("starttls", "ssl", "none"):
                raise ValueError("Choose a valid SMTP security option.")
            if len(password) > 2048:
                raise ValueError("The SMTP password is too long.")
            sender_name, sender_address = parseaddr(raw_from)
            if not sender_address:
                raise ValueError("Enter a valid sender email address.")
            sender_address = validate_email(sender_address, check_deliverability=False).normalized
            mail_from = formataddr((sender_name, sender_address)) if sender_name else sender_address
            if len(mail_from) > 254:
                raise ValueError("The sender address is too long.")

            row = db.session.get(MailSettings, 1)
            if row is None:
                row = MailSettings(id=1)
                db.session.add(row)
            row.smtp_host = host
            row.smtp_port = port
            row.smtp_username = username
            row.smtp_starttls = security == "starttls"
            row.smtp_ssl = security == "ssl"
            row.mail_from = mail_from
            if password:
                row.smtp_password_encrypted = encrypt(password)
            elif request.form.get("clear_smtp_password") == "1":
                # Encrypt an empty string to distinguish an explicit clear from env fallback.
                row.smtp_password_encrypted = encrypt("")
            row.updated_by = current_user.id
            db.session.commit()
        except (ValueError, EmailNotValidError) as exc:
            db.session.rollback()
            flash(str(exc), "error")
        else:
            g.audit_action = "Email delivery settings updated"
            g.audit_category = "Security"
            g.audit_details = (
                f"SMTP host {host or '(empty)'}, port {port}, security {security}, "
                f"sender {mail_from}; credentials were not recorded."
            )
            flash("Email settings saved. Environment values are used only until an admin setting is saved.", "success")
        return redirect(url_for("admin.email_settings"))

    return render_template("admin/email_settings.html", settings=mail_settings_for_admin())


@bp.route("/email-settings/reset", methods=["POST"])
@super_admin_required
def email_settings_reset():
    row = db.session.get(MailSettings, 1)
    if row:
        db.session.delete(row)
        db.session.commit()
    g.audit_action = "Email delivery settings reverted"
    g.audit_category = "Security"
    g.audit_details = "Database SMTP overrides were removed; the portal now uses environment email settings."
    flash("Email settings now use the environment values.", "success")
    return redirect(url_for("admin.email_settings"))


@bp.route("/email-settings/test", methods=["POST"])
@super_admin_required
def email_settings_test():
    recipient = request.form.get("test_email", "").strip()
    try:
        recipient = validate_email(recipient, check_deliverability=False).normalized
    except EmailNotValidError:
        flash("Enter a valid recipient email address for the test message.", "error")
        return redirect(url_for("admin.email_settings"))

    if not mail_configured():
        flash("Email is not configured. Save an SMTP host first.", "error")
        return redirect(url_for("admin.email_settings"))

    email_theme = portal_theme()
    email_theme["email_header_color"] = _adjust_colour_for_contrast(
        email_theme["brand_primary_dark"], "#FFFFFF")
    email_theme["email_button_text"] = email_theme["button_text_color"]
    if _colour_contrast(email_theme["button_color"], email_theme["email_button_text"]) < 4.5:
        email_theme["email_button_text"] = _contrasting_colour(
            email_theme["button_color"], "#1F2A24", "#FFFFFF")
    sent_at = utcnow().strftime("%d %b %Y %H:%M UTC")
    plain_body = (
        f"This is a test email from {email_theme['portal_name']}. SMTP delivery is working.\n"
        f"Recipient: {recipient}\nSent: {sent_at}\n"
    )
    sent = send_mail(
        recipient,
        f"{email_theme['portal_name']} email test",
        plain_body,
        html_body=render_template(
            "emails/test_email.html", theme=email_theme, recipient=recipient,
            timestamp=sent_at, portal_url=current_app.config["PUBLIC_BASE_URL"],
        ),
    )
    if sent:
        flash(f"Test email sent to {recipient}.", "success")
    else:
        flash("The test email could not be sent. Check the SMTP settings and server logs.", "error")
    return redirect(url_for("admin.email_settings"))


@bp.route("/sms-settings", methods=["GET", "POST"])
@super_admin_required
def sms_settings():
    if request.method == "POST":
        sender_id = request.form.get("sender_id", "").strip()
        username = request.form.get("api_username", "").strip()
        password = request.form.get("api_password", "")
        try:
            if not sender_id or len(sender_id) > 32:
                raise ValueError("Enter an Onfon sender ID (maximum 32 characters).")
            if not username or len(username) > 190:
                raise ValueError("Enter a valid Onfon API username (maximum 190 characters).")
            if len(password) > 2048:
                raise ValueError("The Onfon API password is too long.")
            row = db.session.get(SmsSettings, 1)
            if row is None:
                row = SmsSettings(id=1)
                db.session.add(row)
            row.sender_id = sender_id
            row.api_username = username
            if password:
                row.api_password_encrypted = encrypt(password)
            elif request.form.get("clear_api_password") == "1":
                row.api_password_encrypted = encrypt("")
            row.updated_by = current_user.id
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        else:
            g.audit_action = "SMS delivery settings updated"
            g.audit_category = "Security"
            g.audit_details = f"Onfon sender ID {sender_id} and API username were updated; credentials were not recorded."
            flash("Onfon SMS settings saved. Environment values are used until an admin setting is saved.", "success")
        return redirect(url_for("admin.sms_settings"))
    return render_template("admin/sms_settings.html", settings=sms_settings_for_admin())


@bp.route("/sms-settings/reset", methods=["POST"])
@super_admin_required
def sms_settings_reset():
    row = db.session.get(SmsSettings, 1)
    if row:
        db.session.delete(row)
        db.session.commit()
    g.audit_action = "SMS delivery settings reverted"
    g.audit_category = "Security"
    g.audit_details = "Database Onfon overrides were removed; the portal now uses environment SMS settings."
    flash("SMS settings now use the environment values.", "success")
    return redirect(url_for("admin.sms_settings"))


@bp.route("/sms-settings/balance", methods=["POST"])
@super_admin_required
def sms_settings_balance():
    try:
        balance = get_onfon_balance()
    except SmsGatewayError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Onfon SMS balance: {balance}", "success")
    return redirect(url_for("admin.sms_settings"))


@bp.route("/sms-settings/test", methods=["POST"])
@super_admin_required
def sms_settings_test():
    recipient = request.form.get("test_phone", "").strip()
    try:
        phone = send_onfon_sms(recipient, f"Test SMS from {current_app.config['APP_NAME']}. Onfon delivery is working.")
    except ValueError as exc:
        flash(str(exc), "error")
    except SmsGatewayError as exc:
        flash(str(exc), "error")
    else:
        flash(f"Test SMS submitted to +{phone}.", "success")
    return redirect(url_for("admin.sms_settings"))


@bp.route("/security-settings/two-factor", methods=["GET", "POST"])
@super_admin_required
def two_factor_settings():
    if request.method == "POST":
        settings = db.session.get(TwoFactorSettings, 1)
        previous_global = (settings.enabled, settings.method) if settings else (False, "email")
        if settings is None:
            settings = TwoFactorSettings(id=1)
            db.session.add(settings)
        enabled = request.form.get("global_enabled") == "1"
        method = request.form.get("global_method", "email")
        if method not in METHODS:
            flash("Choose email, SMS, or both for the global verification method.", "error")
            return redirect(url_for("admin.two_factor_settings"))
        settings.enabled, settings.method, settings.updated_by = enabled, method, current_user.id

        vendors = Vendor.query.order_by(Vendor.name).all()
        previous_vendors = {
            item.id: (item.name, item.two_factor_override, item.two_factor_method) for item in vendors
        }
        for item in vendors:
            override = request.form.get(f"vendor_{item.id}_override", "")
            vendor_method = request.form.get(f"vendor_{item.id}_method", "")
            if override not in ("", "enabled", "disabled") or vendor_method not in ("", *METHODS):
                db.session.rollback()
                flash("A vendor verification option was invalid. No changes were saved.", "error")
                return redirect(url_for("admin.two_factor_settings"))
            item.two_factor_override = override or None
            item.two_factor_method = vendor_method or None

        try:
            if enabled and not delivery_ready(method):
                raise ValueError(f"Configure the {method} delivery service before enabling the global policy.")
            for item in vendors:
                effective_enabled = item.two_factor_override == "enabled" or (
                    enabled and item.two_factor_override != "disabled"
                )
                effective_method = item.two_factor_method or method
                if effective_enabled and not delivery_ready(effective_method):
                    raise ValueError(
                        f"Configure the {effective_method} delivery service before enabling it for {item.name}."
                    )
            for user in User.query.filter_by(is_active_flag=True).all():
                vendor_override = user.vendor.two_factor_override if user.vendor else None
                vendor_method = user.vendor.two_factor_method if user.vendor else None
                effective_enabled = (vendor_override == "enabled" or
                                     (enabled and vendor_override != "disabled"))
                effective_method = vendor_method or method
                if effective_enabled and effective_method in ("sms", "both"):
                    try:
                        normalize_kenyan_phone(user.phone)
                    except ValueError:
                        raise ValueError(f"Add a valid mobile number for {user.email} before enabling SMS verification.") from None
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        else:
            g.audit_action = "Two-factor settings updated"
            g.audit_category = "Security"
            changes = []
            if previous_global != (enabled, method):
                changes.append(
                    f"Global policy {previous_global[0]}/{previous_global[1]} → {enabled}/{method}"
                )
            current_vendor_policies = {
                item.id: (item.two_factor_override, item.two_factor_method) for item in vendors
            }
            changed_vendors = []
            for item_id, (name, old_override, old_method) in previous_vendors.items():
                new_override, new_method = current_vendor_policies[item_id]
                if (old_override, old_method) != (new_override, new_method):
                    old_policy = f"{old_override or 'inherit'}/{old_method or 'global'}"
                    new_policy = f"{new_override or 'inherit'}/{new_method or 'global'}"
                    changed_vendors.append(f"{name}: {old_policy} → {new_policy}")
            if changed_vendors:
                changes.append("Vendor overrides: " + ", ".join(changed_vendors[:8]))
                if len(changed_vendors) > 8:
                    changes.append(f"and {len(changed_vendors) - 8} more vendor changes")
            g.audit_details = "; ".join(changes) or "Saved the global and per-vendor two-factor policy; no values changed."
            flash("Two-factor authentication settings saved.", "success")
        return redirect(url_for("admin.two_factor_settings"))

    settings = db.session.get(TwoFactorSettings, 1)
    return render_template(
        "admin/two_factor_settings.html",
        settings=settings or TwoFactorSettings(enabled=False, method="email"),
        vendors=Vendor.query.order_by(Vendor.name).all(),
        user_counts={vendor.id: User.query.filter_by(vendor_id=vendor.id, is_active_flag=True).count()
                     for vendor in Vendor.query.all()},
    )


@bp.route("/security-settings", methods=["GET", "POST"])
@super_admin_required
def security_settings():
    if request.method == "POST":
        try:
            idle_timeout = int(request.form.get("idle_timeout_minutes", ""))
            session_lifetime = int(request.form.get("session_lifetime_hours", ""))
            password_minimum = int(request.form.get("password_min_length", ""))
            password_expiry_days = int(request.form.get("password_expiry_days", ""))
            password_expiry_reminder_days = int(request.form.get("password_expiry_reminder_days", ""))
            login_attempts = int(request.form.get("login_attempts", ""))
            login_window = int(request.form.get("login_window_minutes", ""))
            upload_alert_threshold = int(request.form.get("upload_alert_batch_threshold", ""))
            upload_alert_window = int(request.form.get("upload_alert_window_minutes", ""))
        except (TypeError, ValueError):
            flash("Enter whole numbers for each timeout, password length, and alert limit.", "error")
            return redirect(url_for("admin.security_settings"))

        previous = get_security_settings()
        if not 1 <= idle_timeout <= 480:
            flash("Idle timeout must be between 1 and 480 minutes.", "error")
        elif not 1 <= session_lifetime <= 168:
            flash("Maximum session lifetime must be between 1 and 168 hours.", "error")
        elif not 10 <= password_minimum <= 64:
            flash("Minimum password length must be between 10 and 64 characters.", "error")
        elif not 0 <= password_expiry_days <= 3650:
            flash("Password expiry must be between 1 and 3650 days, or 0 to disable expiry.", "error")
        elif not 1 <= password_expiry_reminder_days <= 90:
            flash("Password expiry reminders must be between 1 and 90 days before expiry.", "error")
        elif not 2 <= login_attempts <= 50:
            flash("Sign-in attempts must be between 2 and 50.", "error")
        elif not 1 <= login_window <= 60:
            flash("The sign-in limit window must be between 1 and 60 minutes.", "error")
        elif not 2 <= upload_alert_threshold <= 100:
            flash("Upload alert threshold must be between 2 and 100 batches.", "error")
        elif not 1 <= upload_alert_window <= 1440:
            flash("Upload alert window must be between 1 and 1440 minutes.", "error")
        else:
            settings = db.session.get(SecuritySettings, 1)
            if settings is None:
                settings = SecuritySettings(id=1)
                db.session.add(settings)
            settings.idle_timeout_minutes = idle_timeout
            settings.session_lifetime_hours = session_lifetime
            settings.password_min_length = password_minimum
            settings.password_require_number = request.form.get("password_require_number") == "1"
            settings.password_require_uppercase = request.form.get("password_require_uppercase") == "1"
            settings.password_require_special = request.form.get("password_require_special") == "1"
            settings.password_expiry_days = password_expiry_days
            settings.password_expiry_reminders_enabled = request.form.get("password_expiry_reminders_enabled") == "1"
            settings.password_expiry_reminder_days = password_expiry_reminder_days
            settings.login_attempts = login_attempts
            settings.login_window_minutes = login_window
            settings.upload_alert_batch_threshold = upload_alert_threshold
            settings.upload_alert_window_minutes = upload_alert_window
            settings.updated_by = current_user.id
            db.session.commit()
            apply_security_settings(current_app)
            g.audit_action = "Security settings updated"
            g.audit_category = "Security"
            after = {
                "idle_timeout_minutes": idle_timeout,
                "session_lifetime_hours": session_lifetime,
                "password_min_length": password_minimum,
                "password_require_number": request.form.get("password_require_number") == "1",
                "password_require_uppercase": request.form.get("password_require_uppercase") == "1",
                "password_require_special": request.form.get("password_require_special") == "1",
                "password_expiry_days": password_expiry_days,
                "password_expiry_reminders_enabled": request.form.get("password_expiry_reminders_enabled") == "1",
                "password_expiry_reminder_days": password_expiry_reminder_days,
                "login_attempts": login_attempts,
                "login_window_minutes": login_window,
                "upload_alert_batch_threshold": upload_alert_threshold,
                "upload_alert_window_minutes": upload_alert_window,
            }
            labels = {
                "idle_timeout_minutes": "idle timeout (minutes)",
                "session_lifetime_hours": "maximum session (hours)",
                "password_min_length": "minimum password length",
                "password_require_number": "require number",
                "password_require_uppercase": "require uppercase",
                "password_require_special": "require special character",
                "password_expiry_days": "password expiry (days)",
                "password_expiry_reminders_enabled": "expiry reminders",
                "password_expiry_reminder_days": "expiry reminder window (days)",
                "login_attempts": "sign-in attempts",
                "login_window_minutes": "sign-in window (minutes)",
                "upload_alert_batch_threshold": "upload batch threshold",
                "upload_alert_window_minutes": "upload alert window (minutes)",
            }
            changes = [
                f"{labels[key]}: {previous[key]} → {value}"
                for key, value in after.items() if previous.get(key) != value
            ]
            g.audit_details = "; ".join(changes) or "Security settings saved; no values changed."
            flash("Security settings saved.", "success")
            return redirect(url_for("admin.security_settings"))

    settings = get_security_settings()
    password_users = []
    password_statuses = {}
    if settings["password_expiry_days"] > 0:
        password_users = User.query.options(joinedload(User.vendor)).filter_by(
            is_active_flag=True
        ).order_by(User.email).all()
        password_statuses = {
            user.id: password_expiry_status(user) for user in password_users
        }
    return render_template(
        "admin/security_settings.html",
        settings=settings,
        password_users=password_users,
        password_statuses=password_statuses,
    )


@bp.route("/logs")
@super_admin_required
def logs():
    query = AuditEvent.query
    category = request.args.get("category", "").strip()
    search = request.args.get("q", "").strip()[:120]
    if category in ("Activity", "Authentication", "Security", "Error"):
        query = query.filter_by(category=category)
    else:
        category = ""
    if search:
        term = f"%{search}%"
        query = query.filter(or_(
            AuditEvent.actor_email.ilike(term), AuditEvent.action.ilike(term),
            AuditEvent.details.ilike(term), AuditEvent.path.ilike(term),
            AuditEvent.vendor_name.ilike(term),
        ))
    rows = query.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc()).all()
    return render_template("admin/logs.html", rows=rows, category=category, search=search)


@bp.route("/templates")
@super_admin_required
def templates():
    rows = VendorExtractionTemplate.query.options(joinedload(VendorExtractionTemplate.vendor)).order_by(
        VendorExtractionTemplate.vendor_id, VendorExtractionTemplate.id.desc()).all()
    return render_template("admin/templates.html", rows=rows,
                           vendors=Vendor.query.order_by(Vendor.name).all(),
                           upload_extensions=get_upload_extensions(), upload_formats=UPLOAD_FORMATS)


@bp.route("/templates/upload-settings", methods=["POST"])
@super_admin_required
def upload_settings_save():
    try:
        extensions = validate_upload_extensions(request.form.getlist("allowed_extensions"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin.templates"))
    previous_extensions = get_upload_extensions()
    settings = db.session.get(UploadSettings, 1)
    if settings is None:
        settings = UploadSettings(id=1)
        db.session.add(settings)
    settings.allowed_extensions = ",".join(extensions)
    settings.updated_by = current_user.id
    db.session.commit()
    g.audit_action = "Vendor upload file types updated"
    g.audit_category = "Security"
    old_types = ", ".join(ext.upper() for ext in previous_extensions)
    new_types = ", ".join(ext.upper() for ext in extensions)
    g.audit_details = f"Allowed vendor upload extensions changed from [{old_types}] to [{new_types}]."
    flash("Vendor upload file types saved.", "success")
    return redirect(url_for("admin.templates"))


@bp.route("/templates/upload", methods=["POST"])
@super_admin_required
def template_upload():
    upload = request.files.get("file")
    kind = request.form.get("kind")
    vendor_id = request.form.get("vendor_id", type=int)
    vendor = db.session.get(Vendor, vendor_id) if vendor_id else None
    doc_type = request.form.get("doc_type", "").strip() or None
    template_type = request.form.get("template_type", "").strip() or None
    pages = request.form.get("pages", type=int)
    fingerprint = request.form.get("layout_fingerprint", "").strip().lower() or None
    if fingerprint and not re.fullmatch(r"[0-9a-f]{64}", fingerprint):
        flash("Layout fingerprint must be the 64-character value from Test a PDF.", "error")
        return redirect(url_for("admin.templates"))
    if kind not in ("config", "tabula") or not upload or not upload.filename:
        flash("Choose a template type and a JSON file.", "error")
        return redirect(url_for("admin.templates"))
    if vendor_id and not vendor:
        flash("Unknown vendor.", "error")
        return redirect(url_for("admin.templates"))
    if doc_type not in (None, "invoice", "delivery_note", "estimate", "credit_note"):
        flash("Choose a supported document type.", "error")
        return redirect(url_for("admin.templates"))
    if pages is not None and not 1 <= pages <= 50:
        flash("Page count must be between 1 and 50.", "error")
        return redirect(url_for("admin.templates"))
    try:
        content = json.loads(upload.read().decode("utf-8-sig"))
        if kind == "config":
            extraction.normalise_config(content)
            content = content.get("template", content)
        else:
            extraction.validate_tabula_template(content)
    except (ValueError, UnicodeDecodeError) as exc:
        flash(f"Template rejected: {exc}", "error")
        return redirect(url_for("admin.templates"))
    if kind == "config":
        VendorExtractionTemplate.query.filter_by(
            vendor_id=vendor_id, kind="config", doc_type=doc_type,
            layout_fingerprint=fingerprint,
        ).update({"is_active": False})
    row = VendorExtractionTemplate(
        vendor_id=vendor_id, kind=kind, content=content, uploaded_by=current_user.id,
        name=(request.form.get("name", "").strip() or os.path.splitext(upload.filename)[0])[:120],
        doc_type=doc_type, template_type=template_type[:60] if template_type else None,
        pages=pages, layout_fingerprint=fingerprint, is_active=True,
    )
    db.session.add(row)
    db.session.commit()
    flash("Extraction template uploaded and activated.", "success")
    return redirect(url_for("admin.templates"))


@bp.route("/templates/<int:template_id>/<action>", methods=["POST"])
@super_admin_required
def template_action(template_id, action):
    row = db.get_or_404(VendorExtractionTemplate, template_id)
    if action == "delete":
        db.session.delete(row)
    elif action == "toggle":
        row.is_active = not row.is_active
        if row.is_active and row.kind == "config":
            VendorExtractionTemplate.query.filter_by(
                vendor_id=row.vendor_id, kind="config", doc_type=row.doc_type,
                layout_fingerprint=row.layout_fingerprint,
            ).filter(VendorExtractionTemplate.id != row.id).update({"is_active": False})
    else:
        return redirect(url_for("admin.templates"))
    db.session.commit()
    return redirect(url_for("admin.templates"))


@bp.route("/templates/test", methods=["GET", "POST"])
@super_admin_required
def template_test():
    vendors = Vendor.query.order_by(Vendor.name).all()
    result = error = None
    if request.method == "POST":
        vendor = db.session.get(Vendor, request.form.get("vendor_id", type=int) or 0)
        upload = request.files.get("file")
        if not vendor or not upload or not upload.filename:
            flash("Choose a vendor and a PDF.", "error")
        else:
            if upload.stream.read(5) != b"%PDF-":
                flash("The sample file must be a PDF.", "error")
                return render_template("admin/template_test.html", vendors=vendors, result=None, error=None)
            upload.stream.seek(0)
            path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
                    tmp.write(upload.stream.read())
                    tmp.flush()
                    path = tmp.name
                result = extraction.extract(path, vendor, request.form.get("document_type"))
            except Exception as exc:
                error = str(exc)
            finally:
                if path and os.path.exists(path):
                    os.unlink(path)
    return render_template("admin/template_test.html", vendors=vendors, result=result, error=error)


@bp.route("/")
@super_admin_required
def vendors():
    session.pop("acting_vendor_id", None)
    rows = Vendor.query.order_by(Vendor.name).all()
    document_counts = dict(db.session.query(VendorDocument.vendor_id, func.count()).group_by(VendorDocument.vendor_id))
    user_counts = dict(db.session.query(User.vendor_id, func.count()).group_by(User.vendor_id))
    return render_template("admin/vendors.html", rows=rows, document_counts=document_counts, user_counts=user_counts)


@bp.route("/lpos", methods=["GET", "POST"])
@super_admin_required
def lpos():
    if request.method == "POST":
        vendor_id = request.form.get("vendor_id", type=int)
        vendor = db.session.get(Vendor, vendor_id) if vendor_id else None
        upload = request.files.get("file")
        if not vendor or not upload or not upload.filename:
            flash("Choose a vendor and a CSV file.", "error")
            return redirect(url_for("admin.lpos"))
        try:
            reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig")))
            if not reader.fieldnames or "number" not in reader.fieldnames:
                raise ValueError("The CSV must contain a number column.")
            entries = []
            for row in reader:
                number = (row.get("number") or "").strip()
                if not number or len(number) > 100:
                    raise ValueError("Each row needs a valid number and field lengths within the limits.")
                entries.append((number, row))
            if not entries:
                raise ValueError("The CSV has no LPO rows.")
            grouped = {}
            for number, row in entries:
                grouped.setdefault(number, []).append(row)
            for number, line_rows in grouped.items():
                row = line_rows[0]
                lpo = LPO.query.filter_by(vendor_id=vendor.id, number=number).first()
                if not lpo:
                    lpo = LPO(vendor_id=vendor.id, number=number)
                    db.session.add(lpo)
                    db.session.flush()
                def value(key):
                    return (row.get(key) or "").strip() or None
                def decimal(key):
                    raw = value(key)
                    if raw is None:
                        return None
                    try:
                        return Decimal(raw.replace(",", ""))
                    except InvalidOperation:
                        raise ValueError(f"Invalid number in {key} for {number}.") from None
                def parsed_date(key):
                    raw = value(key)
                    return date.fromisoformat(raw) if raw else None
                lpo.external_id = value("external_id")
                lpo.description = value("description")
                lpo.order_date = parsed_date("order_date")
                lpo.buyer_name = value("buyer_name")
                lpo.buyer_contact_name = value("buyer_contact_name")
                lpo.buyer_contact_email = value("buyer_contact_email")
                lpo.buyer_contact_phone = value("buyer_contact_phone")
                lpo.bill_to = value("bill_to")
                lpo.ship_to = value("ship_to")
                lpo.department = value("department")
                lpo.project_code = value("project_code")
                lpo.currency = (value("currency") or "KES").upper()[:3]
                lpo.subtotal, lpo.tax_amount, lpo.total_amount = decimal("subtotal"), decimal("tax_amount"), decimal("total_amount")
                lpo.payment_terms = value("payment_terms")
                lpo.delivery_date = parsed_date("delivery_date")
                lpo.status = value("status") or "Open"
                lpo.notes = value("notes")
                lpo.source = "Dynamics"
                if value("item_description"):
                    lpo.items.clear()
                    for index, item_row in enumerate(line_rows, 1):
                        item_description = (item_row.get("item_description") or "").strip()
                        if not item_description:
                            continue
                        def item_decimal(key):
                            raw = (item_row.get(key) or "").strip()
                            if not raw:
                                return None
                            try:
                                return Decimal(raw.replace(",", ""))
                            except InvalidOperation:
                                raise ValueError(f"Invalid item number in {key} for {number}.") from None
                        raw_line = (item_row.get("line_number") or "").strip()
                        try:
                            line_number = int(raw_line) if raw_line else index
                        except ValueError:
                            raise ValueError(f"Invalid line_number for {number}.") from None
                        lpo.items.append(LPOItem(
                            line_number=line_number,
                            item_code=(item_row.get("item_code") or "").strip() or None,
                            description=item_description[:500],
                            quantity=item_decimal("quantity") or Decimal("1"),
                            unit=(item_row.get("unit") or "").strip() or None,
                            unit_price=item_decimal("unit_price"),
                            discount_amount=item_decimal("discount_amount"),
                            tax_rate=item_decimal("tax_rate"),
                            tax_amount=item_decimal("item_tax_amount"),
                            line_total=item_decimal("line_total"),
                            requested_delivery_date=date.fromisoformat(item_row["requested_delivery_date"])
                            if (item_row.get("requested_delivery_date") or "").strip() else None,
                            received_quantity=item_decimal("received_quantity"),
                        ))
            db.session.commit()
        except (ValueError, UnicodeDecodeError, csv.Error) as exc:
            db.session.rollback()
            flash(f"Import failed. {exc}", "error")
        else:
            flash(f"Imported {len(entries)} LPO rows.", "success")
        return redirect(url_for("admin.lpos"))
    rows = LPO.query.options(joinedload(LPO.vendor)).order_by(LPO.created_at.desc()).all()
    return render_template("admin/lpos.html", rows=rows, vendors=Vendor.query.order_by(Vendor.name).all())


@bp.route("/payments", methods=["GET", "POST"])
@super_admin_required
def payments():
    if request.method == "POST":
        vendor_id = request.form.get("vendor_id", type=int)
        vendor = db.session.get(Vendor, vendor_id) if vendor_id else None
        upload = request.files.get("file")
        if not vendor or not upload or not upload.filename:
            flash("Choose a vendor and a Dynamics payment CSV file.", "error")
            return redirect(url_for("admin.payments"))
        try:
            reader = csv.DictReader(io.StringIO(upload.read().decode("utf-8-sig")))
            required = {"payment_number", "invoice_reference", "amount"}
            if not reader.fieldnames or not required.issubset(reader.fieldnames):
                raise ValueError("The CSV must include payment_number, invoice_reference and amount columns.")
            imported = 0
            for row in reader:
                number = (row.get("payment_number") or "").strip()
                if not number or len(number) > 100:
                    raise ValueError("Every payment must have a payment_number (up to 100 characters).")

                def value(key):
                    return (row.get(key) or "").strip() or None

                def money(key, required_value=False):
                    raw = value(key)
                    if raw is None:
                        if required_value:
                            raise ValueError(f"Payment {number} is missing {key}.")
                        return None
                    try:
                        return Decimal(raw.replace(",", ""))
                    except InvalidOperation:
                        raise ValueError(f"Invalid {key} for payment {number}.") from None

                def day(key):
                    raw = value(key)
                    return date.fromisoformat(raw) if raw else None

                invoice_reference = value("invoice_reference")
                invoice = VendorDocument.find_invoice(vendor.id, invoice_reference) if invoice_reference else None
                if not invoice:
                    raise ValueError(
                        f"Invoice '{invoice_reference}' has not been uploaded by {vendor.name}."
                    )
                payment = VendorPayment.query.filter_by(vendor_id=vendor.id, payment_number=number).first()
                if not payment:
                    payment = VendorPayment(vendor_id=vendor.id, payment_number=number)
                    db.session.add(payment)
                payment.invoice_document_id = invoice.id
                payment.external_id = value("external_id")
                payment.payment_date, payment.posting_date = day("payment_date"), day("posting_date")
                payment.amount = money("amount", required_value=True)
                payment.currency = (value("currency") or "KES").upper()[:3]
                payment.payment_method = value("payment_method")
                payment.status = value("status") or "Posted"
                payment.bank_reference, payment.transaction_id = value("bank_reference"), value("transaction_id")
                payment.payer_name, payment.payee_name = value("payer_name"), value("payee_name")
                payment.invoice_reference, payment.remittance_reference = value("invoice_reference"), value("remittance_reference")
                payment.withholding_amount, payment.bank_charges, payment.net_amount = (
                    money("withholding_amount"), money("bank_charges"), money("net_amount"))
                payment.description, payment.notes = value("description"), value("notes")
                payment.source = "Dynamics"
                db.session.flush()
                record_invoice_payment(invoice, payment, current_user.id)
                imported += 1
            if imported == 0:
                raise ValueError("The CSV contains no payment rows.")
            db.session.commit()
        except (ValueError, UnicodeDecodeError, csv.Error) as exc:
            db.session.rollback()
            flash(f"Payment import failed. {exc}", "error")
        else:
            flash(f"Imported {imported} payment records.", "success")
        return redirect(url_for("admin.payments"))
    rows = VendorPayment.query.options(joinedload(VendorPayment.vendor)).order_by(
        VendorPayment.payment_date.desc(), VendorPayment.id.desc()).all()
    vendors = Vendor.query.order_by(Vendor.name).all()
    return render_template("admin/payments.html", rows=rows, vendors=vendors)


@bp.route("/vendors/new", methods=["GET", "POST"])
@super_admin_required
def vendor_new():
    if request.method == "POST":
        f = request.form
        name, pin = f.get("name", "").strip(), f.get("tax_pin", "").strip().upper() or None
        admin_email = f.get("admin_email", "").strip()
        err = None
        if not name or len(name) > 200:
            err = "Enter a vendor name of up to 200 characters."
        elif pin and len(pin) > 20:
            err = "Tax ID must be up to 20 characters."
        elif pin and Vendor.query.filter_by(tax_pin=pin).first():
            err = "A vendor with this tax ID already exists."
        elif admin_email:
            try:
                admin_email = validate_email(admin_email, check_deliverability=False).normalized
            except EmailNotValidError:
                err = "Enter a valid email for the vendor administrator."
            else:
                if User.query.filter_by(email=admin_email.lower()).first():
                    err = "That email already has an account."
        try:
            details = vendor_details_from_form(f)
        except ValueError as exc:
            err = str(exc)
        if err:
            flash(err, "error")
            return render_template("admin/vendor_form.html", c=None, form=f, field_groups=VENDOR_FIELD_GROUPS)
        c = Vendor(name=name, tax_pin=pin, address=f.get("address", "").strip() or None,
                    phone=f.get("phone", "").strip() or None, vendor_details=details)
        db.session.add(c)
        db.session.commit()
        if admin_email:
            _, link, emailed = invite_user(admin_email, "vendor_admin", c, f.get("first_name", ""), f.get("last_name", ""))
            flash(f"{name} created. " + ("Invitation emailed." if emailed else f"Send the administrator this link (valid 72 hours): {link}"),
                  "success" if emailed else "info")
        else:
            flash(f"{name} created.", "success")
        return redirect(url_for("admin.vendor_edit", vendor_id=c.id))
    return render_template("admin/vendor_form.html", c=None, form={}, field_groups=VENDOR_FIELD_GROUPS)


@bp.route("/vendors/<int:vendor_id>", methods=["GET", "POST"])
@super_admin_required
def vendor_edit(vendor_id):
    c = db.get_or_404(Vendor, vendor_id)
    if request.method == "POST":
        name, pin = request.form.get("name", "").strip(), request.form.get("tax_pin", "").strip().upper() or None
        clash = Vendor.query.filter(Vendor.tax_pin == pin, Vendor.id != c.id).first() if pin else None
        try:
            details = vendor_details_from_form(request.form)
        except ValueError as exc:
            flash(str(exc), "error")
            return render_template("admin/vendor_form.html", c=c, form=request.form,
                                   field_groups=VENDOR_FIELD_GROUPS,
                                   users=User.query.filter_by(vendor_id=c.id).all())
        if not name or len(name) > 200 or (pin and len(pin) > 20) or clash:
            flash("Enter a vendor name and a unique tax ID if provided.", "error")
            return render_template("admin/vendor_form.html", c=c, form=request.form,
                                   field_groups=VENDOR_FIELD_GROUPS,
                                   users=User.query.filter_by(vendor_id=c.id).all())
        else:
            c.name, c.tax_pin = name, pin
            c.address = request.form.get("address", "").strip() or None
            c.phone = request.form.get("phone", "").strip() or None
            c.vendor_details = details
            c.is_active = request.form.get("is_active") == "1"
            db.session.commit()
            flash("Vendor updated." + ("" if c.is_active else " Its users can no longer sign in."), "success")
        return redirect(url_for("admin.vendor_edit", vendor_id=c.id))
    users = User.query.filter_by(vendor_id=c.id).all()
    return render_template("admin/vendor_form.html", c=c, form={}, field_groups=VENDOR_FIELD_GROUPS, users=users)


@bp.route("/vendors/<int:vendor_id>/enter", methods=["POST"])
@super_admin_required
def vendor_enter(vendor_id):
    db.get_or_404(Vendor, vendor_id)
    session["acting_vendor_id"] = vendor_id
    return redirect(url_for("main.dashboard"))


@bp.route("/documents")
@super_admin_required
def documents():
    session.pop("acting_vendor_id", None)
    vendor_id = request.args.get("vendor_id", type=int)
    kind = request.args.get("type", "").strip()
    status = request.args.get("status", "").strip()
    extraction_status = request.args.get("extraction_status", "").strip()
    search = request.args.get("q", "").strip()

    query = (
        VendorDocument.query.options(
            joinedload(VendorDocument.vendor),
            joinedload(VendorDocument.lpo),
            joinedload(VendorDocument.extraction),
        )
        .outerjoin(LPO, VendorDocument.lpo_id == LPO.id)
        .outerjoin(VendorDocumentExtraction, VendorDocumentExtraction.document_id == VendorDocument.id)
    )
    if vendor_id:
        query = query.filter(VendorDocument.vendor_id == vendor_id)
    if kind in DOCUMENT_TYPES:
        query = query.filter(VendorDocument.document_type == kind)
    if status in DOCUMENT_STATUSES:
        query = query.filter(VendorDocument.status == status)
    if extraction_status in ("Extracted", "Needs review", "Failed", "Processing", "Not required"):
        query = query.filter(VendorDocument.extraction_status == extraction_status)
    if search:
        like = f"%{search}%"
        query = query.filter(or_(
            VendorDocument.original_filename.ilike(like),
            VendorDocument.reference.ilike(like),
            LPO.number.ilike(like),
            VendorDocumentExtraction.document_number.ilike(like),
        ))

    rows = query.order_by(VendorDocument.created_at.desc(), VendorDocument.id.desc()).all()
    lpo_matches = {}
    for row in rows:
        if row.lpo_id and row.lpo_id not in lpo_matches:
            lpo_matches[row.lpo_id] = lpo_match_summary(row.lpo)
    counts = {
        "total": VendorDocument.query.count(),
        "new": VendorDocument.query.filter_by(status="New").count(),
        "needs_review": VendorDocument.query.filter_by(extraction_status="Needs review").count(),
        "failed": VendorDocument.query.filter_by(extraction_status="Failed").count(),
    }
    return render_template(
        "admin/documents.html",
        rows=rows,
        lpo_matches=lpo_matches,
        counts=counts,
        vendors=Vendor.query.order_by(Vendor.name).all(),
        types=DOCUMENT_TYPES,
        statuses=DOCUMENT_STATUSES,
        extraction_statuses=("Needs review", "Failed", "Extracted", "Processing", "Not required"),
        selected_vendor_id=vendor_id,
        selected_type=kind,
        selected_status=status,
        selected_extraction_status=extraction_status,
        search=search,
    )


@bp.route("/documents/<int:document_id>", methods=["GET", "POST"])
@super_admin_required
def document_review(document_id):
    session.pop("acting_vendor_id", None)
    doc = (
        VendorDocument.query.options(
            joinedload(VendorDocument.vendor),
            joinedload(VendorDocument.lpo),
            joinedload(VendorDocument.extraction),
        )
        .filter_by(id=document_id)
        .first_or_404()
    )
    if request.method == "POST":
        action = request.form.get("action")
        if action == "extract":
            if doc.document_type not in ("Invoice", "Delivery note", "Estimate"):
                abort(400)
            if doc.extraction:
                db.session.delete(doc.extraction)
                doc.extraction = None
            doc.extraction_status = "Processing"
            doc.extraction_error = None
            doc.log_event("extraction_requested", "Administrator requested a new extraction run.", current_user.id)
            result = process_document(doc, doc.vendor, current_user.id)
            db.session.commit()
            state = "needs review" if result and result.warnings else "extracted" if result else "failed"
            flash(f"Extraction {state}.", "success" if result else "warning")
            return redirect(url_for("admin.document_review", document_id=doc.id))
        if action == "save_extraction":
            if doc.document_type not in ("Invoice", "Delivery note", "Estimate"):
                abort(400)
            try:
                apply_manual_extraction(doc, request.form, current_user.id)
                db.session.commit()
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "error")
            else:
                flash("Extracted details saved.", "success")
            return redirect(url_for("admin.document_review", document_id=doc.id))
        if action == "tag":
            lpo = LPO.query.filter_by(id=request.form.get("lpo_id", type=int), vendor_id=doc.vendor_id).first()
            if not lpo:
                flash("Choose an LPO belonging to this vendor.", "error")
            else:
                old_lpo = doc.lpo.number if doc.lpo else "Unassigned"
                doc.lpo_id = lpo.id
                doc.log_event("lpo_linked", f"LPO link changed from {old_lpo} to {lpo.number}.", current_user.id)
                db.session.commit()
                flash("LPO updated.", "success")
            return redirect(url_for("admin.document_review", document_id=doc.id))
        try:
            emails = update_document_status(
                doc, doc.vendor, request.form.get("status"), current_user.id,
                reason=request.form.get("reason"),
                notify_vendor=True,
            )
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        else:
            send_notifications_async(emails, "document_status")
            flash("Document status updated and vendor notified." if emails else "Document status updated.", "success")
        return redirect(url_for("admin.document_review", document_id=doc.id))

    lpos = LPO.query.filter_by(vendor_id=doc.vendor_id).order_by(LPO.number.desc()).all()
    match = lpo_match_summary(doc.lpo) if doc.lpo else None
    payment_summary = invoice_payment_summary(doc) if doc.document_type == "Invoice" else None
    return render_template("admin/document_detail.html", doc=doc, statuses=DOCUMENT_STATUSES, lpos=lpos,
                           match=match, payment_summary=payment_summary)
