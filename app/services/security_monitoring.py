"""Threshold based email alerts for repeated sign-in failures."""
from datetime import timedelta

from sqlalchemy import func, select

from ..extensions import db
from ..models import AuditEvent, User, utcnow
from .mailer import send_mail_batch


FAILURE_ACTIONS = (
    "Sign-in failed",
    "Two-factor verification failed",
    "Two-factor verification expired",
)
ALERT_ACTION = "Repeated failed sign-ins alert"


def alert_repeated_sign_in_failures(app, ip_address):
    """Email active super admins after the configured failure threshold is reached.

    Alert attempts are recorded in the existing audit table and share a cooldown
    per source IP, including when SMTP is temporarily unavailable.
    """
    if not ip_address:
        return

    try:
        now = utcnow()
        threshold = app.config["SECURITY_ALERT_FAILURE_THRESHOLD"]
        window = timedelta(minutes=app.config["SECURITY_ALERT_WINDOW_MINUTES"])
        cooldown = timedelta(minutes=app.config["SECURITY_ALERT_COOLDOWN_MINUTES"])

        with db.engine.connect() as connection:
            failures = connection.scalar(
                select(func.count()).select_from(AuditEvent).where(
                    AuditEvent.category == "Authentication",
                    AuditEvent.action.in_(FAILURE_ACTIONS),
                    AuditEvent.ip_address == ip_address,
                    AuditEvent.occurred_at >= now - window,
                )
            ) or 0
            if failures < threshold:
                return

            recent_alert = connection.scalar(
                select(func.count()).select_from(AuditEvent).where(
                    AuditEvent.category == "Security",
                    AuditEvent.action == ALERT_ACTION,
                    AuditEvent.ip_address == ip_address,
                    AuditEvent.occurred_at >= now - cooldown,
                )
            ) or 0
            if recent_alert:
                return

            recipients = connection.scalars(
                select(User.email).where(
                    User.role == "super_admin",
                    User.is_active_flag.is_(True),
                )
            ).all()

        recipients = sorted({email for email in recipients if email})
        logs_url = f"{app.config['PUBLIC_BASE_URL']}/admin/logs?category=Security"
        body = (
            "The vendor portal detected repeated failed sign-in attempts.\n\n"
            f"Failed attempts from source IP {ip_address}: {failures} within "
            f"{app.config['SECURITY_ALERT_WINDOW_MINUTES']} minutes.\n"
            f"Review the security audit events: {logs_url}\n\n"
            "This alert does not include submitted passwords or one-time codes."
        )
        messages = [
            (recipient, "Vendor portal security alert: repeated sign-in failures", body)
            for recipient in recipients
        ]
        delivered = bool(messages) and send_mail_batch(messages)

        delivery_status = "sent" if delivered else "not sent (email unavailable or unconfigured)"
        with db.engine.begin() as connection:
            connection.execute(AuditEvent.__table__.insert().values(
                occurred_at=now,
                category="Security",
                action=ALERT_ACTION,
                details=(
                    f"Alert {delivery_status}; {failures} failed sign-in attempts from this IP "
                    f"within {app.config['SECURITY_ALERT_WINDOW_MINUTES']} minutes."
                )[:500],
                method="SYSTEM",
                endpoint="security_monitoring",
                path="/admin/logs?category=Security",
                status_code=200 if delivered else 503,
                ip_address=ip_address,
            ))
        if not delivered:
            app.logger.warning(
                "Security alert for repeated sign-in failures from %s was not delivered",
                ip_address,
            )
    except Exception:
        # Monitoring failures must not prevent the original authentication response.
        app.logger.exception("Could not process repeated sign-in failure alert")
