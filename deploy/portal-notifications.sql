-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE portal_notifications (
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
) ENGINE=InnoDB;
