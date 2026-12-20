-- Run once on an existing bylon_vendor_portal database to add document activity history.
-- Fresh databases receive this table from `flask --app wsgi init-db`.

CREATE TABLE vendor_document_logs (
    id INT NOT NULL AUTO_INCREMENT,
    document_id INT NOT NULL,
    user_id INT NULL,
    action VARCHAR(40) NOT NULL,
    message VARCHAR(1000) NOT NULL,
    level VARCHAR(10) NOT NULL DEFAULT 'info',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY ix_vendor_document_logs_document_id (document_id),
    KEY ix_vendor_document_logs_user_id (user_id),
    KEY ix_vendor_document_logs_created_at (created_at),
    CONSTRAINT fk_vendor_document_logs_document FOREIGN KEY (document_id)
        REFERENCES vendor_documents(id) ON DELETE CASCADE,
    CONSTRAINT fk_vendor_document_logs_user FOREIGN KEY (user_id)
        REFERENCES users(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
