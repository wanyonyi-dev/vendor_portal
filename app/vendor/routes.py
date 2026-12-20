from email_validator import EmailNotValidError, validate_email
from flask import Response, abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy import func

from ..accounts import invite_user, resend_invite, send_reset_email
from ..extensions import db
from ..services.sms import normalize_kenyan_phone
from ..models import AuthToken, User, Vendor, VendorDocument, utcnow
from ..security import require_vendor, vendor_admin_required
from ..services.branding import (_adjust_colour_for_contrast, _colour_contrast,
                                 _contrasting_colour, portal_logo_file, portal_theme)
from ..vendor_fields import VENDOR_FIELD_GROUPS, vendor_details_from_form
from . import bp


@bp.route("/portal-logo")
def portal_logo():
    path, mimetype = portal_logo_file()
    if not path:
        abort(404)
    return send_file(path, mimetype=mimetype, conditional=True)


@bp.route("/portal-theme.css")
def portal_theme_css():
    theme = portal_theme()
    colours = ("brand_primary", "brand_primary_dark", "brand_primary_light", "brand_bg",
               "brand_surface", "text", "text_muted", "border", "warning", "danger", "info",
               "button_color", "button_text_color", "side_menu_color")
    effective_primary_dark = _adjust_colour_for_contrast(
        theme["brand_primary_dark"], theme["brand_surface"])
    button_text = theme["button_text_color"]
    if _colour_contrast(theme["button_color"], button_text) < 4.5:
        button_text = _contrasting_colour(theme["button_color"], "#1F2A24", "#FFFFFF")
    rules = ";".join(
        f"--{key.replace('_', '-')}:" +
        (effective_primary_dark if key == "brand_primary_dark" else theme[key])
        for key in colours
    )
    rules += (f";--theme-primary-dark:{theme['brand_primary_dark']}"
              f";--brand-primary-dark-on:{_contrasting_colour(effective_primary_dark, '#101613', '#F7FAFC')}"
              f";--button-text-color:{button_text}")
    side_text = _contrasting_colour(theme["side_menu_color"], "#1F2A24", "#F7FAFC")
    side_muted = _contrasting_colour(theme["side_menu_color"], "#5E6B64", "#C5D0C8")
    side_border = "#DCE3DE" if side_text == "#1F2A24" else "#4B5964"
    rules += (f";--side-menu-text:{side_text};--side-menu-muted:{side_muted}"
              f";--side-menu-border:{side_border}")
    return Response(f":root{{{rules}}}", mimetype="text/css")


@bp.route("/settings", methods=["GET", "POST"])
@vendor_admin_required
def settings():
    vendor = require_vendor()
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        pin = request.form.get("tax_pin", "").strip().upper() or None
        clash = Vendor.query.filter(Vendor.tax_pin == pin, Vendor.id != vendor.id).first() if pin else None
        try:
            details = vendor_details_from_form(request.form)
            if not name or len(name) > 200 or (pin and len(pin) > 20) or clash:
                raise ValueError("Enter a vendor name and a unique tax ID if provided.")
        except ValueError as exc:
            flash(str(exc), "error")
        else:
            vendor.name, vendor.tax_pin, vendor.vendor_details = name, pin, details
            vendor.address = request.form.get("address", "").strip() or None
            vendor.phone = request.form.get("phone", "").strip() or None
            db.session.commit()
            flash("Vendor profile saved.", "success")
        return redirect(url_for("vendor.settings"))
    return render_template("vendor/settings.html", c=vendor, field_groups=VENDOR_FIELD_GROUPS)


@bp.route("/team")
@vendor_admin_required
def team():
    vendor = require_vendor()
    users = User.query.filter_by(vendor_id=vendor.id).order_by(User.created_at).all()
    user_ids = [u.id for u in users]
    pending_tokens = {}
    doc_counts = {}
    if user_ids:
        for tok in AuthToken.query.filter(
            AuthToken.user_id.in_(user_ids),
            AuthToken.purpose == "invite",
            AuthToken.used_at.is_(None),
        ).all():
            pending_tokens[tok.user_id] = tok
        doc_counts = dict(
            db.session.query(VendorDocument.uploaded_by, func.count())
            .filter(VendorDocument.vendor_id == vendor.id, VendorDocument.uploaded_by.in_(user_ids))
            .group_by(VendorDocument.uploaded_by)
            .all()
        )
    now = utcnow()
    invite_states = {}
    pending_count = 0
    for u in users:
        tok = pending_tokens.get(u.id)
        if not u.is_active:
            invite_states[u.id] = ("Deactivated", "grey")
        elif tok and u.last_login is None:
            pending_count += 1
            if tok.expires_at > now:
                invite_states[u.id] = ("Pending invite", "amber")
            else:
                invite_states[u.id] = ("Invite expired", "red")
        else:
            invite_states[u.id] = ("Active", "green")
    stats = {
        "total": len(users),
        "active": sum(1 for u in users if u.is_active and invite_states[u.id][0] == "Active"),
        "pending": pending_count,
        "sms_ready": sum(1 for u in users if u.is_active and u.phone),
    }
    return render_template(
        "vendor/team.html",
        users=users,
        invite_states=invite_states,
        doc_counts=doc_counts,
        stats=stats,
    )


@bp.route("/team/invite", methods=["POST"])
@vendor_admin_required
def invite():
    vendor = require_vendor()
    email = request.form.get("email", "").strip()
    role = request.form.get("role") if request.form.get("role") in ("vendor_admin", "vendor_user") else "vendor_user"
    try:
        email = validate_email(email, check_deliverability=False).normalized
    except EmailNotValidError:
        flash("Enter a valid email address.", "error")
        return redirect(url_for("vendor.team"))
    if User.query.filter_by(email=email.lower()).first():
        flash("That email already has an account.", "error")
        return redirect(url_for("vendor.team"))
    raw_phone = request.form.get("phone", "").strip()
    try:
        phone = "+" + normalize_kenyan_phone(raw_phone) if raw_phone else None
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("vendor.team"))
    invited, link, emailed = invite_user(email, role, vendor, request.form.get("first_name", ""), request.form.get("last_name", ""))
    invited.phone = phone
    db.session.commit()
    flash(f"Invitation emailed to {email}." if emailed else f"Send this link to {email} (valid 72 hours): {link}",
          "success" if emailed else "info")
    return redirect(url_for("vendor.team"))


@bp.route("/team/<int:user_id>", methods=["POST"])
@vendor_admin_required
def team_update(user_id):
    vendor = require_vendor()
    user = User.query.filter_by(id=user_id, vendor_id=vendor.id).first_or_404()
    if user.id == current_user.id:
        flash("You cannot change your own role or status.", "error")
        return redirect(url_for("vendor.team"))
    action = request.form.get("action")
    if action == "toggle":
        user.is_active_flag = not user.is_active_flag
        user.session_version += 1
        flash(f"{user.full_name} {'activated' if user.is_active_flag else 'deactivated'}.", "success")
    elif action == "role" and request.form.get("role") in ("vendor_admin", "vendor_user"):
        user.role = request.form["role"]
        flash(f"{user.full_name} is now {user.role.replace('_', ' ').title()}.", "success")
    elif action == "profile":
        first = request.form.get("first_name", "").strip()[:80]
        last = request.form.get("last_name", "").strip()[:80]
        user.first_name = first or None
        user.last_name = last or None
        flash("Staff member name updated.", "success")
    elif action == "phone":
        raw_phone = request.form.get("phone", "").strip()
        try:
            user.phone = "+" + normalize_kenyan_phone(raw_phone) if raw_phone else None
        except ValueError as exc:
            flash(str(exc), "error")
            return redirect(url_for("vendor.team"))
        flash("Staff member mobile number updated.", "success")
    elif action == "logout_all":
        user.session_version += 1
        flash(f"Signed out {user.full_name} on all devices.", "success")
    elif action == "resend_invite":
        link, emailed = resend_invite(user, vendor)
        flash(f"Invitation emailed to {user.email}." if emailed
              else f"Send this link to {user.email} (valid 72 hours): {link}",
              "success" if emailed else "info")
    elif action == "reset":
        link, emailed = send_reset_email(user)
        flash(f"Password reset email sent to {user.email}." if emailed
              else f"Password reset link for {user.email} (valid 24 hours): {link}",
              "success" if emailed else "info")
    db.session.commit()
    return redirect(url_for("vendor.team"))
