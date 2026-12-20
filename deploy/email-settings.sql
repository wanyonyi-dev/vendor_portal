-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE mail_settings (
    id INT NOT NULL PRIMARY KEY,
    smtp_host VARCHAR(255) NOT NULL DEFAULT '',
    smtp_port INT NOT NULL DEFAULT 587,
    smtp_username VARCHAR(190) NOT NULL DEFAULT '',
    smtp_password_encrypted TEXT NULL,
    smtp_starttls BOOLEAN NOT NULL DEFAULT TRUE,
    smtp_ssl BOOLEAN NOT NULL DEFAULT FALSE,
    mail_from VARCHAR(254) NOT NULL,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;
