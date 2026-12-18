from __future__ import annotations

import csv
import email
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import date, datetime
from email.header import decode_header, make_header
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from modules.paths import ATTACH_DIR, ensure_storage

MAX_BYTES = 16_000_000
MAX_FILES = 24
PER_FILE_TEXT = 120_000
CHUNK_TEXT = 100_000
EXTRACT_VERSION = 4
SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")
ZW = re.compile(
    r"[\u200b\u200c\u200d\u2060\ufeff\u00ad\u034f\u200e\u200f\u202a-\u202e\u2066-\u2069]+"
)
OCR_PS1 = Path(__file__).resolve().parent / "windows_ocr.ps1"

SKIP_MEDIA = {
    "audio/mpeg",
    "audio/wav",
    "video/mp4",
    "video/quicktime",
    "application/x-msdownload",
}

PDF = "application/pdf"
PASSWORD_REQUIRED = "password-required"
WRONG_PASSWORD = "wrong-password"
_PDF_PASSWORDS: dict[str, str] = {}
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC = "application/msword"
ODT = "application/vnd.oasis.opendocument.text"
RTF = "application/rtf"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
XLS = "application/vnd.ms-excel"
ODS = "application/vnd.oasis.opendocument.spreadsheet"
PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ODP = "application/vnd.oasis.opendocument.presentation"
ICS = "text/calendar"
EML = "message/rfc822"

_IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tif", ".tiff")
_GENERIC_ALT = {"", "image", "img", "logo", "icon", "spacer", "divider", "banner"}
_HIDDEN_STYLE = re.compile(
    r"(?:display\s*:\s*none|visibility\s*:\s*hidden|opacity\s*:\s*0\b|font-size\s*:\s*0(?:px|pt|em|%)?\b|mso-hide\s*:\s*all)",
    re.I,
)
_MD_TRACK_IMG = re.compile(r"\[\s*!\[[^\]]*\]\(https?://[^)]+\)\s*\]\(https?://[^)]+\)")
_LONG_URL = re.compile(r"https?://[^\s<>\]\)\"']{90,}")


def clean_mail_text(text: str) -> str:
    if not text:
        return ""
    text = ZW.sub("", text)
    text = text.replace("\xa0", " ").replace("\u202f", " ").replace("\r\n", "\n")
    text = re.sub(r"[ \t]{2,}", " ", text)
    lines: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if re.fullmatch(r"[|*_.\-`~=]{3,}", line):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def clean_for_ai(text: str) -> str:
    """Strip HTML leftovers, giant tracking URLs, and markdown image-link noise."""
    if not text:
        return ""
    body, sep, tail = text.partition("[Attachments]")
    if looks_like_html(body) or re.search(r"<(?:div|table|tr|td|style|meta)\b", body[:1500], re.I):
        body = html_to_text(body)
    cleaned = f"{body}{sep}{tail}" if sep else body
    cleaned = _MD_TRACK_IMG.sub("", cleaned)

    def _shorten_url(match: re.Match[str]) -> str:
        url = match.group(0)
        host = urlparse(url).netloc.lower().lstrip("www.")
        if any(
            k in url.lower()
            for k in ("redirect", "postmaster", "track", "click", "utm_", "atorigin", "pixel", "/c/e")
        ):
            return f"[link: {host}]" if host else ""
        return url[:160]

    cleaned = _LONG_URL.sub(_shorten_url, cleaned)
    cleaned = re.sub(r"\[\s*\]", "", cleaned)
    return clean_mail_text(cleaned)


def looks_like_html(text: str) -> bool:
    head = (text or "").lstrip()[:800].lower()
    return (
        head.startswith("<!doctype")
        or head.startswith("<html")
        or "<html" in head
        or ("<body" in head and "</" in head)
    )


def mail_body_text(raw: str, fallback: str = "") -> str:
    src = raw or fallback or ""
    if looks_like_html(src):
        return html_to_text(src)
    return clean_mail_text(src)


def html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "lxml")
    for tag in list(soup(["script", "style", "noscript", "head", "title", "svg"])):
        if tag.attrs is not None:
            tag.decompose()
    for tag in list(soup.find_all(attrs={"hidden": True})):
        if tag.attrs is not None:
            tag.decompose()
    for tag in list(soup.find_all(attrs={"aria-hidden": re.compile(r"^true$", re.I)})):
        if tag.attrs is not None:
            tag.decompose()
    for tag in list(soup.find_all(style=True)):
        if tag.attrs is None:
            continue
        style = str(tag.get("style") or "")
        if _HIDDEN_STYLE.search(style):
            tag.decompose()
    for table in list(soup.find_all("table")):
        if table.attrs is None:
            continue
        rows: list[str] = []
        for tr in table.find_all("tr"):
            cells = [
                clean_mail_text(c.get_text(" ", strip=True))
                for c in tr.find_all(["th", "td"])
            ]
            cells = [c for c in cells if c]
            if cells:
                rows.append(" | ".join(cells))
        replacement = "\n".join(rows)
        table.replace_with(soup.new_string("\n" + replacement + "\n") if replacement else "")
    for img in list(soup.find_all("img")):
        if img.attrs is None:
            continue
        w = str(img.get("width") or "").strip().rstrip("px")
        h = str(img.get("height") or "").strip().rstrip("px")
        if (w.isdigit() and int(w) <= 4) or (h.isdigit() and int(h) <= 4):
            img.decompose()
            continue
        alt = clean_mail_text((img.get("alt") or img.get("title") or "").strip())
        if alt and len(alt) > 1 and alt.lower() not in _GENERIC_ALT:
            img.replace_with(soup.new_string(f"[Image: {alt}]"))
        else:
            img.decompose()
    return clean_mail_text(soup.get_text("\n"))


def _filename(part: Message) -> str:
    raw = part.get_filename() or ""
    if not raw:
        return ""
    try:
        return str(make_header(decode_header(raw)))
    except Exception:
        return raw


def _is_body_part(part: Message) -> bool:
    disp = str(part.get("Content-Disposition") or "").lower()
    if "attachment" in disp:
        return False
    ctype = part.get_content_type()
    if ctype in {"text/plain", "text/html"} and not _filename(part):
        return True
    return False


def _is_inline_image(part: Message) -> bool:
    disp = str(part.get("Content-Disposition") or "").lower()
    if "attachment" in disp:
        return False
    return bool(part.get("Content-ID") or "inline" in disp or not _filename(part))


def _payload(part: Message) -> bytes:
    data = part.get_payload(decode=True)
    if data is None:
        return b""
    return bytes(data) if isinstance(data, (bytes, bytearray)) else b""


def _from_text(data: bytes, charset: str) -> str:
    try:
        return data.decode(charset or "utf-8", errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")


def _normalize_table_text(text: str) -> str:
    text = clean_mail_text(text)
    if not text:
        return ""
    lines: list[str] = []
    for raw in text.splitlines():
        line = re.sub(r"[ \t]{2,}", " | ", raw.strip())
        line = re.sub(r"\s+\|\s+", " | ", line)
        if line:
            lines.append(line)
    return "\n".join(lines)


def _format_cell(val: Any) -> str:
    if val is None:
        return ""
    if isinstance(val, datetime):
        if val.hour == 0 and val.minute == 0 and val.second == 0:
            return val.strftime("%Y-%m-%d")
        return val.strftime("%Y-%m-%d %H:%M")
    if isinstance(val, date):
        return val.isoformat()
    if isinstance(val, float):
        if val.is_integer():
            return str(int(val))
        return f"{val:.6g}" if abs(val) < 1e12 else str(val)
    return clean_mail_text(str(val))


def _pdf_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def remember_pdf_password(data: bytes, password: str) -> None:
    if not data or not password:
        return
    digest = _pdf_digest(data)
    _PDF_PASSWORDS[digest] = password
    try:
        from modules.credentials import save_pdf_password

        save_pdf_password(digest, password)
    except Exception:
        pass


def lookup_pdf_password(data: bytes) -> str:
    digest = _pdf_digest(data)
    if digest in _PDF_PASSWORDS:
        return _PDF_PASSWORDS[digest]
    try:
        from modules.credentials import load_pdf_password

        stored = load_pdf_password(digest) or ""
    except Exception:
        stored = ""
    if stored:
        _PDF_PASSWORDS[digest] = stored
    return stored


def _decrypt_pdf_reader(data: bytes, password: str):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if not getattr(reader, "is_encrypted", False):
        return reader
    try:
        result = reader.decrypt(password or "")
        if int(result) > 0:
            _ = len(reader.pages)
            return reader
    except Exception:
        pass
    try:
        import pikepdf

        opened = pikepdf.open(io.BytesIO(data), password=password or "")
        out = io.BytesIO()
        opened.save(out)
        return PdfReader(io.BytesIO(out.getvalue()))
    except Exception:
        return None


def _open_pdf(data: bytes, password: str | None = None):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if not getattr(reader, "is_encrypted", False):
        return reader, ""
    if password:
        unlocked = _decrypt_pdf_reader(data, password)
        if unlocked is not None:
            remember_pdf_password(data, password)
            return unlocked, ""
        return None, WRONG_PASSWORD
    stored = lookup_pdf_password(data)
    for pwd in ([stored, ""] if stored else [""]):
        unlocked = _decrypt_pdf_reader(data, pwd)
        if unlocked is not None:
            if pwd:
                remember_pdf_password(data, pwd)
            return unlocked, ""
    return None, PASSWORD_REQUIRED


def _pdf_decrypted_bytes(data: bytes, password: str = "") -> bytes:
    if not password:
        return data
    try:
        from pypdf import PdfReader, PdfWriter

        reader = PdfReader(io.BytesIO(data))
        if not getattr(reader, "is_encrypted", False):
            return data
        if int(reader.decrypt(password)) > 0:
            writer = PdfWriter()
            for page in reader.pages:
                writer.add_page(page)
            buf = io.BytesIO()
            writer.write(buf)
            return buf.getvalue()
    except Exception:
        pass
    return data


def _pdfplumber_pages(raw_bytes: bytes, max_pages: int = 120) -> list[str]:
    try:
        import pdfplumber
    except Exception:
        return []
    out: list[str] = []
    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page in pdf.pages[:max_pages]:
                parts: list[str] = []
                try:
                    txt = page.extract_text(layout=True) or page.extract_text() or ""
                    if txt.strip():
                        parts.append(_normalize_table_text(txt))
                except Exception:
                    pass
                try:
                    for table in page.extract_tables() or []:
                        rows: list[str] = []
                        for row in table:
                            cells = [clean_mail_text(c or "") for c in (row or [])]
                            cells = [c for c in cells if c]
                            if cells:
                                rows.append(" | ".join(cells))
                        if rows:
                            tbl_block = "\n".join(rows)
                            if tbl_block not in "\n".join(parts):
                                parts.append(tbl_block)
                except Exception:
                    pass
                out.append("\n".join(p for p in parts if p).strip())
    except Exception:
        return []
    return out


def _render_pdf_page_images(data: bytes, page_indices: list[int], password: str = "") -> dict[int, bytes]:
    if not page_indices:
        return {}
    try:
        import pypdfium2 as pdfium
    except Exception:
        return {}
    try:
        doc = pdfium.PdfDocument(data, password=password or None)
    except TypeError:
        try:
            doc = pdfium.PdfDocument(data)
        except Exception:
            return {}
    except Exception:
        return {}
    rendered: dict[int, bytes] = {}
    for index in page_indices[:12]:
        if index < 0 or index >= len(doc):
            continue
        try:
            bitmap = doc[index].render(scale=2)
            pil = bitmap.to_pil()
            buf = io.BytesIO()
            pil.save(buf, format="PNG")
            rendered[index] = buf.getvalue()
        except Exception:
            continue
    return rendered


def _from_pdf(
    data: bytes, password: str | None = None, *, defer_vision: bool = False
) -> tuple[str, str]:
    reader, err = _open_pdf(data, password)
    if reader is None:
        return "", err
    pwd = password or lookup_pdf_password(data)
    decrypted_bytes = _pdf_decrypted_bytes(data, pwd)
    plumber_pages = _pdfplumber_pages(decrypted_bytes, max_pages=120)

    total_pages = min(len(reader.pages), 120)
    page_texts: list[str] = []
    scanned_indices: list[int] = []

    for idx in range(total_pages):
        page = reader.pages[idx]
        layout = ""
        plain = ""
        try:
            layout = page.extract_text(extraction_mode="layout") or ""
        except Exception:
            layout = ""
        try:
            plain = page.extract_text() or ""
        except Exception:
            plain = ""
        pypdf_chunk = _normalize_table_text(layout if len(layout.strip()) >= len(plain.strip()) else plain)
        plumber_chunk = plumber_pages[idx] if idx < len(plumber_pages) else ""
        best = plumber_chunk if len(plumber_chunk) >= len(pypdf_chunk) else pypdf_chunk
        page_texts.append(best)
        if len(best.strip()) < 30:
            scanned_indices.append(idx)

    if scanned_indices and not defer_vision:
        rendered = _render_pdf_page_images(data, scanned_indices, pwd)
        for idx, img_bytes in rendered.items():
            vis_text, _vis_err = _from_image(
                img_bytes, f"pdf-page-{idx + 1}.png", allow_decorative_skip=False
            )
            if vis_text.strip():
                page_texts[idx] = vis_text.strip()

    formatted: list[str] = []
    for idx, chunk in enumerate(page_texts):
        if not chunk.strip():
            continue
        if total_pages > 1:
            formatted.append(f"[Page {idx + 1}]\n{chunk.strip()}")
        else:
            formatted.append(chunk.strip())

    text = "\n\n".join(formatted).strip()
    note = ""
    if not text:
        note = (
            "PDF image reading queued for background AI."
            if defer_vision
            else "Scanned or image-only PDF; no selectable or readable text found."
        )
    return text, note


def _from_docx(data: bytes) -> str:
    from docx import Document
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    doc = Document(io.BytesIO(data))
    lines: list[str] = []
    seen_hf: set[str] = set()

    for section in doc.sections:
        for hf in (section.header, section.footer):
            for para in hf.paragraphs:
                txt = clean_mail_text(para.text)
                if txt and txt not in seen_hf:
                    seen_hf.add(txt)
                    lines.append(txt)

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            txt = clean_mail_text(para.text)
            if txt:
                lines.append(txt)
        elif isinstance(child, CT_Tbl):
            table = Table(child, doc)
            for row in table.rows:
                cells = [clean_mail_text(c.text) for c in row.cells]
                cells = [c for c in cells if c]
                if cells:
                    lines.append(" | ".join(cells))

    text = "\n".join(lines).strip()
    if len(text) < 40:
        media_notes: list[str] = []
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                media = [
                    n
                    for n in sorted(z.namelist())
                    if n.startswith("word/media/") and n.lower().endswith(_IMAGE_EXTS)
                ]
                for name in media[:6]:
                    img_bytes = z.read(name)
                    img_text, _ = _from_image(img_bytes, Path(name).name, allow_decorative_skip=True)
                    if img_text.strip():
                        media_notes.append(img_text.strip())
        except Exception:
            pass
        if media_notes:
            text = (text + "\n" + "\n".join(media_notes)).strip()
    return text


def _from_rtf(data: bytes) -> str:
    from striprtf.striprtf import rtf_to_text

    raw = _from_text(data, "latin-1")
    return clean_mail_text(rtf_to_text(raw))


def _from_odt(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    if "content.xml" not in z.namelist():
        return ""
    root = ET.fromstring(z.read("content.xml"))
    text_ns = "{urn:oasis:names:tc:opendocument:xmlns:text:1.0}"
    table_ns = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    office_ns = "{urn:oasis:names:tc:opendocument:xmlns:office:1.0}"
    body = root.find(f".//{office_ns}text") or root
    lines: list[str] = []
    for child in body:
        if child.tag in {f"{text_ns}p", f"{text_ns}h"}:
            txt = clean_mail_text("".join(child.itertext()))
            if txt:
                lines.append(txt)
        elif child.tag == f"{text_ns}list":
            for item in child.findall(f".//{text_ns}list-item"):
                txt = clean_mail_text(" ".join(t.strip() for t in item.itertext() if t.strip()))
                if txt:
                    lines.append(f"• {txt}")
        elif child.tag == f"{table_ns}table":
            for row in child.findall(f".//{table_ns}table-row"):
                cells: list[str] = []
                for cell in row.findall(f"{table_ns}table-cell"):
                    val = clean_mail_text(" ".join(t.strip() for t in cell.itertext() if t.strip()))
                    if val:
                        cells.append(val)
                if cells:
                    lines.append(" | ".join(cells))
    return "\n".join(lines)


def _from_doc(data: bytes) -> str:
    head = data[:256].lstrip()
    if head.startswith(b"{\\rtf"):
        return _from_rtf(data)
    if head.startswith(b"PK\x03\x04"):
        return _from_docx(data)
    if looks_like_html(head.decode("latin-1", errors="ignore")):
        return html_to_text(_from_text(data, "utf-8"))
    # Legacy binary .doc (OLE2): extract clean printable UTF-16LE / ASCII text runs
    chunks: list[str] = []
    for m in re.finditer(rb"(?:[\x20-\x7e\r\n\t]\x00){10,}", data):
        decoded = m.group(0).decode("utf-16-le", errors="ignore")
        cleaned = clean_mail_text(decoded)
        if len(cleaned.split()) >= 3:
            chunks.append(cleaned)
    if not chunks:
        for m in re.finditer(rb"[\x20-\x7e\r\n\t]{16,}", data):
            decoded = m.group(0).decode("latin-1", errors="ignore")
            cleaned = clean_mail_text(decoded)
            if len(cleaned.split()) >= 4 and not re.match(r"^(?:Root Entry|WordDocument|Microsoft|Times New Roman|Calibri)\b", cleaned):
                chunks.append(cleaned)
    return "\n".join(dict.fromkeys(chunks))


def _xlsx_shared(z: zipfile.ZipFile) -> list[str]:
    name = "xl/sharedStrings.xml"
    if name not in z.namelist():
        return []
    root = ET.fromstring(z.read(name))
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    out: list[str] = []
    for si in root.findall(f"{ns}si"):
        out.append("".join((t.text or "") for t in si.iter(f"{ns}t")))
    return out


def _xlsx_cell_value(cell: ET.Element, shared: list[str]) -> str:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    kind = cell.get("t")
    is_el = cell.find(f"{ns}is")
    if is_el is not None:
        return "".join((t.text or "") for t in is_el.iter(f"{ns}t"))
    v = cell.find(f"{ns}v")
    if v is None or v.text is None:
        return ""
    if kind == "s":
        try:
            return shared[int(v.text)]
        except (ValueError, IndexError):
            return v.text
    if kind == "b":
        return "TRUE" if v.text == "1" else "FALSE"
    return v.text


def _from_xlsx_xml(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    shared = _xlsx_shared(z)
    sheets = sorted(
        (n for n in z.namelist() if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")),
        key=lambda s: [int(x) if x.isdigit() else x for x in re.split(r"(\d+)", s)],
    )
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    blocks: list[str] = []
    for idx, sheet in enumerate(sheets[:16], start=1):
        root = ET.fromstring(z.read(sheet))
        rows: list[str] = []
        for row in root.iter(f"{ns}row"):
            cells = [_xlsx_cell_value(c, shared) for c in row.findall(f"{ns}c")]
            cells = [clean_mail_text(c) for c in cells if clean_mail_text(c)]
            if cells:
                rows.append(" | ".join(cells))
            if len(rows) >= 400:
                break
        if rows:
            blocks.append(f"## Sheet {idx}\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def _from_xlsx(data: bytes) -> str:
    try:
        import openpyxl

        for data_only in (True, False):
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=data_only)
            try:
                blocks: list[str] = []
                for name in wb.sheetnames[:16]:
                    ws = wb[name]
                    rows: list[str] = []
                    for row in ws.iter_rows(values_only=True):
                        cells = [_format_cell(v) for v in row]
                        while cells and not cells[-1]:
                            cells.pop()
                        non_empty = [c for c in cells if c]
                        if non_empty:
                            rows.append(" | ".join(c for c in cells if c))
                        if len(rows) >= 400:
                            break
                    if rows:
                        blocks.append(f"## Sheet: {name}\n" + "\n".join(rows))
                if blocks:
                    return "\n\n".join(blocks)
            finally:
                wb.close()
    except Exception:
        pass
    return _from_xlsx_xml(data)


def _from_xls(data: bytes) -> str:
    import xlrd

    book = xlrd.open_workbook(file_contents=data)
    blocks: list[str] = []
    for sheet in book.sheets()[:16]:
        rows: list[str] = []
        for rx in range(min(sheet.nrows, 400)):
            cells: list[str] = []
            for cx in range(sheet.ncols):
                ctype = sheet.cell_type(rx, cx)
                val = sheet.cell_value(rx, cx)
                if ctype == xlrd.XL_CELL_DATE:
                    try:
                        val = xlrd.xldate_as_datetime(val, book.datemode)
                    except Exception:
                        pass
                elif ctype == xlrd.XL_CELL_BOOLEAN:
                    val = "TRUE" if val else "FALSE"
                formatted = _format_cell(val)
                if formatted:
                    cells.append(formatted)
            if cells:
                rows.append(" | ".join(cells))
        if rows:
            blocks.append(f"## Sheet: {sheet.name}\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def _from_ods(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    if "content.xml" not in z.namelist():
        return ""
    root = ET.fromstring(z.read("content.xml"))
    table_ns = "{urn:oasis:names:tc:opendocument:xmlns:table:1.0}"
    blocks: list[str] = []
    for sheet in root.findall(f".//{table_ns}table")[:16]:
        name = sheet.get(f"{table_ns}name") or "Sheet"
        rows: list[str] = []
        for row in sheet.findall(f"{table_ns}table-row"):
            cells: list[str] = []
            for cell in row.findall(f"{table_ns}table-cell"):
                val = clean_mail_text(" ".join(t.strip() for t in cell.itertext() if t.strip()))
                rep = int(cell.get(f"{table_ns}number-columns-repeated") or 1)
                if val:
                    for _ in range(min(rep, 12)):
                        cells.append(val)
            if cells:
                rows.append(" | ".join(cells))
            if len(rows) >= 400:
                break
        if rows:
            blocks.append(f"## Sheet: {name}\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def _from_csv(data: bytes, charset: str, is_tsv: bool = False) -> str:
    raw = _from_text(data, charset)
    delimiter = "\t" if is_tsv else ","
    if not is_tsv:
        try:
            dialect = csv.Sniffer().sniff(raw[:4096], delimiters=",;\t|")
            delimiter = dialect.delimiter
        except Exception:
            delimiter = ","
    rows: list[str] = []
    reader = csv.reader(io.StringIO(raw), delimiter=delimiter)
    for row in reader:
        cells = [clean_mail_text(c) for c in row]
        cells = [c for c in cells if c]
        if cells:
            rows.append(" | ".join(cells))
        if len(rows) >= 500:
            break
    return "\n".join(rows)


def _natural_key(path: str) -> list[Any]:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", path)]


def _from_pptx(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    slides = sorted(
        (n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)),
        key=_natural_key,
    )
    a_ns = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    blocks: list[str] = []
    for idx, slide in enumerate(slides[:60], start=1):
        root = ET.fromstring(z.read(slide))
        texts = [clean_mail_text(t.text or "") for t in root.iter(f"{a_ns}t")]
        texts = [t for t in texts if t]
        notes_txt = ""
        rels_path = f"ppt/slides/_rels/{Path(slide).name}.rels"
        if rels_path in z.namelist():
            try:
                rels_root = ET.fromstring(z.read(rels_path))
                for rel in rels_root:
                    target = str(rel.get("Target") or "")
                    if "notesSlide" in target:
                        resolved = os.path.normpath(os.path.join("ppt/slides", target)).replace("\\", "/")
                        if resolved in z.namelist():
                            n_root = ET.fromstring(z.read(resolved))
                            n_bits = [clean_mail_text(t.text or "") for t in n_root.iter(f"{a_ns}t")]
                            n_bits = [t for t in n_bits if t and not t.isdigit()]
                            if n_bits:
                                notes_txt = "Notes: " + " ".join(n_bits)
                            break
            except Exception:
                pass
        body = " ".join(texts)
        if notes_txt:
            body = f"{body}\n{notes_txt}".strip()
        if body:
            blocks.append(f"[Slide {idx}] {body}")
    return "\n".join(blocks)


def _from_odp(data: bytes) -> str:
    z = zipfile.ZipFile(io.BytesIO(data))
    if "content.xml" not in z.namelist():
        return ""
    root = ET.fromstring(z.read("content.xml"))
    draw_ns = "{urn:oasis:names:tc:opendocument:xmlns:drawing:1.0}"
    blocks: list[str] = []
    for idx, page in enumerate(root.findall(f".//{draw_ns}page")[:60], start=1):
        bits = [clean_mail_text(t) for t in page.itertext() if clean_mail_text(t)]
        if bits:
            blocks.append(f"[Slide {idx}] " + " ".join(bits))
    return "\n".join(blocks)


def _human_ics_dt(value: str) -> str:
    token = (value or "").strip()
    match = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2})(\d{2})?)?", token)
    if not match:
        return token
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    hour, minute = match.group(4), match.group(5)
    try:
        if hour is not None:
            dt = datetime(year, month, day, int(hour), int(minute or 0))
            return f"{dt.day} {dt.strftime('%b %Y, %H:%M')}"
        dt = datetime(year, month, day)
        return f"{dt.day} {dt.strftime('%b %Y')}"
    except ValueError:
        return token


def _from_ics(data: bytes, charset: str) -> str:
    raw = _from_text(data, charset)
    unfolded = re.sub(r"\r?\n[ \t]", "", raw)
    keys = ("SUMMARY", "DESCRIPTION", "DTSTART", "DTEND", "LOCATION", "ORGANIZER", "STATUS")
    lines: list[str] = []
    for line in unfolded.splitlines():
        if ":" not in line:
            continue
        key, val = line.split(":", 1)
        name = key.split(";", 1)[0].upper()
        if name not in keys or not val.strip():
            continue
        value = val.strip().replace("\\n", " ").replace("\\,", ",").replace("\\;", ";")
        if name in {"DTSTART", "DTEND"}:
            value = _human_ics_dt(value)
        lines.append(f"{name}: {value}")
    return "\n".join(lines) or clean_mail_text(raw)


def _from_eml(data: bytes) -> str:
    msg = email.message_from_bytes(data)
    parts: list[str] = []
    for hdr in ("From", "To", "Subject", "Date"):
        raw = msg.get(hdr)
        if raw:
            try:
                val = str(make_header(decode_header(raw)))
            except Exception:
                val = raw
            parts.append(f"{hdr}: {val}")
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_maintype() == "multipart":
                continue
            ctype = part.get_content_type()
            payload = _payload(part)
            if not payload:
                continue
            if ctype == "text/plain" and not _filename(part):
                parts.append(clean_mail_text(_from_text(payload, part.get_content_charset() or "utf-8")))
            elif ctype == "text/html" and not _filename(part):
                parts.append(html_to_text(_from_text(payload, part.get_content_charset() or "utf-8")))
    else:
        payload = _payload(msg)
        if payload:
            txt = _from_text(payload, msg.get_content_charset() or "utf-8")
            parts.append(html_to_text(txt) if msg.get_content_type() == "text/html" else clean_mail_text(txt))
    return "\n".join(p for p in parts if p).strip()


def _from_zip(data: bytes) -> tuple[str, str]:
    total_uncompressed = 0
    chunks: list[str] = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        entries = [
            info
            for info in z.infolist()
            if not info.is_dir()
            and not info.filename.startswith("__MACOSX/")
            and not Path(info.filename).name.startswith(".")
        ]
        for info in entries[:10]:
            if info.file_size > 4_000_000:
                continue
            total_uncompressed += info.file_size
            if total_uncompressed > 10_000_000:
                break
            if info.filename.lower().endswith(".zip"):
                continue
            raw = z.read(info.filename)
            text, _err = _extract_text(Path(info.filename).name, "", raw, "utf-8")
            if text.strip():
                chunks.append(f"[{info.filename}]\n{text.strip()}")
    if chunks:
        return "\n\n".join(chunks), ""
    names = [info.filename for info in z.infolist() if not info.is_dir()][:15]
    return "", ("ZIP archive contained no readable documents" + (f" ({', '.join(names)})" if names else ""))


def _tesseract_exe() -> str | None:
    found = shutil.which("tesseract")
    if found:
        return found
    for candidate in (
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")),
        Path(os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe")),
    ):
        if candidate.is_file():
            return str(candidate)
    return None


def _ocr_tesseract(path: Path) -> str:
    exe = _tesseract_exe()
    if not exe:
        return ""
    try:
        proc = subprocess.run(
            [exe, str(path), "stdout", "-l", "eng", "--psm", "6"],
            capture_output=True,
            timeout=40,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (proc.stdout or b"").decode("utf-8", errors="replace").strip()


def _ocr_windows(path: Path) -> str:
    if os.name != "nt" or not OCR_PS1.is_file():
        return ""
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(OCR_PS1),
                "-Path",
                str(path),
            ],
            capture_output=True,
            timeout=25,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return ""
    out = (proc.stdout or b"").decode("utf-8", errors="replace").strip()
    if proc.returncode != 0 and not out:
        return ""
    return out


def _png_text_chunks(data: bytes) -> str:
    if not data.startswith(b"\x89PNG"):
        return ""
    try:
        from PIL import Image
        from PIL.PngImagePlugin import PngImageFile

        im = Image.open(io.BytesIO(data))
        bits: list[str] = []
        info = getattr(im, "info", {}) or {}
        for key in ("text", "Comment", "Description", "Title"):
            val = info.get(key)
            if isinstance(val, str) and val.strip():
                bits.append(val.strip())
        if isinstance(im, PngImageFile) and im.text:
            for val in im.text.values():
                if isinstance(val, str) and val.strip():
                    bits.append(val.strip())
        return "\n".join(dict.fromkeys(bits))
    except Exception:
        return ""


def _image_meta(data: bytes) -> tuple[int, int]:
    try:
        from PIL import Image

        im = Image.open(io.BytesIO(data))
        return int(im.width or 0), int(im.height or 0)
    except Exception:
        return 0, 0


def _vision_describe_image(data: bytes, filename: str, ocr_hint: str = "") -> str:
    try:
        from modules.ai_engine import describe_image

        return describe_image(data, filename=filename, ocr_hint=ocr_hint)
    except Exception:
        return ""


def _ocr_image(data: bytes, filename: str) -> tuple[str, str]:
    width, height = _image_meta(data)
    if (width and width <= 4) or (height and height <= 4) or len(data) < 400:
        return "", "Tiny image skipped (likely a spacer)"
    chunk = _png_text_chunks(data)
    suffix = Path(filename or "image.png").suffix or ".png"
    if suffix.lower() not in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp", ".gif"}:
        suffix = ".png"
    tmp: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as handle:
            handle.write(data)
            tmp = Path(handle.name)
        tess = _ocr_tesseract(tmp)
        win = _ocr_windows(tmp) if len(tess) < 8 else ""
        text = tess if len(tess) >= len(win) else win
        text = clean_mail_text(text)
        if chunk and chunk.lower() not in text.lower():
            text = f"{text}\n{chunk}".strip()
        if text:
            return text, ""
        if tess or win:
            return "", "OCR ran but found no readable text"
        if chunk:
            return chunk, ""
        engine = "Tesseract not installed; Windows OCR found no readable text"
        if os.name != "nt":
            engine = "No local OCR engine found"
        return "", engine
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass


def _from_image(
    data: bytes,
    filename: str,
    *,
    allow_decorative_skip: bool = True,
    defer_vision: bool = False,
) -> tuple[str, str]:
    width, height = _image_meta(data)
    if (width and width <= 8) or (height and height <= 8) or len(data) < 400:
        return "", "Tiny image skipped (likely a spacer)"
    if defer_vision:
        chunk = _png_text_chunks(data)
        return chunk, ("" if chunk else "Image analysis queued")
    ocr_text, ocr_err = _ocr_image(data, filename)
    vision = _vision_describe_image(data, filename, ocr_hint=ocr_text)
    if vision.strip().upper() == "DECORATIVE":
        if ocr_text.strip() and not allow_decorative_skip:
            return ocr_text.strip(), ""
        return "", "Decorative image skipped"
    if vision.strip():
        combined = vision.strip()
        if ocr_text.strip():
            # Append exact OCR text only if it contributes extra lines not already covered
            missing_lines = [
                ln.strip()
                for ln in ocr_text.splitlines()
                if len(ln.strip()) >= 4 and ln.strip().lower() not in combined.lower()
            ]
            if missing_lines:
                combined = f"{combined}\n\nOCR text:\n" + "\n".join(missing_lines[:40])
        return combined, ""
    if ocr_text.strip():
        return ocr_text.strip(), ""
    return "", ocr_err or "Image contained no readable text"


def _extract_text(
    filename: str,
    ctype: str,
    data: bytes,
    charset: str,
    password: str | None = None,
    *,
    defer_vision: bool = False,
) -> tuple[str, str]:
    name = (filename or "").lower()
    kind = (ctype or "").lower()
    if not data:
        return "", "Empty file"
    if len(data) > MAX_BYTES:
        return "", f"File is larger than {MAX_BYTES // 1_000_000} MB"
    if kind in SKIP_MEDIA or kind.startswith("audio/") or kind.startswith("video/"):
        return "", f"No text to extract from {kind or 'this file type'}"
    try:
        if kind == PDF or name.endswith(".pdf"):
            return _from_pdf(data, password, defer_vision=defer_vision)
        if kind == DOCX or name.endswith((".docx", ".docm")):
            text = _from_docx(data)
            return text, ("" if text.strip() else "Word document had no extractable text")
        if kind == DOC or name.endswith(".doc"):
            text = _from_doc(data)
            return text, ("" if text.strip() else "Legacy .doc had no extractable text")
        if kind == ODT or name.endswith(".odt"):
            text = _from_odt(data)
            return text, ("" if text.strip() else "ODT document had no extractable text")
        if kind == RTF or name.endswith(".rtf"):
            text = _from_rtf(data)
            return text, ("" if text.strip() else "RTF document had no extractable text")
        if kind == XLSX or name.endswith((".xlsx", ".xlsm")):
            text = _from_xlsx(data)
            return text, ("" if text.strip() else "Spreadsheet had no extractable cells")
        if kind == XLS or name.endswith(".xls"):
            text = _from_xls(data)
            return text, ("" if text.strip() else "Spreadsheet had no extractable cells")
        if kind == ODS or name.endswith(".ods"):
            text = _from_ods(data)
            return text, ("" if text.strip() else "Spreadsheet had no extractable cells")
        if kind == PPTX or name.endswith(".pptx"):
            text = _from_pptx(data)
            return text, ("" if text.strip() else "Presentation had no extractable text")
        if kind == ODP or name.endswith(".odp"):
            text = _from_odp(data)
            return text, ("" if text.strip() else "Presentation had no extractable text")
        if kind == ICS or name.endswith(".ics"):
            text = _from_ics(data, charset)
            return text, ("" if text.strip() else "Calendar file had no extractable text")
        if kind == EML or name.endswith(".eml"):
            text = _from_eml(data)
            return text, ("" if text.strip() else "Forwarded email had no extractable text")
        if kind.startswith("image/") or name.endswith(_IMAGE_EXTS):
            return _from_image(data, filename, defer_vision=defer_vision)
        if kind in {"text/html", "application/xhtml+xml"} or name.endswith((".html", ".htm")):
            text = html_to_text(_from_text(data, charset))
            return text, ("" if text.strip() else "HTML had no extractable text")
        if kind in {"text/csv", "application/csv"} or name.endswith((".csv", ".tsv")):
            text = _from_csv(data, charset, is_tsv=name.endswith(".tsv"))
            return text, ("" if text.strip() else "CSV/TSV file was empty")
        if name.endswith(".json") or kind == "application/json":
            raw = _from_text(data, charset)
            try:
                parsed = json.loads(raw)
                text = json.dumps(parsed, ensure_ascii=False, indent=2)
            except Exception:
                text = clean_mail_text(raw)
            return text, ("" if text.strip() else "JSON file was empty")
        if (
            kind.startswith("text/")
            or kind in {"application/xml", "text/xml"}
            or name.endswith((".txt", ".md", ".xml", ".log", ".yaml", ".yml"))
        ):
            raw = _from_text(data, charset)
            text = clean_mail_text(raw)
            return text, ("" if text.strip() else "Text file was empty")
        if name.endswith(".zip") or kind in {"application/zip", "application/x-zip-compressed"}:
            return _from_zip(data)
    except Exception as exc:
        return "", f"Extract failed: {exc}"
    return "", f"No text extractor for {kind or name or 'this file type'}"


def _safe_filename(name: str, index: int) -> str:
    base = SAFE_NAME.sub("_", (name or f"file-{index}").strip())[:80]
    return base or f"file-{index}"


def attachment_dir(message_id: str, scope: str = "") -> Path:
    ensure_storage()
    seed = f"{scope}::{message_id}" if scope else (message_id or "unknown")
    digest = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:40]
    path = ATTACH_DIR / digest
    path.mkdir(parents=True, exist_ok=True)
    return path


def clear_attachment_store(message_id: str, scope: str = "") -> None:
    if not message_id:
        return
    for candidate_seed in ([f"{scope}::{message_id}", message_id] if scope else [message_id]):
        digest = hashlib.sha256(candidate_seed.encode("utf-8")).hexdigest()[:40]
        path = ATTACH_DIR / digest
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def _summarize_text(text: str, filename: str) -> str:
    del filename
    cleaned = clean_mail_text(text)
    if not cleaned:
        return ""
    compact = " ".join(cleaned.split())
    if len(compact) <= 420:
        return compact
    end = max(compact.rfind(". ", 0, 420), compact.rfind("? ", 0, 420), compact.rfind("! ", 0, 420))
    if end >= 80:
        return compact[: end + 1].strip()
    cut = compact[:420].rsplit(" ", 1)[0].rstrip(" ,;:")
    return cut


def _interesting(part: Message) -> bool:
    filename = _filename(part)
    ctype = part.get_content_type()
    disp = str(part.get("Content-Disposition") or "").lower()
    name = (filename or "").lower()
    if "attachment" in disp or filename:
        return True
    if ctype in {PDF, DOCX, DOC, ODT, RTF, XLSX, XLS, ODS, PPTX, ODP, ICS, EML}:
        return True
    if ctype.startswith("image/"):
        return True
    if name.endswith(
        (
            ".pdf",
            ".docx",
            ".docm",
            ".doc",
            ".odt",
            ".rtf",
            ".xlsx",
            ".xlsm",
            ".xls",
            ".ods",
            ".pptx",
            ".odp",
            ".txt",
            ".csv",
            ".tsv",
            ".md",
            ".json",
            ".xml",
            ".log",
            ".html",
            ".htm",
            ".ics",
            ".eml",
            ".zip",
        )
        + _IMAGE_EXTS
    ):
        return True
    return False


def _chunk_for_summary(filename: str, text: str, error: str) -> str:
    label = filename or "file"
    body = clean_mail_text(text)
    if error in {PASSWORD_REQUIRED, WRONG_PASSWORD}:
        return ""
    if body:
        clipped = body[:CHUNK_TEXT]
        return f"### {label}\n{clipped}"
    if error and error not in {"Tiny image skipped (likely a spacer)", "Decorative image skipped"}:
        return f"### {label}\n{_public_error(error)}"
    return f"### {label}"


def extract_attachments(
    msg: Message,
    message_id: str = "",
    *,
    scope: str = "",
    defer_vision: bool = False,
) -> tuple[str, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    chunks: list[str] = []
    used = 0
    store = attachment_dir(message_id, scope=scope) if message_id else None
    for part in msg.walk():
        if used >= MAX_FILES:
            break
        if part.get_content_maintype() == "multipart":
            continue
        if _is_body_part(part):
            continue
        if not _interesting(part):
            continue
        filename = _filename(part)
        ctype = part.get_content_type()
        data = _payload(part)
        if not data:
            continue
        inline_img = (ctype.startswith("image/") or filename.lower().endswith(_IMAGE_EXTS)) and _is_inline_image(part)
        if inline_img:
            width, height = _image_meta(data)
            if len(data) < 2500 or (width and width <= 48) or (height and height <= 48):
                continue
        text, error = _extract_text(
            filename,
            ctype,
            data,
            part.get_content_charset() or "utf-8",
            defer_vision=defer_vision,
        )
        if inline_img and not defer_vision and not text.strip():
            # Skip decorative inline email images/logos that carry no readable text or meaning
            continue
        label = filename or ctype or f"file-{used}"
        stored_name = ""
        if store is not None and data:
            stored_name = _safe_filename(filename or f"part-{used}", used)
            try:
                (store / stored_name).write_bytes(data)
            except OSError as exc:
                error = error or f"Could not store file: {exc}"
                stored_name = ""
        record = _finish_record(
            {
                "filename": label,
                "type": ctype or "application/octet-stream",
                "size": len(data),
                "stored": stored_name,
                "vision_pending": bool(defer_vision and error in {"Image analysis queued", "PDF image reading queued for background AI."}),
                "inline": bool(inline_img),
            },
            text,
            "" if error in {"Image analysis queued", "PDF image reading queued for background AI."} else error,
        )
        records.append(record)
        chunks.append(_chunk_for_summary(label, text, record.get("error") or ""))
        used += 1
    if store is not None and records:
        (store / "index.json").write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    joined = "\n".join(c for c in chunks if c).strip()
    return joined, records


def _public_error(error: str) -> str:
    if error == PASSWORD_REQUIRED:
        return "This PDF is password protected. Enter the password to read it on this PC."
    if error == WRONG_PASSWORD:
        return "That password did not open the PDF."
    return error


def _finish_record(rec: dict[str, Any], text: str, error: str) -> dict[str, Any]:
    updated = dict(rec)
    locked = error in {PASSWORD_REQUIRED, WRONG_PASSWORD}
    updated["summary"] = "" if locked else (_summarize_text(text, str(rec.get("filename") or "")) if text.strip() else "")
    updated["error"] = _public_error(error)
    updated["needs_password"] = locked
    updated["extract_ver"] = EXTRACT_VERSION
    updated["text"] = "" if locked else (text or "")[:PER_FILE_TEXT]
    return updated


def _apply_extract(rec: dict[str, Any], data: bytes, password: str | None = None) -> dict[str, Any]:
    text, error = _extract_text(
        str(rec.get("filename") or ""),
        str(rec.get("type") or ""),
        data,
        "utf-8",
        password,
    )
    updated = _finish_record(rec, text, error)
    updated["vision_pending"] = False
    updated["size"] = len(data) or int(rec.get("size") or 0)
    return updated


def unlock_stored_attachment(
    message_id: str, index: int, password: str, *, scope: str = ""
) -> list[dict[str, Any]]:
    password = (password or "").strip()
    if not password:
        raise ValueError("Enter the PDF password.")
    store = attachment_dir(message_id, scope=scope)
    index_path = store / "index.json"
    if not index_path.is_file() and scope:
        store = attachment_dir(message_id)
        index_path = store / "index.json"
    if not index_path.is_file():
        raise ValueError("Attachment not found")
    try:
        records = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError("Attachment not found") from exc
    if not isinstance(records, list) or index < 0 or index >= len(records):
        raise ValueError("Attachment not found")
    rec = records[index]
    if not isinstance(rec, dict):
        raise ValueError("Attachment not found")
    name = str(rec.get("stored") or "")
    if not name:
        raise ValueError("Attachment not found")
    path = (store / name).resolve()
    try:
        path.relative_to(store.resolve())
    except ValueError as exc:
        raise ValueError("Attachment not found") from exc
    if not path.is_file():
        raise ValueError("Attachment not found")
    data = path.read_bytes()
    updated = _apply_extract(rec, data, password)
    if updated.get("needs_password"):
        records[index] = updated
        try:
            index_path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        except OSError:
            pass
        raise ValueError("That password did not open the PDF.")
    records[index] = updated
    try:
        index_path.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return records


def text_from_records(records: list[dict[str, Any]]) -> str:
    chunks: list[str] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        chunks.append(
            _chunk_for_summary(
                str(rec.get("filename") or "file"),
                str(rec.get("text") or rec.get("summary") or ""),
                str(rec.get("error") or ""),
            )
        )
    return "\n".join(c for c in chunks if c).strip()


def reextract_from_store(message_id: str, *, scope: str = "") -> tuple[str, list[dict[str, Any]]]:
    store = attachment_dir(message_id, scope=scope)
    index_path = store / "index.json"
    if not index_path.is_file() and scope:
        store = attachment_dir(message_id)
        index_path = store / "index.json"
    if not index_path.is_file():
        return "", []
    try:
        records = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return "", []
    if not isinstance(records, list):
        return "", []
    out: list[dict[str, Any]] = []
    chunks: list[str] = []
    for rec in records:
        if not isinstance(rec, dict):
            continue
        name = str(rec.get("stored") or "")
        path = (store / name).resolve() if name else None
        data = b""
        if path is not None:
            try:
                path.relative_to(store.resolve())
                if path.is_file():
                    data = path.read_bytes()
            except (ValueError, OSError):
                data = b""
        if data:
            rec = _apply_extract(rec, data)
            if rec.get("inline") and not str(rec.get("text") or "").strip():
                continue
        elif int(rec.get("extract_ver") or 0) < EXTRACT_VERSION and rec.get("text"):
            rec = dict(rec)
            rec["extract_ver"] = EXTRACT_VERSION
            rec["summary"] = rec.get("summary") or _summarize_text(str(rec.get("text") or ""), str(rec.get("filename") or ""))
        out.append(rec)
        chunks.append(
            _chunk_for_summary(
                str(rec.get("filename") or "file"),
                str(rec.get("text") or ""),
                str(rec.get("error") or ""),
            )
        )
    try:
        index_path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
    return "\n".join(c for c in chunks if c).strip(), out


def load_attachment_file(message_id: str, index: int, *, scope: str = "") -> tuple[Path, str, str] | None:
    store = attachment_dir(message_id, scope=scope)
    index_path = store / "index.json"
    if not index_path.is_file() and scope:
        store = attachment_dir(message_id)
        index_path = store / "index.json"
    if not index_path.is_file():
        return None
    try:
        records = json.loads(index_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(records, list) or index < 0 or index >= len(records):
        return None
    rec = records[index]
    name = str(rec.get("stored") or "")
    if not name:
        return None
    path = (store / name).resolve()
    try:
        path.relative_to(store.resolve())
    except ValueError:
        return None
    if not path.is_file():
        return None
    return path, str(rec.get("filename") or name), str(rec.get("type") or "application/octet-stream")
