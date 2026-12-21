import secrets
from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy import UniqueConstraint, or_

from .extensions import db


def utcnow():
    """Naive UTC, whole seconds."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


ROLES = ("super_admin", "vendor_admin", "vendor_user")

class Vendor(db.Model):
    __tablename__ = "vendors"
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    tax_pin = db.Column(db.String(20), nullable=True, unique=True)
    address = db.Column(db.String(255))
    phone = db.Column(db.String(40))
    vendor_details = db.Column(db.JSON)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    two_factor_override = db.Column(db.String(12))  # enabled | disabled | inherit (null)
    two_factor_method = db.Column(db.String(10))  # email | sms | both; null inherits global

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    users = db.relationship("User", back_populates="vendor")



DOCUMENT_TYPES = ("Invoice", "Delivery note", "Estimate", "Image", "Video", "Supporting document", "Other")
DOCUMENT_STATUSES = ("New", "In transit", "Delivered", "Invoiced", "Rejected")


class LPO(db.Model):
    __tablename__ = "lpos"
    __table_args__ = (UniqueConstraint("vendor_id", "number", name="uq_lpo_vendor_number"),)
    id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False, index=True)
    number = db.Column(db.String(100), nullable=False)
    external_id = db.Column(db.String(150))
    order_date = db.Column(db.Date)
    description = db.Column(db.String(255))
    buyer_name = db.Column(db.String(200))
    buyer_contact_name = db.Column(db.String(150))
    buyer_contact_email = db.Column(db.String(190))
    buyer_contact_phone = db.Column(db.String(40))
    bill_to = db.Column(db.Text)
    ship_to = db.Column(db.Text)
    department = db.Column(db.String(120))
    project_code = db.Column(db.String(120))
    currency = db.Column(db.String(3), nullable=False, default="KES")
    subtotal = db.Column(db.Numeric(16, 2))
    tax_amount = db.Column(db.Numeric(16, 2))
    total_amount = db.Column(db.Numeric(16, 2))
    payment_terms = db.Column(db.String(255))
    delivery_date = db.Column(db.Date)
    status = db.Column(db.String(30), nullable=False, default="Open")
    notes = db.Column(db.Text)
    source = db.Column(db.String(30), nullable=False, default="Dynamics")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    vendor = db.relationship("Vendor")
    items = db.relationship("LPOItem", back_populates="lpo", cascade="all, delete-orphan",
                            order_by="LPOItem.line_number")


class LPOItem(db.Model):
    __tablename__ = "lpo_items"
    id = db.Column(db.Integer, primary_key=True)
    lpo_id = db.Column(db.Integer, db.ForeignKey("lpos.id", ondelete="CASCADE"), nullable=False, index=True)
    line_number = db.Column(db.Integer, nullable=False)
    item_code = db.Column(db.String(100))
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Numeric(16, 4), nullable=False, default=1)
    unit = db.Column(db.String(40))
    unit_price = db.Column(db.Numeric(16, 4))
    discount_amount = db.Column(db.Numeric(16, 2))
    tax_rate = db.Column(db.Numeric(7, 4))
    tax_amount = db.Column(db.Numeric(16, 2))
    line_total = db.Column(db.Numeric(16, 2))
    requested_delivery_date = db.Column(db.Date)
    received_quantity = db.Column(db.Numeric(16, 4))
    lpo = db.relationship("LPO", back_populates="items")


class VendorPayment(db.Model):
    __tablename__ = "vendor_payments"
    __table_args__ = (UniqueConstraint("vendor_id", "payment_number", name="uq_payment_vendor_number"),)
    id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_document_id = db.Column(db.Integer, db.ForeignKey("vendor_documents.id", ondelete="RESTRICT"),
                                    nullable=False, index=True)
    payment_number = db.Column(db.String(100), nullable=False)
    external_id = db.Column(db.String(150))
    payment_date = db.Column(db.Date)
    posting_date = db.Column(db.Date)
    amount = db.Column(db.Numeric(16, 2), nullable=False)
    currency = db.Column(db.String(3), nullable=False, default="KES")
    payment_method = db.Column(db.String(60))
    status = db.Column(db.String(30), nullable=False, default="Posted")
    bank_reference = db.Column(db.String(150))
    transaction_id = db.Column(db.String(150))
    payer_name = db.Column(db.String(200))
    payee_name = db.Column(db.String(200))
    invoice_reference = db.Column(db.String(255), nullable=False)
    remittance_reference = db.Column(db.String(150))
    withholding_amount = db.Column(db.Numeric(16, 2))
    bank_charges = db.Column(db.Numeric(16, 2))
    net_amount = db.Column(db.Numeric(16, 2))
    description = db.Column(db.String(255))
    notes = db.Column(db.Text)
    source = db.Column(db.String(30), nullable=False, default="Dynamics")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    vendor = db.relationship("Vendor")
    invoice_document = db.relationship("VendorDocument")

    @property
    def lpo(self):
        return self.invoice_document.lpo if self.invoice_document else None


class VendorDocument(db.Model):
    __tablename__ = "vendor_documents"
    id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False, index=True)
    lpo_id = db.Column(db.Integer, db.ForeignKey("lpos.id", ondelete="SET NULL"), index=True)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    document_type = db.Column(db.String(30), nullable=False)
    reference = db.Column(db.String(100))
    notes = db.Column(db.Text)
    original_filename = db.Column(db.String(255), nullable=False)
    stored_file = db.Column(db.String(120), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="New")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    extraction_status = db.Column(db.String(20), nullable=False, default="Pending")
    extraction_error = db.Column(db.Text)
    lpo = db.relationship("LPO")
    vendor = db.relationship("Vendor")
    extraction = db.relationship("VendorDocumentExtraction", back_populates="document", uselist=False,
                                 cascade="all, delete-orphan")
    logs = db.relationship("VendorDocumentLog", back_populates="document", cascade="all, delete-orphan",
                          order_by="VendorDocumentLog.created_at.desc()")

    def log_event(self, action, message, user_id=None, level="info"):
        self.logs.append(VendorDocumentLog(action=action, message=message[:1000],
                                           user_id=user_id, level=level))

    @classmethod
    def find_invoice(cls, vendor_id, invoice_reference):
        """Match a vendor invoice by reference, original filename, or extracted document number."""
        direct = cls.query.filter(
            cls.vendor_id == vendor_id,
            cls.document_type == "Invoice",
            or_(cls.reference == invoice_reference,
                cls.original_filename == invoice_reference),
        ).order_by(cls.id.desc()).first()
        if direct:
            return direct
        return (
            cls.query.join(VendorDocumentExtraction, VendorDocumentExtraction.document_id == cls.id)
            .filter(
                cls.vendor_id == vendor_id,
                cls.document_type == "Invoice",
                VendorDocumentExtraction.document_number == invoice_reference,
            )
            .order_by(cls.id.desc())
            .first()
        )


class VendorDocumentLog(db.Model):
    __tablename__ = "vendor_document_logs"
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("vendor_documents.id", ondelete="CASCADE"),
                            nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"), index=True)
    action = db.Column(db.String(40), nullable=False)
    message = db.Column(db.String(1000), nullable=False)
    level = db.Column(db.String(10), nullable=False, default="info")
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    document = db.relationship("VendorDocument", back_populates="logs")
    user = db.relationship("User")


class VendorExtractionTemplate(db.Model):
    __tablename__ = "vendor_extraction_templates"
    id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), index=True)
    kind = db.Column(db.String(10), nullable=False)  # config | tabula
    name = db.Column(db.String(120), nullable=False)
    doc_type = db.Column(db.String(30))
    template_type = db.Column(db.String(60))
    pages = db.Column(db.Integer)
    layout_fingerprint = db.Column(db.String(64), index=True)
    content = db.Column(db.JSON, nullable=False)
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="SET NULL"))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    vendor = db.relationship("Vendor")


class VendorDocumentExtraction(db.Model):
    __tablename__ = "vendor_document_extractions"
    id = db.Column(db.Integer, primary_key=True)
    document_id = db.Column(db.Integer, db.ForeignKey("vendor_documents.id", ondelete="CASCADE"),
                            nullable=False, unique=True, index=True)
    document_type = db.Column(db.String(30), nullable=False)
    document_number = db.Column(db.String(100))
    reference_number = db.Column(db.String(100))
    document_date = db.Column(db.Date)
    dates_found = db.Column(db.JSON)
    counterparty_pin = db.Column(db.String(30))
    total_amount = db.Column(db.Numeric(16, 2))
    metadata_json = db.Column(db.JSON, nullable=False, default=dict)
    warnings = db.Column(db.JSON, nullable=False, default=list)
    template_used = db.Column(db.String(200))
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    document = db.relationship("VendorDocument", back_populates="extraction")
    items = db.relationship("VendorDocumentItem", back_populates="extraction", cascade="all, delete-orphan",
                            order_by="VendorDocumentItem.line_no")


class VendorDocumentItem(db.Model):
    __tablename__ = "vendor_document_items"
    id = db.Column(db.Integer, primary_key=True)
    extraction_id = db.Column(db.Integer, db.ForeignKey("vendor_document_extractions.id", ondelete="CASCADE"),
                              nullable=False, index=True)
    line_no = db.Column(db.Integer, nullable=False)
    item_code = db.Column(db.String(100))
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Numeric(16, 4), nullable=False, default=1)
    unit = db.Column(db.String(40))
    unit_price = db.Column(db.Numeric(16, 4))
    discount_amount = db.Column(db.Numeric(16, 2))
    tax_rate = db.Column(db.Numeric(7, 4))
    tax_amount = db.Column(db.Numeric(16, 2))
    line_total = db.Column(db.Numeric(16, 2))
    class_hint = db.Column(db.String(20))
    extraction = db.relationship("VendorDocumentExtraction", back_populates="items")


class User(UserMixin, db.Model):
    __tablename__ = "users"
    id = db.Column(db.Integer, primary_key=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), index=True)
    email = db.Column(db.String(190), nullable=False, unique=True)
    phone = db.Column(db.String(40))
    two_factor_personal_enabled = db.Column(db.Boolean, nullable=False, default=False)
    two_factor_personal_method = db.Column(db.String(10))
    password_hash = db.Column(db.String(100), nullable=False)
    password_changed_at = db.Column(db.DateTime, nullable=True, default=utcnow)
    password_expiry_reminder_sent_for = db.Column(db.DateTime)
    first_name = db.Column(db.String(80))
    last_name = db.Column(db.String(80))
    role = db.Column(db.String(20), nullable=False, default="vendor_user")
    is_active_flag = db.Column("is_active", db.Boolean, nullable=False, default=True)
    session_version = db.Column(db.Integer, nullable=False, default=0)
    last_login = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    vendor = db.relationship("Vendor", back_populates="users")

    @property
    def is_active(self):  # Flask-Login hook
        return bool(self.is_active_flag)

    @property
    def full_name(self):
        return (f"{self.first_name or ''} {self.last_name or ''}").strip() or self.email

    @property
    def is_super(self):
        return self.role == "super_admin"

    @property
    def is_vendor_admin(self):
        return self.role in ("super_admin", "vendor_admin")


class AuthToken(db.Model):
    """One-time password-reset / invitation tokens. Only the SHA-256 hash is stored."""
    __tablename__ = "auth_tokens"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    purpose = db.Column(db.String(10), nullable=False)  # reset | invite
    expires_at = db.Column(db.DateTime, nullable=False)
    used_at = db.Column(db.DateTime)

    user = db.relationship("User")


class MailSettings(db.Model):
    __tablename__ = "mail_settings"
    id = db.Column(db.Integer, primary_key=True)
    smtp_host = db.Column(db.String(255), nullable=False, default="")
    smtp_port = db.Column(db.Integer, nullable=False, default=587)
    smtp_username = db.Column(db.String(190), nullable=False, default="")
    smtp_password_encrypted = db.Column(db.Text)
    smtp_starttls = db.Column(db.Boolean, nullable=False, default=True)
    smtp_ssl = db.Column(db.Boolean, nullable=False, default=False)
    mail_from = db.Column(db.String(254), nullable=False)
    updated_by = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class SmsSettings(db.Model):
    __tablename__ = "sms_settings"
    id = db.Column(db.Integer, primary_key=True)
    sender_id = db.Column(db.String(32), nullable=False, default="")
    api_username = db.Column(db.String(190), nullable=False, default="")
    api_password_encrypted = db.Column(db.Text)
    updated_by = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class TwoFactorSettings(db.Model):
    __tablename__ = "two_factor_settings"
    id = db.Column(db.Integer, primary_key=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    method = db.Column(db.String(10), nullable=False, default="email")
    updated_by = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class SecuritySettings(db.Model):
    __tablename__ = "security_settings"
    id = db.Column(db.Integer, primary_key=True)
    idle_timeout_minutes = db.Column(db.Integer, nullable=False, default=30)
    session_lifetime_hours = db.Column(db.Integer, nullable=False, default=12)
    password_min_length = db.Column(db.Integer, nullable=False, default=10)
    password_require_number = db.Column(db.Boolean, nullable=False, default=True)
    password_require_uppercase = db.Column(db.Boolean, nullable=False, default=False)
    password_require_special = db.Column(db.Boolean, nullable=False, default=False)
    password_expiry_days = db.Column(db.Integer, nullable=False, default=0)
    password_expiry_reminders_enabled = db.Column(db.Boolean, nullable=False, default=True)
    password_expiry_reminder_days = db.Column(db.Integer, nullable=False, default=7)
    login_attempts = db.Column(db.Integer, nullable=False, default=10)
    login_window_minutes = db.Column(db.Integer, nullable=False, default=1)
    upload_alert_batch_threshold = db.Column(db.Integer, nullable=False, default=5)
    upload_alert_window_minutes = db.Column(db.Integer, nullable=False, default=10)
    updated_by = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class UploadSettings(db.Model):
    __tablename__ = "upload_settings"
    id = db.Column(db.Integer, primary_key=True)
    allowed_extensions = db.Column(db.String(255), nullable=False, default="pdf,png,jpg,jpeg,mp4,mov,docx,xlsx,txt,csv")
    updated_by = db.Column(db.Integer)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)


class AuthOtpChallenge(db.Model):
    """Short-lived login OTP. Challenge and code are stored only as hashes."""
    __tablename__ = "auth_otp_challenges"
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    challenge_hash = db.Column(db.String(64), nullable=False, unique=True)
    code_hash = db.Column(db.String(64), nullable=False)
    method = db.Column(db.String(10), nullable=False)
    expires_at = db.Column(db.DateTime, nullable=False, index=True)
    attempts = db.Column(db.Integer, nullable=False, default=0)
    resends = db.Column(db.Integer, nullable=False, default=0)
    used_at = db.Column(db.DateTime)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    user = db.relationship("User")


class AuditEvent(db.Model):
    __tablename__ = "audit_events"
    id = db.Column(db.Integer, primary_key=True)
    occurred_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    category = db.Column(db.String(24), nullable=False, index=True)
    action = db.Column(db.String(120), nullable=False)
    details = db.Column(db.String(500))
    actor_id = db.Column(db.Integer, index=True)
    actor_email = db.Column(db.String(190), index=True)
    vendor_id = db.Column(db.Integer, index=True)
    vendor_name = db.Column(db.String(200))
    method = db.Column(db.String(10))
    endpoint = db.Column(db.String(120))
    path = db.Column(db.String(255))
    status_code = db.Column(db.Integer)
    ip_address = db.Column(db.String(45))
    user_agent = db.Column(db.String(255))


class PortalNotification(db.Model):
    __tablename__ = "portal_notifications"
    __table_args__ = (UniqueConstraint("user_id", "event_key", name="uq_notification_user_event"),)
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id", ondelete="CASCADE"), nullable=False, index=True)
    event_key = db.Column(db.String(180), nullable=False)
    kind = db.Column(db.String(24), nullable=False)
    title = db.Column(db.String(180), nullable=False)
    message = db.Column(db.String(500), nullable=False)
    target_url = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    read_at = db.Column(db.DateTime)

    user = db.relationship("User")
    vendor = db.relationship("Vendor")
