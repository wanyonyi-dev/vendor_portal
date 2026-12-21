# Vendor document portal

The portal manages multiple vendors. Each vendor has its own profile, team and
documents. A vendor can upload invoices, delivery notes, estimates or quotations,
and other supporting files.

## Features

- Administration for creating and editing vendors
- Vendor profiles with contacts, addresses, tax and payment terms
- Vendor teams and invitations
- Document uploads, downloads and status tracking
- Estimate and quotation PDF uploads with original-file preview and download
- PDF extraction templates, extracted document metadata and line items stored in SQL
- LPO import and document links for invoices, delivery notes, images, videos and supporting files
- Dynamics payment imports linked to invoices uploaded by the matching vendor
- A dashboard and document filters
- Searchable and pageable data tables with CSV, Excel and PDF export
- Configurable portal branding in Portal settings

Documents start with the status New. Vendor administrators can update the status
to In transit, Delivered, Invoiced or Rejected. Uploads are stored under the
vendor ID in the configured storage directory.

Invoices, delivery notes and estimates are uploaded as PDFs. The portal keeps
the original file and extracts document references, dates, PINs, totals and
line items into `vendor_document_extractions` and `vendor_document_items`.
Extraction results, warnings, engine, confidence score and layout fingerprint appear
on the document details page. Administrators can manage vendor-specific or shared
extraction templates under Extraction templates and test a template against a PDF.
The parser tries Tabula and then PyMuPDF's native table detector, so selectable-text
PDFs can be processed even when Java/Tabula cannot read their table. Tabula remains
available for layout-area templates and requires Java 11 or newer. Scanned image-only
PDFs are detected and reported; production OCR still requires an OCR runtime and
language data to be installed and configured.

Administrators can import Dynamics LPO exports under Manage LPOs. Select the
vendor and upload a UTF-8 CSV with a `number` column. Include header columns
such as `order_date`, `delivery_date`, `buyer_name`, `buyer_contact_email`,
`bill_to`, `ship_to`, `currency`, `subtotal`, `tax_amount`,
`total_amount`, `payment_terms`, `status` and `notes`. Add item columns
`item_code`, `item_description`, `quantity`, `unit`, `unit_price`,
`discount_amount`, `tax_rate`, `item_tax_amount`, `line_total`,
`requested_delivery_date` and `received_quantity`. Repeat the LPO number for
each item row. Vendors can view order details and items from the LPOs page.

For an existing database, run `deploy/lpo-schema.sql` once before starting
the updated app. A fresh `init-db` includes the LPO table and link.
Run `deploy/vendor-payments.sql` once to add the posted payments table to an
existing database. Each imported payment must reference an invoice already
uploaded by the selected vendor.

Run `deploy/vendor-extraction.sql` once to add extraction fields, templates and
extracted metadata tables to an existing database. A fresh `init-db` creates them.
Before deploying the layout-aware extraction release to an existing database, also
run `deploy/extraction-layout-fingerprints.sql` once. A fresh `init-db` creates the
fingerprint column automatically.
Run `deploy/vendor-document-logs.sql` once on an existing database to add the
per-document activity history. A fresh `init-db` creates it automatically.
Run `deploy/portal-notifications.sql` once on an existing database to add the
in-app notification table used by the Dynamics payment and purchase-order
webhooks. A fresh `init-db` creates it automatically.
Run `deploy/audit-logs.sql` once on an existing database to add the
super-admin audit log table. A fresh `init-db` creates it automatically.
Repeated failed password or two-factor sign-ins from one IP trigger an email
alert to active super admins after five failures in 15 minutes. Alerts are
listed under **Activity logs → Security** and are limited to one per IP every
30 minutes. Configure the threshold, window and cooldown with
`SECURITY_ALERT_FAILURE_THRESHOLD`, `SECURITY_ALERT_WINDOW_MINUTES` and
`SECURITY_ALERT_COOLDOWN_MINUTES`. Alerts use the configured SMTP settings; if
email delivery is unavailable, the failed alert attempt is recorded in Security
logs and in the application log.
Run `deploy/email-settings.sql` once on an existing database to enable
admin-managed SMTP settings. A fresh `init-db` creates it automatically.
Super admins can edit outgoing SMTP settings from **Email settings**.
Saved values override environment defaults; the SMTP password is encrypted with
`FIELD_ENCRYPTION_KEY`, and the page can send a test message to the admin account.
Use **Revert to environment settings** to remove the database override.
Run `deploy/sms-settings.sql` once on an existing database to enable
admin-managed Onfon SMS settings. A fresh `init-db` creates the table automatically.
Super admins can save the sender ID and API credentials, check account balance,
and send a test SMS to a Kenyan mobile number from **SMS settings**. The API
password is encrypted with `FIELD_ENCRYPTION_KEY`. Environment defaults are
`ONFON_SENDER_ID`, `ONFON_API_USERNAME` and `ONFON_API_PASSWORD`.
Two-factor sign-in can be configured globally or per vendor in the admin
Two-factor authentication page. Email, Onfon SMS, or both can deliver a
six-digit code after password verification. Users needing SMS must add a valid
Kenyan mobile number in My account or on the vendor Team page. Before deploying
to an existing database, run deploy/two-factor-auth.sql and
deploy/two-factor-personal-opt-in.sql once. A fresh init-db creates the required
fields and tables. Enable SMS only after Onfon and affected
user mobile numbers are ready. Users may also opt in for their personal account
from My account when no administrator policy already requires it.

Signed-in sessions end after 30 minutes without user activity. Set
SESSION_IDLE_MINUTES in the environment to change this timeout.

Data listing pages use locally hosted DataTables and Buttons assets for search,
pagination and CSV, Excel and PDF export. Exports include all records in the
current server-side filter scope; action controls are excluded.

## Start with a fresh database

Configure the application environment and point `DATABASE_URL` at a new MySQL
database. From the project directory, install dependencies and initialize it
(or import `deploy/schema.sql` directly into MySQL/MariaDB).

    pip install -r requirements.txt
    flask --app wsgi init-db
    flask --app wsgi create-superadmin
    flask --app wsgi run

Sign in as the super administrator, open Vendors and create the first vendor.
Use Portal settings to configure the name, logo, support email and colors.


