# Dynamics webhook integration

The portal accepts Dynamics events at two HTTPS endpoints:

- `POST /api/integrations/dynamics/lpos`
- `POST /api/integrations/dynamics/payments`

Configure `DYNAMICS_WEBHOOK_TOKEN` on the portal server with a long random secret. Send it on every request as `Authorization: Bearer <token>`. The endpoints return `503` until the server secret is configured and `401` for a missing or incorrect token. Do not put the token in a URL or event body.

For an existing SQL database, apply `deploy/portal-notifications.sql` once before enabling the integration. A fresh database created with `flask --app wsgi init-db` gets the table automatically. Email alerts use the portal's existing SMTP settings; configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS`, and `MAIL_FROM` to send them. Each active user on the matched vendor team receives an in-app notification and an email. Retries with the same Dynamics `ControlNumber` do not create duplicate notifications or emails.

## Vendor routing

Every event must include `vendor_tax_pin` (or `vendor_pin` / `tax_pin`) matching the vendor's Tax ID / PIN in the portal. This routes the event to that vendor's workspace and team.

## Purchase order event

Send a `Purchase order confirmed` event to the LPO endpoint. A top-level event or `{"events": [...]}` batch is accepted. The JSON fields use the portal's LPO import names; camel case and spaces are accepted for common Dynamics fields.

```json
{
  "event_id": "purchase-event-123",
  "vendor_tax_pin": "P000000000D",
  "number": "LPO-1042",
  "external_id": "purchase-order-record-1042",
  "order_date": "2026-12-18",
  "delivery_date": "2027-01-15",
  "description": "Office supplies",
  "currency": "KES",
  "subtotal": "25000.00",
  "tax_amount": "4000.00",
  "total_amount": "29000.00",
  "items": [
    {"line_number": 1, "item_code": "PEN-01", "description": "Pens", "quantity": "100", "unit_price": "250"}
  ]
}
```

Supported LPO fields include `number`, `external_id`, `order_date`, `delivery_date`, `description`, buyer and delivery details, `currency`, amounts, `payment_terms`, `status`, `notes`, and `items`. Each item can include `line_number`, `item_code`, `description`, `quantity`, `unit`, `unit_price`, `discount_amount`, `tax_rate`, `item_tax_amount`, `line_total`, `requested_delivery_date`, and `received_quantity`.

## Posted payment event

Send a `Vendor payment posted` event to the payments endpoint. Each payment event maps to one invoice already uploaded in that vendor's portal. `invoice_reference` must match the uploaded invoice reference or filename.

```json
{
  "event_id": "payment-event-807",
  "vendor_tax_pin": "P000000000D",
  "payment_number": "PAY-807",
  "invoice_reference": "INV-2204",
  "amount": "14500.00",
  "currency": "KES",
  "payment_date": "2026-12-18",
  "posting_date": "2026-12-18",
  "payment_method": "Bank transfer",
  "bank_reference": "BNK-807"
}
```

Supported payment fields include `external_id`, dates, amount, currency, method, status, bank reference, transaction ID, payer/payee, remittance reference, withholding, bank charges, net amount, description, and notes.

Dynamics business-event wrappers with a nested `BusinessEvent`, `payload`, or `data` object are accepted. The portal uses the Finance and Operations `ControlNumber` for retry deduplication, or `event_id` / `request_id` when supplied by a relay. If none is present, it falls back to the purchase order or payment number. The API acknowledges an event after the record and in-app notifications are committed to SQL. It queues SMTP email delivery after the response so a slow mail server does not hold up Dynamics retries.
