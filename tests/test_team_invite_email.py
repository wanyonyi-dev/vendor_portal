import unittest
import re
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet

from app import create_app
from app.config import TestConfig
from app.extensions import db
from app.models import AuthToken, MailSettings, User, Vendor, utcnow
from app.security import check_password, encrypt, hash_password


class TeamInviteEmailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)
        cls.app.config["FIELD_ENCRYPTION_KEY"] = Fernet.generate_key().decode()

    def setUp(self):
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()

        self.vendor = Vendor(name="Summit Engineering Limited", tax_pin="P444444444D")
        db.session.add(self.vendor)
        db.session.flush()

        self.vendor_admin = User(
            vendor_id=self.vendor.id,
            email="lead@summit.com",
            password_hash=hash_password("LeadPass123!"),
            role="vendor_admin",
            first_name="Lead",
            last_name="Admin",
        )
        db.session.add(self.vendor_admin)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def test_invite_and_resend_send_themed_html_email_using_saved_mail_settings(self):
        db.session.add(MailSettings(
            id=1,
            smtp_host="smtp.saved.example.com",
            smtp_port=587,
            smtp_username="mailer@saved.example.com",
            smtp_password_encrypted=encrypt("saved-smtp-secret"),
            smtp_starttls=True,
            smtp_ssl=False,
            mail_from="Saved Portal <noreply@saved.example.com>",
        ))
        db.session.commit()

        client = self.app.test_client()
        client.post("/auth/login", data={"email": "lead@summit.com", "password": "LeadPass123!"})

        sent_messages = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=15):
                self.host = host
                self.port = port

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def starttls(self, context=None):
                pass

            def login(self, user, password):
                self.logged_in = (user, password)

            def send_message(self, message):
                sent_messages.append((self.host, self.port, self.logged_in, message))

        with patch("app.services.mailer.smtplib.SMTP", FakeSMTP):
            resp = client.post(
                "/vendor/team/invite",
                data={
                    "first_name": "James",
                    "last_name": "Wanyonyi",
                    "email": "james@summit.com",
                    "role": "vendor_user",
                },
                follow_redirects=True,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertIn(b"Invitation emailed to james@summit.com.", resp.data)
            self.assertIn(b"Resend invite", resp.data)

            invited = User.query.filter_by(email="james@summit.com").first()
            self.assertIsNotNone(invited)
            first_token_count = AuthToken.query.filter_by(user_id=invited.id, purpose="invite", used_at=None).count()
            self.assertEqual(first_token_count, 1)

            resend_resp = client.post(
                f"/vendor/team/{invited.id}",
                data={"action": "resend_invite"},
                follow_redirects=True,
            )
            self.assertEqual(resend_resp.status_code, 200)
            self.assertIn(b"Invitation emailed to james@summit.com.", resend_resp.data)

        self.assertEqual(len(sent_messages), 2)
        for host, port, creds, msg in sent_messages:
            self.assertEqual(host, "smtp.saved.example.com")
            self.assertEqual(port, 587)
            self.assertEqual(creds, ("mailer@saved.example.com", "saved-smtp-secret"))
            self.assertEqual(msg["From"], "Saved Portal <noreply@saved.example.com>")
            self.assertEqual(msg["To"], "james@summit.com")
            html_part = msg.get_body(preferencelist=("html",))
            self.assertIsNotNone(html_part)
            html = html_part.get_content()
            self.assertIn("Team invitation", html)
            self.assertIn("Accept invitation", html)
            self.assertIn("/auth/invite/", html)

    def test_staff_status_profile_role_toggle_logout_all_and_reset_email(self):
        db.session.add(MailSettings(
            id=1,
            smtp_host="smtp.saved.example.com",
            smtp_port=587,
            smtp_username="mailer@saved.example.com",
            smtp_password_encrypted=encrypt("saved-smtp-secret"),
            smtp_starttls=True,
            smtp_ssl=False,
            mail_from="Saved Portal <noreply@saved.example.com>",
        ))
        db.session.commit()

        client = self.app.test_client()
        client.post("/auth/login", data={"email": "lead@summit.com", "password": "LeadPass123!"})

        sent_messages = []

        class FakeSMTP:
            def __init__(self, host, port, timeout=15):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def starttls(self, context=None):
                pass

            def login(self, user, password):
                pass

            def send_message(self, message):
                sent_messages.append(message)

        with patch("app.services.mailer.smtplib.SMTP", FakeSMTP):
            invite_resp = client.post(
                "/vendor/team/invite",
                data={"first_name": "Jane", "last_name": "Doe", "email": "jane@summit.com", "role": "vendor_user"},
                follow_redirects=True,
            )
            self.assertIn(b"Pending invite", invite_resp.data)

            staff = User.query.filter_by(email="jane@summit.com").first()
            self.assertEqual(staff.session_version, 0)

            # Edit name
            client.post(
                f"/vendor/team/{staff.id}",
                data={"action": "profile", "first_name": "Janet", "last_name": "Wanjiku"},
                follow_redirects=True,
            )
            db.session.refresh(staff)
            self.assertEqual(staff.full_name, "Janet Wanjiku")

            # Promote to admin then demote back to user
            client.post(f"/vendor/team/{staff.id}", data={"action": "role", "role": "vendor_admin"})
            db.session.refresh(staff)
            self.assertEqual(staff.role, "vendor_admin")

            client.post(f"/vendor/team/{staff.id}", data={"action": "role", "role": "vendor_user"})
            db.session.refresh(staff)
            self.assertEqual(staff.role, "vendor_user")

            # Sign out everywhere bumps session_version
            client.post(f"/vendor/team/{staff.id}", data={"action": "logout_all"})
            db.session.refresh(staff)
            self.assertEqual(staff.session_version, 1)

            # Reset password sends themed HTML reset email
            reset_resp = client.post(
                f"/vendor/team/{staff.id}",
                data={"action": "reset"},
                follow_redirects=True,
            )
            self.assertIn(b"Password reset email sent to jane@summit.com.", reset_resp.data)

        self.assertEqual(len(sent_messages), 2)
        reset_html = sent_messages[1].get_body(preferencelist=("html",)).get_content()
        self.assertIn("Reset your password", reset_html)
        self.assertIn("/auth/reset/", reset_html)

    def test_forgot_password_sends_themed_one_hour_email_and_rejects_expired_or_reused_links(self):
        from app.services.branding import email_theme

        theme = email_theme()
        theme["portal_name"] = "Summit Supplier Workspace"
        sent = []
        client = self.app.test_client()

        with patch("app.accounts.email_theme", return_value=theme), patch(
            "app.accounts.send_mail",
            side_effect=lambda to, subject, body, html_body=None: sent.append(
                (to, subject, body, html_body)
            ) or True,
        ):
            response = client.post(
                "/auth/forgot",
                data={"email": self.vendor_admin.email},
                follow_redirects=True,
            )

            self.assertEqual(response.status_code, 200)
            self.assertIn(b"If that email is registered", response.data)
            self.assertEqual(len(sent), 1)
            recipient, subject, body, html = sent[0]
            self.assertEqual(recipient, self.vendor_admin.email)
            self.assertIn("Summit Supplier Workspace", subject)
            self.assertIn("valid 1 hour", body)
            self.assertIn("Summit Supplier Workspace", html)
            self.assertIn("In 1 hour", html)
            self.assertIn("Set new password", html)

            match = re.search(r"https?://[^\s]+(/auth/reset/[A-Za-z0-9_-]+)", body)
            self.assertIsNotNone(match)
            reset_path = match.group(1)
            token = AuthToken.query.filter_by(
                user_id=self.vendor_admin.id, purpose="reset", used_at=None
            ).one()
            remaining = token.expires_at - utcnow()
            self.assertGreater(remaining, timedelta(minutes=59))
            self.assertLessEqual(remaining, timedelta(hours=1))

            first_use = client.post(
                reset_path,
                data={"password": "NewPass456!", "confirm": "NewPass456!"},
            )
            self.assertEqual(first_use.status_code, 302)
            db.session.refresh(token)
            self.assertIsNotNone(token.used_at)
            self.assertTrue(check_password("NewPass456!", self.vendor_admin.password_hash))
            password_hash_after_success = self.vendor_admin.password_hash

            reused = client.post(
                reset_path,
                data={"password": "AnotherPass789!", "confirm": "AnotherPass789!"},
            )
            self.assertEqual(reused.status_code, 302)
            self.assertEqual(self.vendor_admin.password_hash, password_hash_after_success)

            client.post("/auth/forgot", data={"email": self.vendor_admin.email})
            expired_match = re.search(r"https?://[^\s]+(/auth/reset/[A-Za-z0-9_-]+)", sent[-1][2])
            self.assertIsNotNone(expired_match)
            expired_token = AuthToken.query.filter_by(
                user_id=self.vendor_admin.id, purpose="reset", used_at=None
            ).one()
            expired_token.expires_at = utcnow() - timedelta(seconds=1)
            db.session.commit()

            expired = client.post(
                expired_match.group(1),
                data={"password": "ExpiredPass123!", "confirm": "ExpiredPass123!"},
            )
            self.assertEqual(expired.status_code, 302)
            self.assertEqual(self.vendor_admin.password_hash, password_hash_after_success)


if __name__ == "__main__":
    unittest.main()
