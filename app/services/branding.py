"""Portal-wide branding assets uploaded by vendor administrators."""
from io import BytesIO
import base64
from functools import lru_cache
import json
import os
import re

from flask import current_app
from PIL import Image, ImageChops, ImageOps, UnidentifiedImageError


MAX_LOGO_BYTES = 2 * 1024 * 1024
MAX_LOGO_DIMENSION = 4096
LOGO_FORMATS = {
    "PNG": ("png", "image/png"),
    "JPEG": ("jpg", "image/jpeg"),
}

THEME_DEFAULTS = {
    "portal_name": "Supplier Portal",
    "portal_owner_name": "",
    "support_email": "",
    "tagline": "One secure place for purchase orders, invoices and delivery notes.",
    "brand_primary": "#2563EB",
    "brand_primary_dark": "#1E40AF",
    "brand_primary_light": "#EFF6FF",
    "button_color": "#1E40AF",
    "button_text_color": "#FFFFFF",
    "side_menu_color": "#FFFFFF",
    "brand_bg": "#F5F7F6",
    "brand_surface": "#FFFFFF",
    "text": "#1F2A24",
    "text_muted": "#5E6B64",
    "border": "#DCE3DE",
    "warning": "#C27A12",
    "danger": "#C0392B",
    "info": "#2B6CB0",
}
THEME_TEXT_SETTINGS = ("portal_name", "portal_owner_name", "support_email", "tagline")
THEME_COLOURS = tuple(key for key in THEME_DEFAULTS if key not in THEME_TEXT_SETTINGS)


def portal_theme():
    path = os.path.join(_logo_dir(), "theme.json")
    try:
        with open(path, encoding="utf-8") as theme_file:
            stored = json.load(theme_file)
    except FileNotFoundError:
        stored = {}
    if "portal_owner_name" not in stored:
        stored["portal_owner_name"] = stored.get("company_name", "")
    theme = {key: stored.get(key, default) for key, default in THEME_DEFAULTS.items()}
    theme["button_color"] = stored.get("button_color", stored.get("brand_primary_dark", THEME_DEFAULTS["button_color"]))
    return theme


def email_theme():
    """Return portal theme with contrast-checked header and button colors for HTML emails."""
    theme = portal_theme()
    theme["email_header_color"] = _adjust_colour_for_contrast(theme["brand_primary_dark"], "#FFFFFF")
    theme["email_button_text"] = theme["button_text_color"]
    if _colour_contrast(theme["button_color"], theme["email_button_text"]) < 4.5:
        theme["email_button_text"] = _contrasting_colour(theme["button_color"], "#1F2A24", "#FFFFFF")
    return theme


def validate_portal_theme(values):
    theme = {key: values.get(key, "").strip() for key in THEME_DEFAULTS}
    if not theme["portal_name"] or len(theme["portal_name"]) > 100:
        raise ValueError("Enter a portal name with 100 characters or fewer.")
    if len(theme["portal_owner_name"]) > 200:
        raise ValueError("Keep the vendor name within 200 characters.")
    if len(theme["tagline"]) > 240:
        raise ValueError("Keep the tagline within 240 characters.")
    if any(not re.fullmatch(r"#[0-9a-fA-F]{6}", theme[key]) for key in THEME_COLOURS):
        raise ValueError("Enter a six digit hex colour for every theme colour.")
    return theme


def _colour_contrast(first, second):
    def luminance(colour):
        components = []
        for index in (1, 3, 5):
            channel = int(colour[index:index + 2], 16) / 255
            components.append(channel / 12.92 if channel <= .04045 else ((channel + .055) / 1.055) ** 2.4)
        return .2126 * components[0] + .7152 * components[1] + .0722 * components[2]

    first_luminance = luminance(first)
    second_luminance = luminance(second)
    lighter = max(first_luminance, second_luminance)
    darker = min(first_luminance, second_luminance)
    return (lighter + .05) / (darker + .05)


def _contrasting_colour(background, dark, light):
    """Choose whichever supplied foreground has the strongest contrast."""
    return dark if _colour_contrast(background, dark) >= _colour_contrast(background, light) else light


def _adjust_colour_for_contrast(foreground, background, minimum=4.5):
    """Keep the chosen hue while moving it just enough for readable contrast."""
    if _colour_contrast(foreground, background) >= minimum:
        return foreground

    candidates = []
    for target in ("#000000", "#FFFFFF"):
        if _colour_contrast(target, background) < minimum:
            continue
        low, high = 0.0, 1.0
        for _ in range(16):
            amount = (low + high) / 2
            adjusted = "#" + "".join(
                f"{round(int(foreground[i:i + 2], 16) * (1 - amount) + int(target[i:i + 2], 16) * amount):02X}"
                for i in (1, 3, 5)
            )
            if _colour_contrast(adjusted, background) >= minimum:
                high = amount
            else:
                low = amount
        adjusted = "#" + "".join(
            f"{round(int(foreground[i:i + 2], 16) * (1 - high) + int(target[i:i + 2], 16) * high):02X}"
            for i in (1, 3, 5)
        )
        candidates.append((high, adjusted))
    return min(candidates, key=lambda option: option[0])[1] if candidates else foreground


def save_portal_theme(values):
    theme = validate_portal_theme(values)
    directory = _logo_dir()
    os.makedirs(directory, exist_ok=True)
    temporary = os.path.join(directory, "theme.json.tmp")
    with open(temporary, "w", encoding="utf-8") as theme_file:
        json.dump(theme, theme_file)
    os.replace(temporary, os.path.join(directory, "theme.json"))


def _logo_dir():
    return os.path.abspath(os.path.join(current_app.config["STORAGE_DIR"], "branding"))


def portal_logo_file():
    """Return the uploaded portal logo path and MIME type, if one exists."""
    for extension, mimetype in (("png", "image/png"), ("jpg", "image/jpeg")):
        path = os.path.join(_logo_dir(), f"portal-logo.{extension}")
        if os.path.isfile(path):
            return path, mimetype
    return None, None


def portal_logo_data_url():
    """Return the stored logo for display in portal pages."""
    path, mimetype = portal_logo_file()
    if not path:
        return None
    return _display_logo(path, os.stat(path).st_mtime_ns)


@lru_cache(maxsize=4)
def _display_logo(path, modified):
    """Trim surrounding blank space for display while keeping the original upload."""
    with Image.open(path) as source:
        image = source.convert("RGBA")
    alpha = image.getchannel("A")
    if alpha.getextrema()[0] < 255:
        bounds = alpha.getbbox()
    else:
        rgb = image.convert("RGB")
        difference = ImageChops.difference(rgb, Image.new("RGB", rgb.size, "white"))
        red, green, blue = difference.split()
        mask = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(lambda value: 255 if value > 40 else 0)
        bounds = mask.getbbox()
    if bounds:
        left, top, right, bottom = bounds
        pad_x = max(2, round((right - left) * .03))
        pad_y = max(2, round((bottom - top) * .08))
        image = image.crop((max(0, left - pad_x), max(0, top - pad_y),
                            min(image.width, right + pad_x), min(image.height, bottom + pad_y)))
    image.thumbnail((1200, 600), Image.Resampling.LANCZOS)
    output = BytesIO()
    image.save(output, format="PNG")
    encoded = base64.b64encode(output.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def save_portal_logo(upload):
    """Validate, normalize, and atomically replace the public portal logo."""
    data = upload.stream.read(MAX_LOGO_BYTES + 1)
    if not data:
        raise ValueError("Choose a PNG or JPG logo to upload.")
    if len(data) > MAX_LOGO_BYTES:
        raise ValueError("The logo must be 2 MB or smaller.")

    try:
        image = Image.open(BytesIO(data))
        image_format = image.format
        if image_format not in LOGO_FORMATS:
            raise ValueError("Upload the logo as a PNG or JPG image.")
        if image.width > MAX_LOGO_DIMENSION or image.height > MAX_LOGO_DIMENSION:
            raise ValueError("The logo dimensions must be 4096 pixels or smaller.")
        image.verify()

        image = ImageOps.exif_transpose(Image.open(BytesIO(data)))
        extension, _ = LOGO_FORMATS[image_format]
        if image_format == "PNG":
            image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
            save_options = {"optimize": True}
        else:
            image = image.convert("RGB")
            save_options = {"quality": 90, "optimize": True}

        normalized = BytesIO()
        image.save(normalized, format=image_format, **save_options)
        normalized_data = normalized.getvalue()
        if len(normalized_data) > MAX_LOGO_BYTES:
            raise ValueError("The processed logo must be 2 MB or smaller.")
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise ValueError("The logo file is not a valid PNG or JPG image.") from None

    directory = _logo_dir()
    os.makedirs(directory, exist_ok=True)
    destination = os.path.join(directory, f"portal-logo.{extension}")
    temporary = destination + ".tmp"
    with open(temporary, "wb") as logo_file:
        logo_file.write(normalized_data)
    os.replace(temporary, destination)

    old_extension = "jpg" if extension == "png" else "png"
    old_path = os.path.join(directory, f"portal-logo.{old_extension}")
    try:
        os.remove(old_path)
    except FileNotFoundError:
        pass


def remove_portal_logo():
    directory = _logo_dir()
    for extension in ("png", "jpg"):
        try:
            os.remove(os.path.join(directory, f"portal-logo.{extension}"))
        except FileNotFoundError:
            pass
