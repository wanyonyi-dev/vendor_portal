"""Authenticated Dynamics webhooks and signed-in notification APIs."""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
import hmac
import re

from flask import current_app, jsonify, request, url_for
from flask_login import current_user, login_required
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import csrf, db, limiter
from ..models import LPO, LPOItem, PortalNotification, Vendor, VendorDocument, VendorPayment, utcnow
from ..services.branding import portal_theme
from ..services.notifications import queue_vendor_notifications, send_notifications_async
from ..services.reconciliation import record_invoice_payment
from . import bp


def _field_key(value):
    return re.sub(r"[^a-z0-9]", "", str(value).lower())


def _unpack_event(raw):
    if not isinstance(raw, dict):
        raise ValueError("Each event must be a JSON object.")
    fields = dict(raw)
    for key, nested in raw.items():
        if _field_key(key) not in {"businessevent", "payload", "data"}:
            continue
        if isinstance(nested, dict):
            fields.update(nested)
    return {_field_key(key): value for key, value in fields.items()}


def _pick(fields, *names):
    for name in names:
        value = fields.get(_field_key(name))
        if value is not None and str(value).strip() != "":
            return value
    return None


def _text(fields, names, label, limit, required=False):
    if isinstance(names, str):
        names = (names,)
    value = _pick(fields, *names)
    value = str(value).strip() if value is not None else ""
    if required and not value:
        raise ValueError(f"The event is missing {label}.")
    if len(value) > limit:
        raise ValueError(f"{label} must be {limit} characters or fewer.")
    return value or None


def _decimal(value, label, required=False):
    if value is None or str(value).strip() == "":
        if required:
            raise ValueError(f"The event is missing {label}.")
        return None
    try:
        amount = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        raise ValueError(f"{label} must be a valid number.") from None
    if not amount.is_finite():
        raise ValueError(f"{label} must be a valid number.")
    return amount


def _day(fields, names, label):
    value = _pick(fields, *names)
    if value is None or str(value).strip() == "":
        return None
    raw = str(value).strip()
    legacy_date = re.fullmatch(r"/Date\((-?\d+)(?:[+-]\d{4})?\)/", raw)
    try:
        if legacy_date:
            return datetime.fromtimestamp(int(legacy_date.group(1)) / 1000, tz=timezone.utc).date()
        return date.fromisoformat(raw[:10])
    except (ValueError, OverflowError, OSError):
        raise ValueError(f"{label} must use YYYY-MM-DD format.") from None


def _vendor_for_event(fields):
    pin = _text(fields, ("vendor_tax_pin", "vendor_pin", "tax_pin", "supplier_tax_pin", "supplier_pin"),
                 "vendor tax PIN", 20, required=True).upper()
    vendor = Vendor.query.filter_by(tax_pin=pin, is_active=True).first()
    if not vendor:
        raise ValueError(f"No active vendor is configured with tax PIN {pin}.")
    return vendor


def _verify_dynamics_request():
    expected = current_app.config.get("DYNAMICS_WEBHOOK_TOKEN", "")
    if not expected:
        return jsonify(error="Dynamics webhooks are not configured on this server."), 503
    authorization = request.headers.get("Authorization", "")
    scheme, _, supplied = authorization.partition(" ")
    if scheme.lower() != "bearer" or not supplied or not hmac.compare_digest(supplied, expected):
        return jsonify(error="A valid bearer token is required."), 401
    return None


def _request_events():
    payload = request.get_json(silent=True)
    if isinstance(payload, dict) and isinstance(payload.get("events"), list):
        events = payload["events"]
    elif isinstance(payload, dict):
        events = [payload]
    else:
        raise ValueError("Send a JSON event object or an events array.")
    if not events or len(events) > 50:
        raise ValueError("Send between one and 50 events per request.")
    return events


def _notification_key(fields, kind, vendor_id, fallback):
    event_id = _text(fields, ("control_number", "event_id", "request_id"), "event ID", 130)
    identity = event_id or fallback
    key = f"{kind}:{vendor_id}:{identity}"
    if len(key) > 180:
        raise ValueError("The event ID is too long.")
    return key


def _upsert_lpo(fields, queued_keys, emails):
    vendor = _vendor_for_event(fields)
    number = _text(fields, ("number", "purchase_order_number", "purchaseordernumber", "purchid"),
                    "purchase order number", 100, required=True)
    lpo = LPO.query.filter_by(vendor_id=vendor.id, number=number).first()
    if not lpo:
        lpo = LPO(vendor_id=vendor.id, number=number)
        db.session.add(lpo)
        db.session.flush()

    lpo.external_id = _text(fields, ("external_id", "record_id", "recid"), "external ID", 150)
    lpo.order_date = _day(fields, ("order_date", "purchasetabledate"), "Order date")
    lpo.delivery_date = _day(fields, ("delivery_date", "requested_delivery_date"), "Delivery date")
    lpo.description = _text(fields, "description", "Description", 255)
    lpo.buyer_name = _text(fields, "buyer_name", "Buyer name", 200)
    lpo.buyer_contact_name = _text(fields, "buyer_contact_name", "Buyer contact name", 150)
    lpo.buyer_contact_email = _text(fields, "buyer_contact_email", "Buyer contact email", 190)
    lpo.buyer_contact_phone = _text(fields, "buyer_contact_phone", "Buyer contact phone", 40)
    lpo.bill_to = _text(fields, "bill_to", "Bill to", 4000)
    lpo.ship_to = _text(fields, "ship_to", "Ship to", 4000)
    lpo.department = _text(fields, "department", "Department", 120)
    lpo.project_code = _text(fields, "project_code", "Project code", 120)
    lpo.currency = (_text(fields, "currency", "Currency", 3) or "KES").upper()
    if not re.fullmatch(r"[A-Z]{3}", lpo.currency):
        raise ValueError("Currency must be a three-letter code.")
    lpo.subtotal = _decimal(_pick(fields, "subtotal"), "Subtotal")
    lpo.tax_amount = _decimal(_pick(fields, "tax_amount"), "Tax amount")
    lpo.total_amount = _decimal(_pick(fields, "total_amount"), "Total amount")
    lpo.payment_terms = _text(fields, "payment_terms", "Payment terms", 255)
    lpo.status = _text(fields, "status", "Status", 30) or "Confirmed"
    lpo.notes = _text(fields, "notes", "Notes", 4000)
    lpo.source = "Dynamics"

    items = _pick(fields, "items", "lines", "purchase_order_lines")
    if items is not None:
        if not isinstance(items, list) or len(items) > 500:
            raise ValueError("Purchase order items must be an array of at most 500 rows.")
        lpo.items.clear()
        for index, raw_item in enumerate(items, 1):
            item = _unpack_event(raw_item)
            description = _text(item, ("description", "item_description"), "Item description", 500, required=True)
            raw_line = _pick(item, "line_number", "line_no")
            try:
                line_number = int(raw_line) if raw_line is not None else index
            except (TypeError, ValueError):
                raise ValueError("Item line numbers must be whole numbers.") from None
            lpo.items.append(LPOItem(
                line_number=line_number,
                item_code=_text(item, "item_code", "Item code", 100),
                description=description,
                quantity=_decimal(_pick(item, "quantity"), "Item quantity") or Decimal("1"),
                unit=_text(item, "unit", "Item unit", 40),
                unit_price=_decimal(_pick(item, "unit_price"), "Unit price"),
                discount_amount=_decimal(_pick(item, "discount_amount"), "Discount amount"),
                tax_rate=_decimal(_pick(item, "tax_rate"), "Tax rate"),
                tax_amount=_decimal(_pick(item, "item_tax_amount", "tax_amount"), "Item tax amount"),
                line_total=_decimal(_pick(item, "line_total"), "Line total"),
                requested_delivery_date=_day(item, ("requested_delivery_date",), "Item delivery date"),
                received_quantity=_decimal(_pick(item, "received_quantity"), "Received quantity"),
            ))

    event_key = _notification_key(fields, "lpo", vendor.id,
                                  _text(fields, ("external_id", "record_id", "recid"), "External ID", 130) or number)
    message = f"Purchase order {number} is available in the {vendor.name} portal."
    target_url = url_for("main.lpo_detail", lpo_id=lpo.id)
    queue_vendor_notifications(
        vendor, event_key, "lpo", f"New LPO {number}", message, target_url,
        f"{portal_theme()['portal_name']}: new purchase order {number}", queued_keys, emails)


def _upsert_payment(fields, queued_keys, emails):
    vendor = _vendor_for_event(fields)
    number = _text(fields, ("payment_number", "payment_reference", "voucher", "document_number"),
                    "payment number", 100, required=True)
    invoice_reference = _text(fields, ("invoice_reference", "invoice_number", "invoice_id", "invoice"),
                              "invoice reference", 255, required=True)
    invoice = VendorDocument.find_invoice(vendor.id, invoice_reference)
    if not invoice:
        raise ValueError(f"Invoice '{invoice_reference}' has not been uploaded by {vendor.name}.")

    amount = _decimal(_pick(fields, "amount", "payment_amount"), "Payment amount", required=True)
    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero.")
    payment = VendorPayment.query.filter_by(vendor_id=vendor.id, payment_number=number).first()
    if not payment:
        payment = VendorPayment(vendor_id=vendor.id, payment_number=number)
        db.session.add(payment)
    payment.invoice_document_id = invoice.id
    payment.external_id = _text(fields, ("external_id", "record_id", "recid"), "External ID", 150)
    payment.payment_date = _day(fields, ("payment_date", "transaction_date"), "Payment date")
    payment.posting_date = _day(fields, ("posting_date", "posted_date"), "Posting date")
    payment.amount = amount
    payment.currency = (_text(fields, "currency", "Currency", 3) or "KES").upper()
    if not re.fullmatch(r"[A-Z]{3}", payment.currency):
        raise ValueError("Currency must be a three-letter code.")
    payment.payment_method = _text(fields, "payment_method", "Payment method", 60)
    payment.status = _text(fields, "status", "Status", 30) or "Posted"
    payment.bank_reference = _text(fields, "bank_reference", "Bank reference", 150)
    payment.transaction_id = _text(fields, "transaction_id", "Transaction ID", 150)
    payment.payer_name = _text(fields, "payer_name", "Payer name", 200)
    payment.payee_name = _text(fields, "payee_name", "Payee name", 200)
    payment.invoice_reference = invoice_reference
    payment.remittance_reference = _text(fields, "remittance_reference", "Remittance reference", 150)
    payment.withholding_amount = _decimal(_pick(fields, "withholding_amount"), "Withholding amount")
    payment.bank_charges = _decimal(_pick(fields, "bank_charges"), "Bank charges")
    payment.net_amount = _decimal(_pick(fields, "net_amount"), "Net amount")
    payment.description = _text(fields, "description", "Description", 255)
    payment.notes = _text(fields, "notes", "Notes", 4000)
    payment.source = "Dynamics"
    db.session.flush()
    record_invoice_payment(invoice, payment)

    event_key = _notification_key(fields, "payment", vendor.id,
                                  _text(fields, ("external_id", "record_id", "recid"), "External ID", 130) or number)
    message = (f"Payment {number} for {payment.currency} {amount:,.2f} was posted "
               f"for invoice {invoice_reference}.")
    target_url = url_for("main.payments")
    queue_vendor_notifications(
        vendor, event_key, "payment", f"Payment posted: {number}", message, target_url,
        f"{portal_theme()['portal_name']}: payment posted", queued_keys, emails)


def _ingest_dynamics_events(kind):
    auth_error = _verify_dynamics_request()
    if auth_error:
        return auth_error
    try:
        events = _request_events()
        queued_keys, emails = set(), []
        for raw in events:
            fields = _unpack_event(raw)
            if kind == "lpo":
                _upsert_lpo(fields, queued_keys, emails)
            else:
                _upsert_payment(fields, queued_keys, emails)
        db.session.commit()
    except (ValueError, TypeError) as exc:
        db.session.rollback()
        return jsonify(error=str(exc)), 422
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception("Could not store Dynamics %s event", kind)
        return jsonify(error="The event could not be stored."), 500

    send_notifications_async(emails, f"Dynamics {kind}")
    return jsonify(accepted=len(events), notifications=len(emails)), 202


@bp.route("/integrations/dynamics/lpos", methods=["POST"])
@csrf.exempt
@limiter.limit("120 per minute")
def dynamics_lpos():
    return _ingest_dynamics_events("lpo")


@bp.route("/integrations/dynamics/payments", methods=["POST"])
@csrf.exempt
@limiter.limit("120 per minute")
def dynamics_payments():
    return _ingest_dynamics_events("payment")


@bp.route("/notifications", methods=["GET"])
@login_required
def notifications():
    rows = PortalNotification.query.filter_by(user_id=current_user.id).order_by(
        PortalNotification.created_at.desc(), PortalNotification.id.desc()).limit(15).all()
    unread = PortalNotification.query.filter_by(user_id=current_user.id, read_at=None).count()
    return jsonify(
        unread_count=unread,
        items=[{
            "id": item.id,
            "kind": item.kind,
            "title": item.title,
            "message": item.message,
            "url": item.target_url,
            "created_at": item.created_at.isoformat() + "Z",
            "unread": item.read_at is None,
        } for item in rows],
    )


@bp.route("/notifications/<int:notification_id>/read", methods=["POST"])
@login_required
def notification_read(notification_id):
    notification = PortalNotification.query.filter_by(
        id=notification_id, user_id=current_user.id).first_or_404()
    if notification.read_at is None:
        notification.read_at = utcnow()
        db.session.commit()
    return jsonify(ok=True)


@bp.route("/notifications/read-all", methods=["POST"])
@login_required
def notifications_read_all():
    PortalNotification.query.filter_by(user_id=current_user.id, read_at=None).update(
        {PortalNotification.read_at: utcnow()}, synchronize_session=False)
    db.session.commit()
    return jsonify(ok=True)
