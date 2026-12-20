"""Onfon Media SMS gateway integration and admin settings resolution."""
import json
import re
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from flask import current_app
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from ..extensions import db
from ..models import SmsSettings
from ..security import decrypt

ONFON_API_BASE = "https://apis.onfonmedia.co.ke"


class SmsGatewayError(Exception):
    """Safe, user-facing SMS gateway error without credentials or response bodies."""


def effective_sms_settings():
    config = {
        "sender_id": current_app.config.get("ONFON_SENDER_ID", ""),
        "api_username": current_app.config.get("ONFON_API_USERNAME", ""),
        "api_password": current_app.config.get("ONFON_API_PASSWORD", ""),
    }
    try:
        with db.engine.connect() as connection:
            row = connection.execute(
                select(SmsSettings.__table__).where(SmsSettings.id == 1)
            ).mappings().first()
    except SQLAlchemyError:
        current_app.logger.warning("Could not load database SMS settings; using environment values")
        return config, None

    if row:
        config.update({"sender_id": row["sender_id"], "api_username": row["api_username"]})
        if row["api_password_encrypted"] is not None:
            config["api_password"] = decrypt(row["api_password_encrypted"])
    return config, row


def sms_settings_for_admin():
    config, row = effective_sms_settings()
    return {
        "sender_id": config["sender_id"],
        "api_username": config["api_username"],
        "password_configured": bool(config["api_password"]),
        "password_stored": bool(row and row["api_password_encrypted"] and config["api_password"]),
        "database_override": row is not None,
        "configured": bool(config["sender_id"] and config["api_username"] and config["api_password"]),
    }


def _credentials():
    config, _ = effective_sms_settings()
    if not config["api_username"] or not config["api_password"]:
        raise SmsGatewayError("Enter Onfon API credentials before using SMS.")
    return config


def normalize_kenyan_phone(phone):
    digits = re.sub(r"[\s().-]", "", phone or "")
    if digits.startswith("+"):
        digits = digits[1:]
    if digits.startswith("0") and len(digits) == 10:
        digits = "254" + digits[1:]
    elif len(digits) == 9 and digits[0] in "17":
        digits = "254" + digits
    if not re.fullmatch(r"254[17]\d{8}", digits):
        raise ValueError("Enter a valid Kenyan mobile number, such as 0712345678 or +254712345678.")
    return digits


def _request_json(method, path, payload=None, token=None):
    headers = {"Accept": "application/json"}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    elif path == "/v1/authorization":
        headers["Authorization"] = "Bearer AccessToken"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = Request(ONFON_API_BASE + path, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=20) as response:
            status = response.status
            raw = response.read(65536)
    except HTTPError as exc:
        if exc.code in (401, 403):
            raise SmsGatewayError("Onfon rejected the API credentials. Check the username and password.") from None
        if exc.code == 402:
            raise SmsGatewayError("Onfon reports insufficient SMS credit.") from None
        raise SmsGatewayError(f"Onfon request failed (HTTP {exc.code}).") from None
    except (URLError, TimeoutError, OSError):
        raise SmsGatewayError("Could not connect to Onfon. Check the server connection and try again.") from None
    if status < 200 or status >= 300:
        raise SmsGatewayError(f"Onfon request failed (HTTP {status}).")
    try:
        return json.loads(raw.decode("utf-8")) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise SmsGatewayError("Onfon returned an unreadable response.") from None


def _access_token(config):
    response = _request_json("POST", "/v1/authorization", {
        "apiUsername": config["api_username"],
        "apiPassword": config["api_password"],
    })
    token = response.get("token") if isinstance(response, dict) else None
    if not token or not isinstance(token, str):
        raise SmsGatewayError("Onfon did not return an access token. Check the API credentials.")
    return token


def get_onfon_balance():
    config = _credentials()
    token = _access_token(config)
    response = _request_json("GET", "/v2_balance", token=token)
    balance = response.get("balance") if isinstance(response, dict) else None
    if balance is None:
        raise SmsGatewayError("Onfon did not include the SMS balance in its response.")
    return balance


def send_onfon_sms(to, message):
    config = _credentials()
    if not config["sender_id"]:
        raise SmsGatewayError("Enter an Onfon sender ID before sending SMS.")
    phone = normalize_kenyan_phone(to)
    if not message or len(message) > 1000:
        raise ValueError("SMS message must contain 1 to 1000 characters.")
    token = _access_token(config)
    _request_json("POST", "/v2_send", {
        "to": phone,
        "from": config["sender_id"],
        "content": message,
        "dlr": "no",
    }, token=token)
    return phone
