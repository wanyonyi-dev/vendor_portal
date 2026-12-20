import unittest
from datetime import date
from decimal import Decimal

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import (
    LPO,
    LPOItem,
    User,
    Vendor,
    VendorDocument,
    VendorDocumentExtraction,
    VendorDocumentItem,
    VendorPayment,
)
from app.security import hash_password
from app.services.reconciliation import invoice_payment_summary, lpo_match_summary, vendor_invoice_aging


class ReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.vendor = Vendor(name="Supply Co", tax_pin="P333333333C")
        db.session.add(self.vendor)
        db.session.flush()

        self.admin = User(
            email="super@example.com",
            password_hash=hash_password("AdminPass123!"),
            role="super_admin",
        )
        self.user = User(
            vendor_id=self.vendor.id,
            email="user@supply.com",
            password_hash=hash_password("UserPass123!"),
            role="vendor_user",
        )
        db.session.add_all([self.admin, self.user])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_three_way_match_detects_matched_and_overbilled_states(self):
        lpo = LPO(vendor_id=self.vendor.id, number="LPO-300", currency="KES", total_amount=Decimal("2000.00"))
        lpo.items.append(LPOItem(
            line_number=1, item_code="ITEM-1", description="Printer Paper",
            quantity=Decimal("10"), unit_price=Decimal("200.00"), line_total=Decimal("2000.00"),
        ))
        db.session.add(lpo)
        db.session.flush()

        dn = VendorDocument(
            vendor_id=self.vendor.id, lpo_id=lpo.id, document_type="Delivery note",
            original_filename="dn.pdf", stored_file="dn.pdf",
        )
        inv = VendorDocument(
            vendor_id=self.vendor.id, lpo_id=lpo.id, document_type="Invoice",
            original_filename="inv.pdf", stored_file="inv.pdf",
        )
        db.session.add_all([dn, inv])
        db.session.flush()

        dn_ext = VendorDocumentExtraction(document_id=dn.id, document_type="delivery_note", document_number="DN-300")
        dn_ext.items.append(VendorDocumentItem(
            line_no=1, item_code="ITEM-1", description="Printer Paper", quantity=Decimal("10"),
        ))
        inv_ext = VendorDocumentExtraction(
            document_id=inv.id, document_type="invoice", document_number="INV-300", total_amount=Decimal("2000.00"),
        )
        inv_ext.items.append(VendorDocumentItem(
            line_no=1, item_code="ITEM-1", description="Printer Paper",
            quantity=Decimal("10"), unit_price=Decimal("200.00"), line_total=Decimal("2000.00"),
        ))
        db.session.add_all([dn_ext, inv_ext])
        db.session.commit()

        matched = lpo_match_summary(lpo)
        self.assertEqual(matched["status"], "Matched")
        self.assertEqual(matched["remaining_amount"], Decimal("0.00"))
        self.assertEqual(matched["line_comparisons"][0]["status"], "Matched")

        # Increasing invoiced quantity above LPO quantity triggers Over-billed.
        inv_ext.items[0].quantity = Decimal("12")
        inv_ext.total_amount = Decimal("2400.00")
        db.session.commit()
        over = lpo_match_summary(lpo)
        self.assertEqual(over["status"], "Over-billed")
        self.assertEqual(over["line_comparisons"][0]["status"], "Over-billed")

    def test_invoice_payment_summary_and_dynamics_auto_invoiced(self):
        lpo = LPO(vendor_id=self.vendor.id, number="LPO-301", currency="KES", total_amount=Decimal("1000.00"))
        db.session.add(lpo)
        db.session.flush()

        inv = VendorDocument(
            vendor_id=self.vendor.id, lpo_id=lpo.id, document_type="Invoice",
            reference="INV-301", original_filename="inv301.pdf", stored_file="inv301.pdf",
        )
        db.session.add(inv)
        db.session.flush()
        db.session.add(VendorDocumentExtraction(
            document_id=inv.id, document_type="invoice", document_number="INV-301", total_amount=Decimal("1000.00"),
        ))
        db.session.commit()

        self.assertEqual(invoice_payment_summary(inv)["status"], "Unpaid")

        self.app.config["DYNAMICS_WEBHOOK_TOKEN"] = "secret-token"
        client = self.app.test_client()
        headers = {"Authorization": "Bearer secret-token"}

        # Partial payment -> Partially Paid, status stays New.
        r1 = client.post("/api/integrations/dynamics/payments", headers=headers, json={
            "event_id": "pay-1", "vendor_tax_pin": self.vendor.tax_pin,
            "payment_number": "PAY-1", "invoice_reference": "INV-301", "amount": "400.00",
        })
        self.assertEqual(r1.status_code, 202)
        db.session.refresh(inv)
        partial = invoice_payment_summary(inv)
        self.assertEqual(partial["status"], "Partially Paid")
        self.assertEqual(partial["remaining_balance"], Decimal("600.00"))
        self.assertEqual(inv.status, "New")

        # Final payment -> Paid and document status advances to Invoiced.
        r2 = client.post("/api/integrations/dynamics/payments", headers=headers, json={
            "event_id": "pay-2", "vendor_tax_pin": self.vendor.tax_pin,
            "payment_number": "PAY-2", "invoice_reference": "INV-301", "amount": "600.00",
        })
        self.assertEqual(r2.status_code, 202)
        db.session.refresh(inv)
        paid = invoice_payment_summary(inv)
        self.assertEqual(paid["status"], "Paid")
        self.assertEqual(paid["remaining_balance"], Decimal("0.00"))
        self.assertEqual(inv.status, "Invoiced")

        # LPO detail, payments list & document detail pages render cleanly with the new cards.
        client.post("/auth/login", data={"email": "user@supply.com", "password": "UserPass123!"})
        self.assertEqual(client.get(f"/lpos/{lpo.id}").status_code, 200)
        self.assertEqual(client.get("/payments").status_code, 200)
        self.assertEqual(client.get(f"/documents/{inv.id}").status_code, 200)

    def test_vendor_invoice_aging_buckets_and_remittance_advice(self):
        lpo = LPO(vendor_id=self.vendor.id, number="LPO-AGE-1", currency="KES")
        db.session.add(lpo)
        db.session.flush()

        def make_invoice(num, doc_date, total, status="New"):
            doc = VendorDocument(
                vendor_id=self.vendor.id, lpo_id=lpo.id, document_type="Invoice",
                reference=num, original_filename=f"{num}.pdf", stored_file=f"{num}.pdf", status=status,
            )
            db.session.add(doc)
            db.session.flush()
            db.session.add(VendorDocumentExtraction(
                document_id=doc.id, document_type="invoice", document_number=num,
                document_date=doc_date, total_amount=Decimal(total),
            ))
            return doc

        inv_15 = make_invoice("INV-15D", date(2026, 12, 5), "1000.00")
        inv_45 = make_invoice("INV-45D", date(2026, 11, 5), "2500.00")
        inv_75 = make_invoice("INV-75D", date(2026, 10, 6), "3000.00")
        inv_110 = make_invoice("INV-110D", date(2026, 9, 1), "4000.00")
        inv_paid = make_invoice("INV-PAID", date(2026, 10, 1), "500.00")
        make_invoice("INV-REJ", date(2026, 9, 1), "900.00", status="Rejected")

        # Partial payment on inv_45 (500 paid -> 2000 due) and full payment on inv_paid.
        pay_partial = VendorPayment(
            vendor_id=self.vendor.id, invoice_document_id=inv_45.id, payment_number="PAY-45",
            invoice_reference="INV-45D", amount=Decimal("500.00"), withholding_amount=Decimal("25.00"),
            bank_charges=Decimal("10.00"), net_amount=Decimal("465.00"),
            payment_date=date(2026, 11, 20), posting_date=date(2026, 11, 20),
            payment_method="Bank transfer", bank_reference="BNK-45",
        )
        pay_full = VendorPayment(
            vendor_id=self.vendor.id, invoice_document_id=inv_paid.id, payment_number="PAY-FULL",
            invoice_reference="INV-PAID", amount=Decimal("500.00"),
        )
        db.session.add_all([pay_partial, pay_full])
        db.session.commit()

        aging = vendor_invoice_aging(self.vendor.id, as_of=date(2026, 12, 20))
        kes = aging["summary"]["KES"]
        self.assertEqual(kes["0-30"], Decimal("1000.00"))
        self.assertEqual(kes["31-60"], Decimal("2000.00"))
        self.assertEqual(kes["61-90"], Decimal("3000.00"))
        self.assertEqual(kes["90+"], Decimal("4000.00"))
        self.assertEqual(kes["total"], Decimal("10000.00"))
        self.assertEqual(kes["count"], 4)

        client = self.app.test_client()
        client.post("/auth/login", data={"email": "user@supply.com", "password": "UserPass123!"})

        aging_resp = client.get("/aging?as_of=2026-12-20")
        self.assertEqual(aging_resp.status_code, 200)
        self.assertIn(b"INV-110D", aging_resp.data)
        self.assertNotIn(b"INV-PAID", aging_resp.data)
        self.assertNotIn(b"INV-REJ", aging_resp.data)

        remit_resp = client.get(f"/payments/{pay_partial.id}/remittance")
        self.assertEqual(remit_resp.status_code, 200)
        self.assertIn(b"Payment Remittance Advice", remit_resp.data)
        self.assertIn(b"PAY-45", remit_resp.data)
        self.assertIn(b"BNK-45", remit_resp.data)
        self.assertIn(b"465.00", remit_resp.data)

        # Server-side structured PDF downloads for remittance, aging, and statement.
        import pymupdf
        for url, expected_text in (
            (f"/payments/{pay_partial.id}/remittance/pdf", "PAY-45"),
            ("/aging/pdf?as_of=2026-12-20", "INV-110D"),
            ("/statements/pdf", "INV-45D"),
        ):
            pdf_resp = client.get(url)
            self.assertEqual(pdf_resp.status_code, 200)
            self.assertEqual(pdf_resp.mimetype, "application/pdf")
            self.assertTrue(pdf_resp.data.startswith(b"%PDF-"))
            with pymupdf.open(stream=pdf_resp.data, filetype="pdf") as pdf_doc:
                text = "\n".join(pg.get_text("text") for pg in pdf_doc)
            self.assertIn(expected_text, text)
            self.assertNotIn("127.0.0.1", text)

        # Other vendor cannot access this payment's remittance advice.
        client.post("/auth/logout")
        other_vendor = Vendor(name="Other Co", tax_pin="P999999999Z")
        db.session.add(other_vendor)
        db.session.flush()
        other_user = User(
            vendor_id=other_vendor.id, email="other@other.com",
            password_hash=hash_password("OtherPass123!"), role="vendor_user",
        )
        db.session.add(other_user)
        db.session.commit()

        other_client = self.app.test_client()
        other_client.post("/auth/login", data={"email": "other@other.com", "password": "OtherPass123!"})
        self.assertEqual(other_client.get(f"/payments/{pay_partial.id}/remittance").status_code, 404)


if __name__ == "__main__":
    unittest.main()
