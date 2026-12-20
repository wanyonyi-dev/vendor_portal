-- Run once on an existing bylon_vendor_portal database to add extraction templates/results.
-- Fresh databases receive these objects from `flask --app wsgi init-db`.

ALTER TABLE vendor_documents
    ADD COLUMN extraction_status VARCHAR(20) NOT NULL DEFAULT 'Pending',
    ADD COLUMN extraction_error TEXT NULL;

CREATE TABLE vendor_extraction_templates (
    id INT NOT NULL AUTO_INCREMENT,
    vendor_id INT NULL,
    kind VARCHAR(10) NOT NULL,
    name VARCHAR(120) NOT NULL,
    doc_type VARCHAR(30) NULL,
    template_type VARCHAR(60) NULL,
    pages INT NULL,
    content JSON NOT NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    uploaded_by INT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY ix_vendor_extraction_templates_vendor_id (vendor_id),
    CONSTRAINT fk_vendor_extraction_templates_vendor FOREIGN KEY (vendor_id)
        REFERENCES vendors(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_extraction_templates_user FOREIGN KEY (uploaded_by)
        REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE vendor_document_extractions (
    id INT NOT NULL AUTO_INCREMENT,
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
    PRIMARY KEY (id),
    UNIQUE KEY uq_vendor_document_extractions_document (document_id),
    KEY ix_vendor_document_extractions_document_id (document_id),
    CONSTRAINT fk_vendor_document_extractions_document FOREIGN KEY (document_id)
        REFERENCES vendor_documents(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE vendor_document_items (
    id INT NOT NULL AUTO_INCREMENT,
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
    PRIMARY KEY (id),
    KEY ix_vendor_document_items_extraction_id (extraction_id),
    CONSTRAINT fk_vendor_document_items_extraction FOREIGN KEY (extraction_id)
        REFERENCES vendor_document_extractions(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
