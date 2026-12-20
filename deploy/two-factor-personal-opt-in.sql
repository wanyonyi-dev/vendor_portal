-- Run once on an existing bylon_vendor_portal database after two-factor-auth.sql.
USE bylon_vendor_portal;

ALTER TABLE users
    ADD COLUMN two_factor_personal_enabled BOOLEAN NOT NULL DEFAULT FALSE,
    ADD COLUMN two_factor_personal_method VARCHAR(10) NULL;
