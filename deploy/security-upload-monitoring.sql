-- Run once on an existing database that already has security_settings.
USE bylon_vendor_portal;

ALTER TABLE security_settings
    ADD COLUMN upload_alert_batch_threshold INT NOT NULL DEFAULT 5,
    ADD COLUMN upload_alert_window_minutes INT NOT NULL DEFAULT 10;
