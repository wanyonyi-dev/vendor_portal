"""In-app notification queuing and asynchronous email delivery."""
from concurrent.futures import ThreadPoolExecutor

from flask import current_app

from ..extensions import db
from ..models import PortalNotification, User
from .mailer import send_mail_batch

_email_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="portal-notifications")


def queue_vendor_notifications(vendor, event_key, kind, title, message, target_url, subject,
                               queued_keys=None, emails=None):
    """Queue in-app notifications and email payloads for every active user on a vendor."""
    if queued_keys is None:
        queued_keys = set()
    if emails is None:
        emails = []
    users = User.query.filter_by(vendor_id=vendor.id, is_active_flag=True).all()
    for user in users:
        dedupe_key = (user.id, event_key)
        if dedupe_key in queued_keys:
            continue
        already_notified = PortalNotification.query.filter_by(
            user_id=user.id, event_key=event_key).first()
        if already_notified:
            continue
        queued_keys.add(dedupe_key)
        db.session.add(PortalNotification(
            user_id=user.id,
            vendor_id=vendor.id,
            event_key=event_key,
            kind=kind,
            title=title[:180],
            message=message[:500],
            target_url=target_url,
        ))
        portal_url = current_app.config["PUBLIC_BASE_URL"] + target_url
        body = f"Hello {user.full_name},\n\n{message}\n\nOpen your vendor portal: {portal_url}\n"
        emails.append((user.email, subject[:180], body))
    return emails


def _deliver_notification_emails(app, emails, kind):
    with app.app_context():
        if emails and not send_mail_batch(emails):
            app.logger.warning("Email delivery failed for a %s notification batch", kind)


def send_notifications_async(emails, kind):
    """Submit queued notification emails to the background thread pool."""
    if not emails:
        return
    app = current_app._get_current_object()
    _email_executor.submit(_deliver_notification_emails, app, emails, kind)
