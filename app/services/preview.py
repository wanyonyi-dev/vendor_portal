"""Read uploaded documents into browser-friendly preview formats."""
import csv
from itertools import islice
from pathlib import Path


INLINE_TYPES = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".mp4": "video/mp4", ".mov": "video/quicktime",
}


def preview_data(path, page=1, sheet=0):
    extension = Path(path).suffix.lower()
    if extension in INLINE_TYPES:
        return {"kind": "video" if extension in (".mp4", ".mov") else "image"}
    if extension == ".pdf":
        import pymupdf
        with pymupdf.open(path) as document:
            return {"kind": "pdf", "pages": len(document), "page": min(max(page, 1), max(len(document), 1))}
    if extension == ".docx":
        from docx import Document
        from docx.table import Table
        document = Document(path)
        blocks = []
        for block in islice(document.iter_inner_content(), 500):
            if isinstance(block, Table):
                blocks.append({"kind": "table", "rows": [[cell.text for cell in row.cells] for row in block.rows[:200]]})
            else:
                blocks.append({"kind": "paragraph", "text": block.text})
        return {"kind": "word", "blocks": blocks}
    if extension == ".xlsx":
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            names = workbook.sheetnames
            sheet = min(max(sheet, 0), len(names) - 1)
            rows = list(workbook[names[sheet]].iter_rows(max_row=200, max_col=30, values_only=True))
            return {"kind": "sheet", "sheets": names, "sheet": sheet, "rows": rows}
        finally:
            workbook.close()
    if extension == ".csv":
        with open(path, encoding="utf-8-sig", newline="") as source:
            rows = list(islice(csv.reader(source), 200))
        return {"kind": "sheet", "sheets": [], "rows": [row[:30] for row in rows]}
    if extension == ".txt":
        with open(path, encoding="utf-8-sig") as source:
            return {"kind": "text", "text": source.read(100000)}
    return {"kind": "unavailable"}


def pdf_page_png(path, page):
    import pymupdf
    with pymupdf.open(path) as document:
        if page < 1 or page > len(document):
            raise ValueError("Page not found.")
        pdf_page = document[page - 1]
        scale = min(1.5, 1600 / max(pdf_page.rect.width, pdf_page.rect.height, 1))
        return pdf_page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False).tobytes("png")
