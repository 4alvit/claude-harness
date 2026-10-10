"""Recognize bounded, passive XLSX data attached to native PowerPoint charts.

This is a narrow exception to the converter's embedded-object ban. It does not
authorize arbitrary OLE objects, workbooks, relationships or spreadsheet code.
"""
import io
import math
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/"
NS = "http://schemas.openxmlformats.org/drawingml/2006/chart"
SHEET_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
PACKAGE_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"
CONTENT_TYPES = {
    "xl/workbook.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
    "xl/worksheets/sheet1.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
    "xl/styles.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml",
    "xl/sharedStrings.xml": "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml",
    "xl/theme/theme1.xml": "application/vnd.openxmlformats-officedocument.theme+xml",
    "docProps/core.xml": "application/vnd.openxmlformats-package.core-properties+xml",
    "docProps/app.xml": "application/vnd.openxmlformats-officedocument.extended-properties+xml",
}


def _xml(archive, name, fail):
    try:
        return ET.fromstring(archive.read(name))
    except (ET.ParseError, KeyError):
        fail("UNSAFE_CONVERSION", "Chart data contains invalid or missing XML parts.")


def _relationships(root, fail):
    if root.tag != "{" + PACKAGE_NS + "}Relationships":
        fail("UNSAFE_CONVERSION", "Chart data has an invalid relationships root.")
    seen = set()
    for node in root:
        rid = node.get("Id")
        if (node.tag != "{" + PACKAGE_NS + "}Relationship" or not rid or rid in seen
                or node.get("TargetMode", "Internal") != "Internal"):
            fail("UNSAFE_CONVERSION", "Chart relationships require unique IDs and internal targets.")
        seen.add(rid)
    return list(root)


def _passive_workbook(archive, fail):
    """Check physical parts and cells before any dimension-trusting XLSX reader."""
    names = set(archive.namelist())
    required = {"[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                "xl/_rels/workbook.xml.rels", "xl/worksheets/sheet1.xml"}
    allowed = set(CONTENT_TYPES) | required
    if not required <= names or names - allowed:
        fail("UNSAFE_CONVERSION", "Chart workbook contains unexpected or missing parts.")
    if sum(entry.file_size for entry in archive.infolist()) > 2 * 1024**2:
        fail("UNSAFE_CONVERSION", "Chart workbook expands beyond its budget.")
    roots = {}
    for entry in archive.infolist():
        if entry.file_size > 512 * 1024:
            fail("UNSAFE_CONVERSION", "Chart workbook part exceeds its budget.")
        root = roots[entry.filename] = _xml(archive, entry.filename, fail)
        for item in root.iter():
            if item.tag.rsplit("}", 1)[-1] in {
                "f", "definedName", "hyperlink", "oleObject", "extLst", "externalReference",
                "externalReferences", "connection", "drawing", "legacyDrawing", "control",
                "ddeLink", "oleLink", "webPublishObject",
            }:
                fail("UNSAFE_CONVERSION", "Chart data must be literal values without formulas, names or links.")

    types = roots["[Content_Types].xml"]
    if types.tag != "{" + TYPES_NS + "}Types":
        fail("UNSAFE_CONVERSION", "Chart workbook has invalid content types.")
    seen_types = set()
    for item in types:
        if item.tag == "{" + TYPES_NS + "}Default":
            key = item.get("Extension")
            expected = {"xml": "application/xml", "rels": "application/vnd.openxmlformats-package.relationships+xml"}.get(key)
        elif item.tag == "{" + TYPES_NS + "}Override":
            key = item.get("PartName", "")
            expected = CONTENT_TYPES.get(key[1:]) if key.startswith("/") and key[1:] in names else None
        else:
            expected, key = None, None
        if not expected or key in seen_types or item.get("ContentType") != expected:
            fail("UNSAFE_CONVERSION", "Chart workbook has an unexpected or duplicate content type.")
        seen_types.add(key)
    if any("/" + name not in seen_types for name in names & set(CONTENT_TYPES)):
        fail("UNSAFE_CONVERSION", "Chart workbook parts require explicit passive content types.")

    expected_rels = {
        "_rels/.rels": {REL + "officeDocument": "xl/workbook.xml",
                        "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties": "docProps/core.xml",
                        REL + "extended-properties": "docProps/app.xml"},
        "xl/_rels/workbook.xml.rels": {REL + "worksheet": "xl/worksheets/sheet1.xml",
                                      REL + "styles": "xl/styles.xml", REL + "theme": "xl/theme/theme1.xml",
                                      REL + "sharedStrings": "xl/sharedStrings.xml"},
    }
    worksheet_rid = None
    for name, expected in expected_rels.items():
        seen_targets = set()
        base = "xl" if name.startswith("xl/") else ""
        for node in _relationships(roots[name], fail):
            target = node.get("Target", "")
            resolved = target[1:] if target.startswith("/") else posixpath.normpath(posixpath.join(base, target))
            if (not target or target.startswith("//") or any(c in target for c in ("\\", ":", "?", "#", "%"))
                    or ".." in target.split("/") or resolved not in names
                    or expected.get(node.get("Type")) != resolved or resolved in seen_targets):
                fail("UNSAFE_CONVERSION", "Chart workbook relationships must target known passive parts.")
            seen_targets.add(resolved)
            if node.get("Type") == REL + "worksheet":
                worksheet_rid = node.get("Id")
        mandatory = "xl/workbook.xml" if not base else "xl/worksheets/sheet1.xml"
        if mandatory not in seen_targets:
            fail("UNSAFE_CONVERSION", "Chart workbook is missing its internal document relationship.")

    workbook = roots["xl/workbook.xml"]
    if workbook.tag != "{" + SHEET_NS + "}workbook":
        fail("UNSAFE_CONVERSION", "Chart workbook has an invalid root.")
    sheets = workbook.findall("{" + SHEET_NS + "}sheets/{" + SHEET_NS + "}sheet")
    if (len(sheets) != 1 or sheets[0].get("name") != "Sheet1"
            or sheets[0].get("{" + REL[:-1] + "}id") != worksheet_rid):
        fail("UNSAFE_CONVERSION", "Chart data requires one internally referenced Sheet1 worksheet.")
    worksheet = roots["xl/worksheets/sheet1.xml"]
    if worksheet.tag != "{" + SHEET_NS + "}worksheet":
        fail("UNSAFE_CONVERSION", "Chart worksheet has an invalid root.")
    all_rows = worksheet.findall(".//{" + SHEET_NS + "}row")
    direct_rows = worksheet.findall("{" + SHEET_NS + "}sheetData/{" + SHEET_NS + "}row")
    if len(worksheet.findall("{" + SHEET_NS + "}sheetData")) != 1 or len(all_rows) != len(direct_rows):
        fail("UNSAFE_CONVERSION", "Chart data requires one direct worksheet cell collection.")
    seen_rows, seen_cells = set(), set()
    previous_row = 0
    for row in direct_rows:
        row_id = row.get("r", "")
        if not re.fullmatch(r"[1-9]|1[0-3]", row_id) or row_id in seen_rows or int(row_id) <= previous_row:
            fail("UNSAFE_CONVERSION", "Chart data rows must be unique and limited to 13.")
        seen_rows.add(row_id)
        previous_row = int(row_id)
        previous_column = ""
        for cell in row:
            ref = cell.get("r", "")
            if (cell.tag != "{" + SHEET_NS + "}c" or not re.fullmatch(r"[A-E](?:[1-9]|1[0-3])", ref)
                    or ref[1:] != row_id or ref in seen_cells or ref[0] <= previous_column):
                fail("UNSAFE_CONVERSION", "Chart data cells must be unique and inside A1:E13.")
            seen_cells.add(ref)
            previous_column = ref[0]
    if len(worksheet.findall(".//{" + SHEET_NS + "}c")) != len(seen_cells):
        fail("UNSAFE_CONVERSION", "Chart data contains cells outside its direct rows.")
    dimensions = worksheet.findall("{" + SHEET_NS + "}dimension")
    if len(dimensions) != 1:
        fail("UNSAFE_CONVERSION", "Chart data requires explicit bounded dimensions.")
    dimension = re.fullmatch(r"([A-E])([1-9]|1[0-3])(?::([A-E])([1-9]|1[0-3]))?", dimensions[0].get("ref", ""))
    if not dimension:
        fail("UNSAFE_CONVERSION", "Chart data dimensions exceed A1:E13.")
    left, top, right, bottom = dimension.groups()
    right, bottom = right or left, int(bottom or top)
    if left > right or int(top) > bottom or any(not (left <= ref[0] <= right and int(top) <= int(ref[1:]) <= bottom) for ref in seen_cells):
        fail("UNSAFE_CONVERSION", "Chart data dimensions cannot hide physical cells.")


def chart_workbooks(archive, validate_zip, validate_package, fail):
    """Return approved part names and (relationship part, id) pairs."""
    names = set(archive.namelist())
    embedded = {n for n in names if "/embeddings/" in n.lower()}
    if not embedded:
        return set(), set()
    if len(embedded) > 30 or sum(archive.getinfo(n).file_size for n in embedded) > 8 * 1024**2:
        fail("UNSAFE_CONVERSION", "Chart workbooks exceed the package budget.")
    parts, relationships = set(), set()
    for name in names:
        if not re.fullmatch(r"ppt/charts/_rels/chart[0-9]+\.xml\.rels", name):
            continue
        chart = name.replace("/_rels/", "/").removesuffix(".rels")
        if chart not in names:
            fail("UNSAFE_CONVERSION", "A chart relationship has no chart.")
        chart_root = _xml(archive, chart, fail)
        if chart_root.tag != "{" + NS + "}chartSpace":
            fail("UNSAFE_CONVERSION", "Embedded chart data requires a native chart root.")
        data_refs = chart_root.findall(".//{" + NS + "}externalData")
        ref_ids = [node.get("{" + REL[:-1] + "}id") for node in data_refs]
        for item in chart_root.findall(".//{" + NS + "}f"):
            if not re.fullmatch(r"(?:Sheet1|'Sheet1')!\$?[A-E]\$?(?:[1-9]|1[0-3])(?::\$?[A-E]\$?(?:[1-9]|1[0-3]))?", item.text or ""):
                fail("UNSAFE_CONVERSION", "Native chart references must address its own bounded Sheet1 data.")
        for node in _relationships(_xml(archive, name, fail), fail):
            if node.get("Type") != REL + "package":
                continue
            target = node.get("Target", "")
            part = posixpath.normpath(posixpath.join("ppt/charts", target))
            rid = node.get("Id")
            if (node.get("TargetMode", "Internal") != "Internal" or not rid or ref_ids != [rid]
                    or not re.fullmatch(r"\.\./embeddings/[A-Za-z0-9_.-]+\.xlsx", target)
                    or part not in embedded or part in parts
                    or archive.getinfo(part).file_size > 1024**2):
                fail("UNSAFE_CONVERSION", "Only one passive internal XLSX per chart is supported.")
            raw = archive.read(part)
            stream = io.BytesIO(raw)
            validate_zip(stream)
            with zipfile.ZipFile(io.BytesIO(raw)) as workbook_zip:
                _passive_workbook(workbook_zip, fail)
            stream.seek(0)
            validate_package(stream, "xlsx")
            from openpyxl import load_workbook
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
            try:
                if len(workbook.worksheets) != 1:
                    fail("UNSAFE_CONVERSION", "Chart data requires exactly one worksheet.")
                sheet = workbook.worksheets[0]
                if sheet.max_row is None or sheet.max_column is None or sheet.max_row > 13 or sheet.max_column > 5:
                    fail("UNSAFE_CONVERSION", "Chart data exceeds 12 categories or four series.")
                for row in sheet:
                    for cell in row:
                        value = cell.value
                        if (cell.data_type in {"f", "e"} or
                                isinstance(value, str) and len(value) > 300 or
                                type(value) in {float, int} and (not math.isfinite(value) or abs(value) > 1e12) or
                                value is not None and type(value) not in {str, float, int, bool}):
                            fail("UNSAFE_CONVERSION", "Unsupported chart workbook value.")
            finally:
                workbook.close()
            parts.add(part)
            relationships.add((name, rid))
    if parts != embedded:
        fail("UNSAFE_CONVERSION", "Embedded objects must be referenced passive chart workbooks.")
    return parts, relationships
