"""Read and validate the portal's vendor upload format policy."""
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from flask import current_app

from ..extensions import db
from ..models import UploadSettings


UPLOAD_FORMATS = {
    "pdf": ("PDF documents", "pdf"),
    "png": ("PNG images", "png"),
    "jpg": ("JPEG images", "jpg"),
    "jpeg": ("JPEG images", "jpeg"),
    "mp4": ("MP4 videos", "mp4"),
    "mov": ("MOV videos", "mov"),
    "docx": ("Word documents", "docx"),
    "xlsx": ("Excel spreadsheets", "xlsx"),
    "txt": ("Text files", "txt"),
    "csv": ("CSV files", "csv"),
}
DEFAULT_UPLOAD_EXTENSIONS = tuple(UPLOAD_FORMATS)


def _normalise_extensions(values):
    if isinstance(values, str):
        values = values.split(",")
    return tuple(ext.strip().lower().lstrip(".") for ext in values if ext.strip().lower().lstrip("."))


def get_upload_extensions():
    """Return the current allowlist, falling back to environment defaults before migration."""
    configured = _normalise_extensions(current_app.config.get("UPLOAD_ALLOWED_EXTENSIONS", DEFAULT_UPLOAD_EXTENSIONS))
    allowed = tuple(ext for ext in configured if ext in UPLOAD_FORMATS)
    try:
        with db.engine.connect() as connection:
            row = connection.execute(
                select(UploadSettings.allowed_extensions).where(UploadSettings.id == 1)
            ).scalar_one_or_none()
    except SQLAlchemyError:
        return allowed or DEFAULT_UPLOAD_EXTENSIONS
    if row is not None:
        saved = tuple(ext for ext in _normalise_extensions(row) if ext in UPLOAD_FORMATS)
        return saved or ("pdf",)
    return allowed or DEFAULT_UPLOAD_EXTENSIONS


def validate_upload_extensions(values):
    extensions = _normalise_extensions(values)
    if len(extensions) != len(set(extensions)):
        raise ValueError("Remove duplicate file types.")
    unknown = [ext for ext in extensions if ext not in UPLOAD_FORMATS]
    if unknown:
        raise ValueError("Choose only supported file types.")
    if "pdf" not in extensions:
        raise ValueError("PDF must stay enabled because invoices, delivery notes and estimates use PDF extraction.")
    return tuple(ext for ext in UPLOAD_FORMATS if ext in extensions)
