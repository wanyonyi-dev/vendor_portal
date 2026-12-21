import os
from datetime import date
from io import BytesIO
from pathlib import Path

from flask import abort, current_app, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required
from sqlalchemy import func
from sqlalchemy.orm import joinedload

from ..errors import UserFacingError
from ..extensions import db
from ..models import DOCUMENT_STATUSES, DOCUMENT_TYPES, LPO, VendorDocument, VendorPayment
from ..security import current_vendor, require_vendor
from ..services import pdf_reports, preview, storage
from ..services.document_extraction import (apply_manual_extraction, find_duplicate_invoice,
                                          process_document, update_document_status)
from ..services.notifications import send_notifications_async
from ..services.upload_settings import get_upload_extensions
from ..services.reconciliation import invoice_payment_summary, lpo_match_summary, vendor_invoice_aging
from . import bp


@bp.route("/")
def index():
    return redirect(url_for("main.dashboard") if current_user.is_authenticated else url_for("auth.login"))


def _document(document_id, vendor_id):
    return VendorDocument.query.filter_by(id=document_id, vendor_id=vendor_id).first_or_404()


@bp.route("/dashboard")
@login_required
def dashboard():
    if current_user.is_super and not current_user.vendor:
        from ..security import current_vendor
        if not current_vendor():
            return redirect(url_for("admin.vendors"))
    vendor = require_vendor()
    counts = dict(db.session.query(VendorDocument.status, func.count())
                  .filter_by(vendor_id=vendor.id).group_by(VendorDocument.status))
    recent = VendorDocument.query.filter_by(vendor_id=vendor.id).order_by(VendorDocument.created_at.desc()).limit(8).all()
    return render_template("dashboard.html", vendor=vendor, counts=counts, statuses=DOCUMENT_STATUSES,
                           total=sum(counts.values()), recent=recent)


@bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    vendor = require_vendor()
    lpos = LPO.query.filter_by(vendor_id=vendor.id).order_by(LPO.number.desc()).all()
    if request.method == "POST":
        kind = request.form.get("document_type")
        lpo_id = request.form.get("lpo_id", type=int)
        lpo = LPO.query.filter_by(id=lpo_id, vendor_id=vendor.id).first() if lpo_id else None
        files = [f for f in request.files.getlist("files") if f.filename]
        reference = request.form.get("reference", "").strip()
        notes = request.form.get("notes", "").strip()
        if kind not in DOCUMENT_TYPES:
            flash("Choose a valid document type.", "error")
        elif (kind != "Estimate" and not lpo) or (lpo_id and not lpo):
            flash("Choose an LPO belonging to your vendor.", "error")
        elif not files or len(files) > current_app.config["MAX_FILES_PER_UPLOAD"]:
            flash("Choose a document type and at least one file within the upload limit.", "error")
        elif len(reference) > 100 or len(notes) > 4000:
            flash("Reference or notes exceed the allowed length.", "error")
        else:
            stored = []
            extraction_results = []
            try:
                for file in files:
                    structured = kind in ("Invoice", "Delivery note", "Estimate")
                    path, original = (storage.save_pdf_upload(vendor.id, file) if structured
                                      else storage.save_document_upload(vendor.id, file))
                    stored.append(path)
                    document = VendorDocument(
                        vendor_id=vendor.id, lpo_id=lpo.id if lpo else None, uploaded_by=current_user.id,
                        document_type=kind, reference=reference or None, notes=notes or None,
                        original_filename=original, stored_file=path,
                        extraction_status="Processing" if structured else "Not required",
                    )
                    db.session.add(document)
                    db.session.flush()
                    document.log_event("uploaded", f"{kind} uploaded: {original}", current_user.id)
                    if structured:
                        result = process_document(document, vendor, current_user.id)
                        extraction_results.append(result)
                    elif kind == "Invoice" and reference:
                        dup = find_duplicate_invoice(vendor.id, reference, exclude_document_id=document.id)
                        if dup:
                            document.log_event(
                                "duplicate_warning",
                                f"Duplicate invoice reference '{reference}' matches {dup.original_filename} (#{dup.id}).",
                                current_user.id,
                                "warning",
                            )
                db.session.commit()
            except UserFacingError as exc:
                db.session.rollback()
                for path in stored:
                    storage.remove_file(vendor.id, path)
                flash(str(exc), "error")
            else:
                g.audit_action = "Vendor upload batch"
                g.audit_category = "Activity"
                g.audit_details = (
                    f"Account uploaded {len(stored)} file(s)"
                    + (f" as {kind}" if kind else "")
                    + ". Filenames are retained in the document activity history."
                )
                parsed_count = sum(result is not None for result in extraction_results)
                review_count = sum(bool(result and result.warnings) for result in extraction_results)
                failed_count = len(extraction_results) - parsed_count
                message = f"{len(stored)} document(s) uploaded."
                if extraction_results:
                    message += f" Extracted {parsed_count}; {review_count} need review; {failed_count} failed extraction."
                flash(message, "success" if not failed_count else "warning")
                return redirect(url_for("main.documents"))
    allowed_extensions = get_upload_extensions()
    return render_template("upload.html", types=DOCUMENT_TYPES, lpos=lpos,
                           limit=current_app.config["MAX_FILES_PER_UPLOAD"],
                           allowed_extensions=allowed_extensions,
                           allowed_accept=",".join(f".{ext}" for ext in allowed_extensions),
                           selected_type=request.values.get("document_type") or request.args.get("type", "Invoice"))


@bp.route("/estimates", methods=["GET", "POST"])
@login_required
def estimates():
    vendor = require_vendor()
    if request.method == "POST":
        upload = request.files.get("file")
        reference = request.form.get("reference", "").strip()
        notes = request.form.get("notes", "").strip()
        lpo_id = request.form.get("lpo_id", type=int)
        lpo = LPO.query.filter_by(id=lpo_id, vendor_id=vendor.id).first() if lpo_id else None
        if not upload or not upload.filename:
            flash("Choose the estimate PDF to upload.", "error")
        elif lpo_id and not lpo:
            flash("Choose an LPO belonging to your vendor.", "error")
        elif len(reference) > 100 or len(notes) > 4000:
            flash("Reference or notes exceed the allowed length.", "error")
        else:
            path = None
            try:
                path, original = storage.save_pdf_upload(vendor.id, upload)
                document = VendorDocument(vendor_id=vendor.id, lpo_id=lpo.id if lpo else None,
                                          uploaded_by=current_user.id, document_type="Estimate",
                                          reference=reference or None, notes=notes or None,
                                          original_filename=original, stored_file=path,
                                          extraction_status="Processing")
                db.session.add(document)
                db.session.flush()
                document.log_event("uploaded", f"Estimate uploaded: {original}", current_user.id)
                result = process_document(document, vendor, current_user.id)
                db.session.commit()
            except UserFacingError as exc:
                db.session.rollback()
                storage.remove_file(vendor.id, path)
                flash(str(exc), "error")
            else:
                g.audit_action = "Vendor upload batch"
                g.audit_category = "Activity"
                g.audit_details = "Account uploaded 1 file as Estimate. Filename is retained in the document activity history."
                state = "needs review" if result and result.warnings else "extracted" if result else "uploaded; extraction failed"
                flash(f"Estimate {state}. The original PDF is available to preview and download.",
                      "success" if result else "warning")
                return redirect(url_for("main.estimates"))
    rows = VendorDocument.query.options(joinedload(VendorDocument.lpo)).filter_by(
        vendor_id=vendor.id, document_type="Estimate").order_by(
        VendorDocument.created_at.desc()).all()
    lpos = LPO.query.filter_by(vendor_id=vendor.id).order_by(LPO.number.desc()).all()
    return render_template("estimates.html", pagination=rows, lpos=lpos)


@bp.route("/lpos")
@login_required
def lpos():
    vendor = require_vendor()
    rows = LPO.query.filter_by(vendor_id=vendor.id).order_by(LPO.number.desc()).all()
    return render_template("lpos.html", rows=rows)


@bp.route("/lpos/<int:lpo_id>")
@login_required
def lpo_detail(lpo_id):
    vendor = require_vendor()
    lpo = LPO.query.filter_by(id=lpo_id, vendor_id=vendor.id).first_or_404()
    documents = VendorDocument.query.options(joinedload(VendorDocument.lpo)).filter_by(
        vendor_id=vendor.id, lpo_id=lpo.id).order_by(
        VendorDocument.created_at.desc()).all()
    payments = VendorPayment.query.join(VendorDocument).filter(
        VendorPayment.vendor_id == vendor.id, VendorDocument.lpo_id == lpo.id).order_by(
            VendorPayment.payment_date.desc()).all()
    match = lpo_match_summary(lpo, documents=documents)
    return render_template("lpo_detail.html", lpo=lpo, documents=documents, payments=payments, match=match)


@bp.route("/payments")
@login_required
def payments():
    vendor = require_vendor()
    query = VendorPayment.query.filter_by(vendor_id=vendor.id)
    status = request.args.get("status", "").strip()
    if status:
        query = query.filter_by(status=status)
    rows = query.options(joinedload(VendorPayment.invoice_document).joinedload(VendorDocument.lpo)).order_by(
        VendorPayment.payment_date.desc(), VendorPayment.id.desc()).all()
    statuses = [row[0] for row in db.session.query(VendorPayment.status).filter_by(
        vendor_id=vendor.id).distinct().order_by(VendorPayment.status).all()]
    return render_template("payments.html", rows=rows, statuses=statuses, selected_status=status)


@bp.route("/payments/<int:payment_id>/remittance")
@login_required
def payment_remittance(payment_id):
    vendor = require_vendor()
    payment = (
        VendorPayment.query.options(
            joinedload(VendorPayment.invoice_document).joinedload(VendorDocument.lpo),
            joinedload(VendorPayment.invoice_document).joinedload(VendorDocument.extraction),
        )
        .filter_by(id=payment_id, vendor_id=vendor.id)
        .first_or_404()
    )
    invoice_summary = invoice_payment_summary(payment.invoice_document) if payment.invoice_document else None
    return render_template("remittance.html", vendor=vendor, payment=payment, invoice_summary=invoice_summary)


@bp.route("/payments/<int:payment_id>/remittance/pdf")
@login_required
def payment_remittance_pdf(payment_id):
    vendor = require_vendor()
    payment = (
        VendorPayment.query.options(
            joinedload(VendorPayment.invoice_document).joinedload(VendorDocument.lpo),
            joinedload(VendorPayment.invoice_document).joinedload(VendorDocument.extraction),
        )
        .filter_by(id=payment_id, vendor_id=vendor.id)
        .first_or_404()
    )
    invoice_summary = invoice_payment_summary(payment.invoice_document) if payment.invoice_document else None
    pdf_bytes = pdf_reports.render_remittance_pdf(vendor, payment, invoice_summary)
    safe_num = "".join(c if c.isalnum() or c in "-_" else "_" for c in payment.payment_number)
    return send_file(
        BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Remittance-{safe_num}.pdf",
    )


def _aging_as_of():
    raw_as_of = request.args.get("as_of", "").strip()
    if not raw_as_of:
        return None
    try:
        return date.fromisoformat(raw_as_of)
    except ValueError:
        flash("Enter a valid As-of date.", "warning")
        return None


@bp.route("/aging")
@login_required
def aging():
    vendor = require_vendor()
    report = vendor_invoice_aging(vendor.id, as_of=_aging_as_of())
    return render_template("aging.html", vendor=vendor, report=report)


@bp.route("/aging/pdf")
@login_required
def aging_pdf():
    vendor = require_vendor()
    report = vendor_invoice_aging(vendor.id, as_of=_aging_as_of())
    pdf_bytes = pdf_reports.render_aging_pdf(vendor, report)
    return send_file(
        BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"Invoice-Aging-{report['as_of'].isoformat()}.pdf",
    )


def _statement_data(vendor):
    def parse_filter(name, label):
        raw = request.args.get(name, "").strip()
        if not raw:
            return None
        try:
            return date.fromisoformat(raw)
        except ValueError:
            flash(f"Enter a valid {label}.", "warning")
            return None

    start_date = parse_filter("start", "start date")
    end_date = parse_filter("end", "end date")
    if start_date and end_date and start_date > end_date:
        flash("The start date must be on or before the end date.", "warning")
        start_date = end_date = None

    ledger = []
    invoices = VendorDocument.query.filter_by(
        vendor_id=vendor.id, document_type="Invoice").all()
    for invoice in invoices:
        extraction = invoice.extraction
        invoice_date = (extraction.document_date if extraction and extraction.document_date
                        else invoice.created_at.date())
        amount = extraction.total_amount if extraction else None
        currency = (invoice.lpo.currency if invoice.lpo and invoice.lpo.currency else "KES").upper()
        reference = ((extraction.document_number if extraction else None)
                     or invoice.reference or invoice.original_filename)
        ledger.append({
            "date": invoice_date,
            "kind": "Invoice",
            "reference": reference,
            "description": f"Invoice uploaded · {invoice.original_filename}",
            "status": invoice.status,
            "currency": currency,
            "debit": amount,
            "credit": None,
            "url": url_for("main.document", document_id=invoice.id),
        })

    payments = VendorPayment.query.filter_by(vendor_id=vendor.id).all()
    for payment in payments:
        payment_date = payment.posting_date or payment.payment_date or payment.created_at.date()
        invoice_name = payment.invoice_reference or "Invoice"
        if payment.invoice_document:
            invoice_name = payment.invoice_reference or payment.invoice_document.original_filename
        ledger.append({
            "date": payment_date,
            "kind": "Payment",
            "reference": payment.payment_number,
            "description": f"Payment received · {invoice_name}",
            "status": payment.status,
            "currency": (payment.currency or "KES").upper(),
            "debit": None,
            "credit": payment.amount,
            "url": url_for("main.document", document_id=payment.invoice_document_id),
        })

    ledger.sort(key=lambda row: (row["date"], row["kind"] == "Payment", row["reference"]))
    period_rows = [row for row in ledger
                   if (not start_date or row["date"] >= start_date)
                   and (not end_date or row["date"] <= end_date)]

    currencies = sorted({row["currency"] for row in ledger})
    summary = {}
    for currency in currencies:
        opening = invoices_total = payments_total = 0
        for row in ledger:
            if row["currency"] != currency or row["debit"] is None and row["credit"] is None:
                continue
            debit = row["debit"] or 0
            credit = row["credit"] or 0
            if start_date and row["date"] < start_date:
                opening += debit - credit
            elif not end_date or row["date"] <= end_date:
                invoices_total += debit
                payments_total += credit
        summary[currency] = {
            "opening": opening,
            "invoices": invoices_total,
            "payments": payments_total,
            "closing": opening + invoices_total - payments_total,
        }

    running_balances = {currency: totals["opening"] for currency, totals in summary.items()}
    for row in period_rows:
        balance = running_balances[row["currency"]]
        if row["debit"] is not None:
            balance += row["debit"]
        if row["credit"] is not None:
            balance -= row["credit"]
        running_balances[row["currency"]] = balance
        row["balance"] = balance

    has_unpriced = any(
        row["kind"] == "Invoice" and row["debit"] is None
        and (not end_date or row["date"] <= end_date) for row in ledger
    )
    return period_rows, summary, start_date, end_date, has_unpriced


@bp.route("/statements")
@login_required
def statements():
    vendor = require_vendor()
    period_rows, summary, start_date, end_date, has_unpriced = _statement_data(vendor)
    return render_template(
        "statements.html", vendor=vendor, rows=period_rows, summary=summary,
        start_date=start_date, end_date=end_date,
        has_unpriced_invoices=has_unpriced,
    )


@bp.route("/statements/pdf")
@login_required
def statements_pdf():
    vendor = require_vendor()
    period_rows, summary, start_date, end_date, _ = _statement_data(vendor)
    pdf_bytes = pdf_reports.render_statement_pdf(vendor, period_rows, summary, start_date, end_date)
    return send_file(
        BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=True,
        download_name="Vendor-Statement.pdf",
    )


@bp.route("/documents")
@login_required
def documents():
    vendor = require_vendor()
    query = VendorDocument.query.filter_by(vendor_id=vendor.id)
    status, kind = request.args.get("status"), request.args.get("type")
    if status in DOCUMENT_STATUSES:
        query = query.filter_by(status=status)
    if kind in DOCUMENT_TYPES:
        query = query.filter_by(document_type=kind)
    lpo_id = request.args.get("lpo_id", type=int)
    if lpo_id:
        query = query.filter_by(lpo_id=lpo_id)
    rows = query.options(joinedload(VendorDocument.lpo)).order_by(VendorDocument.created_at.desc()).all()
    return render_template("documents.html", pagination=rows, statuses=DOCUMENT_STATUSES, types=DOCUMENT_TYPES,
                           selected_status=status, selected_type=kind, lpo_id=lpo_id)


@bp.route("/documents/<int:document_id>", methods=["GET", "POST"])
@login_required
def document(document_id):
    vendor = require_vendor()
    doc = _document(document_id, vendor.id)
    if request.method == "POST":
        if request.form.get("action") == "extract":
            if doc.document_type not in ("Invoice", "Delivery note", "Estimate"):
                abort(400)
            if doc.extraction:
                db.session.delete(doc.extraction)
                doc.extraction = None
            doc.extraction_status = "Processing"
            doc.extraction_error = None
            doc.log_event("extraction_requested", "Vendor requested a new extraction run.", current_user.id)
            result = process_document(doc, vendor, current_user.id)
            db.session.commit()
            state = "needs review" if result and result.warnings else "extracted" if result else "failed"
            flash(f"Extraction {state}.", "success" if result else "warning")
            return redirect(url_for("main.document", document_id=doc.id))
        if request.form.get("action") == "save_extraction":
            if doc.document_type not in ("Invoice", "Delivery note", "Estimate"):
                abort(400)
            if doc.status == "Invoiced" and not current_user.is_super:
                flash("Invoiced documents are locked and cannot be edited.", "error")
                return redirect(url_for("main.document", document_id=doc.id))
            try:
                apply_manual_extraction(doc, request.form, current_user.id)
                db.session.commit()
            except ValueError as exc:
                db.session.rollback()
                flash(str(exc), "error")
            else:
                flash("Extracted details saved.", "success")
            return redirect(url_for("main.document", document_id=doc.id))
        if request.form.get("action") == "tag":
            lpo = LPO.query.filter_by(id=request.form.get("lpo_id", type=int), vendor_id=vendor.id).first()
            if not lpo:
                flash("Choose an LPO belonging to your vendor.", "error")
            else:
                old_lpo = doc.lpo.number if doc.lpo else "Unassigned"
                doc.lpo_id = lpo.id
                doc.log_event("lpo_linked", f"LPO link changed from {old_lpo} to {lpo.number}.", current_user.id)
                db.session.commit()
                flash("LPO updated.", "success")
            return redirect(url_for("main.document", document_id=doc.id))
        if not current_user.is_vendor_admin:
            abort(403)
        try:
            emails = update_document_status(
                doc, vendor, request.form.get("status"), current_user.id,
                reason=request.form.get("reason"),
                notify_vendor=current_user.is_super,
            )
            db.session.commit()
        except ValueError as exc:
            db.session.rollback()
            flash(str(exc), "error")
        else:
            send_notifications_async(emails, "document_status")
            flash("Document status updated.", "success")
        return redirect(url_for("main.document", document_id=doc.id))
    lpos = LPO.query.filter_by(vendor_id=vendor.id).order_by(LPO.number.desc()).all()
    match = lpo_match_summary(doc.lpo) if doc.lpo else None
    payment_summary = invoice_payment_summary(doc) if doc.document_type == "Invoice" else None
    return render_template("document.html", doc=doc, statuses=DOCUMENT_STATUSES, lpos=lpos,
                           match=match, payment_summary=payment_summary)


@bp.route("/documents/<int:document_id>/download")
@login_required
def download(document_id):
    doc, path = _document_path(document_id)
    doc.log_event("downloaded", f"Original file downloaded: {doc.original_filename}", current_user.id)
    db.session.commit()
    return send_file(path, as_attachment=True, download_name=doc.original_filename)


def _document_path(document_id):
    vendor = current_vendor()
    if vendor is None and current_user.is_super:
        doc = db.session.get(VendorDocument, document_id)
        if not doc:
            abort(404)
        path = storage.abs_path(doc.vendor_id, doc.stored_file)
    else:
        vendor = require_vendor()
        doc = _document(document_id, vendor.id)
        path = storage.abs_path(vendor.id, doc.stored_file)
    if not os.path.isfile(path):
        abort(404)
    return doc, path


@bp.route("/documents/<int:document_id>/preview")
@login_required
def document_preview(document_id):
    doc, path = _document_path(document_id)
    if request.args.get("page", "1") == "1" and request.args.get("sheet", "0") == "0":
        doc.log_event("previewed", f"Original file preview opened: {doc.original_filename}", current_user.id)
        db.session.commit()
    try:
        data = preview.preview_data(path, request.args.get("page", 1, type=int),
                                    request.args.get("sheet", 0, type=int))
    except Exception:
        current_app.logger.exception("Could not preview document %s", doc.id)
        data = {"kind": "unavailable"}
    return render_template("preview.html", doc=doc, preview=data)


@bp.route("/documents/<int:document_id>/preview/media")
@login_required
def preview_media(document_id):
    _, path = _document_path(document_id)
    mimetype = preview.INLINE_TYPES.get(Path(path).suffix.lower())
    if not mimetype:
        abort(404)
    return send_file(path, mimetype=mimetype, as_attachment=False, conditional=True)


@bp.route("/documents/<int:document_id>/preview/page/<int:page>")
@login_required
def preview_page(document_id, page):
    _, path = _document_path(document_id)
    if Path(path).suffix.lower() != ".pdf":
        abort(404)
    try:
        image = preview.pdf_page_png(path, page)
    except Exception:
        current_app.logger.exception("Could not render document %s page %s", document_id, page)
        abort(404)
    return send_file(BytesIO(image), mimetype="image/png")
