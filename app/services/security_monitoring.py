"""Email alerts for repeated sign-in failures, upload batches, and admin changes."""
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
UPLOAD_BATCH_ACTION = "Vendor upload batch"
UPLOAD_ALERT_ACTION = "Repeated upload batches alert"
ADMIN_CHANGE_ALERT_ACTION = "Sensitive admin change alert"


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


def alert_repeated_upload_batches(app, event, threshold, window_minutes):
    """Alert when one account submits many vendor upload batches in a short window."""
    actor_id = event.get("actor_id")
    if not actor_id:
        return
    try:
        now = utcnow()
        window = timedelta(minutes=window_minutes)
        cooldown = timedelta(minutes=app.config["SECURITY_ALERT_COOLDOWN_MINUTES"])
        with db.engine.connect() as connection:
            batches = connection.scalar(
                select(func.count()).select_from(AuditEvent).where(
                    AuditEvent.category == "Activity",
                    AuditEvent.action == UPLOAD_BATCH_ACTION,
                    AuditEvent.actor_id == actor_id,
                    AuditEvent.occurred_at >= now - window,
                )
            ) or 0
            previous_alert = connection.scalar(
                select(func.count()).select_from(AuditEvent).where(
                    AuditEvent.category == "Security",
                    AuditEvent.action == UPLOAD_ALERT_ACTION,
                    AuditEvent.actor_id == actor_id,
                    AuditEvent.occurred_at >= now - cooldown,
                )
            ) or 0
            if batches < threshold or previous_alert:
                return
            recipients = connection.scalars(
                select(User.email).where(User.role == "super_admin", User.is_active_flag.is_(True))
            ).all()

        details = (
            f"Account {event.get('actor_email') or actor_id} submitted {batches} upload batches "
            f"within {window_minutes} minutes for {event.get('vendor_name') or 'a vendor'}; "
            f"source IP {event.get('ip_address') or 'unknown'}."
        )
        messages = [
            (email, "Vendor portal alert: repeated upload activity",
             "The portal detected repeated upload batches from one account.\n\n"
             f"{details}\n\nReview the security audit events: "
             f"{app.config['PUBLIC_BASE_URL']}/admin/logs?category=Security")
            for email in sorted({email for email in recipients if email})
        ]
        delivered = bool(messages) and send_mail_batch(messages)
        _record_security_alert(app, UPLOAD_ALERT_ACTION, details, event, delivered)
    except Exception:
        app.logger.exception("Could not process repeated upload batch alert")


def notify_sensitive_admin_change(app, event):
    """Notify active super admins about a security policy change without including secrets."""
    try:
        with db.engine.connect() as connection:
            recipients = connection.scalars(
                select(User.email).where(User.role == "super_admin", User.is_active_flag.is_(True))
            ).all()
        actor = event.get("actor_email") or "Unknown administrator"
        details = event.get("details") or "No change details were recorded."
        body = (
            "A sensitive administrator setting changed in the vendor portal.\n\n"
            f"Action: {event.get('action')}\nAdministrator: {actor}\n"
            f"Vendor: {event.get('vendor_name') or 'Portal-wide'}\n"
            f"Source IP: {event.get('ip_address') or 'unknown'}\nDetails: {details}\n\n"
            f"Review the security audit events: {app.config['PUBLIC_BASE_URL']}/admin/logs?category=Security"
        )
        messages = [
            (email, f"Vendor portal security setting changed: {event.get('action')}", body)
            for email in sorted({email for email in recipients if email})
        ]
        delivered = bool(messages) and send_mail_batch(messages)
        _record_security_alert(app, ADMIN_CHANGE_ALERT_ACTION, f"Alert for '{event.get('action')}' "
                               f"{'sent' if delivered else 'not sent (email unavailable or unconfigured)'}.",
                               event, delivered)
    except Exception:
        app.logger.exception("Could not notify super admins about a sensitive setting change")


def _record_security_alert(app, action, details, source_event, delivered):
    with db.engine.begin() as connection:
        connection.execute(AuditEvent.__table__.insert().values(
            occurred_at=utcnow(), category="Security", action=action, details=details[:500],
            actor_id=source_event.get("actor_id"), actor_email=source_event.get("actor_email"),
            vendor_id=source_event.get("vendor_id"), vendor_name=source_event.get("vendor_name"),
            method="SYSTEM", endpoint="security_monitoring", path="/admin/logs?category=Security",
            status_code=200 if delivered else 503, ip_address=source_event.get("ip_address"),
            user_agent=source_event.get("user_agent"),
        ))
    if not delivered:
        app.logger.warning("Security alert '%s' was not delivered", action)
