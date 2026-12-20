"""Three-way matching (LPO vs. Delivery Notes vs. Invoices) and per-invoice payment summaries."""
import re
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import joinedload

from ..models import VendorDocument, VendorPayment, utcnow

_TOLERANCE = Decimal("0.05")


def _norm_key(value):
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def _lpo_item_total(item):
    if item.line_total is not None:
        return item.line_total
    if item.unit_price is not None:
        return (item.quantity or Decimal("0")) * item.unit_price - (item.discount_amount or Decimal("0")) + (item.tax_amount or Decimal("0"))
    return Decimal("0")


def _match_lpo_item(line, lpo_items, by_code, by_desc):
    code = _norm_key(line.item_code)
    if code and code in by_code:
        return by_code[code]
    desc = _norm_key(line.description)
    if desc and desc in by_desc:
        return by_desc[desc]
    if desc:
        for item in lpo_items:
            item_desc = _norm_key(item.description)
            if item_desc and (item_desc in desc or desc in item_desc):
                return item
    return None


def lpo_match_summary(lpo, documents=None):
    """Compute three-way match status, totals variance, and line comparisons for an LPO."""
    if not lpo:
        return {
            "status": "No LPO",
            "badge": "grey",
            "currency": "KES",
            "lpo_total": None,
            "invoiced_total": Decimal("0"),
            "remaining_amount": None,
            "invoice_count": 0,
            "delivery_note_count": 0,
            "unextracted_invoices": 0,
            "line_comparisons": [],
            "unmatched_lines": [],
            "issues": [],
        }

    if documents is None:
        documents = VendorDocument.query.filter_by(vendor_id=lpo.vendor_id, lpo_id=lpo.id).all()

    active_docs = [doc for doc in documents if doc.status != "Rejected"]
    invoices = [doc for doc in active_docs if doc.document_type == "Invoice"]
    delivery_notes = [doc for doc in active_docs if doc.document_type == "Delivery note"]

    lpo_total = lpo.total_amount
    if lpo_total is None and lpo.items:
        lpo_total = sum((_lpo_item_total(item) for item in lpo.items), Decimal("0"))

    invoiced_total = Decimal("0")
    unextracted_invoices = 0
    for inv in invoices:
        if inv.extraction and inv.extraction.total_amount is not None:
            invoiced_total += inv.extraction.total_amount
        else:
            unextracted_invoices += 1

    lpo_items = list(lpo.items or [])
    by_code = {_norm_key(item.item_code): item for item in lpo_items if _norm_key(item.item_code)}
    by_desc = {_norm_key(item.description): item for item in lpo_items if _norm_key(item.description)}

    inv_qty_by_id = {item.id: Decimal("0") for item in lpo_items}
    dn_qty_by_id = {item.id: Decimal("0") for item in lpo_items}
    inv_prices_by_id = {item.id: [] for item in lpo_items}
    unmatched_lines = []

    for doc in invoices + delivery_notes:
        if not doc.extraction:
            continue
        is_invoice = doc.document_type == "Invoice"
        for line in doc.extraction.items:
            matched = _match_lpo_item(line, lpo_items, by_code, by_desc)
            if not matched:
                unmatched_lines.append({
                    "document_id": doc.id,
                    "document_type": doc.document_type,
                    "filename": doc.original_filename,
                    "item_code": line.item_code,
                    "description": line.description,
                    "quantity": line.quantity,
                    "unit_price": line.unit_price,
                    "line_total": line.line_total,
                })
                continue
            qty = line.quantity or Decimal("0")
            if is_invoice:
                inv_qty_by_id[matched.id] += qty
                if line.unit_price is not None:
                    inv_prices_by_id[matched.id].append(line.unit_price)
            else:
                dn_qty_by_id[matched.id] += qty

    line_comparisons = []
    has_over_qty = False
    has_price_mismatch = False
    for item in lpo_items:
        ordered_qty = item.quantity or Decimal("0")
        delivered_qty = dn_qty_by_id[item.id]
        if delivered_qty == 0 and item.received_quantity is not None:
            delivered_qty = item.received_quantity
        invoiced_qty = inv_qty_by_id[item.id]
        prices = inv_prices_by_id[item.id]
        invoiced_price = prices[-1] if prices else None
        price_diff = (invoiced_price - item.unit_price) if (invoiced_price is not None and item.unit_price is not None) else None

        if invoiced_qty > ordered_qty + _TOLERANCE:
            line_status, line_badge = "Over-billed", "red"
            has_over_qty = True
        elif delivered_qty > ordered_qty + _TOLERANCE:
            line_status, line_badge = "Over-delivered", "amber"
        elif price_diff is not None and abs(price_diff) > _TOLERANCE:
            line_status, line_badge = "Price mismatch", "amber"
            has_price_mismatch = True
        elif invoiced_qty > 0 and abs(invoiced_qty - ordered_qty) <= _TOLERANCE:
            line_status, line_badge = "Matched", "green"
        elif invoiced_qty > 0 or delivered_qty > 0:
            line_status, line_badge = "Partial", "blue"
        else:
            line_status, line_badge = "Pending", "grey"

        line_comparisons.append({
            "line_number": item.line_number,
            "item_code": item.item_code,
            "description": item.description,
            "ordered_qty": ordered_qty,
            "delivered_qty": delivered_qty,
            "invoiced_qty": invoiced_qty,
            "lpo_unit_price": item.unit_price,
            "invoiced_unit_price": invoiced_price,
            "price_diff": price_diff,
            "status": line_status,
            "badge": line_badge,
        })

    issues = []
    remaining_amount = (lpo_total - invoiced_total) if lpo_total is not None else None
    if unextracted_invoices:
        issues.append(f"{unextracted_invoices} invoice(s) have no extracted total yet.")
    if not delivery_notes:
        issues.append("No active delivery note is linked to this LPO.")
    if has_over_qty:
        issues.append("One or more lines are invoiced above the LPO quantity.")
    if has_price_mismatch:
        issues.append("One or more invoiced unit prices differ from the LPO.")
    if unmatched_lines:
        issues.append(f"{len(unmatched_lines)} extracted line item(s) could not be matched to LPO lines.")
    if remaining_amount is not None and remaining_amount < -_TOLERANCE:
        issues.append(f"Invoiced total exceeds LPO total by {lpo.currency} {abs(remaining_amount):,.2f}.")

    if not invoices:
        status, badge = "Incomplete", "grey"
    elif (remaining_amount is not None and remaining_amount < -_TOLERANCE) or has_over_qty:
        status, badge = "Over-billed", "red"
    elif has_price_mismatch:
        status, badge = "Price mismatch", "amber"
    elif unextracted_invoices or not delivery_notes:
        status, badge = "Incomplete", "amber"
    elif remaining_amount is not None and remaining_amount > _TOLERANCE:
        status, badge = "Under-billed", "amber"
    else:
        status, badge = "Matched", "green"

    return {
        "status": status,
        "badge": badge,
        "currency": lpo.currency,
        "lpo_total": lpo_total,
        "invoiced_total": invoiced_total,
        "remaining_amount": remaining_amount,
        "invoice_count": len(invoices),
        "delivery_note_count": len(delivery_notes),
        "unextracted_invoices": unextracted_invoices,
        "line_comparisons": line_comparisons,
        "unmatched_lines": unmatched_lines,
        "issues": issues,
    }


def invoice_payment_summary(document):
    """Compute posted payment totals, balance, and status for a single invoice document."""
    payments = VendorPayment.query.filter_by(invoice_document_id=document.id).order_by(
        VendorPayment.payment_date.desc(), VendorPayment.id.desc()
    ).all()
    invoice_total = document.extraction.total_amount if document.extraction else None
    paid_total = sum((p.amount or Decimal("0") for p in payments), Decimal("0"))
    withholding_total = sum((p.withholding_amount or Decimal("0") for p in payments), Decimal("0"))
    charges_total = sum((p.bank_charges or Decimal("0") for p in payments), Decimal("0"))
    currency = (payments[0].currency if payments else
                (document.lpo.currency if document.lpo and document.lpo.currency else "KES")).upper()

    remaining_balance = (invoice_total - paid_total) if invoice_total is not None else None
    if not payments:
        status, badge = "Unpaid", "grey"
    elif invoice_total is None:
        status, badge = "Recorded", "blue"
    elif remaining_balance < -_TOLERANCE:
        status, badge = "Overpaid", "red"
    elif remaining_balance <= _TOLERANCE:
        status, badge = "Paid", "green"
    else:
        status, badge = "Partially Paid", "amber"

    return {
        "status": status,
        "badge": badge,
        "currency": currency,
        "invoice_total": invoice_total,
        "paid_total": paid_total,
        "withholding_total": withholding_total,
        "charges_total": charges_total,
        "remaining_balance": remaining_balance,
        "payments": payments,
    }


def record_invoice_payment(invoice, payment, actor_id=None):
    """Log posted payment on the invoice and advance status to Invoiced when fully paid."""
    invoice.log_event(
        "payment_posted",
        f"Payment {payment.payment_number} posted ({payment.currency} {payment.amount:,.2f}).",
        actor_id,
    )
    summary = invoice_payment_summary(invoice)
    if (
        summary["status"] in ("Paid", "Overpaid")
        and invoice.status not in ("Invoiced", "Rejected")
    ):
        previous = invoice.status
        invoice.status = "Invoiced"
        invoice.log_event(
            "status_changed",
            f"Status changed from {previous} to Invoiced after full payment.",
            actor_id,
        )


AGING_BUCKETS = ("0-30", "31-60", "61-90", "90+")


def _aging_bucket(days):
    if days <= 30:
        return "0-30"
    if days <= 60:
        return "31-60"
    if days <= 90:
        return "61-90"
    return "90+"


def vendor_invoice_aging(vendor_id, as_of=None):
    """Compute open-invoice aging buckets (0-30, 31-60, 61-90, 90+ days) for a single vendor."""
    as_of_date = as_of or utcnow().date()
    invoices = (
        VendorDocument.query.options(
            joinedload(VendorDocument.lpo),
            joinedload(VendorDocument.extraction),
        )
        .filter(
            VendorDocument.vendor_id == vendor_id,
            VendorDocument.document_type == "Invoice",
            VendorDocument.status != "Rejected",
        )
        .all()
    )
    invoice_ids = [inv.id for inv in invoices]
    payments_by_doc = {}
    if invoice_ids:
        for p in VendorPayment.query.filter(VendorPayment.invoice_document_id.in_(invoice_ids)).all():
            payments_by_doc.setdefault(p.invoice_document_id, []).append(p)

    summary = {}
    rows = []
    unpriced_count = 0

    for inv in invoices:
        inv_total = inv.extraction.total_amount if inv.extraction else None
        if inv_total is None:
            unpriced_count += 1
            continue
        inv_payments = payments_by_doc.get(inv.id, [])
        paid_total = sum((p.amount or Decimal("0") for p in inv_payments), Decimal("0"))
        balance = inv_total - paid_total
        if balance <= _TOLERANCE:
            continue
        currency = (
            inv_payments[0].currency if inv_payments
            else (inv.lpo.currency if inv.lpo and inv.lpo.currency else "KES")
        ).upper()
        inv_date = (
            inv.extraction.document_date if inv.extraction and inv.extraction.document_date
            else inv.created_at.date()
        )
        age_days = max(0, (as_of_date - inv_date).days)
        bucket = _aging_bucket(age_days)

        if currency not in summary:
            summary[currency] = {
                "0-30": Decimal("0"),
                "31-60": Decimal("0"),
                "61-90": Decimal("0"),
                "90+": Decimal("0"),
                "total": Decimal("0"),
                "count": 0,
            }
        summary[currency][bucket] += balance
        summary[currency]["total"] += balance
        summary[currency]["count"] += 1

        rows.append({
            "document_id": inv.id,
            "filename": inv.original_filename,
            "reference": (inv.extraction.document_number if inv.extraction and inv.extraction.document_number else None)
                         or inv.reference or inv.original_filename,
            "lpo_id": inv.lpo_id,
            "lpo_number": inv.lpo.number if inv.lpo else None,
            "invoice_date": inv_date,
            "age_days": age_days,
            "bucket": bucket,
            "status": inv.status,
            "currency": currency,
            "invoice_total": inv_total,
            "paid_total": paid_total,
            "balance": balance,
        })

    rows.sort(key=lambda r: (-r["age_days"], r["reference"]))
    return {
        "as_of": as_of_date,
        "summary": dict(sorted(summary.items())),
        "rows": rows,
        "unpriced_count": unpriced_count,
    }
