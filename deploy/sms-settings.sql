-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE sms_settings (
    id INT NOT NULL PRIMARY KEY,
    sender_id VARCHAR(32) NOT NULL DEFAULT '',
    api_username VARCHAR(190) NOT NULL DEFAULT '',
    api_password_encrypted TEXT NULL,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;
