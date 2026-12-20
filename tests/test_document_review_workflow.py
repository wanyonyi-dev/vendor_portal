import os
import unittest
from decimal import Decimal

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import (
    LPO,
    PortalNotification,
    User,
    Vendor,
    VendorDocument,
    VendorDocumentExtraction,
)
from app.security import hash_password
from app.services.document_extraction import process_document


class DocumentReviewWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.vendor_a = Vendor(name="Vendor Alpha", tax_pin="P111111111A")
        self.vendor_b = Vendor(name="Vendor Beta", tax_pin="P222222222B")
        db.session.add_all([self.vendor_a, self.vendor_b])
        db.session.flush()

        self.super_admin = User(
            email="admin@example.com",
            password_hash=hash_password("AdminPass123!"),
            role="super_admin",
            first_name="Super",
            last_name="Admin",
        )
        self.vendor_user = User(
            vendor_id=self.vendor_a.id,
            email="vendor@alpha.com",
            password_hash=hash_password("VendorPass123!"),
            role="vendor_user",
            first_name="Alpha",
            last_name="User",
        )
        db.session.add_all([self.super_admin, self.vendor_user])
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def _login(self, client, email, password):
        return client.post("/auth/login", data={"email": email, "password": password}, follow_redirects=False)

    def test_duplicate_invoice_detection_flags_needs_review_and_ignores_rejected(self):
        os.makedirs(os.path.join(self.app.config["STORAGE_DIR"], str(self.vendor_a.id), "uploads"), exist_ok=True)
        with open(os.path.join("samples", "INV-1001.pdf"), "rb") as src:
            pdf_bytes = src.read()

        p1 = os.path.join(self.app.config["STORAGE_DIR"], str(self.vendor_a.id), "uploads", "dup1.pdf")
        p2 = os.path.join(self.app.config["STORAGE_DIR"], str(self.vendor_a.id), "uploads", "dup2.pdf")
        with open(p1, "wb") as f1, open(p2, "wb") as f2:
            f1.write(pdf_bytes)
            f2.write(pdf_bytes)

        doc1 = VendorDocument(
            vendor_id=self.vendor_a.id,
            document_type="Invoice",
            original_filename="inv1.pdf",
            stored_file="uploads/dup1.pdf",
        )
        db.session.add(doc1)
        db.session.flush()
        process_document(doc1, self.vendor_a, self.vendor_user.id)
        db.session.commit()
        self.assertEqual(doc1.extraction_status, "Extracted")

        doc2 = VendorDocument(
            vendor_id=self.vendor_a.id,
            document_type="Invoice",
            original_filename="inv2.pdf",
            stored_file="uploads/dup2.pdf",
        )
        db.session.add(doc2)
        db.session.flush()
        parsed2 = process_document(doc2, self.vendor_a, self.vendor_user.id)
        db.session.commit()
        self.assertEqual(doc2.extraction_status, "Needs review")
        self.assertTrue(any("Duplicate invoice number" in w for w in parsed2.warnings))

        # Rejected first invoice should no longer count as an active duplicate.
        doc1.status = "Rejected"
        db.session.delete(doc2.extraction)
        doc2.extraction = None
        parsed2_retry = process_document(doc2, self.vendor_a, self.vendor_user.id)
        db.session.commit()
        self.assertEqual(doc2.extraction_status, "Extracted")
        self.assertFalse(any("Duplicate invoice number" in w for w in parsed2_retry.warnings))

    def test_manual_extraction_edit_creates_and_updates_items_and_locks_when_invoiced(self):
        doc = VendorDocument(
            vendor_id=self.vendor_a.id,
            document_type="Invoice",
            original_filename="scanned.pdf",
            stored_file="missing.pdf",
            extraction_status="Failed",
        )
        db.session.add(doc)
        db.session.commit()

        client = self.app.test_client()
        self._login(client, "vendor@alpha.com", "VendorPass123!")

        resp = client.post(
            f"/documents/{doc.id}",
            data={
                "action": "save_extraction",
                "document_number": "INV-MANUAL-1",
                "document_date": "2026-12-19",
                "counterparty_pin": "p999999999z",
                "total_amount": "1500.00",
                "item_code": ["SKU-1", ""],
                "item_description": ["Surgical Gloves", "Delivery Fee"],
                "item_quantity": ["10", "1"],
                "item_unit": ["Box", "Trip"],
                "item_unit_price": ["120.00", "300.00"],
                "item_discount": ["", ""],
                "item_tax": ["", ""],
                "item_line_total": ["", ""],
                "item_class_hint": ["", ""],
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)

        db.session.refresh(doc)
        self.assertEqual(doc.extraction_status, "Extracted")
        self.assertEqual(doc.extraction.document_number, "INV-MANUAL-1")
        self.assertEqual(doc.extraction.counterparty_pin, "P999999999Z")
        self.assertEqual(doc.extraction.total_amount, Decimal("1500.00"))
        self.assertEqual(len(doc.extraction.items), 2)
        self.assertEqual(doc.extraction.items[0].line_total, Decimal("1200.00"))

        # Invoiced documents are locked against edits by vendor users.
        doc.status = "Invoiced"
        db.session.commit()
        locked_resp = client.post(
            f"/documents/{doc.id}",
            data={"action": "save_extraction", "document_number": "INV-TAMPER"},
            follow_redirects=True,
        )
        self.assertIn(b"locked", locked_resp.data)
        db.session.refresh(doc)
        self.assertEqual(doc.extraction.document_number, "INV-MANUAL-1")

    def test_admin_document_queue_and_rejection_reason_notification(self):
        lpo = LPO(vendor_id=self.vendor_b.id, number="LPO-B-100")
        db.session.add(lpo)
        db.session.flush()

        doc_a = VendorDocument(
            vendor_id=self.vendor_a.id,
            document_type="Invoice",
            original_filename="alpha_inv.pdf",
            stored_file="a.pdf",
            extraction_status="Needs review",
        )
        doc_b = VendorDocument(
            vendor_id=self.vendor_b.id,
            lpo_id=lpo.id,
            document_type="Delivery note",
            original_filename="beta_dn.pdf",
            stored_file="b.pdf",
            extraction_status="Extracted",
        )
        db.session.add_all([doc_a, doc_b])
        db.session.flush()
        db.session.add(VendorDocumentExtraction(
            document_id=doc_a.id,
            document_type="invoice",
            document_number="INV-ALPHA-1",
            total_amount=Decimal("2500.00"),
        ))
        db.session.commit()

        client = self.app.test_client()
        self._login(client, "admin@example.com", "AdminPass123!")

        queue_resp = client.get("/admin/documents?extraction_status=Needs+review")
        self.assertEqual(queue_resp.status_code, 200)
        self.assertIn(b"alpha_inv.pdf", queue_resp.data)
        self.assertNotIn(b"beta_dn.pdf", queue_resp.data)

        # Rejecting without a reason must fail and keep status unchanged.
        no_reason = client.post(
            f"/admin/documents/{doc_a.id}",
            data={"status": "Rejected", "reason": ""},
            follow_redirects=True,
        )
        self.assertIn(b"Enter a reason", no_reason.data)
        db.session.refresh(doc_a)
        self.assertEqual(doc_a.status, "New")

        # Rejecting with a reason updates status, logs reason, and notifies vendor user.
        with_reason = client.post(
            f"/admin/documents/{doc_a.id}",
            data={"status": "Rejected", "reason": "Missing signed stamp on page 2"},
            follow_redirects=True,
        )
        self.assertEqual(with_reason.status_code, 200)
        db.session.refresh(doc_a)
        self.assertEqual(doc_a.status, "Rejected")
        self.assertTrue(any("Missing signed stamp on page 2" in log.message for log in doc_a.logs))

        notif = PortalNotification.query.filter_by(user_id=self.vendor_user.id, kind="document_status").first()
        self.assertIsNotNone(notif)
        self.assertIn("Missing signed stamp on page 2", notif.message)
        self.assertEqual(notif.target_url, f"/documents/{doc_a.id}")


if __name__ == "__main__":
    unittest.main()
