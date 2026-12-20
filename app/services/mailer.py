import smtplib
import ssl
from email.message import EmailMessage

from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import MailSettings
from ..security import decrypt


def effective_mail_settings():
    """Return DB overrides, falling back to environment configuration."""
    config = {
        "SMTP_HOST": current_app.config["SMTP_HOST"],
        "SMTP_PORT": current_app.config["SMTP_PORT"],
        "SMTP_USER": current_app.config["SMTP_USER"],
        "SMTP_PASSWORD": current_app.config["SMTP_PASSWORD"],
        "SMTP_STARTTLS": current_app.config["SMTP_STARTTLS"],
        "SMTP_SSL": current_app.config.get("SMTP_SSL", False),
        "MAIL_FROM": current_app.config["MAIL_FROM"],
    }
    try:
        with db.engine.connect() as connection:
            row = connection.execute(
                select(MailSettings.__table__).where(MailSettings.id == 1)
            ).mappings().first()
    except SQLAlchemyError:
        current_app.logger.warning("Could not load database email settings; using environment values")
        return config, None

    if row:
        config.update({
            "SMTP_HOST": row["smtp_host"],
            "SMTP_PORT": row["smtp_port"],
            "SMTP_USER": row["smtp_username"],
            "SMTP_STARTTLS": row["smtp_starttls"],
            "SMTP_SSL": row["smtp_ssl"],
            "MAIL_FROM": row["mail_from"],
        })
        if row["smtp_password_encrypted"] is not None:
            config["SMTP_PASSWORD"] = decrypt(row["smtp_password_encrypted"])
    return config, row


def mail_settings_for_admin():
    config, row = effective_mail_settings()
    return {
        "smtp_host": config["SMTP_HOST"],
        "smtp_port": config["SMTP_PORT"],
        "smtp_username": config["SMTP_USER"],
        "smtp_starttls": config["SMTP_STARTTLS"],
        "smtp_ssl": config["SMTP_SSL"],
        "mail_from": config["MAIL_FROM"],
        "password_configured": bool(config["SMTP_PASSWORD"]),
        "password_stored": bool(row and row["smtp_password_encrypted"] and config["SMTP_PASSWORD"]),
        "database_override": row is not None,
    }


def mail_configured() -> bool:
    config, _ = effective_mail_settings()
    return bool(config["SMTP_HOST"])


def _smtp_connection(config):
    if config["SMTP_SSL"]:
        return smtplib.SMTP_SSL(
            config["SMTP_HOST"], config["SMTP_PORT"], timeout=15,
            context=ssl.create_default_context(),
        )
    smtp = smtplib.SMTP(config["SMTP_HOST"], config["SMTP_PORT"], timeout=15)
    if config["SMTP_STARTTLS"]:
        smtp.starttls(context=ssl.create_default_context())
    return smtp


def send_mail(to: str, subject: str, body: str, html_body: str | None = None) -> bool:
    """Best effort. Return False when SMTP is unconfigured or sending fails."""
    try:
        config, _ = effective_mail_settings()
        if not config["SMTP_HOST"]:
            return False
        message = EmailMessage()
        message["From"], message["To"], message["Subject"] = config["MAIL_FROM"], to, subject
        message.set_content(body)
        if html_body:
            message.add_alternative(html_body, subtype="html")
        with _smtp_connection(config) as smtp:
            if config["SMTP_USER"]:
                smtp.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
            smtp.send_message(message)
        return True
    except Exception:
        current_app.logger.exception("Could not send email to %s", to)
        return False


def send_mail_batch(messages) -> bool:
    """Send individualized messages over one SMTP connection."""
    try:
        config, _ = effective_mail_settings()
        if not config["SMTP_HOST"]:
            return False
        with _smtp_connection(config) as smtp:
            if config["SMTP_USER"]:
                smtp.login(config["SMTP_USER"], config["SMTP_PASSWORD"])
            for recipient, subject, body in messages:
                message = EmailMessage()
                message["From"], message["To"], message["Subject"] = config["MAIL_FROM"], recipient, subject
                message.set_content(body)
                smtp.send_message(message)
        return True
    except Exception:
        current_app.logger.exception("Could not send a batch of portal notification emails")
        return False
