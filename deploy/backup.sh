#!/usr/bin/env bash
# Nightly backup: database dump + uploaded documents. Put in cron:  15 2 * * * /srv/vendor-portal/deploy/backup.sh
set -euo pipefail
DEST=${BACKUP_DIR:-/var/backups/vendor-portal}; STAMP=$(date +%F)
mkdir -p "$DEST"
mysqldump --single-transaction --routines "${DB_NAME:-bylon_vendor_portal}" | gzip > "$DEST/db-$STAMP.sql.gz"
tar -czf "$DEST/files-$STAMP.tar.gz" -C "${STORAGE_DIR:-/var/lib/vendor-portal/storage}" .
find "$DEST" -type f -mtime +30 -delete
