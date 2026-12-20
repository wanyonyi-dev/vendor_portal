-- Run once on an existing bylon_vendor_portal database before deploying the 2FA release.
USE bylon_vendor_portal;

ALTER TABLE users
    ADD COLUMN phone VARCHAR(40) NULL;

ALTER TABLE vendors
    ADD COLUMN two_factor_override VARCHAR(12) NULL,
    ADD COLUMN two_factor_method VARCHAR(10) NULL;

CREATE TABLE two_factor_settings (
    id INT NOT NULL PRIMARY KEY,
    enabled BOOLEAN NOT NULL DEFAULT FALSE,
    method VARCHAR(10) NOT NULL DEFAULT 'email',
    updated_by INT NULL,
    updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP
) ENGINE=InnoDB;

CREATE TABLE auth_otp_challenges (
    id INT NOT NULL AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    challenge_hash CHAR(64) NOT NULL UNIQUE,
    code_hash CHAR(64) NOT NULL,
    method VARCHAR(10) NOT NULL,
    expires_at DATETIME NOT NULL,
    attempts INT NOT NULL DEFAULT 0,
    resends INT NOT NULL DEFAULT 0,
    used_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX ix_auth_otp_challenges_user_id (user_id),
    INDEX ix_auth_otp_challenges_expires_at (expires_at),
    CONSTRAINT fk_auth_otp_challenges_user
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
) ENGINE=InnoDB;
