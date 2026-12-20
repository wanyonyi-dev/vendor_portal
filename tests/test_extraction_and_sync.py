import json
import os
import unittest
from decimal import Decimal

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import Vendor, VendorDocument, VendorDocumentExtraction
from app.services import extraction


class ExtractionAndSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.vendor = Vendor(name="Acme Supplies", tax_pin="P000000000A")
        db.session.add(self.vendor)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_normalise_config_supports_default_config_json(self):
        with open(os.path.join("resources", "default.config.json"), encoding="utf-8") as fh:
            raw = json.load(fh)
        cfg = extraction.normalise_config(raw)
        mp = cfg["items"]["head_mapping"]
        self.assertEqual(mp["class_code"], ["HS Code", "HSCode", "Class Code"])
        self.assertEqual(mp["discount_amount"], ["Disc", "Discount", "Discount Amount"])
        self.assertEqual(mp["tax_amount"], ["Tax", "Taxes", "VAT", "VAT Amt", "Tax Amount"])
        self.assertEqual(mp["amount"], ["Total", "Line Total", "Amount", "Amt", "Net Amount"])
        self.assertIn("payments", cfg["sections"])
        self.assertTrue(cfg["ignore_lines"])

    def test_extract_document_date_named_months_and_inline_priority(self):
        cfg = extraction.normalise_config({})
        text = "Invoice No: INV-2025\nInvoice Date: 16-Jul-2025\nDue Date: 30-Jul-2025\n"
        self.assertEqual(extraction.extract_document_date(text, cfg), "2025-07-16")
        self.assertEqual(extraction.extract_dates(text), ["2025-07-16", "2025-07-30"])

        text_block = "Invoice Date\nJuly 5, 2025\n"
        self.assertEqual(extraction.extract_document_date(text_block, cfg), "2025-07-05")

        text_short_yr = "Date: 09/02/25\n"
        self.assertEqual(extraction.extract_document_date(text_short_yr, cfg), "2025-02-09")

    def test_map_columns_prefers_exact_match_over_partial_substring(self):
        cfg = extraction.normalise_config({})
        header = ["Description", "Qty", "Unit Price", "Taxable Amount", "Amount"]
        colmap = extraction._map_columns(header, cfg["items"]["head_mapping"])
        self.assertEqual(colmap["unit_price"], 2)
        self.assertEqual(colmap["amount"], 4)

    def test_parse_rows_ignores_noise_sections_and_non_grand_totals(self):
        with open(os.path.join("resources", "default.config.json"), encoding="utf-8") as fh:
            cfg = extraction.normalise_config(json.load(fh))
        chunk = [
            ["Page: 1 / 1"],
            ["Description", "Qty", "Rate", "Amt"],
            ["Total Protein", "1", "800.00", "800.00"],
            ["Credit Adjustment", "1", "-100.00", "-100.00"],
            ["Subtotal: 700.00"],
            ["VAT Total: 112.00"],
            ["Grand Total: 812.00"],
            ["Total Paid: 0.00"],
            ["Payment History"],
            ["1", "2025-07-16", "MPESA", "REF1", "812.00"],
        ]
        doc = extraction.parse_rows([chunk], cfg, own_pin=self.vendor.tax_pin, document_type="credit_note")
        self.assertEqual(len(doc.lines), 2)
        self.assertEqual(doc.lines[0].name, "Total Protein")
        self.assertEqual(doc.lines[1].unit_price, Decimal("-100.00"))
        self.assertEqual(doc.total, Decimal("812.00"))

    def test_parse_rows_handles_tax_inclusive_line_totals_with_document_vat(self):
        cfg = extraction.normalise_config({})
        chunk = [
            ["Items", "Unit price", "Quantity", "Discount", "Total"],
            ["PU FOAM - UNIVERSAL PU FOAM 750ML 900G", "KES301.72", "120.00 Pcs", "KES0.00", "KES41,999.42"],
            ["001514 - AIR STAPLER PINS 80/16mm", "KES521.55", "16.00 Pkts", "KES0.00", "KES9,679.97"],
            ["001246 - P040235P Circular Saw", "KES7,550.00", "3.00 Pcs", "KES0.00", "KES26,274.00"],
            ["Subtotal", "KES67,201.20"],
            ["VAT 16% (16.00%)", "KES10,752.19"],
            ["Total", "KES77,953.39"],
        ]
        doc = extraction.parse_rows([chunk], cfg, own_pin=self.vendor.tax_pin, document_type="invoice")
        doc.document_number = "INV00161"
        doc.warnings = [w for w in doc.warnings if not w.startswith("Document reference number")]
        self.assertEqual(len(doc.lines), 3)
        self.assertEqual(doc.warnings, [])
        self.assertEqual(doc.lines[0].tax_rate, Decimal("16.00"))
        self.assertEqual(doc.lines[0].tax_amount, Decimal("5793.02"))
        self.assertEqual(doc.total, Decimal("77953.39"))

    def test_sample_pdfs_extract_cleanly(self):
        expected = {
            "INV-1001.pdf": ("INV-1001", Decimal("4720.00"), 4),
            "INV-1002.pdf": ("INV-1002", Decimal("19452.00"), 3),
            "INV-1003.pdf": ("INV-1003", Decimal("3200.00"), 2),
        }
        for filename, (num, total, line_count) in expected.items():
            res = extraction.extract(os.path.join("samples", filename), self.vendor, "Invoice")
            self.assertEqual(res.document_number, num)
            self.assertEqual(res.total, total)
            self.assertEqual(len(res.lines), line_count)
            self.assertEqual(res.warnings, [])

    def test_find_invoice_matches_extracted_document_number(self):
        doc = VendorDocument(
            vendor_id=self.vendor.id,
            document_type="Invoice",
            reference=None,
            original_filename="scan_upload.pdf",
            stored_file="abc123.pdf",
        )
        db.session.add(doc)
        db.session.flush()
        db.session.add(VendorDocumentExtraction(
            document_id=doc.id,
            document_type="invoice",
            document_number="INV-9901",
        ))
        db.session.commit()

        matched = VendorDocument.find_invoice(self.vendor.id, "INV-9901")
        self.assertIsNotNone(matched)
        self.assertEqual(matched.id, doc.id)

    def test_dynamics_lpo_and_payment_webhooks_link_extracted_invoice(self):
        self.app.config["DYNAMICS_WEBHOOK_TOKEN"] = "test-dynamics-secret"
        client = self.app.test_client()
        headers = {"Authorization": "Bearer test-dynamics-secret"}

        lpo_resp = client.post("/api/integrations/dynamics/lpos", headers=headers, json={
            "event_id": "evt-lpo-1",
            "vendor_tax_pin": self.vendor.tax_pin,
            "number": "LPO-500",
            "total_amount": "4720.00",
        })
        self.assertEqual(lpo_resp.status_code, 202)

        doc = VendorDocument(
            vendor_id=self.vendor.id,
            document_type="Invoice",
            reference=None,
            original_filename="uploaded_invoice.pdf",
            stored_file="inv500.pdf",
        )
        db.session.add(doc)
        db.session.flush()
        db.session.add(VendorDocumentExtraction(
            document_id=doc.id,
            document_type="invoice",
            document_number="INV-500",
            total_amount=Decimal("4720.00"),
        ))
        db.session.commit()

        pay_resp = client.post("/api/integrations/dynamics/payments", headers=headers, json={
            "event_id": "evt-pay-1",
            "vendor_tax_pin": self.vendor.tax_pin,
            "payment_number": "PAY-500",
            "invoice_reference": "INV-500",
            "amount": "4720.00",
        })
        self.assertEqual(pay_resp.status_code, 202)


if __name__ == "__main__":
    unittest.main()
