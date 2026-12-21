-- Run after deploy/security-settings.sql on an existing bylon_vendor_portal database.
USE bylon_vendor_portal;

ALTER TABLE users
    ADD COLUMN password_changed_at DATETIME NULL,
    ADD COLUMN password_expiry_reminder_sent_for DATETIME NULL;

UPDATE users
SET password_changed_at = CURRENT_TIMESTAMP
WHERE password_changed_at IS NULL;

ALTER TABLE security_settings
    ADD COLUMN password_expiry_days INT NOT NULL DEFAULT 0,
    ADD COLUMN password_expiry_reminders_enabled BOOLEAN NOT NULL DEFAULT TRUE,
    ADD COLUMN password_expiry_reminder_days INT NOT NULL DEFAULT 7;
