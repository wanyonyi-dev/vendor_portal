-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE vendor_payments (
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
    INDEX ix_vendor_payments_invoice_document_id (invoice_document_id),
    CONSTRAINT fk_vendor_payments_vendor
        FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_payments_invoice
        FOREIGN KEY (invoice_document_id) REFERENCES vendor_documents(id) ON DELETE RESTRICT
) ENGINE=InnoDB;
