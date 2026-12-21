-- Run once on an existing vendor_portal database to enable admin-managed
-- vendor upload file types on the Extraction templates page.
USE bylon_vendor_portal;

CREATE TABLE IF NOT EXISTS upload_settings (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    allowed_extensions VARCHAR(255) NOT NULL DEFAULT 'pdf,png,jpg,jpeg,mp4,mov,docx,xlsx,txt,csv',
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
