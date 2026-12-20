-- Run once on an existing MySQL vendor portal database.
USE bylon_vendor_portal;

CREATE TABLE lpos (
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
    CONSTRAINT fk_lpos_vendor FOREIGN KEY (vendor_id) REFERENCES vendors(id) ON DELETE CASCADE
) ENGINE=InnoDB;

CREATE TABLE lpo_items (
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
    CONSTRAINT fk_lpo_items_lpo FOREIGN KEY (lpo_id) REFERENCES lpos(id) ON DELETE CASCADE
) ENGINE=InnoDB;

ALTER TABLE vendor_documents
    ADD COLUMN lpo_id INT NULL,
    ADD INDEX ix_vendor_documents_lpo_id (lpo_id),
    ADD CONSTRAINT fk_vendor_documents_lpo FOREIGN KEY (lpo_id) REFERENCES lpos(id) ON DELETE SET NULL;
