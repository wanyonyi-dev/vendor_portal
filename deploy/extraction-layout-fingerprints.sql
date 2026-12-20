-- Run once on an existing bylon_vendor_portal database before deploying this extraction release.
USE bylon_vendor_portal;

ALTER TABLE vendor_extraction_templates
    ADD COLUMN layout_fingerprint VARCHAR(64) NULL,
    ADD INDEX ix_vendor_extraction_templates_layout_fingerprint (layout_fingerprint);
