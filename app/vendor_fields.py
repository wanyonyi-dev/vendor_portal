"""Fields collected for a vendor profile."""

VENDOR_FIELD_GROUPS = (
    ("Business details", (
        ("trading_name", "Trading name", "text"),
        ("registration_number", "Business registration number", "text"),
        ("vendor_code", "Vendor reference", "text"),
        ("category", "Goods or services category", "text"),
        ("business_type", "Business type", "text"),
        ("website", "Website", "url"),
    )),
    ("Contacts", (
        ("contact_name", "Primary contact name", "text"),
        ("contact_email", "Primary contact email", "email"),
        ("alternate_contact", "Alternate contact name", "text"),
        ("alternate_email", "Alternate contact email", "email"),
        ("alternate_phone", "Alternate contact phone", "tel"),
    )),
    ("Address details", (
        ("city", "City or town", "text"),
        ("region", "County or region", "text"),
        ("postal_code", "Postal code", "text"),
        ("country", "Country", "text"),
        ("billing_address", "Billing address", "text"),
        ("delivery_address", "Delivery address", "text"),
    )),
    ("Tax and compliance", (
        ("vat_number", "VAT registration number", "text"),
        ("tax_status", "Tax status", "text"),
        ("licence_number", "Licence number", "text"),
        ("compliance_reference", "Compliance certificate reference", "text"),
    )),
    ("Payment details", (
        ("currency", "Payment currency", "text"),
        ("payment_terms", "Payment terms", "text"),
        ("payment_method", "Preferred payment method", "text"),
    )),
    ("Additional information", (("notes", "Notes", "textarea"),)),
)


def vendor_details_from_form(form):
    details = {}
    for _, fields in VENDOR_FIELD_GROUPS:
        for key, label, kind in fields:
            value = form.get(key, "").strip()
            if len(value) > (4000 if kind == "textarea" else 255):
                raise ValueError(f"{label} is too long.")
            if value:
                details[key] = value
    return details
