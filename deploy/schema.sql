-- Complete fresh-setup schema for bylon_vendor_portal (all 18 tables).
-- Run once on a new database instead of running individual incremental deploy/*.sql files,
-- or use `flask --app wsgi init-db` to create the same schema via SQLAlchemy.

CREATE DATABASE IF NOT EXISTS bylon_vendor_portal
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE bylon_vendor_portal;

CREATE TABLE IF NOT EXISTS vendors (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(200) NOT NULL,
    tax_pin VARCHAR(20) NULL UNIQUE,
    address VARCHAR(255) NULL,
    phone VARCHAR(40) NULL,
    vendor_details JSON NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    two_factor_override VARCHAR(12) NULL,
    two_factor_method VARCHAR(10) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS users (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    vendor_id INT NULL,
    email VARCHAR(190) NOT NULL UNIQUE,
    phone VARCHAR(40) NULL,
    two_factor_personal_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    two_factor_personal_method VARCHAR(10) NULL,
    password_hash VARCHAR(100) NOT NULL,
    password_changed_at DATETIME NULL,
    password_expiry_reminder_sent_for DATETIME NULL,
    first_name VARCHAR(80) NULL,
    last_name VARCHAR(80) NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'vendor_user',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    session_version INT NOT NULL DEFAULT 0,
    last_login DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_users_vendor_id (vendor_id),
    CONSTRAINT fk_users_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS auth_tokens (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    token_hash VARCHAR(64) NOT NULL UNIQUE,
    purpose VARCHAR(10) NOT NULL,
    expires_at DATETIME NOT NULL,
    used_at DATETIME NULL,
    INDEX ix_auth_tokens_user_id (user_id),
    CONSTRAINT fk_auth_tokens_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS lpos (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    vendor_id INT NOT NULL,
    number VARCHAR(100) NOT NULL,
    external_id VARCHAR(150) NULL,
    order_date DATE NULL,
    description VARCHAR(255) NULL,
    buyer_name VARCHAR(200) NULL,
    buyer_contact_name VARCHAR(150) NULL,
    buyer_contact_email VARCHAR(190) NULL,
    buyer_contact_phone VARCHAR(40) NULL,
    bill_to TEXT NULL,
    ship_to TEXT NULL,
    department VARCHAR(120) NULL,
    project_code VARCHAR(120) NULL,
    currency VARCHAR(3) NOT NULL DEFAULT 'KES',
    subtotal DECIMAL(16,2) NULL,
    tax_amount DECIMAL(16,2) NULL,
    total_amount DECIMAL(16,2) NULL,
    payment_terms VARCHAR(255) NULL,
    delivery_date DATE NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'Open',
    notes TEXT NULL,
    source VARCHAR(30) NOT NULL DEFAULT 'Dynamics',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_lpo_vendor_number (vendor_id, number),
    INDEX ix_lpos_vendor_id (vendor_id),
    CONSTRAINT fk_lpos_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS lpo_items (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    lpo_id INT NOT NULL,
    line_number INT NOT NULL,
    item_code VARCHAR(100) NULL,
    description VARCHAR(500) NOT NULL,
    quantity DECIMAL(16,4) NOT NULL DEFAULT 1,
    unit VARCHAR(40) NULL,
    unit_price DECIMAL(16,4) NULL,
    discount_amount DECIMAL(16,2) NULL,
    tax_rate DECIMAL(7,4) NULL,
    tax_amount DECIMAL(16,2) NULL,
    line_total DECIMAL(16,2) NULL,
    requested_delivery_date DATE NULL,
    received_quantity DECIMAL(16,4) NULL,
    INDEX ix_lpo_items_lpo_id (lpo_id),
    CONSTRAINT fk_lpo_items_lpo
        FOREIGN KEY (lpo_id) REFERENCES lpos(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_documents (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    vendor_id INT NOT NULL,
    lpo_id INT NULL,
    uploaded_by INT NULL,
    document_type VARCHAR(30) NOT NULL,
    reference VARCHAR(100) NULL,
    notes TEXT NULL,
    original_filename VARCHAR(255) NOT NULL,
    stored_file VARCHAR(120) NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'New',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    extraction_status VARCHAR(20) NOT NULL DEFAULT 'Pending',
    extraction_error TEXT NULL,
    INDEX ix_vendor_documents_vendor_id (vendor_id),
    INDEX ix_vendor_documents_lpo_id (lpo_id),
    INDEX ix_vendor_documents_uploaded_by (uploaded_by),
    CONSTRAINT fk_vendor_documents_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_documents_lpo
        FOREIGN KEY (lpo_id) REFERENCES lpos(id) ON DELETE SET NULL,
    CONSTRAINT fk_vendor_documents_uploaded_by
        FOREIGN KEY (uploaded_by) REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_document_logs (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    user_id INT NULL,
    action VARCHAR(40) NOT NULL,
    message VARCHAR(1000) NOT NULL,
    level VARCHAR(10) NOT NULL DEFAULT 'info',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_vendor_document_logs_document_id (document_id),
    INDEX ix_vendor_document_logs_user_id (user_id),
    INDEX ix_vendor_document_logs_created_at (created_at),
    CONSTRAINT fk_vendor_document_logs_document
        FOREIGN KEY (document_id) REFERENCES vendor_documents(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_document_logs_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_extraction_templates (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    vendor_id INT NULL,
    kind VARCHAR(10) NOT NULL,
    name VARCHAR(120) NOT NULL,
    doc_type VARCHAR(30) NULL,
    template_type VARCHAR(60) NULL,
    pages INT NULL,
    layout_fingerprint VARCHAR(64) NULL,
    content JSON NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    uploaded_by INT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_vendor_extraction_templates_vendor_id (vendor_id),
    INDEX ix_vendor_extraction_templates_layout_fingerprint (layout_fingerprint),
    CONSTRAINT fk_vendor_extraction_templates_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_extraction_templates_user
        FOREIGN KEY (uploaded_by) REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_document_extractions (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    document_id INT NOT NULL,
    document_type VARCHAR(30) NOT NULL,
    document_number VARCHAR(100) NULL,
    reference_number VARCHAR(100) NULL,
    document_date DATE NULL,
    dates_found JSON NULL,
    counterparty_pin VARCHAR(30) NULL,
    total_amount DECIMAL(16,2) NULL,
    metadata_json JSON NOT NULL,
    warnings JSON NOT NULL,
    template_used VARCHAR(200) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
    UNIQUE KEY uq_vendor_document_extractions_document (document_id),
    INDEX ix_vendor_document_extractions_document_id (document_id),
    CONSTRAINT fk_vendor_document_extractions_document
        FOREIGN KEY (document_id) REFERENCES vendor_documents(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_document_items (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    extraction_id INT NOT NULL,
    line_no INT NOT NULL,
    item_code VARCHAR(100) NULL,
    description VARCHAR(500) NOT NULL,
    quantity DECIMAL(16,4) NOT NULL DEFAULT 1,
    unit VARCHAR(40) NULL,
    unit_price DECIMAL(16,4) NULL,
    discount_amount DECIMAL(16,2) NULL,
    tax_rate DECIMAL(7,4) NULL,
    tax_amount DECIMAL(16,2) NULL,
    line_total DECIMAL(16,2) NULL,
    class_hint VARCHAR(20) NULL,
    INDEX ix_vendor_document_items_extraction_id (extraction_id),
    CONSTRAINT fk_vendor_document_items_extraction
        FOREIGN KEY (extraction_id) REFERENCES vendor_document_extractions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS vendor_payments (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    vendor_id INT NOT NULL,
    invoice_document_id INT NOT NULL,
    payment_number VARCHAR(100) NOT NULL,
    external_id VARCHAR(150) NULL,
    payment_date DATE NULL,
    posting_date DATE NULL,
    amount DECIMAL(16,2) NOT NULL,
    currency VARCHAR(3) NOT NULL DEFAULT 'KES',
    payment_method VARCHAR(60) NULL,
    status VARCHAR(30) NOT NULL DEFAULT 'Posted',
    bank_reference VARCHAR(150) NULL,
    transaction_id VARCHAR(150) NULL,
    payer_name VARCHAR(200) NULL,
    payee_name VARCHAR(200) NULL,
    invoice_reference VARCHAR(255) NOT NULL,
    remittance_reference VARCHAR(150) NULL,
    withholding_amount DECIMAL(16,2) NULL,
    bank_charges DECIMAL(16,2) NULL,
    net_amount DECIMAL(16,2) NULL,
    description VARCHAR(255) NULL,
    notes TEXT NULL,
    source VARCHAR(30) NOT NULL DEFAULT 'Dynamics',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE KEY uq_payment_vendor_number (vendor_id, payment_number),
    INDEX ix_vendor_payments_vendor_id (vendor_id),
    INDEX ix_vendor_payments_invoice_document_id (invoice_document_id),
    CONSTRAINT fk_vendor_payments_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_payments_invoice
        FOREIGN KEY (invoice_document_id) REFERENCES vendor_documents(id) ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS mail_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    smtp_host VARCHAR(255) NOT NULL DEFAULT '',
    smtp_port INT NOT NULL DEFAULT 587,
    smtp_username VARCHAR(190) NOT NULL DEFAULT '',
    smtp_password_encrypted TEXT NULL,
    smtp_starttls BOOLEAN NOT NULL DEFAULT TRUE,
    smtp_ssl BOOLEAN NOT NULL DEFAULT FALSE,
    mail_from VARCHAR(254) NOT NULL,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sms_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    sender_id VARCHAR(32) NOT NULL DEFAULT '',
    api_username VARCHAR(190) NOT NULL DEFAULT '',
    api_password_encrypted TEXT NULL,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS two_factor_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    method VARCHAR(10) NOT NULL DEFAULT 'email',
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS security_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    idle_timeout_minutes INT NOT NULL DEFAULT 30,
    session_lifetime_hours INT NOT NULL DEFAULT 12,
    password_min_length INT NOT NULL DEFAULT 10,
    password_require_number BOOLEAN NOT NULL DEFAULT TRUE,
    password_require_uppercase BOOLEAN NOT NULL DEFAULT FALSE,
    password_require_special BOOLEAN NOT NULL DEFAULT FALSE,
    password_expiry_days INT NOT NULL DEFAULT 0,
    password_expiry_reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    password_expiry_reminder_days INT NOT NULL DEFAULT 7,
    login_attempts INT NOT NULL DEFAULT 10,
    login_window_minutes INT NOT NULL DEFAULT 1,
    upload_alert_batch_threshold INT NOT NULL DEFAULT 5,
    upload_alert_window_minutes INT NOT NULL DEFAULT 10,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS upload_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    allowed_extensions VARCHAR(255) NOT NULL DEFAULT 'pdf,png,jpg,jpeg,mp4,mov,docx,xlsx,txt,csv',
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS auth_otp_challenges (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    challenge_hash CHAR(64) NOT NULL UNIQUE,
    code_hash CHAR(64) NOT NULL,
    method VARCHAR(10) NOT NULL,
    expires_at DATETIME NOT NULL,
    attempts INT NOT NULL DEFAULT 0,
    resends INT NOT NULL DEFAULT 0,
    used_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_auth_otp_challenges_user_id (user_id),
    INDEX ix_auth_otp_challenges_expires_at (expires_at),
    CONSTRAINT fk_auth_otp_challenges_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS audit_events (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    occurred_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    category VARCHAR(24) NOT NULL,
    action VARCHAR(120) NOT NULL,
    details VARCHAR(500) NULL,
    actor_id INT NULL,
    actor_email VARCHAR(190) NULL,
    vendor_id INT NULL,
    vendor_name VARCHAR(200) NULL,
    method VARCHAR(10) NULL,
    endpoint VARCHAR(120) NULL,
    path VARCHAR(255) NULL,
    status_code INT NULL,
    ip_address VARCHAR(45) NULL,
    user_agent VARCHAR(255) NULL,
    INDEX ix_audit_events_occurred_at (occurred_at),
    INDEX ix_audit_events_category (category),
    INDEX ix_audit_events_actor_id (actor_id),
    INDEX ix_audit_events_actor_email (actor_email),
    INDEX ix_audit_events_vendor_id (vendor_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS portal_notifications (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    vendor_id INT NOT NULL,
    event_key VARCHAR(180) NOT NULL,
    kind VARCHAR(24) NOT NULL,
    title VARCHAR(180) NOT NULL,
    message VARCHAR(500) NOT NULL,
    target_url VARCHAR(255) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    read_at DATETIME NULL,
    UNIQUE KEY uq_notification_user_event (user_id, event_key),
    INDEX ix_portal_notifications_user_id (user_id),
    INDEX ix_portal_notifications_vendor_id (vendor_id),
    INDEX ix_portal_notifications_created_at (created_at),
    CONSTRAINT fk_portal_notifications_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
    CONSTRAINT fk_portal_notifications_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
