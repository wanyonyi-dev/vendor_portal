-- Run once on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

CREATE TABLE IF NOT EXISTS security_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    idle_timeout_minutes INT NOT NULL DEFAULT 30,
    session_lifetime_hours INT NOT NULL DEFAULT 12,
    password_min_length INT NOT NULL DEFAULT 10,
    password_require_number BOOLEAN NOT NULL DEFAULT TRUE,
    password_require_uppercase BOOLEAN NOT NULL DEFAULT FALSE,
    password_require_special BOOLEAN NOT NULL DEFAULT FALSE,
    login_attempts INT NOT NULL DEFAULT 10,
    login_window_minutes INT NOT NULL DEFAULT 1,
    upload_alert_batch_threshold INT NOT NULL DEFAULT 5,
    upload_alert_window_minutes INT NOT NULL DEFAULT 10,
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
