"""PDF -> structured invoice, using per-vendor templates.

Two kinds of template (both uploaded by the super admin, see VendorExtractionTemplate):
  config  the rules: keywords for document type / number, column names, end-of-table markers
  tabula  table areas exported from the Tabula app (optional; without one the whole PDF is scanned)

The PDF -> rows step deliberately mirrors the old Converter/utils flow:
  * keywords are searched on ALL pages (PyMuPDF), not just page 1
  * template type: credit_note if its keywords match, "type_1" if any other blueprint type
    matches, otherwise untyped. Typed documents only use typed templates (no fallback)
  * every Tabula area is converted on its own with the cleaned options (pages/area, plus the
    area's lattice flag), written to CSV by tabula's own writer and read back.
    Areas use stream mode unless they were set to Lattice in the Tabula app (ruled item tables)
"""
import copy
import csv
import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from app.errors import UserFacingError
from app.models import VendorExtractionTemplate

log = logging.getLogger(__name__)

PATTERN_PIN = re.compile(r"[AP]\d{9}[A-Z]")
PATTERN_HS = re.compile(r"\b\d{4}\.\d{2}\.\d{2}\b")
NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")

DEFAULT_CONFIG = {
    "header": {
        "document_types": {
            "credit_note": ["credit note", "credit memo"],
            "estimate": ["estimate", "quotation", "quote"],
            "delivery_note": ["delivery note", "delivery docket", "goods received note"],
            "invoice": ["invoice", "tax invoice", "purchase invoice"],
        },
        "document_number": {
            "keys": ["invoice number", "invoice no", "invoice #", "credit note no", "credit note number", "estimate number", "quotation number", "quotation", "quote no", "quote", "delivery note no", "delivery note number", "inv no", "invoice"],
            "patterns": [r"[A-Z0-9][A-Z0-9\-/]{2,24}"],
            "display": "inline",
        },
        "document_date": {
            "keys": ["invoice date", "document date", "issue date", "estimate date", "quotation date", "delivery date", "date"],
            "patterns": [
                r"\d{4}[-/]\d{1,2}[-/]\d{1,2}",
                r"(?:0?[1-9]|[12][0-9]|3[01])[- ](?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[- ,]+(?:\d{4}|\d{2})",
                r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{1,2},?\s+(?:\d{4}|\d{2})",
                r"\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})",
            ],
            "display": "block",
        },
        "reference_number": {
            "keys": ["original invoice", "against invoice", "invoice ref"],
            "patterns": [r"[A-Z0-9][A-Z0-9\-/]{2,24}"],
            "display": "inline",
        },
    },
    "items": {
        "head": ["description", "qty", "quantity", "price", "rate", "amount", "total"],
        "head_mapping": {
            "description": ["description", "item", "service", "particulars", "details", "summary"],
            "class_code": ["hs code", "hscode", "class code"],
            "item_code": ["item code", "product code", "stock code", "sku"],
            "quantity": ["quantity", "qty"],
            "unit_price": ["unit price", "rate", "price", "unit cost"],
            "amount": ["line total", "total price", "amount", "total", "value"],
            "tax_amount": ["tax amount", "tax", "vat amount", "vat"],
            "tax_rate": ["tax rate", "tax %", "vat rate"],
            "discount_amount": ["discount amount", "discount"],
        },
    },
    "footer": {"page_end": [], "totals": ["grand total", "total"]},
    "blueprint": {"types": {}},
    "sections": {},
    "ignore_lines": [],
}
FIELD_ORDER = ("description", "class_code", "quantity", "unit_price", "amount")

_HEAD_MAPPING_ALIASES = {
    "hs_code": "class_code",
    "discount": "discount_amount",
    "tax": "tax_amount",
    "line_total": "amount",
}

# Options of an exported Tabula area that must NOT reach tabula-py (the old utils.py list, minus
# "lattice": that one is read per area and decides the extraction mode, see read_rows)
TABULA_UNWANTED = ("guess", "output_path", "format", "multiple_tables", "stream", "relative_area",
                   "password", "silent", "columns", "batch", "options")


# ---------------------------------------------------------------- config handling
def normalise_config(raw: dict) -> dict:
    """Accepts {"template": {...}} (older exports) or the bare structure; fills gaps from defaults."""
    raw = raw.get("template", raw) if isinstance(raw, dict) else None
    if not isinstance(raw, dict):
        raise ValueError("Template must be a JSON object.")
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    for section in ("header", "items", "footer", "blueprint", "sections"):
        val = raw.get(section)
        if val is None:
            continue
        if not isinstance(val, dict):
            raise ValueError(f"'{section}' must be an object.")
        for k, v in val.items():
            cfg[section][k] = v if not isinstance(v, dict) or k not in cfg[section] else {**cfg[section][k], **v}
    if "ignore_lines" in raw and raw["ignore_lines"] is not None:
        if not isinstance(raw["ignore_lines"], list) or not all(isinstance(x, str) for x in raw["ignore_lines"]):
            raise ValueError("ignore_lines must be a list of regex patterns.")
        cfg["ignore_lines"] = list(raw["ignore_lines"])
    mp = cfg["items"].get("head_mapping", {})
    if not isinstance(mp, dict):
        raise ValueError("items.head_mapping must be an object.")
    raw_mp = raw.get("items", {}).get("head_mapping", {}) if isinstance(raw.get("items"), dict) else {}
    # older configs used a single 'price' list for both rate and amount columns
    if "price" in mp and not raw_mp.get("unit_price"):
        price = mp.pop("price")
        mp["unit_price"] = [p for p in price if not re.search(r"amount|total", p, re.I)] or mp["unit_price"]
        mp["amount"] = [p for p in price if re.search(r"amount|total", p, re.I)] or mp["amount"]
    for legacy_key, canonical_key in _HEAD_MAPPING_ALIASES.items():
        if legacy_key in mp:
            legacy_val = mp.pop(legacy_key)
            if not raw_mp.get(canonical_key):
                mp[canonical_key] = legacy_val
    for f in ("description", "quantity", "unit_price", "amount"):
        if not isinstance(mp.get(f), list) or not all(isinstance(x, str) for x in mp[f]):
            raise ValueError(f"items.head_mapping.{f} must be a list of column names.")
    for f in ("class_code", "item_code", "tax_amount", "tax_rate", "discount_amount"):
        if f not in mp:
            mp[f] = copy.deepcopy(DEFAULT_CONFIG["items"]["head_mapping"][f])
        if not isinstance(mp[f], list) or not all(isinstance(x, str) for x in mp[f]):
            raise ValueError(f"items.head_mapping.{f} must be a list of column names.")
    if not isinstance(cfg["items"]["head"], list):
        raise ValueError("items.head must be a list.")
    if not isinstance(cfg["footer"].get("page_end", []), list):
        raise ValueError("footer.page_end must be a list.")
    return cfg


def validate_tabula_template(obj):
    if not isinstance(obj, list) or not obj:
        raise ValueError("A Tabula template is a non-empty JSON list of table areas.")
    for i, a in enumerate(obj, 1):
        if not isinstance(a, dict) or "page" not in a or not all(k in a for k in ("x1", "y1", "x2", "y2")):
            raise ValueError(f"Area {i} needs page, x1, y1, x2 and y2.")
        try:
            [float(a[k]) for k in ("x1", "y1", "x2", "y2")]
            int(a["page"])
        except (TypeError, ValueError):
            raise ValueError(f"Area {i} has non-numeric coordinates.")
    return obj


def load_config(vendor, document_type=None, layout_fingerprint=None) -> dict:
    """Pick the best active config: vendor, then exact layout and document type."""
    candidates = VendorExtractionTemplate.query.filter(
        VendorExtractionTemplate.kind == "config",
        VendorExtractionTemplate.is_active.is_(True),
        ((VendorExtractionTemplate.vendor_id == vendor.id)
         | VendorExtractionTemplate.vendor_id.is_(None)),
    ).all()
    candidates = [
        item for item in candidates
        if (not item.doc_type or not document_type or item.doc_type == document_type)
        and (not item.layout_fingerprint or item.layout_fingerprint == layout_fingerprint)
    ]
    candidates.sort(key=lambda item: (
        item.vendor_id == vendor.id,
        bool(layout_fingerprint and item.layout_fingerprint == layout_fingerprint),
        bool(document_type and item.doc_type == document_type),
        item.id,
    ), reverse=True)
    for template in candidates:
        try:
            config = normalise_config(template.content)
            config["_template_name"] = template.name
            config["_template_id"] = template.id
            return config
        except ValueError:
            log.warning("Config template #%s is invalid, skipping", template.id)
    return copy.deepcopy(DEFAULT_CONFIG)


def _layout_label(text):
    text = re.sub(r"\d+(?:[.,/]\d+)*", "#", (text or "").lower())
    return re.sub(r"[^a-z#%]+", " ", text).strip()


def layout_fingerprint(pdf_path) -> str:
    """Stable first-page layout signature based on table headers and their geometry."""
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    with pymupdf.open(pdf_path) as pdf:
        if not pdf.page_count:
            return hashlib.sha256(b"empty-pdf").hexdigest()
        page = pdf[0]
        width, height = page.rect.width, page.rect.height
        tables = []
        try:
            for table in page.find_tables().tables:
                rows = table.extract()
                header = rows[0] if rows else []
                x0, y0, x1, y1 = table.bbox
                tables.append({
                    "columns": len(header),
                    "header": [_layout_label(cell) for cell in header],
                    "position": [round(x0 / width, 2), round(y0 / height, 2),
                                 round(x1 / width, 2), round(y1 / height, 2)],
                })
        except Exception:
            log.debug("Could not detect table geometry for layout fingerprint", exc_info=True)
            tables = []
        if not tables:
            labels = []
            for block in page.get_text("dict").get("blocks", []):
                for line in block.get("lines", []):
                    text = " ".join(span.get("text", "") for span in line.get("spans", []))
                    if re.search(r"invoice|quotation|estimate|delivery|date|quantity|qty|description|amount|total|pin|reference|unit price",
                                 text, re.I):
                        bbox = line.get("bbox", (0, 0, 0, 0))
                        labels.append((_layout_label(text),
                                       round(bbox[0] / width, 2), round(bbox[1] / height, 2)))
            tables = [{"labels": labels[:40]}]
        signature = {"aspect": round(width / height, 3), "tables": tables}
        return hashlib.sha256(json.dumps(signature, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def read_pymupdf_tables(pdf_path) -> list[list[list[str]]]:
    """Extract drawn or text-aligned PDF tables without requiring Java/Tabula."""
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    chunks = []
    try:
        with pymupdf.open(pdf_path) as pdf:
            for page in pdf:
                finder = getattr(page, "find_tables", None)
                if not finder:
                    continue
                for table in finder().tables:
                    rows = table.extract()
                    clean = [[_WS.sub(" ", str(cell or "")).strip() for cell in row] for row in rows]
                    if len(clean) > 1 and max((len(row) for row in clean), default=0) > 1:
                        chunks.append(clean)
    except Exception:
        log.exception("PyMuPDF table extraction failed for %s", pdf_path)
    return chunks


def _candidate_score(doc):
    return (3 * bool(doc.document_number) + 2 * bool(doc.customer_pin)
            + 3 * bool(doc.total) + 3 * min(len(doc.lines), 40)
            - 2 * len(doc.warnings))


# ---------------------------------------------------------------- PDF reading
def _pdf_text_and_pages(path) -> tuple[str, int]:
    """Text of ALL pages (original case) and the page count. ("", 0) if unreadable."""
    try:
        import pymupdf
    except ImportError:          # older PyMuPDF releases only ship the fitz name
        import fitz as pymupdf
    try:
        with pymupdf.open(path) as pdf:
            return "\n".join(page.get_text("text") for page in pdf), pdf.page_count
    except Exception:
        log.exception("Could not read %s with PyMuPDF", path)
        return "", 0


def detect_document_type(text_lower: str, cfg: dict) -> str:
    return next((k for k, words in cfg["header"]["document_types"].items()
                 if any(w.lower() in text_lower for w in words)), "invoice")


def detect_template_type(text_lower: str, blueprint_types: dict | None) -> str | None:
    """Same rule as the old get_invoice_type2 + get_invoice_type:
    nothing matched -> None (untyped); credit_note matched -> 'credit_note'; otherwise 'type_1'."""
    matched = [k for k, words in (blueprint_types or {}).items()
               if any(w.lower() in text_lower for w in words)]
    if not matched:
        return None
    return "credit_note" if "credit_note" in matched else "type_1"


def _tabula_template_pages_valid(areas, page_count):
    if not isinstance(areas, list) or not areas:
        return False
    for area in areas:
        try:
            page_number = int(area["page"])
        except (KeyError, TypeError, ValueError):
            return False
        if page_number < 1 or page_number > page_count:
            return False
    return True


def pick_tabula_template(vendor, doc_type, template_type, pages, fingerprint=None):
    """Strict like the old glob: a typed document only uses typed templates of that type,
    an untyped document only uses untyped ones. A template with pages set must match the page count.
    Vendor templates beat global ones."""
    cands = VendorExtractionTemplate.query.filter(
        VendorExtractionTemplate.kind == "tabula", VendorExtractionTemplate.is_active.is_(True),
        (VendorExtractionTemplate.vendor_id == vendor.id) | (VendorExtractionTemplate.vendor_id.is_(None))).all()
    best, best_score = None, -1
    for t in cands:
        if (t.template_type or None) != (template_type or None):
            continue
        if t.doc_type and t.doc_type != doc_type:
            continue
        if t.pages and t.pages != pages:
            continue
        # Tabula areas use one-based page numbers. A template can have a matching
        # document page count and still contain an area for a nonexistent page.
        areas = t.content if isinstance(t.content, list) else []
        if not _tabula_template_pages_valid(areas, pages):
            log.warning("Skipping Tabula template #%s: it references a page outside this %s-page PDF", t.id, pages)
            continue
        if t.layout_fingerprint and t.layout_fingerprint != fingerprint:
            continue
        score = (4 if t.vendor_id else 0) + (3 if t.layout_fingerprint else 0) + (2 if t.template_type else 0) + (1 if t.doc_type else 0) + (1 if t.pages else 0)
        if score > best_score:
            best, best_score = t, score
    return best


def clean_tabula_options(p: dict) -> dict:
    """Drop everything but what tabula-py should get (in practice: pages + area)."""
    return {k: v for k, v in p.items() if k not in TABULA_UNWANTED}


def _convert_to_rows(pdf_path, lattice: bool = False, **options) -> list[list[str]]:
    """tabula.convert_into -> temp CSV -> rows. Stream mode by default (as the old Converter did);
    lattice only for areas that were set to Lattice in the Tabula app (ruled tables)."""
    import tabula
    fd, out = tempfile.mkstemp(suffix=".csv")
    os.close(fd)
    try:
        mode = {"lattice": True} if lattice else {"stream": True}
        tabula.convert_into(input_path=pdf_path, output_path=out, output_format="csv",
                            **mode, **options)
        if not os.path.exists(out) or os.path.getsize(out) == 0:
            return []
        with open(out, newline="", encoding="utf-8-sig", errors="replace") as fh:
            return [row for row in csv.reader(fh)]
    finally:
        if os.path.exists(out):
            os.unlink(out)


def read_rows(pdf_path, tabula_template=None) -> list[list[list[str]]]:
    """Returns a list of table 'chunks' (one per Tabula area), each a list of rows of cell strings."""
    try:
        from tabula import template as tabula_tpl
        if tabula_template:
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
                json.dump(tabula_template, f)
            try:
                areas = tabula_tpl.load_template(f.name)
            finally:
                os.unlink(f.name)
            chunks = []
            for area in areas:
                raw = asdict(area)
                opts = clean_tabula_options(raw)
                use_lattice = bool(opts.pop("lattice", False))   # decided here, not passed twice
                log.debug("Tabula area %s -> lattice=%s %s", raw, use_lattice, opts)
                chunks.append(_convert_to_rows(pdf_path, lattice=use_lattice, **opts))
            return chunks
        # No template: scan the whole PDF (tabula's default guess, as the old flow did)
        return [_convert_to_rows(pdf_path, pages="all")]
    except UserFacingError:
        raise
    except Exception as e:
        log.exception("Tabula failed on %s", pdf_path)
        raise UserFacingError(
            "The PDF could not be read as a table. Make sure it is a text PDF (not a scanned image), "
            "or ask your administrator to upload a template for this layout.") from e


# ---------------------------------------------------------------- dates
_MON = r"(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
_D_DMY_MON = re.compile(rf"\b(0?[1-9]|[12][0-9]|3[01])[- ]{_MON}[a-z]*[- ,]+(\d{{4}}|\d{{2}})\b", re.I)  # 16-Jul-2025
_D_ISO = re.compile(r"\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b")                                  # 2025-07-16
_D_NUMERIC = re.compile(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4}|\d{2})\b")                     # 30/05/2025 or 30/05/25
_D_MON_DMY = re.compile(rf"\b{_MON}[a-z]*\s+(\d{{1,2}}),?\s+(\d{{4}}|\d{{2}})\b", re.I)       # July 16, 2025
_EXTRA_DATE_PATTERNS = [
    r"\d{4}[-/]\d{1,2}[-/]\d{1,2}",
    rf"(?:0?[1-9]|[12][0-9]|3[01])[- ]{_MON}[a-z]*[- ,]+(?:\d{{4}}|\d{{2}})",
    rf"{_MON}[a-z]*\s+\d{{1,2}},?\s+(?:\d{{4}}|\d{{2}})",
    r"\d{1,2}[./-]\d{1,2}[./-](?:\d{4}|\d{2})",
]


def _expand_year(year_str: str) -> int:
    year = int(year_str)
    if len(year_str) == 2:
        return 2000 + year if year < 70 else 1900 + year
    return year


def _parse_date_string(value: str) -> str | None:
    """Parse a single date token in ISO, numeric DMY/MDY, or named-month format to YYYY-MM-DD."""
    text = (value or "").strip()
    if not text:
        return None
    iso = _D_ISO.fullmatch(text)
    if iso:
        year, month, day = map(int, iso.groups())
        try:
            return datetime(year, month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    dmy_mon = _D_DMY_MON.fullmatch(text)
    if dmy_mon:
        day, mon, year_str = dmy_mon.groups()
        try:
            return datetime.strptime(f"{int(day):02d}-{mon[:3].title()}-{_expand_year(year_str)}", "%d-%b-%Y").strftime("%Y-%m-%d")
        except ValueError:
            return None
    mon_dmy = _D_MON_DMY.fullmatch(text)
    if mon_dmy:
        mon, day, year_str = mon_dmy.groups()
        try:
            return datetime.strptime(f"{mon[:3].title()} {int(day)} {_expand_year(year_str)}", "%b %d %Y").strftime("%Y-%m-%d")
        except ValueError:
            return None
    numeric = _D_NUMERIC.fullmatch(text)
    if numeric:
        first_s, second_s, year_str = numeric.groups()
        first, second = int(first_s), int(second_s)
        # Prefer day/month for ambiguous dates (the portal's default locale is Kenya).
        if first > 12 and second <= 12:
            day, month = first, second
        elif second > 12 and first <= 12:
            month, day = first, second
        else:
            day, month = first, second
        try:
            return datetime(_expand_year(year_str), month, day).strftime("%Y-%m-%d")
        except ValueError:
            return None
    return None


def extract_dates(text: str) -> list[str]:
    """All dates found in the PDF text as sorted, de-duplicated YYYY-MM-DD strings."""
    found = set()
    for pat in (_D_DMY_MON, _D_ISO, _D_NUMERIC, _D_MON_DMY):
        for match in pat.finditer(text):
            parsed = _parse_date_string(match.group(0))
            if parsed:
                found.add(parsed)
    return sorted(found)


def extract_document_date(text: str, cfg: dict) -> str | None:
    """Find the date adjacent to a document-date label and return ISO YYYY-MM-DD."""
    spec = cfg["header"].get("document_date")
    if not isinstance(spec, dict):
        return None
    patterns = list(spec.get("patterns") or [])
    for extra in _EXTRA_DATE_PATTERNS:
        if extra not in patterns:
            patterns.append(extra)
    rows = [[line.strip()] for line in text.splitlines() if line.strip()]
    value = _find_value(rows, {**spec, "patterns": patterns, "display": ["inline", "block"]})
    return _parse_date_string(value) if value else None


# ---------------------------------------------------------------- parsing
@dataclass
class ParsedLine:
    name: str
    quantity: Decimal
    unit_price: Decimal | None
    amount: Decimal | None = None
    tax_amount: Decimal | None = None
    tax_rate: Decimal | None = None
    discount_amount: Decimal | None = None
    unit: str | None = None
    item_code: str | None = None
    class_hint: str | None = None


@dataclass
class ParsedDoc:
    document_type: str = "invoice"
    document_number: str | None = None
    reference_number: str | None = None
    document_date: str | None = None
    customer_pin: str | None = None
    total: Decimal | None = None
    lines: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    dates: list = field(default_factory=list)          # YYYY-MM-DD strings found on the PDF
    template_used: str = "built-in defaults"
    engine_used: str = "Tabula"
    layout_fingerprint: str | None = None
    quality_score: int = 0
    page_count: int = 0
    text_characters: int = 0


def num(s) -> Decimal | None:
    m = NUMBER.search(re.sub(r"\s+", "", s or ""))
    if not m:
        return None
    try:
        return Decimal(m.group(0).replace(",", ""))
    except InvalidOperation:
        return None


def _row_text(row):
    return " ".join(c.strip() for c in row if c and c.strip())


def _find_value(rows, spec):
    keys = sorted(spec.get("keys", []), key=len, reverse=True)
    pats = [re.compile(p, re.I) for p in spec.get("patterns", [])]
    display = spec.get("display", "inline")
    allow_block = display == "block" or (isinstance(display, (list, tuple)) and "block" in display)
    for i, row in enumerate(rows):
        text = _row_text(row)
        low = text.lower()
        for k in keys:
            pos = low.find(k.lower())
            if pos < 0:
                continue
            # Always check the label's own line first so block mode doesn't steal a value from the next row.
            cands = [text[pos + len(k):]]
            if allow_block and i + 1 < len(rows):
                cands.append(_row_text(rows[i + 1]))
            for cand in cands:
                cand = re.sub(r"^[\s:#.\-]+", "", cand)
                if re.match(r"(date|due|total|amount|no\b)", cand, re.I):
                    continue
                for p in pats:
                    for m in p.finditer(cand):
                        if re.search(r"\d", m.group(0)):
                            return m.group(0).strip("-/")
    return None


def _map_columns(row, mapping, document_type="invoice"):
    """Return {field: column_index} if this row looks like the items header, else None."""
    best = {}
    for idx, cell in enumerate(row):
        low = (cell or "").lower().strip()
        if not low:
            continue
        best_field, best_score = None, (False, 0)
        for f, aliases in mapping.items():
            for a in aliases:
                alias_low = a.lower().strip()
                if not alias_low:
                    continue
                if alias_low == low:
                    score = (True, len(alias_low))
                elif alias_low in low:
                    score = (False, len(alias_low))
                else:
                    continue
                if score > best_score:
                    best_field, best_score = f, score
        if best_field and (best_field not in best or best_score > best[best_field][0]):
            best[best_field] = (best_score, idx)
    scores = {f: idx for f, (_, idx) in best.items()}
    core = [f for f in ("description", "quantity", "unit_price", "amount") if f in scores]
    minimum_fields = 2 if document_type == "delivery_note" else 3
    if "description" in scores and len(core) >= minimum_fields:
        return scores
    return None


def _cell(row, header, idx):
    """Cell value with tolerance for Tabula spilling a value into a neighbouring blank-header column."""
    def at(i):
        return row[i].strip() if 0 <= i < len(row) and row[i] else ""
    v = at(idx)
    if v:
        return v
    for j in (idx + 1, idx - 1):
        if 0 <= j < len(header) and not (header[j] or "").strip() and at(j):
            return at(j)
    return ""


# ---------------------------------------------------------------- row normalisation
_WS = re.compile(r"\s+")
_HS_LEAD = re.compile(r"^\s*(\d{4}\.\d{2}\.\d{2}|[-–—])\s+(.+)$")  # "0002.21.01 Consultation", "- Lens"
_CURRENCY = re.compile(r"^\(?[A-Za-z]{2,4}\)?$")                  # "(KES)", "KES"
_AMOUNT = r"-?\d[\d,]*(?:\.\d+)?"


def _split_lead(cell: str) -> tuple[str, str] | None:
    """'0002.21.01 Consultation' -> ('0002.21.01', 'Consultation'); '- Lens' -> ('', 'Lens'); else None."""
    m = _HS_LEAD.match(cell or "")
    if not m:
        return None
    return (m.group(1) if m.group(1)[0].isdigit() else ""), m.group(2).strip()


def _alias_in(cell: str, aliases) -> str | None:
    low = cell.lower()
    return next((a for a in sorted(aliases or [], key=len, reverse=True) if a.lower() in low), None)


def _is_header_fragment(row, width, vocab) -> bool:
    """A row that is only a piece of a header that Tabula split over several lines:
    same width as the header row, no digits, and every cell is a header word or a currency tag."""
    if len(row) != width or not any(row):
        return False
    return all(not c or (not any(ch.isdigit() for ch in c) and
                         (_alias_in(c, vocab) or _CURRENCY.match(c)))
               for c in row)


def _find_header_anchor(rows, mapping) -> int | None:
    others = [a for f in ("quantity", "unit_price", "amount") for a in mapping.get(f, [])]
    for i, row in enumerate(rows):
        text = " ".join(row)
        if len(row) < 2 or any(ch.isdigit() for ch in text):
            continue
        if _alias_in(text, mapping.get("description")) and _alias_in(text, others):
            return i
    return None


def normalise_rows(rows, cfg) -> list[list[str]]:
    """Cleans one table chunk so parse_rows sees a regular grid:
      1. collapses whitespace/newlines inside cells and drops blank rows
      2. merges a header that Tabula split over several rows ('Amount' / 'Qty' / '(KES)')
      3. splits '0002.21.01 Consultation' into an HS-code cell and a description cell
      4. turns totals rows ('Grand Total (KES):4,300.00', 'Sub Total:' | '4,300.00') into
         [label, '', ..., value] so the total is read and never mistaken for quantity/price
    Safe to run on clean (e.g. lattice) output: nothing changes when there is nothing to fix."""
    mapping = cfg["items"]["head_mapping"]
    vocab = [a for aliases in mapping.values() for a in aliases] + list(cfg["items"].get("head", []))

    rows = [[_WS.sub(" ", c or "").strip() for c in r] for r in rows]
    rows = [r for r in rows if any(r)]
    ignore_patterns = []
    for raw_pattern in cfg.get("ignore_lines") or []:
        try:
            ignore_patterns.append(re.compile(raw_pattern, re.I))
        except re.error:
            log.warning("Invalid ignore_lines regex %r ignored", raw_pattern)
    if ignore_patterns:
        rows = [r for r in rows if not any(p.search(_row_text(r)) for p in ignore_patterns)]
    if not rows:
        return rows

    # 2. merge a multi-row header around the anchor row
    hi = _find_header_anchor(rows, mapping)
    if hi is not None:
        width = len(rows[hi])
        lo, up = hi, hi
        while lo > 0 and hi - lo < 2 and _is_header_fragment(rows[lo - 1], width, vocab):
            lo -= 1
        while up + 1 < len(rows) and up - hi < 2 and _is_header_fragment(rows[up + 1], width, vocab):
            up += 1
        rows[lo:up + 1] = [[" ".join(x for x in col if x) for col in zip(*rows[lo:up + 1])]]
        hi = lo

        # 3. separate the item code from the description (code = HS code or a '-' placeholder)
        header = rows[hi]
        width = len(header)
        desc_col = next((i for i, c in enumerate(header) if _alias_in(c, mapping["description"])), None)
        class_col = next((i for i, c in enumerate(header) if _alias_in(c, mapping.get("class_code"))), None)
        body = [r for r in rows[hi + 1:] if len(r) == width]
        if desc_col is not None and class_col in (None, desc_col):
            # (a) one header cell "HSCode Description" and one cell per item "0002.21.01 Consultation"
            if any(_split_lead(r[desc_col]) for r in body):
                code_cell, desc_cell = "", header[desc_col]
                alias = _alias_in(desc_cell, mapping.get("class_code"))
                if alias:
                    m = re.search(re.escape(alias), desc_cell, re.I)
                    code_cell = m.group(0)
                    desc_cell = f"{desc_cell[:m.start()]} {desc_cell[m.end():]}".strip()
                header[desc_col:desc_col + 1] = [code_cell, desc_cell]
                for r in body:
                    code, rest = _split_lead(r[desc_col]) or ("", r[desc_col])
                    r[desc_col:desc_col + 1] = [code, rest]
        elif desc_col is not None:
            # (b) separate HSCode and Description columns, but Tabula put "code description"
            #     (e.g. "- Progressive Lens") into one of them and left the other empty
            for r in body:
                if not r[desc_col] and _split_lead(r[class_col]):
                    r[class_col], r[desc_col] = _split_lead(r[class_col])
                elif not r[class_col] and _split_lead(r[desc_col]):
                    r[class_col], r[desc_col] = _split_lead(r[desc_col])

    # 4. totals rows
    keys = [re.escape(k) for k in (cfg["footer"].get("totals") or [])]
    keys += [r"sub\s*total", r"vat\s*total", r"vat", r"grand\s+total", r"total"]
    totals = re.compile(
        rf"^(?P<label>(?:{'|'.join(keys)})(?:\s*\(\s*[A-Za-z]{{3}}\s*\))?)\s*:?\s*(?P<value>{_AMOUNT})$", re.I)
    for i in range((hi + 1) if hi is not None else 0, len(rows)):
        m = totals.match(_row_text(rows[i]))
        if m:
            w = max(len(rows[i]), 2)
            rows[i] = [m["label"] + ":"] + [""] * (w - 2) + [m["value"]]
    return rows


_NON_GRAND_TOTAL_PREFIXES = (
    "sub total", "subtotal", "sub-total",
    "total tax", "total vat", "vat total", "vat", "tax",
    "total discount", "total qty", "total quantity",
    "total items", "total weight", "total paid",
    "untaxed amount", "net total",
)


def _has_aligned_item_numbers(row, header_row, colmap) -> bool:
    if not (colmap and header_row and len(row) == len(header_row)):
        return False
    has_qty = "quantity" in colmap and num(row[colmap["quantity"]]) is not None
    has_price = "unit_price" in colmap and num(row[colmap["unit_price"]]) is not None
    return has_qty or has_price


def parse_rows(chunks, cfg, own_pin=None, document_type=None) -> ParsedDoc:
    doc = ParsedDoc(document_type=document_type or "invoice")
    chunks = [normalise_rows(c, cfg) for c in chunks]
    flat = [r for c in chunks for r in c]
    head_text = " ".join(_row_text(r) for r in flat[:25]).lower()

    if not document_type:
        for dtype, words in cfg["header"]["document_types"].items():
            if any(w.lower() in head_text for w in words):
                doc.document_type = dtype
                break

    doc.document_number = _find_value(flat, cfg["header"]["document_number"])
    if doc.document_type == "credit_note":
        doc.reference_number = _find_value(flat, cfg["header"]["reference_number"])

    own = (own_pin or "").upper()
    for r in flat:
        for pin in PATTERN_PIN.findall(_row_text(r).upper()):
            if pin != own:
                doc.customer_pin = pin
                break
        if doc.customer_pin:
            break

    mapping = cfg["items"]["head_mapping"]
    ends = [e.lower() for e in cfg["footer"].get("page_end", [])]
    totals_map = cfg["footer"].get("totals_map") if isinstance(cfg["footer"].get("totals_map"), dict) else {}
    total_keys = list(dict.fromkeys(
        [t.lower() for t in cfg["footer"].get("totals", ["total"])]
        + [str(t).lower() for t in (totals_map.get("total") or [])]
        + [str(t).lower() for t in (totals_map.get("subtotal") or [])]
        + ["grand total", "total", "sub total", "subtotal", "sub-total", "vat total", "vat", "total tax", "total vat", "total paid"]
    ))
    sections = cfg.get("sections") or {}
    exclude_markers = [str(x).strip().lower() for x in (sections.get("exclude") or []) if str(x).strip()]
    payments_sec = sections.get("payments") if isinstance(sections.get("payments"), dict) else {}
    if payments_sec.get("treat_as") == "payments_not_items":
        exclude_markers.extend(str(x).strip().lower() for x in (payments_sec.get("keys") or []) if str(x).strip())
    header_row, colmap = None, None

    for chunk in chunks:
        active = colmap is not None
        for row in chunk:
            m = _map_columns(row, mapping, doc.document_type)
            if m:
                header_row, colmap, active = row, m, True
                continue
            row_low = _row_text(row).lower()
            if exclude_markers and any(
                row_low == mk or row_low.startswith(mk + ":") or row_low.startswith(mk + " ")
                for mk in exclude_markers
            ):
                active = False
                continue
            first = next((c.strip().lower() for c in row if c and c.strip()), "")
            looks_total = first and any(first.startswith(t) for t in total_keys)
            if looks_total and _has_aligned_item_numbers(row, header_row, colmap):
                # "Total Protein" (a lab test) has a quantity/price; a real totals row does not
                # Only inspect aligned cells here: _cell deliberately spills into adjacent cells
                # for wrapped item rows, but that can mistake a short footer row for an item.
                looks_total = False
            if looks_total:
                val = next((num(c) for c in reversed(row) if num(c) is not None), None)
                if val is not None:
                    if first.startswith(("sub total", "subtotal", "sub-total")):
                        doc._footer_subtotal = val
                    elif first.startswith(("vat", "tax", "total tax", "total vat")):
                        doc._footer_tax_amount = val
                        rate_match = re.search(r"(\d+(?:\.\d+)?)\s*%", _row_text(row))
                        if rate_match:
                            doc._footer_tax_rate = Decimal(rate_match.group(1))
                    elif not first.startswith(_NON_GRAND_TOTAL_PREFIXES):
                        doc.total = val
                active = False
                continue
            if not active:
                continue
            if ends and any(e in row_low for e in ends) and not _has_aligned_item_numbers(row, header_row, colmap):
                active = False
                continue
            _take_line(doc, row, header_row, colmap)
    _finish(doc)
    return doc


def _take_line(doc, row, header, cols):
    name = _cell(row, header, cols["description"])
    quantity_cell = _cell(row, header, cols["quantity"]) if "quantity" in cols else ""
    q = num(quantity_cell)
    p = num(_cell(row, header, cols["unit_price"])) if "unit_price" in cols else None
    amount = num(_cell(row, header, cols["amount"])) if "amount" in cols else None
    tax_amount = num(_cell(row, header, cols["tax_amount"])) if "tax_amount" in cols else None
    tax_rate = num(_cell(row, header, cols["tax_rate"])) if "tax_rate" in cols else None
    discount = num(_cell(row, header, cols["discount_amount"])) if "discount_amount" in cols else None
    item_code = _cell(row, header, cols["item_code"]) if "item_code" in cols else None
    if not name:
        return
    if q is None and p is None and amount is None:
        if doc.lines and len(_row_text(row)) < 200:
            doc.lines[-1].name = (doc.lines[-1].name + " " + name)[:500]
        return
    name = re.sub(r"^[A-Za-z]{3} \d{1,2}, \d{2,4}", "", name).strip()
    if q is None:
        q = Decimal(1)
    if p is None and amount is not None and q != 0:
        p = (amount + (discount or Decimal(0)) - (tax_amount or Decimal(0))) / q
        p = p.quantize(Decimal("0.0001"))
    if p is None and doc.document_type != "delivery_note" and amount is None:
        return
    hint = None
    if "class_code" in cols:
        d = re.sub(r"\D", "", _cell(row, header, cols["class_code"]))
        hint = d if len(d) == 8 else None
    if not hint:
        hs = PATTERN_HS.search(_row_text(row))
        hint = hs.group(0).replace(".", "") if hs and len(hs.group(0).replace(".", "")) == 8 else None
    if not item_code:
        code_match = re.match(r"^([A-Z0-9][A-Z0-9._/-]{1,29})\s*[-–—]\s*(.+)$", name, re.I)
        if code_match:
            item_code, name = code_match.group(1), code_match.group(2).strip()
    doc.lines.append(ParsedLine(
        name=name[:500], quantity=q, unit_price=p, amount=amount,
        tax_amount=tax_amount, tax_rate=tax_rate, discount_amount=discount,
        unit=_unit_from_quantity(quantity_cell), item_code=item_code or None,
        class_hint=hint,
    ))


def _unit_from_quantity(value):
    match = re.search(r"([A-Za-z]{1,12})\s*$", value or "")
    return match.group(1)[:40] if match else None


def _inferred_doc_tax_rate(doc) -> Decimal | None:
    """Return document-level tax rate as a fraction (e.g. Decimal('0.16')) when present."""
    rate = getattr(doc, "_footer_tax_rate", None)
    if rate is not None and rate > 0:
        return rate / Decimal("100")
    sub = getattr(doc, "_footer_subtotal", None)
    tax = getattr(doc, "_footer_tax_amount", None)
    if sub and tax and sub > 0 and tax > 0:
        return tax / sub
    if doc.total and doc.lines and all(l.unit_price is not None for l in doc.lines):
        base_sum = sum(((l.quantity * l.unit_price) - (l.discount_amount or Decimal(0))
                        for l in doc.lines), Decimal(0))
        if base_sum > 0 and doc.total > base_sum:
            ratio = (doc.total - base_sum) / base_sum
            if Decimal("0.01") <= ratio <= Decimal("0.35"):
                return ratio
    return None


def _finish(doc):
    doc_tax_frac = _inferred_doc_tax_rate(doc)
    for line in doc.lines:
        if line.unit_price is None or line.amount is None:
            continue
        base = (line.quantity * line.unit_price) - (line.discount_amount or Decimal(0))
        calculated = base + (line.tax_amount or Decimal(0))
        tol = max(Decimal("0.05"), abs(line.amount) * Decimal("0.005"))
        if abs(calculated - line.amount) <= tol:
            continue
        if line.tax_amount is None and doc_tax_frac is not None:
            inclusive = base * (Decimal(1) + doc_tax_frac)
            if abs(inclusive - line.amount) <= tol:
                line.tax_amount = (line.amount - base).quantize(Decimal("0.01"))
                if line.tax_rate is None:
                    line.tax_rate = (doc_tax_frac * Decimal("100")).quantize(Decimal("0.01"))
                continue
        doc.warnings.append(
            f"'{line.name[:40]}': quantity, tax and discount ({calculated:,.2f}) differ from the line total on the PDF ({line.amount:,.2f})."
        )

    if not doc.document_number:
        doc.warnings.append("Document reference number not found on the PDF - please enter it.")
    if not doc.lines:
        doc.warnings.append("No line items were found. Add them manually, or ask your administrator to adjust the template.")
    if doc.total is not None and doc.lines and all(l.unit_price is not None for l in doc.lines):
        s = sum((l.amount if l.amount is not None else l.quantity * l.unit_price
                 for l in doc.lines), Decimal(0))
        if abs(s - doc.total) > Decimal("0.05"):
            doc.warnings.append(f"Total on the PDF ({doc.total:,.2f}) differs from the sum of the lines read ({s:,.2f}).")


# ---------------------------------------------------------------- entry point
def _quality_score(doc):
    score = (20 * bool(doc.document_number) + 15 * bool(doc.document_date)
             + 10 * bool(doc.customer_pin) + 20 * bool(doc.total)
             + 35 * bool(doc.lines))
    score -= min(40, len(doc.warnings) * 8)
    return max(0, min(100, score))


def extract(pdf_path, vendor, expected_type=None) -> ParsedDoc:
    """Extract using the best matching vendor/layout rules, with native table fallback."""
    text, pages = _pdf_text_and_pages(pdf_path)
    if not pages:
        raise UserFacingError("The PDF could not be opened. Upload a valid, readable PDF.")

    fingerprint = layout_fingerprint(pdf_path)
    initial_cfg = load_config(vendor, layout_fingerprint=fingerprint)
    low = text.lower()
    expected = {"invoice": "invoice", "delivery note": "delivery_note", "estimate": "estimate"}
    dtype = expected.get((expected_type or "").strip().lower()) or detect_document_type(low, initial_cfg)
    cfg = load_config(vendor, dtype, fingerprint)
    ttype = detect_template_type(low, cfg.get("blueprint", {}).get("types"))
    tpl = pick_tabula_template(vendor, dtype, ttype, pages, fingerprint)
    log.debug("doc_type=%s template_type=%s pages=%s fingerprint=%s template=%s",
              dtype, ttype, pages, fingerprint, tpl and tpl.id)

    if not text.strip():
        raise UserFacingError(
            "This PDF appears to be scanned or image-only. OCR is not configured on this server yet. "
            "Ask your administrator to enable OCR or upload a text-based PDF."
        )

    tabula_error = None
    used_tabula_tpl = False
    try:
        tabula_chunks = read_rows(pdf_path, tpl.content if tpl else None)
        doc = parse_rows(tabula_chunks, cfg, vendor.tax_pin, document_type=dtype)
        doc.engine_used = "Tabula"
        used_tabula_tpl = tpl is not None
        if tpl and not doc.lines:
            # A valid but stale capture area may no longer cover the table. Try
            # automatic page detection before deciding the vendor layout failed.
            try:
                auto_doc = parse_rows(read_rows(pdf_path), cfg, vendor.tax_pin, document_type=dtype)
                if _candidate_score(auto_doc) > _candidate_score(doc):
                    doc = auto_doc
                    doc.engine_used = "Tabula automatic detection"
                    used_tabula_tpl = False
            except UserFacingError as retry_exc:
                tabula_error = retry_exc
    except UserFacingError as exc:
        tabula_error = exc
        # Area templates sometimes become stale when a vendor changes page count.
        # Retry Tabula's automatic detection before falling back to native tables.
        if tpl:
            try:
                tabula_chunks = read_rows(pdf_path)
                doc = parse_rows(tabula_chunks, cfg, vendor.tax_pin, document_type=dtype)
                doc.engine_used = "Tabula automatic detection"
                tabula_error = None
            except UserFacingError as retry_exc:
                tabula_error = retry_exc
                doc = parse_rows([], cfg, vendor.tax_pin, document_type=dtype)
                doc.engine_used = "No table extractor"
        else:
            doc = parse_rows([], cfg, vendor.tax_pin, document_type=dtype)
            doc.engine_used = "No table extractor"

    # Skip redundant PyMuPDF table parsing when a matched Tabula template succeeded cleanly.
    if not (used_tabula_tpl and doc.lines and not doc.warnings):
        pymupdf_chunks = read_pymupdf_tables(pdf_path)
        if pymupdf_chunks:
            native_doc = parse_rows(pymupdf_chunks, cfg, vendor.tax_pin, document_type=dtype)
            if _candidate_score(native_doc) > _candidate_score(doc):
                doc = native_doc
                doc.engine_used = "PyMuPDF native tables"
                used_tabula_tpl = False

    # Header fields often sit outside the supplier's item table.
    text_rows = [[line.strip()] for line in text.splitlines() if line.strip()]
    number_spec = {**cfg["header"]["document_number"], "display": "block"}
    doc.document_number = doc.document_number or _find_value(text_rows, number_spec)
    if not doc.document_number:
        # Quote/invoice identifiers are commonly printed without a nearby label.
        identifier = re.search(r"\b(?:QT|QUO|QTN|INV)[-/ ]?[A-Z0-9][A-Z0-9/-]{2,24}\b", text, re.I)
        if identifier:
            doc.document_number = identifier.group(0).strip()
    doc.document_date = extract_document_date(text, cfg)
    if doc.document_type == "credit_note":
        reference_spec = {**cfg["header"]["reference_number"], "display": "block"}
        doc.reference_number = doc.reference_number or _find_value(text_rows, reference_spec)
    if not doc.customer_pin:
        own_pin = (vendor.tax_pin or "").upper()
        doc.customer_pin = next((pin for pin in PATTERN_PIN.findall(text.upper()) if pin != own_pin), None)
    if doc.document_number:
        doc.warnings = [warning for warning in doc.warnings
                        if not warning.startswith("Document reference number not found")]
    if not doc.lines and tabula_error:
        doc.warnings.append(
            "The PDF contains selectable text, but its line-item table was not recognized. "
            "Use a layout-specific template or review the document manually."
        )
    doc.dates = extract_dates(text)
    doc.layout_fingerprint = fingerprint
    doc.page_count = pages
    doc.text_characters = len(text.strip())
    doc.quality_score = _quality_score(doc)
    if used_tabula_tpl and tpl:
        doc.template_used = f"{tpl.name} (#{tpl.id})"
    elif cfg.get("_template_id"):
        doc.template_used = f"{cfg['_template_name']} (#{cfg['_template_id']})"
    return doc
