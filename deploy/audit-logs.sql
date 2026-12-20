-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE audit_events (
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
) ENGINE=InnoDB;
