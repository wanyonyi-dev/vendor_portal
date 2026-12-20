"""Run the restored PDF extractor and save its structured results for a vendor document."""
import logging
import uuid
from datetime import date
from decimal import Decimal, InvalidOperation

from flask import url_for
from sqlalchemy import or_

from ..extensions import db
from ..models import DOCUMENT_STATUSES, VendorDocument, VendorDocumentExtraction, VendorDocumentItem
from . import extraction, storage
from .branding import portal_theme
from .notifications import queue_vendor_notifications

log = logging.getLogger(__name__)


def find_duplicate_invoice(vendor_id, invoice_number, exclude_document_id=None):
    """Return an existing active Invoice document with the same reference or extracted number."""
    target = (invoice_number or "").strip()
    if not target:
        return None
    query = (
        VendorDocument.query.outerjoin(
            VendorDocumentExtraction, VendorDocumentExtraction.document_id == VendorDocument.id
        )
        .filter(
            VendorDocument.vendor_id == vendor_id,
            VendorDocument.document_type == "Invoice",
            VendorDocument.status != "Rejected",
            or_(
                VendorDocument.reference == target,
                VendorDocumentExtraction.document_number == target,
            ),
        )
    )
    if exclude_document_id is not None:
        query = query.filter(VendorDocument.id != exclude_document_id)
    return query.order_by(VendorDocument.id.desc()).first()


def _duplicate_invoice_warning(document, invoice_number):
    if document.document_type != "Invoice":
        return None
    dup = find_duplicate_invoice(document.vendor_id, invoice_number, exclude_document_id=document.id)
    if not dup:
        return None
    return f"Duplicate invoice number '{invoice_number}' already exists on {dup.original_filename} (#{dup.id})."


def process_document(document, vendor, actor_id=None):
    """Extract one uploaded PDF. A parse error is recorded without losing the original upload."""
    try:
        path = storage.abs_path(vendor.id, document.stored_file)
        parsed = extraction.extract(path, vendor, expected_type=document.document_type)
    except Exception as exc:
        log.exception("Extraction failed for vendor document %s", document.id)
        document.extraction_status = "Failed"
        document.extraction_error = str(exc)[:4000] or "The PDF could not be extracted."
        document.log_event("extraction_failed", "Extraction failed: " + (str(exc)[:850] or "PDF could not be read."),
                           actor_id, "error")
        return None

    dup_warning = _duplicate_invoice_warning(document, parsed.document_number or document.reference)
    if dup_warning and dup_warning not in parsed.warnings:
        parsed.warnings.append(dup_warning)

    result = VendorDocumentExtraction(
        document=document,
        document_type=parsed.document_type,
        document_number=(parsed.document_number or "")[:100] or None,
        reference_number=(parsed.reference_number or "")[:100] or None,
        document_date=date.fromisoformat(parsed.document_date) if parsed.document_date else None,
        counterparty_pin=parsed.customer_pin,
        total_amount=parsed.total,
        dates_found=parsed.dates,
        warnings=parsed.warnings,
        template_used=parsed.template_used,
        metadata_json={
            **({"upload_reference": document.reference} if document.reference else {}),
            "extraction_diagnostics": {
                "engine": parsed.engine_used,
                "layout_fingerprint": parsed.layout_fingerprint,
                "quality_score": parsed.quality_score,
                "page_count": parsed.page_count,
                "text_characters": parsed.text_characters,
            },
        },
    )
    for index, line in enumerate(parsed.lines, 1):
        result.items.append(VendorDocumentItem(
            line_no=index, description=line.name[:500], quantity=line.quantity,
            unit_price=line.unit_price,
            line_total=(line.amount if line.amount is not None else
                        line.quantity * line.unit_price if line.unit_price is not None else None),
            item_code=line.item_code,
            unit=line.unit,
            discount_amount=line.discount_amount,
            tax_amount=line.tax_amount,
            tax_rate=line.tax_rate,
            class_hint=line.class_hint,
        ))
    db.session.add(result)
    document.extraction_status = "Needs review" if parsed.warnings or parsed.quality_score < 85 else "Extracted"
    document.extraction_error = None
    summary = f"Extraction completed: {len(parsed.lines)} line item(s) found"
    if parsed.template_used:
        summary += f" using {parsed.template_used}"
    if parsed.warnings:
        summary += f"; {len(parsed.warnings)} warning(s) need review"
    document.log_event("extracted", summary + ".", actor_id,
                       "warning" if parsed.warnings else "info")
    return parsed


def _parse_decimal(raw, label):
    text = (raw or "").strip().replace(",", "")
    if not text:
        return None
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"{label} must be a valid number.") from None
    if not value.is_finite():
        raise ValueError(f"{label} must be a valid number.")
    return value


def apply_manual_extraction(document, form, actor_id=None):
    """Save manually corrected extracted header fields and line items for a document."""
    doc_number = (form.get("document_number") or "").strip()[:100] or None
    ref_number = (form.get("reference_number") or "").strip()[:100] or None
    raw_date = (form.get("document_date") or "").strip()
    doc_date = None
    if raw_date:
        try:
            doc_date = date.fromisoformat(raw_date)
        except ValueError:
            raise ValueError("Document date must use YYYY-MM-DD format.") from None
    pin = (form.get("counterparty_pin") or "").strip().upper()[:30] or None
    total_amount = _parse_decimal(form.get("total_amount"), "Total on document")

    descriptions = form.getlist("item_description")
    item_codes = form.getlist("item_code")
    quantities = form.getlist("item_quantity")
    units = form.getlist("item_unit")
    unit_prices = form.getlist("item_unit_price")
    discounts = form.getlist("item_discount")
    taxes = form.getlist("item_tax")
    line_totals = form.getlist("item_line_total")
    class_hints = form.getlist("item_class_hint")

    def at(values, idx):
        return values[idx].strip() if idx < len(values) and values[idx] else ""

    row_count = max(
        (len(col) for col in (descriptions, item_codes, quantities, units,
                              unit_prices, discounts, taxes, line_totals, class_hints)),
        default=0,
    )
    parsed_items = []
    for idx in range(row_count):
        fields = [
            at(item_codes, idx), at(descriptions, idx), at(quantities, idx), at(units, idx),
            at(unit_prices, idx), at(discounts, idx), at(taxes, idx), at(line_totals, idx),
            at(class_hints, idx),
        ]
        if not any(fields):
            continue
        desc = fields[1]
        if not desc:
            raise ValueError(f"Line {idx + 1} needs a description.")
        qty = _parse_decimal(fields[2], f"Line {idx + 1} quantity")
        if qty is None:
            qty = Decimal("1")
        price = _parse_decimal(fields[4], f"Line {idx + 1} unit price")
        discount = _parse_decimal(fields[5], f"Line {idx + 1} discount")
        tax = _parse_decimal(fields[6], f"Line {idx + 1} tax")
        line_total = _parse_decimal(fields[7], f"Line {idx + 1} line total")
        if line_total is None and price is not None:
            line_total = (qty * price + (tax or Decimal("0")) - (discount or Decimal("0"))).quantize(Decimal("0.01"))
        parsed_items.append(VendorDocumentItem(
            line_no=len(parsed_items) + 1,
            item_code=fields[0][:100] or None,
            description=desc[:500],
            quantity=qty,
            unit=fields[3][:40] or None,
            unit_price=price,
            discount_amount=discount,
            tax_amount=tax,
            line_total=line_total,
            class_hint=fields[8][:20] or None,
        ))

    record = document.extraction
    if not record:
        doc_kind = document.document_type.lower().replace(" ", "_")
        record = VendorDocumentExtraction(
            document=document,
            document_type=doc_kind,
            template_used="Manual entry",
            metadata_json={},
        )
        db.session.add(record)

    record.document_number = doc_number
    record.reference_number = ref_number
    record.document_date = doc_date
    record.counterparty_pin = pin
    record.total_amount = total_amount
    meta = dict(record.metadata_json or {})
    meta["manually_edited"] = True
    record.metadata_json = meta
    record.items.clear()
    for item in parsed_items:
        record.items.append(item)

    warnings = []
    if not doc_number:
        warnings.append("Document reference number is empty — enter it before syncing.")
    dup_warning = _duplicate_invoice_warning(document, doc_number or document.reference)
    if dup_warning:
        warnings.append(dup_warning)
    if total_amount is not None and parsed_items and all(item.line_total is not None for item in parsed_items):
        line_sum = sum((item.line_total for item in parsed_items), Decimal("0"))
        if abs(line_sum - total_amount) > Decimal("0.05"):
            warnings.append(
                f"Total on the document ({total_amount:,.2f}) differs from the sum of the line items ({line_sum:,.2f})."
            )
    record.warnings = warnings
    document.extraction_status = "Needs review" if warnings else "Extracted"
    document.extraction_error = None
    document.log_event(
        "extraction_edited",
        f"Extracted details updated manually ({len(parsed_items)} line item(s)).",
        actor_id,
        "warning" if warnings else "info",
    )
    return record


def update_document_status(document, vendor, new_status, actor_id, reason=None, notify_vendor=False):
    """Update document status, require a reason on rejection, log history, and optionally notify vendor."""
    if new_status not in DOCUMENT_STATUSES:
        raise ValueError("Choose a valid status.")
    reason_text = (reason or "").strip()[:500]
    if new_status == "Rejected" and not reason_text:
        raise ValueError("Enter a reason when rejecting a document.")

    previous_status = document.status
    document.status = new_status
    if new_status != previous_status or reason_text:
        detail = f"Status changed from {previous_status} to {new_status}."
        if reason_text:
            detail += f" Reason: {reason_text}"
        document.log_event("status_changed", detail, actor_id,
                           "warning" if new_status == "Rejected" else "info")

    if not notify_vendor or new_status == previous_status and not reason_text:
        return []

    target_url = url_for("main.document", document_id=document.id)
    title = f"{document.document_type} {new_status.lower()}: {document.original_filename}"
    message = f"{document.document_type} '{document.original_filename}' was marked {new_status}."
    if reason_text:
        message += f" Reason: {reason_text}"
    event_key = f"doc-status:{document.id}:{uuid.uuid4().hex[:12]}"
    subject = f"{portal_theme()['portal_name']}: {document.document_type} {new_status.lower()}"
    return queue_vendor_notifications(
        vendor, event_key, "document_status", title, message, target_url, subject
    )
