import os
import uuid
import zipfile
from io import BytesIO

from PIL import Image, UnidentifiedImageError

from flask import current_app

from ..errors import UserFacingError


def vendor_dir(vendor_id: int, sub: str) -> str:
    p = os.path.join(current_app.config["STORAGE_DIR"], str(vendor_id), sub)
    os.makedirs(p, exist_ok=True)
    return p


def abs_path(vendor_id: int, rel: str) -> str:
    """Resolve a stored relative path, refusing anything that escapes the vendor's folder."""
    base = os.path.realpath(os.path.join(current_app.config["STORAGE_DIR"], str(vendor_id)))
    p = os.path.realpath(os.path.join(base, rel))
    if not p.startswith(base + os.sep):
        raise UserFacingError("Invalid file path.")
    return p


def save_pdf_upload(vendor_id: int, file_storage) -> tuple[str, str]:
    """Validate and store an uploaded PDF under a random name. Returns (relative_path, original_name)."""
    original = os.path.basename(file_storage.filename or "document.pdf")[:255]
    head = file_storage.stream.read(5)
    file_storage.stream.seek(0)
    if head != b"%PDF-":
        raise UserFacingError(f"'{original}' is not a PDF file.")
    rel = f"uploads/{uuid.uuid4().hex}.pdf"
    file_storage.save(os.path.join(vendor_dir(vendor_id, "uploads"), os.path.basename(rel)))
    return rel, original


def save_document_upload(vendor_id: int, file_storage) -> tuple[str, str]:
    original = os.path.basename(file_storage.filename or "document")[:255]
    head = file_storage.stream.read(5)
    file_storage.stream.seek(0)
    if head == b"%PDF-":
        return save_pdf_upload(vendor_id, file_storage)
    video_header = file_storage.stream.read(12)
    file_storage.stream.seek(0)
    extension = os.path.splitext(original)[1].lower().lstrip(".")
    if extension in ("mp4", "mov") and len(video_header) >= 8 and video_header[4:8] == b"ftyp":
        rel = f"uploads/{uuid.uuid4().hex}.{extension}"
        file_storage.save(os.path.join(vendor_dir(vendor_id, "uploads"), os.path.basename(rel)))
        return rel, original
    if extension in ("docx", "xlsx", "txt", "csv"):
        data = file_storage.stream.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
        if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
            raise UserFacingError("Document is too large.")
        if extension in ("docx", "xlsx"):
            try:
                with zipfile.ZipFile(BytesIO(data)) as archive:
                    required = "word/document.xml" if extension == "docx" else "xl/workbook.xml"
                    if required not in archive.namelist():
                        raise UserFacingError("The supporting document format is invalid.")
            except zipfile.BadZipFile:
                raise UserFacingError("The supporting document format is invalid.") from None
        else:
            try:
                data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise UserFacingError("Text documents must use UTF-8.") from None
        rel = f"uploads/{uuid.uuid4().hex}.{extension}"
        with open(os.path.join(vendor_dir(vendor_id, "uploads"), os.path.basename(rel)), "wb") as output:
            output.write(data)
        return rel, original
    data = file_storage.stream.read(current_app.config["MAX_CONTENT_LENGTH"] + 1)
    if len(data) > current_app.config["MAX_CONTENT_LENGTH"]:
        raise UserFacingError("Document is too large.")
    try:
        with Image.open(BytesIO(data)) as image:
            extension = {"PNG": "png", "JPEG": "jpg"}.get(image.format)
            if not extension:
                raise UserFacingError("Unsupported document format.")
            image.verify()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise UserFacingError("Unsupported document format.") from None
    rel = f"uploads/{uuid.uuid4().hex}.{extension}"
    with open(os.path.join(vendor_dir(vendor_id, "uploads"), os.path.basename(rel)), "wb") as output:
        output.write(data)
    return rel, original


def remove_file(vendor_id: int, rel: str | None):
    if not rel:
        return
    try:
        os.remove(abs_path(vendor_id, rel))
    except (OSError, UserFacingError):
        pass
