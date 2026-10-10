"""Create bounded, editable PowerPoint slides from data, never caller markup."""
from __future__ import annotations

import io
import json
import math
import re
import textwrap


class PresentationError(ValueError):
    """A rejected presentation specification; no output has been written."""

    code = "INVALID_SPEC"


def _reject(message):
    raise PresentationError(message)


def _fields(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        _reject("Presentation objects require the documented fields and reject unknown fields.")


def _text(value, limit):
    if not isinstance(value, str) or len(value) > limit or any(
        (ord(char) < 32 and char not in "\t\n\r")
        or 0xD800 <= ord(char) <= 0xDFFF or ord(char) in (0xFFFE, 0xFFFF)
        for char in value
    ):
        _reject(f"Presentation text must contain at most {limit} supported characters.")


def _number(value):
    if type(value) not in (int, float) or abs(value) > 1e12 or not math.isfinite(value):
        _reject("Chart and table numbers must be finite, non-boolean values between -1e12 and 1e12.")


def _lines(value, width):
    # Keep the terminal empty segment: LF creates a real final paragraph or
    # soft break in PowerPoint. Count CRLF once and preserve the conservative
    # treatment of other line separators without changing the supplied text.
    parts = re.split(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]", value)
    return sum(max(1, len(textwrap.wrap(line.expandtabs(4), width=width)))
               for line in parts)


def _bullets(value, count=8, length=300, width=80, lines=16):
    if not isinstance(value, list) or len(value) > count:
        _reject(f"This slide area supports at most {count} bullet paragraphs.")
    for item in value:
        _text(item, length)
    if sum(_lines(item, width) for item in value) > lines:
        _reject("Slide text is too dense for its layout; split it into more slides.")


NUMBER_FORMATS = {
    "number": "0", "decimal": "0.00", "percent": "0%",
    "usd": "$0.00", "kwh": '0.0" kWh"',
}


def validate_presentation(spec):
    """Validate the entire nested specification before constructing any output."""
    _fields(spec, ("slides", "style"), ("slides",))
    slides = spec["slides"]
    if not isinstance(slides, list) or not 1 <= len(slides) <= 30:
        _reject("Deck requires 1–30 slides.")
    style = spec.get("style", {})
    _fields(style, ("accent", "font", "footer"))
    if not isinstance(style.get("accent", "#205781"), str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", style.get("accent", "#205781")):
        _reject("style.accent must be a six-digit #RRGGBB color.")
    if style.get("font", "Arial") not in ("Arial", "Calibri", "Aptos"):
        _reject("style.font must be Arial, Calibri or Aptos; no font files are loaded.")
    _text(style.get("footer", ""), 120)
    if _lines(style.get("footer", ""), 140) > 1:
        _reject("style.footer must fit on one line.")
    cells = 0
    for slide in slides:
        _fields(slide, ("title", "layout", "bullets", "chart", "table", "columns", "notes"), ("title",))
        _text(slide["title"], 100)
        if _lines(slide["title"], 70) > 2:
            _reject("Slide titles must fit on at most two lines.")
        _text(slide.get("notes", ""), 2000)
        layout = slide.get("layout", "bullets")
        if not isinstance(layout, str) or layout not in ("bullets", "chart", "table", "two_column"):
            _reject("layout must be bullets, chart, table or two_column.")
        content_key = "columns" if layout == "two_column" else layout
        if any(key in slide and key != content_key for key in ("bullets", "chart", "table", "columns")):
            _reject("Each slide accepts only the content field matching its layout.")
        if layout == "bullets":
            _bullets(slide.get("bullets", []))
        elif layout == "two_column":
            columns = slide.get("columns")
            if not isinstance(columns, list) or len(columns) != 2:
                _reject("two_column requires exactly two columns.")
            for column in columns:
                _fields(column, ("heading", "bullets"), ("bullets",))
                _text(column.get("heading", ""), 60)
                if _lines(column.get("heading", ""), 36) > 2:
                    _reject("Column headings must fit on at most two lines.")
                _bullets(column["bullets"], count=6, length=200, width=42, lines=12)
        elif layout == "chart":
            chart = slide.get("chart")
            _fields(chart, ("type", "categories", "series", "number_format"), ("type", "categories", "series"))
            if chart["type"] not in ("column", "bar", "line"):
                _reject("chart.type must be column, bar or line.")
            if chart.get("number_format", "decimal") not in tuple(NUMBER_FORMATS):
                _reject("chart.number_format must be number, decimal, percent, usd or kwh.")
            categories = chart["categories"]
            if not isinstance(categories, list) or not 1 <= len(categories) <= 12:
                _reject("Charts require 1–12 categories.")
            for category in categories:
                _text(category, 40)
                if not category.strip() or _lines(category, 24) > 2:
                    _reject("Chart categories must be nonempty labels of at most two short lines.")
            series = chart["series"]
            if not isinstance(series, list) or not 1 <= len(series) <= 4:
                _reject("Charts require 1–4 series.")
            names = set()
            for item in series:
                _fields(item, ("name", "values"), ("name", "values"))
                _text(item["name"], 60)
                if _lines(item["name"], 60) > 1:
                    _reject("Chart series names must fit on one line.")
                if not item["name"].strip() or item["name"] in names:
                    _reject("Chart series names must be nonempty and unique.")
                names.add(item["name"])
                values = item["values"]
                if not isinstance(values, list) or len(values) != len(categories):
                    _reject("Each chart series must have exactly one numeric value per category.")
                for value in values:
                    _number(value)
            cells += (len(categories) + 1) * (len(series) + 1)
        else:
            table = slide.get("table")
            _fields(table, ("headers", "rows"), ("headers", "rows"))
            headers, rows = table["headers"], table["rows"]
            if not isinstance(headers, list) or not 1 <= len(headers) <= 6:
                _reject("Tables require 1–6 column headers.")
            for header in headers:
                _text(header, 60)
            if not isinstance(rows, list) or not 1 <= len(rows) <= 10:
                _reject("Tables require 1–10 data rows.")
            for row in rows:
                if not isinstance(row, list) or len(row) != len(headers):
                    _reject("Every table row must match its headers exactly.")
                for value in row:
                    if isinstance(value, str):
                        _text(value, 120)
                    elif value is not None and type(value) is not bool:
                        _number(value)
            # Use a conservative text estimate for fixed 16:9 slides, including
            # header height. Visual inspection is still required for font metrics.
            width = max(16, int(105 / len(headers)))
            height = sum(.18 + .24 * max(_lines(_printable(value), width) for value in row)
                         for row in [headers] + rows)
            if height > 5.2:
                _reject("Table text is too dense for one slide; split it into more slides.")
            cells += (len(rows) + 1) * len(headers)
    if cells > 2000:
        _reject("Deck is limited to 2000 table and embedded chart cells in total.")
    serialized = json.dumps(spec, ensure_ascii=False, allow_nan=False)
    if len(serialized.encode("utf-8")) > 200000:
        _reject("Presentation specification exceeds 200000 UTF-8 bytes.")
    if sum(len(value) for value in _strings(spec)) > 100000:
        _reject("Presentation text exceeds 100000 characters.")


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _printable(value):
    return "" if value is None else str(value)


def _literal_chart_workbook(definition):
    """Match python-pptx's category references without XlsxWriter auto-formulas."""
    from openpyxl import Workbook
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Sheet1"
    values = [[None] + [item["name"] for item in definition["series"]]]
    values += [[category] + [item["values"][index] for item in definition["series"]]
               for index, category in enumerate(definition["categories"])]
    for row_index, row in enumerate(values, 1):
        for col_index, value in enumerate(row, 1):
            cell = sheet.cell(row_index, col_index, value)
            if isinstance(value, str):
                cell.data_type = "s"
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def create_presentation(spec):
    """Return PPTX bytes; output paths and exclusive writes belong to the adapter."""
    validate_presentation(spec)
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt

    style = spec.get("style", {})
    accent = style.get("accent", "#205781")[1:].upper()
    font = style.get("font", "Arial")
    dark = "172B3A"
    palette = [accent, "B55B00", "29806A", "7548A3"]
    channels = [int(accent[offset:offset + 2], 16) / 255 for offset in (0, 2, 4)]
    luminance = sum(weight * (value / 12.92 if value <= .04045 else ((value + .055) / 1.055) ** 2.4)
                    for weight, value in zip((.2126, .7152, .0722), channels))
    header_text = "000000" if luminance > .179 else "FFFFFF"
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)

    def text_frame(shape, value, size=20, color=dark, bold=False):
        frame = shape.text_frame
        frame.word_wrap = True
        frame.text = value
        for paragraph in frame.paragraphs:
            paragraph.font.name = font
            paragraph.font.size = Pt(size)
            paragraph.font.color.rgb = RGBColor.from_string(color)
            paragraph.font.bold = bold
        return frame

    def box(slide, x, y, width, height, value, size=20, color=dark, bold=False):
        shape = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(width), Inches(height))
        return text_frame(shape, value, size, color, bold)

    def bullet_box(slide, values, x, width, y=1.45, height=5.3, size=20):
        frame = box(slide, x, y, width, height, "", size)
        for index, value in enumerate(values):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            paragraph.text = "• " + value
            paragraph.font.name = font
            paragraph.font.size = Pt(size)
            paragraph.font.color.rgb = RGBColor.from_string(dark)
            paragraph.space_after = Pt(6)

    for slide_index, definition in enumerate(spec["slides"], 1):
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        box(slide, .6, .25, 12.1, 1.05, definition["title"], 26, bold=True)
        rule = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(.65), Inches(1.32), Inches(12), Inches(.035))
        rule.fill.solid()
        rule.fill.fore_color.rgb = RGBColor.from_string(accent)
        rule.line.fill.background()
        layout = definition.get("layout", "bullets")
        if layout == "bullets":
            bullet_box(slide, definition.get("bullets", []), .65, 12)
        elif layout == "two_column":
            for x, column in zip((.65, 6.85), definition["columns"]):
                box(slide, x, 1.45, 5.8, .7, column.get("heading", ""), 22, accent, True)
                bullet_box(slide, column["bullets"], x, 5.8, y=2.25, height=4.6, size=18)
        elif layout == "table":
            table_def = definition["table"]
            values = [table_def["headers"]] + table_def["rows"]
            width = max(16, int(105 / len(table_def["headers"])))
            line_counts = [max(_lines(_printable(value), width) for value in row) for row in values]
            row_heights = [.18 + .24 * count for count in line_counts]
            table = slide.shapes.add_table(len(values), len(table_def["headers"]), Inches(.65), Inches(1.45), Inches(12), Inches(sum(row_heights))).table
            for row_index, row in enumerate(values):
                table.rows[row_index].height = Inches(row_heights[row_index])
                for column_index, value in enumerate(row):
                    cell = table.cell(row_index, column_index)
                    cell.margin_top = cell.margin_bottom = Inches(.05)
                    cell.margin_left = cell.margin_right = Inches(.08)
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = RGBColor.from_string(accent if row_index == 0 else ("F1F5F8" if row_index % 2 else "FFFFFF"))
                    text_frame(cell, _printable(value), 15, header_text if row_index == 0 else dark, row_index == 0)
        else:
            chart_def = definition["chart"]

            class LiteralCategoryChartData(CategoryChartData):
                @property
                def xlsx_blob(self):
                    return _literal_chart_workbook(chart_def)

            number_format = NUMBER_FORMATS[chart_def.get("number_format", "decimal")]
            data = LiteralCategoryChartData(number_format=number_format)
            data.categories = chart_def["categories"]
            for series in chart_def["series"]:
                data.add_series(series["name"], series["values"])
            types = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED, "line": XL_CHART_TYPE.LINE_MARKERS}
            chart = slide.shapes.add_chart(types[chart_def["type"]], Inches(.85), Inches(1.5), Inches(11.65), Inches(5.25), data).chart
            chart.has_legend = len(chart_def["series"]) > 1
            if chart.has_legend:
                chart.legend.position = XL_LEGEND_POSITION.BOTTOM
                chart.legend.include_in_layout = False
                chart.legend.font.size = Pt(13)
                chart.legend.font.name = font
            chart.chart_style = 10
            chart.value_axis.tick_labels.number_format = number_format
            chart.value_axis.tick_labels.number_format_is_linked = False
            for axis in (chart.category_axis, chart.value_axis):
                axis.tick_labels.font.name = font
                axis.tick_labels.font.size = Pt(12)
            for index, series in enumerate(chart.series):
                series.format.fill.solid()
                series.format.fill.fore_color.rgb = RGBColor.from_string(palette[index])
                series.format.line.color.rgb = RGBColor.from_string(palette[index])
        footer = style.get("footer", "")
        if footer:
            box(slide, .65, 7.05, 10.8, .25, footer, 10, "516675")
        box(slide, 12, 7.05, .65, .25, str(slide_index), 10, "516675")
        if "notes" in definition:
            slide.notes_slide.notes_text_frame.text = definition["notes"]
    output = io.BytesIO()
    deck.save(output)
    return output.getvalue()
