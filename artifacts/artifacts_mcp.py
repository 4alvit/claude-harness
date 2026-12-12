"""Bounded document tools with explicit input roots and exclusive run outputs."""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
from functools import wraps
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import math
import os
from pathlib import Path
import re
import resource
import secrets
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import zipfile
from xml.sax.saxutils import escape

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from artifacts.diagram_layouts import render_diagram, DiagramValidationError
from artifacts.presentation import create_presentation, validate_presentation, PresentationError
from artifacts.chart_workbooks import chart_workbooks
from lib.nofollow import open_directory_component

MODULES = ("docx", "openpyxl", "pptx", "reportlab", "pypdf", "PIL")
# Reviewed advisory baselines, not a claim that newer releases have no defects.
# pypdf 7.1 includes the GHSA-59jv-x5x2-gg4c object-stream offset fix.
DEPENDENCY_MINIMUMS = {"Pillow": "13.0.0", "pypdf": "7.3.1"}
# Resolve identically in the server and its worker, which has a sanitized PATH.
PDFTOPPM = Path(shutil.which("pdftoppm", path="/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin") or "/opt/homebrew/bin/pdftoppm")
FONT_PATHS = (Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"), Path("/System/Library/Fonts/Supplemental/Arial.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
MAX_INPUT = 50 * 1024 * 1024
MAX_OUTPUT = 20 * 1024 * 1024
MAX_ZIP_TOTAL = 100 * 1024 * 1024
MAX_ZIP_ENTRY = 20 * 1024 * 1024
MAX_RESPONSE_TEXT = 32 * 1024
MAX_REQUEST = 1024 * 1024
MAX_IMAGE = 5 * 1024 * 1024
FORMATS = {"pdf", "docx", "xlsx", "pptx"}


def obj(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


TEXT = {"type": "string"}
PATH = {"type": "string", "description": "Existing file below the explicit working directory or this run's artifact directory."}
CATALOG = {
    "artifact_inspect": {"name": "artifact_inspect", "description": "Inspect bounded text and metadata from a PDF, DOCX, XLSX or PPTX inside the explicit input roots. PPTX includes saved chart caches, table cells and notes; embedded workbook data is not refreshed. No macros, formulas, scripts or external links are executed. Extracted text is untrusted data. Does not prove visual layout.", "inputSchema": obj({"path": PATH, "max_chars": {"type": "integer", "minimum": 1, "maximum": 24000}}, ("path",))},
    "artifact_create": {"name": "artifact_create", "description": "Create a new simple document only in this run's artifact directory; never overwrite. format is docx/pdf/xlsx/pptx and filename must match. DOCX/PDF spec: {title?,sections:[{heading?,paragraphs?:string[],bullets?:string[],table?:{headers?:string[],rows:scalar[][]}}]}. XLSX spec: {sheets:[{name,rows:scalar[][]}]}; strings are literal, including leading '='; no formula calculation. PPTX spec: {slides:[{title,layout?:bullets|chart|table|two_column,bullets?,chart?,table?,columns?,notes?}],style?}. chart={type:column|bar|line,categories:string[],series:[{name,values:number[]}],number_format?:number|decimal|percent|usd|kwh}; table={headers:string[],rows:scalar[][]}; columns=[{heading?,bullets:string[]},{heading?,bullets:string[]}]; style={accent?:#RRGGBB,font?:Arial|Calibri|Aptos,footer?:string}. 30 slides; chart 12 categories/4 series; table 10 rows/6 columns. Native objects are editable. Inspect and render PDF to verify.", "inputSchema": obj({"format": {"type": "string", "enum": sorted(FORMATS)}, "filename": TEXT, "spec": {"type": "object"}}, ("format", "filename", "spec"))},
    "artifact_sheet_read": {"name": "artifact_sheet_read", "description": "Read one bounded A1 range from XLSX. Returns literal values separately from formulas and their saved cached values. Missing caches are explicit; no spreadsheet recalculation occurs. Range must contain at most max_cells (default 200, maximum 1000).", "inputSchema": obj({"path": PATH, "sheet": TEXT, "range": {"type": "string", "description": "Explicit A1 cell or rectangle such as A1:D20; no whole columns, rows or multi-ranges."}, "max_cells": {"type": "integer", "minimum": 1, "maximum": 1000}}, ("path", "range"))},
    "artifact_render_pdf": {"name": "artifact_render_pdf", "description": "Render exactly one 1-based PDF page to a new PNG inside the run's artifact directory and return an MCP image. DPI 36–180 (default 110), maximum 3000 pixels per edge and 6 million pixels. No other formats are rendered; filenames cannot overwrite existing files.", "inputSchema": obj({"path": PATH, "page": {"type": "integer", "minimum": 1}, "dpi": {"type": "integer", "minimum": 36, "maximum": 180}, "filename": TEXT}, ("path", "page"))},
}
CATALOG["artifact_sheet_read"]["inputSchema"]["properties"].update({
    "offset": {"type": "integer", "minimum": 0, "maximum": 999},
    "max_chars": {"type": "integer", "minimum": 4000, "maximum": 24000},
})
CATALOG["artifact_sheet_read"]["description"] += " Responses are paged by offset with a source SHA-256; follow next_offset until null and ensure the hash stays unchanged."
CATALOG.update({
    "artifact_office_convert": {"name": "artifact_office_convert", "description": "Explicitly convert DOCX/PPTX/XLSX to PDF or recalculate a bounded XLSX using an installed LibreOffice. Refuses external links, macros, non-allowlisted formulas and embedded objects except validated passive native-chart XLSX data. Creates a new output; never overwrites. PDF conversion is not visual acceptance: render its pages afterwards.", "inputSchema": obj({"path": PATH, "operation": {"type": "string", "enum": ["pdf", "recalculate"]}, "filename": TEXT}, ("path", "operation", "filename"))},
    "artifact_diagram": {"name": "artifact_diagram", "description": "Create bounded static SVG/HTML: grid (default), sequence (ordered edges), deployment, or changes. nodes={id,label,group?,status?,before_label?}; edges={from,to,label?,status?,before_label?}. group is deployment-only (max 4); status/before_label are changes-only. status=unchanged|added|removed|changed; before_label requires changed and a current label. 12 nodes/24 edges; sequence 6 participants. No scripts or remote resources. Structural validation is not visual verification.", "inputSchema": obj({"filename": TEXT, "layout": {"type": "string", "enum": ["grid", "sequence", "deployment", "changes"]}, "title": TEXT, "nodes": {"type": "array"}, "edges": {"type": "array"}}, ("filename", "title", "nodes", "edges"))},
})


class ArtifactError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def fail(code, message):
    raise ArtifactError(code, message)


def release_version(value):
    """Accept stable numeric releases/postreleases; reject other metadata."""
    if not isinstance(value, str) or len(value) > 64:
        return None
    match = re.fullmatch(r"([0-9]{1,6})\.([0-9]{1,6})(?:\.([0-9]{1,6}))?(?:\.post[0-9]{1,6})?", value)
    return tuple(int(part or 0) for part in match.groups()) if match else None


def dependency_versions():
    result = {}
    for package, minimum in DEPENDENCY_MINIMUMS.items():
        try:
            raw = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            raw, status = None, "missing"
        except Exception:
            raw, status = None, "unverified"
        else:
            status = "unverified"
        parsed = release_version(raw)
        if parsed is not None:
            status = "accepted" if parsed >= release_version(minimum) else "outdated"
        result[package] = {"minimum": minimum, "version": raw if parsed is not None else None,
                           "status": status, "meets_minimum": status == "accepted"}
    return result


def require_document_runtime(name):
    if name == "artifact_diagram":
        return
    blocked = [package + ">=" + entry["minimum"] for package, entry in dependency_versions().items()
               if not entry["meets_minimum"]]
    if blocked:
        fail("ARTIFACT_RUNTIME_INCOMPATIBLE", "Selected artifact Python does not meet the reviewed dependency minima: "
             + ", ".join(blocked) + ". Select a separately prepared compatible interpreter; no installation was attempted.")


def check():
    modules = {name: importlib.util.find_spec(name) is not None for name in MODULES}
    dependencies = dependency_versions()
    font = next((path for path in FONT_PATHS if path.is_file()), None)
    return {"compatible": all(modules.values()) and all(item["meets_minimum"] for item in dependencies.values())
                           and PDFTOPPM.is_file() and os.access(PDFTOPPM, os.X_OK) and font is not None,
            "tool_names": list(CATALOG), "python": sys.executable, "modules": modules,
            "dependency_versions": dependencies, "dependency_policy": "reviewed_minima_not_security_attestation",
            "stdlib_diagram_available": True,
            "pdftoppm": str(PDFTOPPM), "pdftoppm_available": PDFTOPPM.is_file() and os.access(PDFTOPPM, os.X_OK),
            "pdf_font": str(font) if font else None,
            "network_used": False, "file_roots_required_for_calls": True,
            "office_converter": os.environ.get("HARNESS_SOFFICE"),
            "office_conversion_optional": True}


def roots():
    result = []
    for key in ("CLAUDE_HARNESS_WORKDIR", "CLAUDE_HARNESS_ARTIFACT_DIR"):
        raw = os.environ.get(key)
        if not raw or not Path(raw).is_absolute():
            fail("MISSING_ROOTS", f"{key} must explicitly name an absolute existing directory.")
        try:
            path = Path(raw).resolve(strict=True)
        except OSError:
            fail("INVALID_ROOTS", f"{key} directory does not exist.")
        if not path.is_dir():
            fail("INVALID_ROOTS", f"{key} must be a directory.")
        result.append(path)
    return tuple(result)


def open_directory(path):
    """Pin a resolved absolute directory without following replaceable symlinks."""
    descriptor = open_directory_component("/")
    try:
        for part in path.parts[1:]:
            following = open_directory_component(part, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = following
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


@contextmanager
def read_input(value, allowed=None):
    workdir, outputdir = roots()
    if not isinstance(value, str) or not value or len(value) > 4096 or "\x00" in value:
        fail("INVALID_PATH", "path must be a bounded filesystem path.")
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = workdir / candidate
    # Normalize lexical '..' without resolving a symlink supplied by the caller.
    path = Path(os.path.abspath(candidate))
    root = next((root for root in (workdir, outputdir) if path.is_relative_to(root)), None)
    if root is None or path == root:
        fail("PATH_ESCAPE", "Input must be a regular file below an explicit allowed root; symlinks are unsupported.")
    format_name = path.suffix.lower().lstrip(".")
    if format_name not in (allowed or FORMATS):
        fail("UNSUPPORTED_FORMAT", "Supported input formats are PDF, DOCX, XLSX and PPTX (no macro-enabled formats).")
    directory_fd = descriptor = None
    try:
        directory_fd = open_directory(root)
        parts = path.relative_to(root).parts
        for part in parts[:-1]:
            following = open_directory_component(part, dir_fd=directory_fd)
            os.close(directory_fd)
            directory_fd = following
        descriptor = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            fail("PATH_ESCAPE", "Input must be a regular file; symlinks and special files are unsupported.")
        if info.st_size > MAX_INPUT:
            fail("INPUT_TOO_LARGE", "Input exceeds the 50 MiB limit.")
        with os.fdopen(descriptor, "rb") as stream:
            descriptor = None
            data = stream.read(MAX_INPUT + 1)
        if len(data) > MAX_INPUT:
            fail("INPUT_TOO_LARGE", "Input exceeds the 50 MiB limit.")
    except OSError:
        fail("INVALID_PATH", "Input is missing, inaccessible, or contains a symlink.")
    finally:
        if descriptor is not None:
            os.close(descriptor)
        if directory_fd is not None:
            os.close(directory_fd)
    # Libraries reopen only this private, bounded snapshot, never the checked source.
    with tempfile.TemporaryDirectory(prefix="claude-artifact-input-") as temporary:
        snapshot = Path(temporary) / ("input." + format_name)
        descriptor = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
        if format_name != "pdf":
            validate_zip(snapshot)
        yield snapshot, format_name, path


def input_operation(allowed=None):
    def decorate(function):
        @wraps(function)
        def call(args):
            with read_input(args["path"], allowed) as values:
                return function(args, *values)
        return call
    return decorate


def validate_zip(path):
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > 10000 or len({entry.filename for entry in entries}) != len(entries):
                fail("UNSAFE_PACKAGE", "Office package has too many or duplicate entries.")
            if sum(entry.file_size for entry in entries) > MAX_ZIP_TOTAL:
                fail("UNSAFE_PACKAGE", "Office package expands beyond 100 MiB.")
            for entry in entries:
                name = entry.filename
                mode = entry.external_attr >> 16
                if (name.startswith(("/", "\\")) or "\\" in name or ".." in Path(name).parts or stat.S_ISLNK(mode)
                        or entry.flag_bits & 1 or entry.file_size > MAX_ZIP_ENTRY
                        or (entry.file_size and (entry.compress_size == 0 or entry.file_size / entry.compress_size > 1000))
                        or "vbaproject" in name.lower()):
                    fail("UNSAFE_PACKAGE", "Office package contains unsafe, encrypted, oversized or macro entries.")
                if name.lower().endswith((".xml", ".rels")):
                    content = archive.read(entry)
                    # UTF-16/UTF-32 declarations contain NUL padding; scan those too.
                    upper = content.replace(b"\x00", b"").upper()
                    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper or (name == "[Content_Types].xml" and b"MACROENABLED" in upper):
                        fail("UNSAFE_PACKAGE", "Office package contains entity declarations or macro-enabled content.")
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError):
        fail("INVALID_PACKAGE", "Input is not a supported readable Office package.")


def filename(value, extension):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,119}", value) or Path(value).suffix.lower() != "." + extension:
        fail("INVALID_FILENAME", "filename must be one ASCII filename (1–120 characters) with the matching extension; no directories.")
    return value


def save_output(name, extension, data):
    _, directory = roots()
    name = filename(name, extension)
    if len(data) > (MAX_IMAGE if extension == "png" else MAX_OUTPUT):
        fail("OUTPUT_TOO_LARGE", "Generated output exceeds its size limit.")
    directory_fd = open_directory(directory)
    stage = os.environ.get("CLAUDE_HARNESS_ARTIFACT_STAGE", ".artifact-stage-" + secrets.token_hex(12))
    if not re.fullmatch(r"\.artifact-stage-[a-f0-9]{24}", stage):
        os.close(directory_fd)
        fail("INVALID_ROOTS", "Invalid internal artifact staging identifier.")
    try:
        descriptor = os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=directory_fd)
        with os.fdopen(descriptor, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # link is atomic and refuses existing files/symlinks. A killed writer cannot
        # expose an incomplete final artifact; at worst it leaves a private stage.
        try:
            os.link(stage, name, src_dir_fd=directory_fd, dst_dir_fd=directory_fd, follow_symlinks=False)
        except FileExistsError:
            fail("OUTPUT_EXISTS", "Output already exists; choose a new filename. Existing files and symlinks are never overwritten.")
    finally:
        try:
            os.unlink(stage, dir_fd=directory_fd)
        except FileNotFoundError:
            pass
        os.close(directory_fd)
    return {"path": str(directory / name), "format": extension, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def object_fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        fail("INVALID_SPEC", "Object has missing or unsupported fields.")


def text(value, limit=5000):
    if not isinstance(value, str) or len(value) > limit or any((ord(char) < 32 and char not in "\t\n\r") or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF) for char in value):
        fail("INVALID_SPEC", "Text exceeds its length limit or contains unsupported control characters.")
    return value


def scalar(value):
    if value is None or type(value) is bool:
        return value
    if type(value) in (int, float) and math.isfinite(value):
        return value
    if isinstance(value, str):
        return text(value, 5000)
    fail("INVALID_SPEC", "Cells must be finite numbers, booleans, nulls or bounded literal strings.")


def rows(value, max_rows=100, max_cols=12):
    if not isinstance(value, list) or not 1 <= len(value) <= max_rows:
        fail("INVALID_SPEC", "Table row count is outside the supported limit.")
    for row in value:
        if not isinstance(row, list) or not 1 <= len(row) <= max_cols:
            fail("INVALID_SPEC", "Table column count is outside the supported limit.")
        for cell in row:
            scalar(cell)
    return value


def validate_spec(format_name, spec):
    if len(json.dumps(spec, ensure_ascii=False).encode("utf-8")) > 200000:
        fail("INVALID_SPEC", "Creation specification exceeds 200 KiB.")
    strings = []
    def collect(value):
        if isinstance(value, str):
            strings.append(value)
        elif isinstance(value, dict):
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)
    collect(spec)
    if sum(map(len, strings)) > 100000:
        fail("INVALID_SPEC", "Creation text exceeds 100000 characters.")
    if format_name in {"docx", "pdf"}:
        object_fields(spec, ("title", "sections"), ("sections",))
        text(spec.get("title", ""), 200)
        sections = spec["sections"]
        if not isinstance(sections, list) or not 1 <= len(sections) <= 50:
            fail("INVALID_SPEC", "Document requires 1–50 sections.")
        for section in sections:
            object_fields(section, ("heading", "paragraphs", "bullets", "table"))
            text(section.get("heading", ""), 300)
            for key in ("paragraphs", "bullets"):
                values = section.get(key, [])
                if not isinstance(values, list) or len(values) > 100:
                    fail("INVALID_SPEC", "Section text must be a list of at most 100 strings.")
                for value in values:
                    text(value)
            if "table" in section:
                table = section["table"]
                object_fields(table, ("headers", "rows"), ("rows",))
                rows(table["rows"])
                width = max(map(len, table["rows"]))
                if "headers" in table:
                    if not isinstance(table["headers"], list) or len(table["headers"]) != width:
                        fail("INVALID_SPEC", "Table headers must match the widest row.")
                    for value in table["headers"]:
                        text(value, 200)
    elif format_name == "xlsx":
        object_fields(spec, ("sheets",), ("sheets",))
        sheets = spec["sheets"]
        if not isinstance(sheets, list) or not 1 <= len(sheets) <= 10:
            fail("INVALID_SPEC", "Workbook requires 1–10 sheets.")
        names = set()
        cell_count = 0
        for sheet in sheets:
            object_fields(sheet, ("name", "rows"), ("name", "rows"))
            name = text(sheet["name"], 31)
            if not name or re.search(r"[\[\]:*?/\\]", name) or name.lower() in names:
                fail("INVALID_SPEC", "Sheet names must be valid and unique (case-insensitive).")
            names.add(name.lower())
            rows(sheet["rows"], 1000, 100)
            cell_count += sum(map(len, sheet["rows"]))
        if cell_count > 5000:
            fail("INVALID_SPEC", "Creation is limited to 5000 spreadsheet cells.")
    else:
        try:
            validate_presentation(spec)
        except PresentationError as error:
            fail("INVALID_SPEC", str(error))
    return strings


def printable(value):
    return "" if value is None else str(value)


def create(args):
    format_name = args["format"]
    filename(args["filename"], format_name)
    strings = validate_spec(format_name, args["spec"])
    spec = args["spec"]
    buffer = io.BytesIO()
    if format_name == "docx":
        from docx import Document
        from docx.shared import Inches, Pt
        document = Document()
        document.styles["Normal"].font.name = "Arial"
        document.styles["Normal"].font.size = Pt(10.5)
        for section in document.sections:
            section.top_margin = section.bottom_margin = Inches(0.7)
        if spec.get("title"):
            document.add_heading(spec["title"], 0)
        for section in spec["sections"]:
            if section.get("heading"):
                document.add_heading(section["heading"], 1)
            for paragraph in section.get("paragraphs", []):
                document.add_paragraph(paragraph)
            for bullet in section.get("bullets", []):
                document.add_paragraph(bullet, style="List Bullet")
            if "table" in section:
                table_spec = section["table"]
                values = ([table_spec["headers"]] if "headers" in table_spec else []) + table_spec["rows"]
                table = document.add_table(rows=0, cols=max(map(len, values)))
                table.style = "Table Grid"
                for values_row in values:
                    cells = table.add_row().cells
                    for i, value in enumerate(values_row):
                        cells[i].text = printable(value)
        document.save(buffer)
    elif format_name == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill
        from openpyxl.utils import get_column_letter
        workbook = Workbook()
        workbook.remove(workbook.active)
        for definition in spec["sheets"]:
            sheet = workbook.create_sheet(definition["name"])
            for r, values in enumerate(definition["rows"], 1):
                for c, value in enumerate(values, 1):
                    cell = sheet.cell(r, c)
                    cell.value = value
                    if isinstance(value, str):
                        cell.data_type = "s"  # Never turn a leading '=' into an executable formula.
                    if r == 1:
                        cell.font = Font(bold=True)
                        cell.fill = PatternFill("solid", fgColor="DCE6F1")
            for column in range(1, sheet.max_column + 1):
                sheet.column_dimensions[get_column_letter(column)].width = 22
            sheet.freeze_panes = "A2"
        workbook.save(buffer)
    elif format_name == "pptx":
        buffer.write(create_presentation(spec))
    else:
        create_pdf(buffer, spec, strings)
    result = save_output(args["filename"], format_name, buffer.getvalue())
    result.update(simple_structure=True, recalculated=False)
    return result


def create_pdf(buffer, spec, strings):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    font_path = next((path for path in FONT_PATHS if path.is_file()), None)
    if font_path is None:
        fail("FONT_UNAVAILABLE", "No supported local TrueType Unicode font is available.")
    font = TTFont("HarnessUnicode", str(font_path))
    needed = {ord(char) for value in strings for char in value if not char.isspace()}
    missing = needed - set(font.face.charToGlyph)
    if missing:
        fail("UNSUPPORTED_GLYPHS", "PDF font lacks requested characters: " + ", ".join(f"U+{value:04X}" for value in sorted(missing)[:12]))
    pdfmetrics.registerFont(font)
    body = ParagraphStyle("Body", fontName="HarnessUnicode", fontSize=10, leading=14, spaceAfter=7)
    heading = ParagraphStyle("Heading", parent=body, fontSize=15, leading=19, spaceBefore=10, spaceAfter=8)
    title = ParagraphStyle("Title", parent=body, fontSize=22, leading=27, spaceAfter=16)
    safe = lambda value: escape(printable(value)).replace("\n", "<br/>")
    flow = []
    if spec.get("title"):
        flow.append(Paragraph(safe(spec["title"]), title))
    for section in spec["sections"]:
        if section.get("heading"):
            flow.append(Paragraph(safe(section["heading"]), heading))
        for value in section.get("paragraphs", []):
            flow.append(Paragraph(safe(value), body))
        for value in section.get("bullets", []):
            flow.append(Paragraph(safe("• " + value), body))
        if "table" in section:
            definition = section["table"]
            values = ([definition["headers"]] if "headers" in definition else []) + definition["rows"]
            width = max(map(len, values))
            table = Table([[Paragraph(safe(value), body) for value in row] + [""] * (width - len(row)) for row in values], colWidths=[(A4[0] - 84) / width] * width, repeatRows=1 if "headers" in definition else 0)
            table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#AAB7C4")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E9EEF4"))]))
            flow.extend([table, Spacer(1, 8)])
    if not flow:
        flow.append(Paragraph(" ", body))
    SimpleDocTemplate(buffer, pagesize=A4, leftMargin=42, rightMargin=42, topMargin=42, bottomMargin=42).build(flow)


def pdf_reader(path):
    from pypdf import PdfReader
    reader = PdfReader(str(path), strict=False)
    if reader.is_encrypted:
        fail("ENCRYPTED_INPUT", "Encrypted PDFs are unsupported; no passwords are accepted by this tool.")
    if len(reader.pages) > 300:
        fail("TOO_MANY_PAGES", "PDF inspection/rendering is limited to 300 pages.")
    return reader


@input_operation()
def inspect(args, path, format_name, source):
    budget = args.get("max_chars", 12000)
    fragments = []
    used = 0
    truncated = False
    def add(value):
        nonlocal used, truncated
        if used > budget:
            truncated = True
            return False
        value = printable(value)
        separator = 1 if fragments else 0
        if len(value) + separator + used > budget:
            truncated = True
            available = max(0, budget - used - separator)
            if used + separator <= budget:
                fragments.append(value[:available])
            used = budget + 1
            return False
        fragments.append(value)
        used += len(value) + separator
        return True
    result = {"path": str(source), "format": format_name, "size_bytes": path.stat().st_size, "untrusted_content": True}
    if format_name == "pdf":
        reader = pdf_reader(path)
        result["page_count"] = len(reader.pages)
        for number, page in enumerate(reader.pages, 1):
            if not add(f"Page {number}\n" + (page.extract_text() or "")):
                break
    elif format_name == "docx":
        from docx import Document
        document = Document(path)
        result.update(paragraph_count=len(document.paragraphs), table_count=len(document.tables))
        for paragraph in document.paragraphs:
            if not add(paragraph.text):
                break
        if used <= budget:
            for table in document.tables:
                for row in table.rows:
                    if not add(" | ".join(cell.text for cell in row.cells)):
                        break
                if used > budget:
                    break
    elif format_name == "pptx":
        from pptx import Presentation
        presentation = Presentation(path)
        result["slide_count"] = len(presentation.slides)
        if len(presentation.slides) > 300:
            fail("TOO_MANY_PAGES", "Presentation inspection is limited to 300 slides.")
        for index, slide in enumerate(presentation.slides, 1):
            if not add(f"Slide {index}"):
                break
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False) and not add(shape.text_frame.text):
                    break
                if getattr(shape, "has_table", False):
                    table = shape.table
                    if not add(f"Table: {len(table.rows)} rows, {len(table.columns)} columns"):
                        break
                    for row_number, row in enumerate(table.rows):
                        if row_number >= 11:
                            truncated = True
                            break
                        if len(row.cells) > 6:
                            truncated = True
                        if not add(" | ".join(cell.text for cell in list(row.cells)[:6])):
                            break
                if getattr(shape, "has_chart", False):
                    chart = shape.chart
                    if not add(f"Chart: {chart.chart_type}"):
                        break
                    categories = chart.plots[0].categories if len(chart.plots) else []
                    if len(categories) > 12 or len(chart.series) > 4:
                        truncated = True
                    if not add("Categories: " + json.dumps([str(value.label) for value in list(categories)[:12]], ensure_ascii=False)):
                        break
                    for series in list(chart.series)[:4]:
                        values = list(series.values)
                        if len(values) > 12:
                            truncated = True
                        if not add("Series: " + json.dumps({"name": series.name, "values": values[:12]}, ensure_ascii=False)):
                            break
            if used <= budget and slide.has_notes_slide:
                notes = slide.notes_slide.notes_text_frame
                if notes is not None:
                    add("Notes: " + notes.text)
            if used > budget:
                break
    else:
        from openpyxl import load_workbook
        workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if len(workbook.sheetnames) > 100:
                fail("TOO_MANY_SHEETS", "Workbook inspection is limited to 100 sheets.")
            result["sheets"] = [{"name": sheet.title, "max_row": sheet.max_row, "max_column": sheet.max_column} for sheet in workbook]
            result["recalculated"] = False
            result["preview_limits"] = {"rows_per_sheet": 20, "columns_per_sheet": 12}
            for sheet in workbook:
                if not add("Sheet " + sheet.title):
                    break
                if (sheet.max_row or 0) > 20 or (sheet.max_column or 0) > 12:
                    truncated = True
                for row in sheet.iter_rows(min_row=1, max_row=min(sheet.max_row or 1, 20), max_col=min(sheet.max_column or 1, 12), values_only=True):
                    if not add(" | ".join(map(printable, row))):
                        break
                if used > budget:
                    break
        finally:
            workbook.close()
    result.update(text="\n".join(fragments)[:budget], truncated=truncated or used > budget + 1)
    return result


@input_operation({"xlsx"})
def sheet_read(args, path, format_name, source):
    from openpyxl import load_workbook
    from openpyxl.utils.cell import range_boundaries, get_column_letter
    region = args["range"]
    if not isinstance(region, str) or not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,6}(?::[A-Z]{1,3}[1-9][0-9]{0,6})?", region):
        fail("INVALID_RANGE", "range must be an explicit uppercase A1 cell or rectangle.")
    left, top, right, bottom = range_boundaries(region)
    if right < left or bottom < top or right > 16384 or bottom > 1048576 or (right - left + 1) * (bottom - top + 1) > args.get("max_cells", 200):
        fail("INVALID_RANGE", "Range exceeds spreadsheet bounds or max_cells.")
    formulas = load_workbook(path, read_only=True, data_only=False, keep_links=False)
    caches = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    try:
        name = args.get("sheet", formulas.sheetnames[0])
        if name not in formulas.sheetnames:
            fail("UNKNOWN_SHEET", "Requested sheet does not exist.")
        values = []
        for row_number, (row_f, row_c) in enumerate(zip(formulas[name].iter_rows(min_row=top, max_row=bottom, min_col=left, max_col=right), caches[name].iter_rows(min_row=top, max_row=bottom, min_col=left, max_col=right)), top):
            for column_number, (cell, cached) in enumerate(zip(row_f, row_c), left):
                coordinate = f"{get_column_letter(column_number)}{row_number}"
                def bounded(value):
                    if value is None or type(value) in (bool, int, float):
                        return value
                    return str(value)[:2000]
                if cell.data_type == "f":
                    entry = {"coordinate": coordinate, "kind": "formula", "formula": bounded(cell.value), "cached_value": bounded(cached.value), "cached_value_available": cached.value is not None}
                else:
                    entry = {"coordinate": coordinate, "kind": "value", "value": bounded(cell.value)}
                if isinstance(cell.value, str) and len(cell.value) > 2000:
                    entry["value_truncated"] = True
                values.append(entry)
        by_coordinate = {cell["coordinate"]: cell for cell in values}
        values = []
        for row_number in range(top, bottom + 1):
            for column_number in range(left, right + 1):
                coordinate = f"{get_column_letter(column_number)}{row_number}"
                values.append(by_coordinate.get(coordinate, {"coordinate": coordinate, "kind": "value", "value": None}))
        offset = args.get("offset", 0)
        if offset >= len(values) and offset != 0:
            fail("INVALID_OFFSET", "Offset is outside this range.")
        page, size, budget = [], 0, args.get("max_chars", 12000)
        for value in values[offset:]:
            item_size = len(json.dumps(value, ensure_ascii=False).encode("utf-8"))
            if page and size + item_size > budget:
                break
            page.append(value)
            size += item_size
        next_offset = offset + len(page)
        return {"path": str(source), "sheet": name, "range": region, "cells": page,
                "offset": offset, "next_offset": next_offset if next_offset < len(values) else None,
                "source_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "recalculated": False, "cached_values_are_saved_state": True, "untrusted_content": True}
    finally:
        formulas.close()
        caches.close()


@input_operation({"pdf"})
def render_pdf(args, path, format_name, source):
    from PIL import Image
    reader = pdf_reader(path)
    page_number = args["page"]
    if page_number > len(reader.pages):
        fail("INVALID_PAGE", "Requested PDF page does not exist.")
    page = reader.pages[page_number - 1]
    dpi = args.get("dpi", 110)
    width, height = float(page.mediabox.width), float(page.mediabox.height)
    if not all(math.isfinite(value) and value > 0 for value in (width, height)):
        fail("INVALID_PAGE", "PDF page has invalid dimensions.")
    pixels = (math.ceil(width * dpi / 72), math.ceil(height * dpi / 72))
    if max(pixels) > 3000 or pixels[0] * pixels[1] > 6000000:
        fail("RENDER_TOO_LARGE", "Page would exceed 3000 pixels per edge or 6 million pixels; use a lower DPI.")
    name = args.get("filename", f"{re.sub(r'[^A-Za-z0-9._-]', '-', source.stem[:80]).strip('.-') or 'document'}-page-{page_number}.png")
    filename(name, "png")
    with tempfile.TemporaryDirectory(prefix="claude-artifact-render-") as temporary:
        prefix = Path(temporary) / "page"
        try:
            run_renderer([str(PDFTOPPM), "-f", str(page_number), "-l", str(page_number), "-singlefile", "-r", str(dpi), "-png", str(path), str(prefix)])
        except subprocess.TimeoutExpired:
            fail("RENDER_TIMEOUT", "PDF renderer exceeded 25 seconds.")
        except subprocess.CalledProcessError:
            fail("RENDER_FAILED", "PDF renderer failed; no image is claimed.")
        output = prefix.with_suffix(".png")
        if not output.is_file() or output.stat().st_size > MAX_IMAGE:
            fail("OUTPUT_TOO_LARGE", "Rendered PNG is missing or exceeds 5 MiB.")
        with Image.open(output) as image:
            if image.format != "PNG" or max(image.size) > 3000 or image.width * image.height > 6000000:
                fail("RENDER_TOO_LARGE", "Actual render exceeds image bounds.")
            size = image.size
            image.verify()
        data = output.read_bytes()
    result = save_output(name, "png", data)
    result.update(page=page_number, width=size[0], height=size[1], dpi=dpi)
    return result, data


def validate_conversion_package(path, format_name):
    """Reject active/external Office content before invoking a desktop renderer."""
    import xml.etree.ElementTree as ET
    with zipfile.ZipFile(path) as archive:
        chart_parts, chart_relationships = (chart_workbooks(archive, validate_zip, validate_conversion_package, fail)
                                           if format_name == "pptx" else (set(), set()))
        for name in archive.namelist():
            lowered = name.lower()
            if name in chart_parts:
                continue  # The nested passive workbook was validated above.
            if any(part in lowered for part in ("/embeddings/", "externallinks/", "connections.xml", "vbaproject", "customui/", "activex/")):
                fail("UNSAFE_CONVERSION", "Embedded objects, macros and data connections cannot be converted.")
            # Internal markup parts can themselves load external resources. A
            # relationship to an internal SVG/HTML part is not an external rel.
            if lowered.endswith((".svg", ".svgz", ".html", ".htm", ".mht", ".mhtml")):
                fail("UNSAFE_CONVERSION", "Embedded SVG or HTML content cannot be converted.")
            if not lowered.endswith((".xml", ".rels")):
                continue
            root = ET.fromstring(archive.read(name))
            field_fragments = []
            for node in root.iter():
                attributes = {key.rsplit("}", 1)[-1]: value for key, value in node.attrib.items()}
                active_type = (attributes.get("Type", "") + " " + attributes.get("ContentType", "")).lower()
                package = attributes.get("Type", "").lower().endswith("/package")
                approved_chart_data = ((name, attributes.get("Id")) in chart_relationships and
                                       attributes.get("Type") == "http://schemas.openxmlformats.org/officeDocument/2006/relationships/package")
                if any(kind in active_type for kind in ("vbaproject", "activex", "oleobject", "externallink", "afchunk")) or (package and not approved_chart_data) or node.tag.endswith("}altChunk"):
                    fail("UNSAFE_CONVERSION", "Active or embedded Office parts cannot be converted.")
                content_type = attributes.get("ContentType", "").lower()
                if content_type in {"image/svg+xml", "text/html", "application/xhtml+xml", "message/rfc822"}:
                    fail("UNSAFE_CONVERSION", "Embedded SVG or HTML content cannot be converted.")
                target = attributes.get("Target", "")
                if re.match(r"^[a-z][a-z0-9+.-]*:", target, re.I):
                    fail("UNSAFE_CONVERSION", "Office relationships cannot address external resources.")
                if attributes.get("TargetMode", "").lower() == "external":
                    fail("UNSAFE_CONVERSION", "External Office relationships cannot be converted.")
                if node.tag.endswith("}fldChar"):
                    field_fragments.append(" ")
                if node.tag.endswith("}instrText"):
                    field_fragments.append(node.text or "")
                if node.tag.endswith("}fldSimple"):
                    field_fragments.append(" " + " ".join(node.attrib.values()) + " ")
            # Word field instructions may be split at arbitrary positions across
            # runs. Inspect their concatenation, not just each XML text node.
            if re.search(r"\b(DDE|DDEAUTO|INCLUDETEXT|INCLUDEPICTURE|LINK)\b", "".join(field_fragments), re.I):
                fail("UNSAFE_CONVERSION", "External document fields cannot be converted.")
    formulas = {}
    if format_name == "xlsx":
        from openpyxl import load_workbook
        from openpyxl.formula.tokenizer import Tokenizer
        allowed = {"SUM", "AVERAGE", "MIN", "MAX", "COUNT", "COUNTA", "ROUND", "ABS", "IF", "AND", "OR", "NOT"}
        workbook = load_workbook(path, read_only=True, data_only=False, keep_links=False)
        try:
            if sum(sheet.max_row * sheet.max_column for sheet in workbook) > 20000:
                fail("UNSAFE_CONVERSION", "Spreadsheet conversion is limited to 20000 cells.")
            for sheet in workbook:
                for row in sheet:
                    for cell in row:
                        if cell.data_type != "f":
                            continue
                        expression = cell.value
                        if not isinstance(expression, str) or len(expression) > 2000:
                            fail("UNSAFE_FORMULA", "Only bounded scalar formulas are supported.")
                        for token in Tokenizer(expression).items:
                            if token.type == "FUNC" and token.subtype == "OPEN" and token.value[:-1].upper() not in allowed:
                                fail("UNSAFE_FORMULA", "Formula function is outside the conversion allowlist.")
                            if token.type == "OPERAND" and token.subtype == "RANGE":
                                if not re.fullmatch(r"(?:(?:[A-Za-z_][A-Za-z0-9_ ]*|'[^'\[\]!:]+')!)?\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6}(?::\$?[A-Z]{1,3}\$?[1-9][0-9]{0,6})?", token.value):
                                    fail("UNSAFE_FORMULA", "External links, named ranges and dynamic references are unsupported.")
                        formulas[(sheet.title, cell.coordinate)] = expression
        finally:
            workbook.close()
    return formulas


@input_operation({"docx", "pptx", "xlsx"})
def office_convert(args, path, format_name, source):
    converter = os.environ.get("HARNESS_SOFFICE", "")
    if not converter or not Path(converter).is_absolute() or not os.access(converter, os.X_OK):
        fail("CONVERTER_UNAVAILABLE", "Set HARNESS_SOFFICE to an installed absolute LibreOffice soffice executable.")
    operation = args["operation"]
    if operation == "recalculate" and format_name != "xlsx":
        fail("INVALID_OPERATION", "Recalculation requires an XLSX input.")
    extension = "pdf" if operation == "pdf" else "xlsx"
    name = filename(args["filename"], extension)
    formulas = validate_conversion_package(path, format_name)
    with tempfile.TemporaryDirectory(prefix="claude-office-convert-") as temporary:
        directory = Path(temporary)
        profile = directory / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user/registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>'
            '<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>0</value></prop></item>'
            '</oor:items>', encoding="utf-8")
        output = directory / "output"
        output.mkdir()
        target_format = "pdf" if extension == "pdf" else 'xlsx:Calc MS Excel 2007 XML'
        try:
            run_renderer([converter, "-env:UserInstallation=" + profile.as_uri(), "--headless", "--nologo", "--nodefault", "--nofirststartwizard", "--convert-to", target_format, "--outdir", str(output), str(path)])
        except subprocess.TimeoutExpired:
            fail("CONVERSION_TIMEOUT", "LibreOffice exceeded 25 seconds.")
        except subprocess.CalledProcessError:
            fail("CONVERSION_FAILED", "LibreOffice conversion failed.")
        converted = output / (path.stem + "." + extension)
        if not converted.is_file() or converted.stat().st_size > MAX_OUTPUT:
            fail("CONVERSION_FAILED", "Converted file is absent or too large.")
        verification = {}
        if extension == "pdf":
            pages = len(pdf_reader(converted).pages)
            if not 1 <= pages <= 200:
                fail("CONVERSION_FAILED", "Converted PDF must contain 1–200 pages.")
            verification.update(pages=pages, visually_verified=False)
        else:
            from openpyxl import load_workbook
            validate_zip(converted)
            actual_formulas = validate_conversion_package(converted, "xlsx")
            if actual_formulas != formulas:
                fail("CONVERSION_FAILED", "Recalculation changed the formula expressions; output withheld.")
            cached = load_workbook(converted, read_only=True, data_only=True, keep_links=False)
            try:
                for (sheet, coordinate) in formulas:
                    cell = cached[sheet][coordinate]
                    if cell.value is None or cell.data_type == "e":
                        fail("CONVERSION_FAILED", "A formula has a missing or error cached value after recalculation.")
            finally:
                cached.close()
            verification.update(recalculated=True, formula_count=len(formulas), formula_caches_verified=True)
        result = save_output(name, extension, converted.read_bytes())
    result.update(source=str(source), source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(), operation=operation, **verification)
    return result


def diagram(args):
    try:
        markup, verification = render_diagram(title=args["title"], nodes=args["nodes"], edges=args["edges"],
                                               layout=args.get("layout", "grid"))
    except DiagramValidationError as error:
        fail("INVALID_DIAGRAM", str(error))
    extension = Path(args["filename"]).suffix.lstrip(".")
    if extension not in {"html", "svg"}:
        fail("INVALID_FILENAME", "Diagrams must use an .svg or .html filename.")
    if extension == "html":
        markup = '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>' + escape(args["title"]) + '</title><body style="margin:0;max-width:1600px">' + markup + '</body></html>'
    result = save_output(args["filename"], extension, markup.encode())
    result.update(verification)
    return result


def validate_arguments(name, args):
    if not isinstance(name, str) or name not in CATALOG:
        fail("UNKNOWN_TOOL", "Unknown artifact tool.")
    spec = CATALOG[name]["inputSchema"]
    object_fields(args, spec["properties"], spec["required"])
    for key, value in args.items():
        kind = spec["properties"][key]["type"]
        if kind == "string" and not isinstance(value, str) or kind == "object" and not isinstance(value, dict):
            fail("INVALID_ARGUMENTS", f"Invalid type for {key}.")
        if kind == "integer" and (type(value) is not int or not spec["properties"][key].get("minimum", 0) <= value <= spec["properties"][key].get("maximum", 300)):
            fail("INVALID_ARGUMENTS", f"Invalid integer for {key}.")
        if kind == "array" and not isinstance(value, list):
            fail("INVALID_ARGUMENTS", f"Invalid array for {key}.")
        if "enum" in spec["properties"][key] and value not in spec["properties"][key]["enum"]:
            fail("INVALID_ARGUMENTS", f"Invalid value for {key}.")
    if name == "artifact_create" and args["format"] not in FORMATS:
        fail("UNSUPPORTED_FORMAT", "format must be pdf, docx, xlsx or pptx.")


def execute(name, args):
    validate_arguments(name, args)
    require_document_runtime(name)
    roots()
    image = None
    if name == "artifact_create":
        result = create(args)
    elif name == "artifact_inspect":
        result = inspect(args)
    elif name == "artifact_sheet_read":
        result = sheet_read(args)
    elif name == "artifact_office_convert":
        result = office_convert(args)
    elif name == "artifact_diagram":
        result = diagram(args)
    else:
        result, image = render_pdf(args)
    rendered = json.dumps(result, ensure_ascii=False, allow_nan=False)
    if len(rendered.encode("utf-8")) > MAX_RESPONSE_TEXT:
        fail("RESPONSE_TOO_LARGE", "Result exceeds 32 KiB; request a smaller range or text limit.")
    content = [{"type": "text", "text": rendered}]
    if image is not None:
        content.append({"type": "image", "data": base64.b64encode(image).decode("ascii"), "mimeType": "image/png"})
    return {"content": content, "isError": False}


def error_result(code, message):
    return {"content": [{"type": "text", "text": json.dumps({"error": message, "code": code, "verified": False})}], "isError": True}


RENDERER = None


def stop_owned(process):
    """Stop only a live direct child whose unreaped Popen handle we own."""
    if process is not None and process.poll() is None:
        process.kill()
        process.wait(timeout=3)


def worker_terminated(signum, frame):
    stop_owned(RENDERER)
    raise SystemExit(128 + signum)


def run_renderer(command):
    global RENDERER
    blocked = {signal.SIGTERM, signal.SIGINT, signal.SIGXCPU}
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, blocked)
    try:
        # Stay in the inherited harness process group, including on cancellation.
        RENDERER = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=lambda: signal.pthread_sigmask(signal.SIG_SETMASK, previous))
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)
    try:
        code = RENDERER.wait(timeout=25)
        if code:
            raise subprocess.CalledProcessError(code, command)
    finally:
        stop_owned(RENDERER)
        RENDERER = None


def worker(request):
    try:
        for event in (signal.SIGTERM, signal.SIGINT, signal.SIGXCPU):
            signal.signal(event, worker_terminated)
        resource.setrlimit(resource.RLIMIT_CPU, (35, 40))
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_INPUT, MAX_INPUT))
        resource.setrlimit(resource.RLIMIT_NOFILE, (128, 128))
        if sys.platform != "darwin":
            resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
        return execute(request["name"], request.get("arguments", {}))
    except ArtifactError as exc:
        return error_result(exc.code, str(exc))
    except Exception as exc:
        return error_result("ARTIFACT_FAILED", f"Artifact operation failed ({type(exc).__name__}); no successful result is claimed.")


def tool_result(name, args):
    process = None
    directory_fd = None
    stage = ".artifact-stage-" + secrets.token_hex(12)
    try:
        validate_arguments(name, args)
        require_document_runtime(name)
        workdir, directory = roots()
        directory_fd = open_directory(directory)
        environment = {"PATH": "/opt/homebrew/bin:/usr/bin:/bin", "LANG": "en_US.UTF-8", "CLAUDE_HARNESS_WORKDIR": str(workdir), "CLAUDE_HARNESS_ARTIFACT_DIR": str(directory), "CLAUDE_HARNESS_ARTIFACT_STAGE": stage}
        if os.environ.get("HARNESS_SOFFICE"):
            environment["HARNESS_SOFFICE"] = os.environ["HARNESS_SOFFICE"]
        request = json.dumps({"name": name, "arguments": args}, ensure_ascii=False).encode("utf-8")
        if len(request) > MAX_REQUEST:
            fail("INVALID_ARGUMENTS", "Worker request exceeds 1 MiB.")
        # No new session/process group: the runner retains ownership of all descendants.
        process = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--worker"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment)
        try:
            output, _ = process.communicate(request, timeout=45)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                stop_owned(process)
                process.communicate()
            fail("OPERATION_TIMEOUT", "Artifact operation exceeded 45 seconds; its owned worker was stopped.")
        if process.returncode or len(output) > 8 * 1024 * 1024:
            fail("WORKER_FAILED", "Artifact worker failed or exceeded its response limit.")
        return json.loads(output)
    except ArtifactError as exc:
        return error_result(exc.code, str(exc))
    except Exception as exc:
        return error_result("ARTIFACT_FAILED", f"Artifact operation failed ({type(exc).__name__}); no successful result is claimed.")
    finally:
        stop_owned(process)
        if directory_fd is not None:
            try:
                os.unlink(stage, dir_fd=directory_fd)
            except FileNotFoundError:
                pass
            os.close(directory_fd)


def serve():
    remaining = 128 * 1024
    while True:
        line = sys.stdin.readline(MAX_REQUEST + 1)
        if not line:
            return
        if len(line.encode("utf-8")) > MAX_REQUEST:
            print(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Request exceeds 1 MiB"}}), flush=True)
            return
        request = None
        try:
            request = json.loads(line)
            if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
                raise ValueError("Invalid JSON-RPC request")
            if "id" not in request:
                continue
            method = request.get("method")
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "claude-harness-artifacts", "version": "1.0.0"}}
            elif method == "tools/list":
                result = {"tools": list(CATALOG.values())}
            elif method == "ping":
                result = {}
            elif method == "tools/call":
                params = request.get("params", {})
                if remaining < MAX_RESPONSE_TEXT:
                    result = error_result("OUTPUT_BUDGET_EXHAUSTED", "Start a bounded follow-up task; no action was dispatched.")
                else:
                    result = tool_result(params.get("name"), params.get("arguments", {})) if isinstance(params, dict) else error_result("INVALID_ARGUMENTS", "Tool parameters must be an object.")
                    remaining -= sum(len(item.get("text", "").encode()) for item in result.get("content", []) if item.get("type") == "text")
            else:
                print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "error": {"code": -32601, "message": "Method not found"}}), flush=True)
                continue
            response = {"jsonrpc": "2.0", "id": request["id"], "result": result}
        except (json.JSONDecodeError, ValueError) as exc:
            response = {"jsonrpc": "2.0", "id": request.get("id") if isinstance(request, dict) else None, "error": {"code": -32600, "message": "Invalid JSON-RPC request"}}
        print(json.dumps(response, ensure_ascii=False), flush=True)


def main():
    if sys.argv[1:] == ["--worker"]:
        raw = sys.stdin.buffer.read(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            print(json.dumps(error_result("INVALID_ARGUMENTS", "Worker request exceeds 1 MiB")))
            return 0
        try:
            result = worker(json.loads(raw))
        except Exception:
            result = error_result("INVALID_ARGUMENTS", "Invalid worker request")
        print(json.dumps(result, ensure_ascii=False))
        return 0
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command")
    commands.add_parser("check")
    commands.add_parser("mcp")
    call = commands.add_parser("call")
    call.add_argument("name", choices=list(CATALOG))
    call.add_argument("--arguments", default="{}")
    args = parser.parse_args()
    if args.command == "check":
        result = check()
        print(json.dumps(result, indent=2))
        return 0 if result["compatible"] else 2
    if args.command == "call":
        try:
            arguments = json.loads(args.arguments)
        except ValueError:
            result = error_result("INVALID_ARGUMENTS", "Arguments must be valid JSON")
        else:
            result = tool_result(args.name, arguments)
        print(json.dumps(result, ensure_ascii=False))
        return 2 if result["isError"] else 0
    serve()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
