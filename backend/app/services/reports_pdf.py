"""Build the cases + expenses report as a standard A4 PDF with Persian text."""
from __future__ import annotations

import io
import re
from functools import lru_cache
from pathlib import Path
from xml.sax.saxutils import escape

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import PageBreak, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.platypus.flowables import Flowable

from app.services.dashboard import CARD_SPECS
from app.services.labels import localize_current

STATUS_LABELS = {
    "OPEN": "باز",
    "IN_PROGRESS": "در حال ترخیص",
    "READY_FOR_ACCOUNTING": "آماده حسابداری",
    "EXPORTED": "ارسال‌شده",
    "CLOSED": "بسته‌شده",
}
EXPENSE_TYPE_LABELS = {"FIXED": "ثابت", "VARIABLE": "متغیر"}
FONT_DIR = Path(__file__).resolve().parent.parent / "assets"
_FONTS_REGISTERED = False


def _register_fonts() -> None:
    global _FONTS_REGISTERED
    if _FONTS_REGISTERED:
        return
    regular = FONT_DIR / "Vazirmatn-Regular.ttf"
    bold = FONT_DIR / "Vazirmatn-Bold.ttf"
    if not regular.is_file() or not bold.is_file():
        raise RuntimeError("فونت گزارش PDF روی سرور پیدا نشد")
    pdfmetrics.registerFont(TTFont("Vazirmatn", str(regular)))
    pdfmetrics.registerFont(TTFont("Vazirmatn-Bold", str(bold)))
    pdfmetrics.registerFontFamily("Vazirmatn", normal="Vazirmatn", bold="Vazirmatn-Bold",
                                  italic="Vazirmatn", boldItalic="Vazirmatn-Bold")
    _FONTS_REGISTERED = True


class _FastReshaperConfig:
    """Cache every configparser flag so reshaping does not parse config values for each cell."""

    def __init__(self, source):
        self._source = source
        self._values: dict[str, bool] = {}

    def getboolean(self, key):
        if key not in self._values:
            self._values[key] = bool(self._source.getboolean(key))
        return self._values[key]

    def get(self, key, *args):
        return self._source.get(key, *args)


_SHAPER = arabic_reshaper.ArabicReshaper()
_SHAPER.configuration = _FastReshaperConfig(_SHAPER.configuration)


_IRAN_PLATE_RE = re.compile(r"(?<![0-9])(\d{2}(?:الف|[بپتثجدزسشصطعفقکگلمنوهیژDS])\d{3}-\d{2})(?![0-9])")
_NUMERIC_CODE_RE = re.compile(r"(?<![0-9A-Za-z-])[0-9]{2,}(?:-[0-9]{2,})+(?![0-9A-Za-z])")


def _placeholder(index: int) -> str:
    # Letters only, so the placeholder stays one strong left-to-right run for bidi.
    code = []
    for _ in range(5):
        index, rest = divmod(index, 26)
        code.append(chr(ord("A") + rest))
    return "QZ" + "".join(reversed(code)) + "ZQ"


def _push_ltr_islands(text: str) -> tuple[str, dict[str, str]]:
    """Replace plate and numeric-code tokens with Latin placeholders, so bidi keeps them in written order."""
    if "-" not in text:
        return text, {}
    islands: dict[str, str] = {}

    def keep(visual: str) -> str:
        placeholder = _placeholder(len(islands))
        islands[placeholder] = visual
        return placeholder

    text = _IRAN_PLATE_RE.sub(lambda match: keep(_SHAPER.reshape(match.group(1))), text)
    text = _NUMERIC_CODE_RE.sub(lambda match: keep(match.group(0)), text)
    return text, islands


@lru_cache(maxsize=16384)
def _shape_text(text: str, ltr: bool) -> str:
    if text.isascii():
        return text
    try:
        if ltr:
            return _SHAPER.reshape(text)
        guarded, islands = _push_ltr_islands(text)
        visual = get_display(_SHAPER.reshape(guarded))
        for placeholder, island in islands.items():
            visual = visual.replace(placeholder, island)
        return visual
    except Exception:
        return text


def _normalize_text(value) -> str:
    return "" if value is None else str(value).replace("\r", " ").replace("\n", " ")


def fa(value) -> str:
    """Shape and reorder Persian text so ReportLab draws it right to left."""
    return _shape_text(escape(localize_current(value)), False)


def _styles() -> dict[str, ParagraphStyle]:
    return {
        "title": ParagraphStyle("title", fontName="Vazirmatn-Bold", fontSize=16, leading=24,
                                alignment=TA_RIGHT, textColor=colors.HexColor("#1E3A8A")),
        "subtitle": ParagraphStyle("subtitle", fontName="Vazirmatn", fontSize=8.5, leading=13,
                                   alignment=TA_RIGHT, textColor=colors.HexColor("#555555")),
        "h2": ParagraphStyle("h2", fontName="Vazirmatn-Bold", fontSize=12, leading=19,
                             alignment=TA_RIGHT, spaceBefore=4, spaceAfter=4,
                             textColor=colors.HexColor("#111111")),
        "body": ParagraphStyle("body", fontName="Vazirmatn", fontSize=9, leading=15, alignment=TA_RIGHT),
        "totals": ParagraphStyle("totals", fontName="Vazirmatn-Bold", fontSize=9.5, leading=15, alignment=TA_RIGHT),
        "cell": ParagraphStyle("cell", fontName="Vazirmatn", fontSize=8, leading=12, alignment=TA_RIGHT),
        "cell_bold": ParagraphStyle("cell_bold", fontName="Vazirmatn-Bold", fontSize=8, leading=12, alignment=TA_RIGHT),
        "header": ParagraphStyle("header", fontName="Vazirmatn-Bold", fontSize=8, leading=12, alignment=TA_RIGHT,
                                 textColor=colors.white),
    }


@lru_cache(maxsize=16384)
def _plain_string_width(text: str, font_name: str, font_size: float) -> float:
    return pdfmetrics.stringWidth(text, font_name, font_size)


class _FastCanvas(Canvas):
    """Canvas for already-shaped report text: skip ReportLab bidi shaping and width lookups."""

    def drawString(self, x, y, text, mode=None, charSpace=0, direction=None, wordSpace=None, shaping=False):
        if direction is not None or shaping or mode is not None or charSpace or wordSpace:
            return super().drawString(x, y, text, mode=mode, charSpace=charSpace, direction=direction,
                                      wordSpace=wordSpace, shaping=shaping)
        text = str(text)
        t = self.beginText(x, y)
        t.textLine(text)
        self.drawText(t)

    def drawRightString(self, x, y, text, mode=None, charSpace=0, direction=None, wordSpace=None, shaping=False):
        if direction is not None or shaping or mode is not None or charSpace or wordSpace:
            return super().drawRightString(x, y, text, mode=mode, charSpace=charSpace, direction=direction,
                                           wordSpace=wordSpace, shaping=shaping)
        text = str(text)
        width = _plain_string_width(text, self._fontname, self._fontsize)
        t = self.beginText(x - width, y)
        t.textLine(text)
        self.drawText(t)

    def drawCentredString(self, x, y, text, mode=None, charSpace=0, direction=None, wordSpace=None, shaping=False):
        if direction is not None or shaping or mode is not None or charSpace or wordSpace:
            return super().drawCentredString(x, y, text, mode=mode, charSpace=charSpace, direction=direction,
                                             wordSpace=wordSpace, shaping=shaping)
        text = str(text)
        width = _plain_string_width(text, self._fontname, self._fontsize)
        t = self.beginText(x - 0.5 * width, y)
        t.textLine(text)
        self.drawText(t)


@lru_cache(maxsize=16384)
def _text_width(text: str, font_name: str, font_size: float, ltr: bool) -> float:
    return pdfmetrics.stringWidth(_shape_text(text, ltr), font_name, font_size)


@lru_cache(maxsize=8192)
def _wrap_lines(text: str, font_name: str, font_size: float, max_width: float, ltr: bool) -> tuple[str, ...]:
    """Split logical text into lines by measured shaped width, keeping Persian word order."""
    words = text.split()
    if not words:
        return ("",)

    def width(value: str) -> float:
        return _text_width(value, font_name, font_size, ltr)

    lines: list[str] = []
    current = ""
    for word in words:
        if current:
            candidate = f"{current} {word}"
            if width(candidate) <= max_width:
                current = candidate
                continue
            lines.append(current)
            current = ""
        if width(word) <= max_width:
            current = word
            continue
        rest = word
        while rest:
            cut = len(rest)
            while cut > 1 and width(rest[:cut]) > max_width:
                cut -= 1
            if cut < len(rest):
                hyphen = rest.rfind("-", 1, cut)
                if hyphen > 0:
                    cut = hyphen + 1
            lines.append(rest[:cut])
            rest = rest[cut:]
        current = ""
    if current:
        lines.append(current)
    return tuple(lines)


class _RtlText(Flowable):
    """Compact RTL text flowable that draws cached, shaped lines directly on the canvas."""

    def __init__(self, text, style: ParagraphStyle, ltr: bool = False):
        super().__init__()
        self.raw = localize_current(_normalize_text(text))
        self.style = style
        self.ltr = ltr
        self._lines: tuple[str, ...] = ()
        self._wrap_width: float | None = None
        self.width = 0.0
        self.height = 0.0
        self.spaceBefore = getattr(style, "spaceBefore", 0) or 0
        self.spaceAfter = getattr(style, "spaceAfter", 0) or 0

    def wrap(self, avail_width, avail_height):
        self.width = max(1.0, avail_width)
        wrap_width = round(max(self.width - 0.5, 0.5), 2)
        if self._wrap_width != wrap_width:
            logical = _wrap_lines(self.raw, self.style.fontName, self.style.fontSize, wrap_width, self.ltr)
            self._lines = tuple(_shape_text(line, self.ltr) for line in logical)
            self._wrap_width = wrap_width
            self.height = len(self._lines) * self.style.leading
        return self.width, self.height

    def draw(self):
        canvas = self.canv
        canvas.setFillColor(self.style.textColor)
        canvas.setFont(self.style.fontName, self.style.fontSize)
        ascent = pdfmetrics.getAscent(self.style.fontName, self.style.fontSize)
        y = self.height - ascent
        for line in self._lines:
            canvas.drawRightString(self.width, y, line)
            y -= self.style.leading


def _para(text, style: ParagraphStyle) -> Flowable:
    return _RtlText(text, style)


def _ltr_para(text, style: ParagraphStyle) -> Flowable:
    """Keep mixed Latin/digit identifiers (plates, case numbers) in their written order."""
    return _RtlText(text, style, ltr=True)


FOLLOWUP_PDF_HEADERS = ("وضعیت پیگیری", "تاریخ قول پرداخت", "یادآور")


def _followup_header(styles) -> list[Flowable]:
    return [_para(label, styles["header"]) for label in FOLLOWUP_PDF_HEADERS]


def _followup_cells(row: dict, styles) -> list[Flowable]:
    return [_para(row.get("followup_label") or "—", styles["cell"]),
            _para(row.get("promise_date_jalali") or "—", styles["cell"]),
            _para(row.get("reminder") or "—", styles["cell"])]


def _money(value) -> str:
    amount = int(value or 0)
    return f"منفی {abs(amount):,} ریال" if amount < 0 else f"{amount:,} ریال"


def _number(value) -> str:
    return f"{int(value or 0):,}"


class _DashboardTrendChart(Flowable):
    """Twelve-month expense/receipt bar chart drawn directly on the report canvas."""

    def __init__(self, trend: list[dict], width: float, height: float = 56 * mm):
        super().__init__()
        self.trend = trend or []
        self.width = width
        self.height = height

    def wrap(self, availWidth, availHeight):
        self.width = min(self.width, availWidth)
        return self.width, self.height

    def draw(self):
        canv = self.canv
        width, height = self.width, self.height
        left, right, top, bottom = 22 * mm, 6 * mm, 11 * mm, 16 * mm
        plot_width = max(width - left - right, 1)
        plot_height = max(height - top - bottom, 1)
        base_y = bottom
        expense_color = colors.HexColor("#DC2626")
        receipt_color = colors.HexColor("#16A34A")
        legend_y = height - 6.5 * mm
        x = left
        for color, label in ((receipt_color, "واریزی‌ها"), (expense_color, "هزینه‌ها")):
            canv.setFillColor(color)
            canv.rect(x, legend_y, 3.5 * mm, 3 * mm, stroke=0, fill=1)
            canv.setFillColor(colors.HexColor("#374151"))
            canv.setFont("Vazirmatn", 7)
            text = fa(label)
            canv.drawString(x + 4.8 * mm, legend_y + 0.4 * mm, text)
            x += 4.8 * mm + pdfmetrics.stringWidth(text, "Vazirmatn", 7) + 8 * mm
        canv.setFont("Vazirmatn", 6.5)
        canv.setFillColor(colors.HexColor("#6B7280"))
        canv.drawRightString(width - right, legend_y + 0.4 * mm, fa("عدد زیر هر ماه: تعداد پرونده"))
        if not self.trend:
            return
        max_value = max([1] + [max(int(m.get("expenses_rial") or 0), int(m.get("receipts_rial") or 0))
                               for m in self.trend])
        canv.setLineWidth(0.4)
        for step in (0.25, 0.5, 0.75, 1.0):
            canv.setStrokeColor(colors.HexColor("#E5E7EB"))
            canv.line(left, base_y + plot_height * step, left + plot_width, base_y + plot_height * step)
        canv.setStrokeColor(colors.HexColor("#9CA3AF"))
        canv.line(left, base_y, left + plot_width, base_y)
        canv.setFillColor(colors.HexColor("#6B7280"))
        canv.setFont("Vazirmatn", 5.5)
        for step in (0.0, 0.5, 1.0):
            canv.drawRightString(left - 2 * mm, base_y + plot_height * step - 1.8,
                                 f"{int(round(max_value * step)):,}")
        group_width = plot_width / len(self.trend)
        bar_width = min(group_width * 0.26, 7 * mm)
        gap = min(1.2 * mm, group_width * 0.06)
        pair_width = bar_width * 2 + gap
        for index, month in enumerate(self.trend):
            center = left + group_width * (index + 0.5)
            expenses = int(month.get("expenses_rial") or 0)
            receipts = int(month.get("receipts_rial") or 0)
            first_x = center - pair_width / 2
            for value, color, offset in ((expenses, expense_color, 0), (receipts, receipt_color, bar_width + gap)):
                if value > 0:
                    bar_height = max(1.2, value / max_value * plot_height)
                    canv.setFillColor(color)
                    canv.rect(first_x + offset, base_y, bar_width, bar_height, stroke=0, fill=1)
            canv.setFillColor(colors.HexColor("#374151"))
            canv.setFont("Vazirmatn", 5.8)
            canv.drawCentredString(center, base_y - 8.5, fa(month.get("label") or "—"))
            canv.setFillColor(colors.HexColor("#6B7280"))
            canv.setFont("Vazirmatn", 5.4)
            canv.drawCentredString(center, base_y - 14.2, fa(f"{int(month.get('case_count') or 0):,} پرونده"))


def _plain_table_cell(cell, row_index: int, max_width: float):
    """Return pre-shaped text for regular/header cells so ReportLab can draw them directly."""
    if not isinstance(cell, _RtlText):
        return cell
    style = cell.style
    is_header = row_index == 0
    if not is_header and style.fontName != "Vazirmatn":
        return cell
    if style.fontSize != 8 or style.leading != 12:
        return cell
    wrap_width = round(max(max_width - 0.5, 0.5), 2)
    logical = _wrap_lines(cell.raw, style.fontName, style.fontSize, wrap_width, cell.ltr)
    return "\n".join(_shape_text(line, cell.ltr) for line in logical)


def _columns(usable: float, *ratios: float) -> list[float]:
    """Scale column ratios so every table fills the usable width and stays inside the page margins."""
    total = sum(ratios) or 1.0
    return [usable * ratio / total for ratio in ratios]


def _rtl_table(logical_rows: list[list], logical_widths: list[float], header_bg: str | None = None) -> Table:
    """A table whose first logical column sits on the right side of the page."""
    widths = list(logical_widths)
    data = []
    for row_index, row in enumerate(logical_rows):
        converted = [_plain_table_cell(cell, row_index, widths[col_index] - 8)
                     for col_index, cell in enumerate(row)]
        data.append(list(reversed(converted)))
    table = Table(data, colWidths=list(reversed(widths)), repeatRows=1)
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9CA3AF")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("FONTNAME", (0, 0), (-1, 0), "Vazirmatn-Bold"),
        ("FONTNAME", (0, 1), (-1, -1), "Vazirmatn"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("LEADING", (0, 0), (-1, -1), 12),
        ("ALIGN", (0, 0), (-1, -1), "RIGHT"),
    ]
    if header_bg:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_bg)))
        commands.append(("TEXTCOLOR", (0, 0), (-1, 0), colors.white))
    table.setStyle(TableStyle(commands))
    return table


class _NumberedCanvas(_FastCanvas):
    """Canvas that keeps pages until the end, so the footer can show the total page count."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._page_states: list[dict] = []

    def showPage(self):
        self._page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._page_states)
        for page_no, state in enumerate(self._page_states, start=1):
            self.__dict__.update(state)
            self._draw_footer(page_no, total)
            super().showPage()
        super().save()

    def _draw_footer(self, page_no: int, total: int) -> None:
        self.saveState()
        self.setFont("Vazirmatn", 7.5)
        self.setFillColor(colors.HexColor("#6B7280"))
        self.drawRightString(self._pagesize[0] - 18 * mm, 9 * mm, fa("سامانه جامع مدیریت عملیات گمرکی"))
        self.drawString(18 * mm, 9 * mm, fa(f"صفحه {page_no} از {total}"))
        self.restoreState()


def _build_document(doc, story) -> None:
    """Build every report with the numbered canvas, so all pages show the page number and total."""
    doc.build(story, canvasmaker=_NumberedCanvas)


def _document(title: str, *, landscape_page: bool = False):
    """Standard report document: shared A4 margins and metadata, fonts, styles and byte buffer."""
    _register_fonts()
    styles = _styles()
    buffer = io.BytesIO()
    page = landscape(A4) if landscape_page else A4
    doc = SimpleDocTemplate(
        buffer, pagesize=page, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm, bottomMargin=18 * mm,
        title=title, author="GOMROK SOFT", creator="GOMROK SOFT",
    )
    return buffer, styles, doc, page[0] - 36 * mm


def _report_header(title: str, styles, meta_lines: list[str], summary: str = "") -> list:
    """Shared standard header of the report PDFs: title, system name, meta lines and totals line."""
    story: list = [
        _para(title, styles["title"]),
        _para("سامانه جامع مدیریت عملیات گمرکی", styles["subtitle"]),
        Spacer(1, 4),
    ]
    story.extend(_para(line, styles["body"]) for line in meta_lines)
    if summary:
        story.append(_para(summary, styles["totals"]))
    story.append(Spacer(1, 8))
    return story


def build_cases_report_pdf(cases: list[dict], range_label: str, prepared_at: str) -> bytes:
    """Create one PDF with every selected case and its complete expense list."""
    buffer, styles, doc, usable = _document("گزارش پرونده‌ها و هزینه‌ها")
    total_expenses = sum(int(c.get("total_expenses_rial") or 0) for c in cases)
    total_expense_count = sum(int(c.get("expense_count") or 0) for c in cases)
    story = _report_header("گزارش پرونده‌ها و هزینه‌ها", styles, [
        f"بازه زمانی: {range_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"تعداد پرونده‌ها: {len(cases):,} | تعداد هزینه‌ها: {total_expense_count:,} | "
       f"جمع هزینه‌ها: {_money(total_expenses)}")

    info_widths = _columns(usable, 0.15, 0.35, 0.15, 0.35)
    expense_widths = _columns(usable, 0.06, 0.24, 0.09, 0.17, 0.26, 0.18)
    for index, case in enumerate(cases):
        if index:
            story.append(PageBreak())
        story.append(_para(f"پرونده {case.get('case_number') or ''}", styles["h2"]))
        info_rows = [
            [_para("شماره پرونده", styles["cell_bold"]), _ltr_para(case.get("case_number") or "—", styles["cell"]),
             _para("پلاک کشنده", styles["cell_bold"]), _ltr_para(case.get("tractor_plate") or "—", styles["cell"])],
            [_para("تاریخ ورود", styles["cell_bold"]),
             _para(f"{case.get('date_jalali') or '—'} {case.get('time') or ''}".strip(), styles["cell"]),
             _para("وضعیت", styles["cell_bold"]),
             _para(STATUS_LABELS.get(case.get("status"), case.get("status") or "—"), styles["cell"])],
            [_para("راننده", styles["cell_bold"]), _para(case.get("driver_name") or "—", styles["cell"]),
             _para("صاحب بار", styles["cell_bold"]), _para(case.get("owner_name") or "—", styles["cell"])],
            [_para("شماره اظهارنامه", styles["cell_bold"]), _ltr_para(case.get("declaration_number") or "—", styles["cell"]),
             _para("تعداد هزینه", styles["cell_bold"]), _para(f"{int(case.get('expense_count') or 0):,}", styles["cell"])],
        ]
        story.append(_rtl_table(info_rows, info_widths))
        story.append(Spacer(1, 4))
        story.append(_para(f"شرح کالا: {case.get('cargo_description') or '—'}", styles["body"]))
        story.append(_para(f"توضیحات: {case.get('notes') or '—'}", styles["body"]))
        expenses = case.get("expenses") or []
        story.append(_para(f"ریز هزینه‌ها ({len(expenses):,} مورد)", styles["h2"]))
        if expenses:
            header = [_para("ردیف", styles["header"]), _para("عنوان هزینه", styles["header"]),
                      _para("نوع", styles["header"]), _para("تاریخ", styles["header"]),
                      _para("توضیح", styles["header"]), _para("مبلغ (ریال)", styles["header"])]
            rows = [header]
            for number, expense in enumerate(expenses, start=1):
                rows.append([
                    _para(str(number), styles["cell"]),
                    _para(expense.get("category_name") or "—", styles["cell"]),
                    _para(EXPENSE_TYPE_LABELS.get(expense.get("expense_type"), expense.get("expense_type") or "—"), styles["cell"]),
                    _para(f"{expense.get('date_jalali') or '—'} {expense.get('time') or ''}".strip(), styles["cell"]),
                    _para(expense.get("description") or "—", styles["cell"]),
                    _para(f"{int(expense.get('amount_rial') or 0):,}", styles["cell"]),
                ])
            story.append(_rtl_table(rows, expense_widths, header_bg="#1E3A8A"))
        else:
            story.append(_para("هزینه‌ای ثبت نشده است.", styles["body"]))
        fixed = sum(int(e.get("amount_rial") or 0) for e in expenses if e.get("expense_type") == "FIXED")
        variable = sum(int(e.get("amount_rial") or 0) for e in expenses if e.get("expense_type") == "VARIABLE")
        story.append(Spacer(1, 5))
        story.append(_para(
            f"ثابت: {_money(fixed)} | متغیر: {_money(variable)} | جمع هزینه‌ها: {_money(case.get('total_expenses_rial'))}",
            styles["totals"],
        ))

    _build_document(doc, story)
    return buffer.getvalue()


def build_bank_report_pdf(report: dict, range_label: str, account_label: str, prepared_at: str) -> bytes:
    """Create one PDF with account balances, statement lines and paid expense details."""
    buffer, styles, doc, usable = _document("گزارش حساب‌های بانکی", landscape_page=True)
    accounts = report.get("accounts") or []
    lines = report.get("lines") or []
    expense_items = report.get("expense_items") or []
    totals = report.get("totals") or {}
    story = _report_header("گزارش حساب‌های بانکی", styles, [
        f"بازه زمانی: {range_label}",
        f"حساب: {account_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"تعداد حساب‌ها: {len(accounts):,} | تعداد تراکنش‌ها: {len(lines):,} | "
       f"جمع واریز بازه: {_money(totals.get('period_credit_rial'))} | "
       f"جمع برداشت بازه: {_money(totals.get('period_debit_rial'))} | "
       f"جمع مانده فعلی: {_money(totals.get('balance_rial'))}")
    story.append(_para("خلاصه حساب‌ها", styles["h2"]))
    if accounts:
        account_header = [
            _para("حساب", styles["header"]), _para("بانک", styles["header"]),
            _para("شماره حساب", styles["header"]), _para("موجودی اولیه", styles["header"]),
            _para("واریز بازه", styles["header"]), _para("برداشت بازه", styles["header"]),
            _para("مانده پایان بازه", styles["header"]), _para("مانده فعلی", styles["header"]),
        ]
        account_rows = [account_header]
        for account in accounts:
            account_rows.append([
                _para(account.get("account_title") or "—", styles["cell_bold"]),
                _para(account.get("bank_name") or "—", styles["cell"]),
                _ltr_para(account.get("account_number") or "—", styles["cell"]),
                _para(f"{int(account.get('opening_balance_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('period_credit_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('period_debit_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('closing_balance_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('balance_rial') or 0):,}", styles["cell_bold"]),
            ])
        story.append(_rtl_table(account_rows, _columns(usable, 0.20, 0.13, 0.13, 0.11, 0.11, 0.11, 0.11, 0.10),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("حساب بانکی تعریف نشده است.", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(_para(f"گردش حساب‌ها ({len(lines):,} تراکنش)", styles["h2"]))
    if lines:
        line_header = [
            _para("ردیف", styles["header"]), _para("تاریخ", styles["header"]),
            _para("ساعت", styles["header"]), _para("حساب", styles["header"]),
            _para("شرح", styles["header"]), _para("مرجع", styles["header"]),
            _para("پلاک تریلی", styles["header"]), _para("صاحب تریلی", styles["header"]),
            _para("برداشت", styles["header"]), _para("واریز", styles["header"]),
            _para("مانده پس از تراکنش", styles["header"]),
        ]
        line_rows = [line_header]
        for number, line in enumerate(lines, start=1):
            description = " - ".join(x for x in (line.get("title"), line.get("description"), line.get("reason")) if x) or "—"
            line_rows.append([
                _para(str(number), styles["cell"]),
                _para(line.get("date_jalali") or "—", styles["cell"]),
                _para(line.get("time") or "—", styles["cell"]),
                _para(line.get("bank_account") or "—", styles["cell"]),
                _para(description, styles["cell"]),
                _ltr_para(line.get("reference") or "—", styles["cell"]),
                _ltr_para(line.get("tractor_plate") or "—", styles["cell"]),
                _para(line.get("owner_name") or "—", styles["cell"]),
                _para(f"{int(line.get('debit_rial') or 0):,}" if line.get("debit_rial") else "—", styles["cell"]),
                _para(f"{int(line.get('credit_rial') or 0):,}" if line.get("credit_rial") else "—", styles["cell"]),
                _para(f"{int(line.get('balance_after_rial') or 0):,}", styles["cell"]),
            ])
        story.append(_rtl_table(line_rows, _columns(usable, 0.045, 0.08, 0.05, 0.10, 0.18, 0.115, 0.08, 0.095, 0.08, 0.08, 0.095),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه تراکنشی ثبت نشده است.", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(_para(f"جزئیات هزینه‌ها ({len(expense_items):,} مورد)", styles["h2"]))
    if expense_items:
        expense_header = [
            _para("ردیف", styles["header"]), _para("تاریخ پرداخت", styles["header"]),
            _para("حساب", styles["header"]), _para("شماره پرونده", styles["header"]),
            _para("پلاک تریلی", styles["header"]), _para("صاحب تریلی", styles["header"]),
            _para("عنوان هزینه", styles["header"]), _para("نوع", styles["header"]),
            _para("تاریخ هزینه", styles["header"]), _para("توضیح", styles["header"]),
            _para("مبلغ (ریال)", styles["header"]),
        ]
        expense_rows = [expense_header]
        for number, item in enumerate(expense_items, start=1):
            expense_rows.append([
                _para(str(number), styles["cell"]),
                _para(item.get("line_date_jalali") or "—", styles["cell"]),
                _para(item.get("bank_account") or "—", styles["cell"]),
                _ltr_para(item.get("case_number") or "—", styles["cell"]),
                _ltr_para(item.get("tractor_plate") or "—", styles["cell"]),
                _para(item.get("owner_name") or "—", styles["cell"]),
                _para(item.get("category_name") or "—", styles["cell"]),
                _para(EXPENSE_TYPE_LABELS.get(item.get("expense_type"), item.get("expense_type") or "—"), styles["cell"]),
                _para(item.get("expense_date_jalali") or "—", styles["cell"]),
                _para(item.get("description") or "—", styles["cell"]),
                _para(f"{int(item.get('amount_rial') or 0):,}", styles["cell"]),
            ])
        story.append(_rtl_table(expense_rows, _columns(usable, 0.045, 0.075, 0.10, 0.10, 0.075, 0.115, 0.13, 0.055, 0.075, 0.15, 0.08),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("برای تراکنش‌های این بازه جزئیات هزینه‌ای ثبت نشده است.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_bank_reconciliation_pdf(report: dict, range_label: str, account_label: str, prepared_at: str) -> bytes:
    """Create one PDF with withdrawal lines, saved matches and expenses without a bank line."""
    buffer, styles, doc, usable = _document("گزارش مغایرت‌گیری بانکی", landscape_page=True)
    lines = report.get("lines") or []
    without_statement = report.get("without_statement") or []
    summary = report.get("summary") or {}
    matched_details = [(line, expense) for line in lines for expense in (line.get("expenses") or [])]

    def line_text(line: dict) -> str:
        return " - ".join(x for x in (line.get("title"), line.get("description"), line.get("reason")) if x) or "—"

    story = _report_header("گزارش مغایرت‌گیری بانکی", styles, [
        f"بازه زمانی: {range_label}",
        f"حساب: {account_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"خطوط برداشت: {int(summary.get('lines_count') or 0):,} مورد | "
       f"تطبیق‌شده: {int(summary.get('matched_lines_count') or 0):,} مورد ({_money(summary.get('matched_lines_total_rial'))}) | "
       f"بدون صورت‌حساب: {int(summary.get('unmatched_lines_count') or 0):,} مورد ({_money(summary.get('unmatched_lines_total_rial'))}) | "
       f"هزینه‌های بدون خط بانکی: {int(summary.get('without_statement_count') or 0):,} مورد ({_money(summary.get('without_statement_total_rial'))})")
    story.append(_para(f"خطوط بانکی برداشت ({len(lines):,} مورد)", styles["h2"]))
    if lines:
        line_header = [
            _para("ردیف", styles["header"]), _para("تاریخ", styles["header"]),
            _para("حساب", styles["header"]), _para("شرح", styles["header"]),
            _para("مرجع", styles["header"]), _para("برداشت (ریال)", styles["header"]),
            _para("وضعیت", styles["header"]), _para("شماره پرونده", styles["header"]),
        ]
        rows = [line_header]
        for number, line in enumerate(lines, start=1):
            expenses = line.get("expenses") or []
            status = line.get("status_label") or "—"
            if line.get("status") == "MATCHED":
                details = [line["match_type_label"]] if line.get("match_type_label") else []
                if len(expenses) > 1:
                    details.append(f"{len(expenses):,} هزینه")
                if details:
                    status = f"{status} ({'، '.join(details)})"
            case_number = expenses[0].get("case_number") if expenses else line.get("case_number")
            rows.append([
                _para(str(number), styles["cell"]),
                _para(line.get("date_jalali") or "—", styles["cell"]),
                _para(line.get("bank_account") or "—", styles["cell"]),
                _para(line_text(line), styles["cell"]),
                _ltr_para(line.get("reference") or "—", styles["cell"]),
                _para(f"{int(line.get('debit_rial') or 0):,}", styles["cell_bold"]),
                _para(status, styles["cell_bold"] if line.get("status") != "MATCHED" else styles["cell"]),
                _ltr_para(case_number or "—", styles["cell"]),
            ])
        story.append(_rtl_table(rows, _columns(usable, 0.05, 0.08, 0.11, 0.30, 0.145, 0.095, 0.11, 0.11),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه خط برداشتی ثبت نشده است.", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(_para(f"هزینه‌های تطبیق‌شده ({len(matched_details):,} مورد)", styles["h2"]))
    if matched_details:
        matched_header = [
            _para("ردیف", styles["header"]), _para("تاریخ خط", styles["header"]),
            _para("حساب", styles["header"]), _para("شرح خط", styles["header"]),
            _para("شماره پرونده", styles["header"]), _para("پلاک", styles["header"]),
            _para("صاحب بار", styles["header"]), _para("عنوان هزینه", styles["header"]),
            _para("تاریخ هزینه", styles["header"]), _para("مبلغ (ریال)", styles["header"]),
        ]
        matched_rows = [matched_header]
        for number, (line, expense) in enumerate(matched_details, start=1):
            matched_rows.append([
                _para(str(number), styles["cell"]),
                _para(line.get("date_jalali") or "—", styles["cell"]),
                _para(line.get("bank_account") or "—", styles["cell"]),
                _para(line_text(line), styles["cell"]),
                _ltr_para(expense.get("case_number") or "—", styles["cell"]),
                _ltr_para(expense.get("tractor_plate") or "—", styles["cell"]),
                _para(expense.get("owner_name") or "—", styles["cell"]),
                _para(expense.get("category_name") or "—", styles["cell"]),
                _para(expense.get("date_jalali") or "—", styles["cell"]),
                _para(f"{int(expense.get('amount_rial') or 0):,}", styles["cell_bold"]),
            ])
        story.append(_rtl_table(matched_rows, _columns(usable, 0.04, 0.07, 0.10, 0.18, 0.12, 0.08, 0.10, 0.12, 0.08, 0.11),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("هنوز هزینه‌ای با خطوط بانکی تطبیق نشده است.", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(_para(f"هزینه‌های بدون خط بانکی ({len(without_statement):,} مورد)", styles["h2"]))
    if without_statement:
        expense_header = [
            _para("ردیف", styles["header"]), _para("تاریخ هزینه", styles["header"]),
            _para("شماره پرونده", styles["header"]), _para("پلاک", styles["header"]),
            _para("صاحب بار", styles["header"]), _para("عنوان هزینه", styles["header"]),
            _para("نوع", styles["header"]), _para("حساب", styles["header"]),
            _para("توضیح", styles["header"]), _para("مبلغ (ریال)", styles["header"]),
        ]
        expense_rows = [expense_header]
        for number, item in enumerate(without_statement, start=1):
            expense_rows.append([
                _para(str(number), styles["cell"]),
                _para(item.get("date_jalali") or "—", styles["cell"]),
                _ltr_para(item.get("case_number") or "—", styles["cell"]),
                _ltr_para(item.get("tractor_plate") or "—", styles["cell"]),
                _para(item.get("owner_name") or "—", styles["cell"]),
                _para(item.get("category_name") or "—", styles["cell"]),
                _para(EXPENSE_TYPE_LABELS.get(item.get("expense_type"), item.get("expense_type") or "—"), styles["cell"]),
                _para(item.get("bank_account") or "—", styles["cell"]),
                _para(item.get("description") or "—", styles["cell"]),
                _para(f"{int(item.get('amount_rial') or 0):,}", styles["cell_bold"]),
            ])
        story.append(_rtl_table(expense_rows, _columns(usable, 0.04, 0.08, 0.10, 0.09, 0.14, 0.14, 0.06, 0.11, 0.16, 0.08),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("همه هزینه‌های این بازه خط بانکی دارند.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_data_health_pdf(report: dict, prepared_at: str) -> bytes:
    """Create the data health report with every issue and whether it can be fixed automatically."""
    buffer, styles, doc, usable = _document("گزارش بررسی سلامت داده", landscape_page=True)
    issues = report.get("issues") or []
    summary = report.get("summary") or {}
    count_parts = [f"{item.get('label')}: {int(item.get('count') or 0):,}"
                   for item in (report.get("counts") or []) if int(item.get("count") or 0)]
    meta_lines = [f"زمان بررسی: {report.get('checked_at_jalali') or '—'}", f"تاریخ تهیه گزارش: {prepared_at}"]
    if count_parts:
        meta_lines.append("خلاصه انواع مشکل: " + " | ".join(count_parts))
    story = _report_header("گزارش بررسی سلامت داده", styles, meta_lines,
                           f"مجموع موارد: {int(summary.get('total_count') or 0):,} مورد | "
                           f"قابل اصلاح خودکار: {int(summary.get('fixable_count') or 0):,} مورد")
    story.append(_para(f"موارد یافت‌شده ({len(issues):,} مورد)", styles["h2"]))
    if issues:
        header = [
            _para("ردیف", styles["header"]), _para("نوع مشکل", styles["header"]),
            _para("بخش", styles["header"]), _para("مرجع", styles["header"]),
            _para("توضیح", styles["header"]), _para("اصلاح خودکار", styles["header"]),
        ]
        rows = [header]
        for number, issue in enumerate(issues, start=1):
            rows.append([
                _para(str(number), styles["cell"]),
                _para(issue.get("kind_label") or "—", styles["cell_bold"]),
                _para(issue.get("entity_label") or "—", styles["cell"]),
                _ltr_para(issue.get("reference") or "—", styles["cell"]),
                _para(issue.get("message") or "—", styles["cell"]),
                _para("بله" if issue.get("fixable") else "خیر", styles["cell"]),
            ])
        story.append(_rtl_table(rows, _columns(usable, 0.04, 0.15, 0.10, 0.14, 0.48, 0.09),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("مشکلی پیدا نشد؛ داده‌ها سالم است.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_receivables_aging_pdf(report: dict, as_of_label: str, prepared_at: str) -> bytes:
    """Create one PDF with owner aging summaries and open case debts."""
    buffer, styles, doc, usable = _document("گزارش سن بدهی و مطالبات", landscape_page=True)
    owners = report.get("owners") or []
    cases = report.get("cases") or []
    totals = report.get("totals") or {}
    owner_totals = report.get("owner_totals") or totals
    buckets = [item["key"] for item in (report.get("buckets") or [])]
    bucket_labels = {item["key"]: item["label"] for item in (report.get("buckets") or [])}
    filters = report.get("filters") or {}
    filter_parts = []
    if filters.get("owner_name"):
        filter_parts.append(f"صاحب بار: {filters['owner_name']}")
    if filters.get("bucket_label"):
        filter_parts.append(f"بازه سن بدهی: {filters['bucket_label']}")
    if filters.get("followup_status"):
        filter_parts.append("وضعیت پیگیری: " + (filters.get("followup_label") or filters["followup_status"]))
    if filters.get("query"):
        filter_parts.append(f"جست‌وجو: {filters['query']}")
    meta_lines = [f"تا تاریخ: {as_of_label}"]
    if filter_parts:
        meta_lines.append("فیلترها: " + " | ".join(filter_parts))
    meta_lines += [f"تاریخ تهیه گزارش: {prepared_at}",
                   f"بدهی بیش از {report.get('due_days', 0):,} روز سررسید گذشته حساب می‌شود."]
    story = _report_header("گزارش سن بدهی و مطالبات", styles, meta_lines,
                           f"تعداد صاحبان بار: {len(owners):,} | تعداد پرونده‌های بدهکار: {len(cases):,} | "
                           f"جمع مطالبات: {_money(totals.get('debt_rial'))} | "
                           f"مطالبات سررسید گذشته: {_money(totals.get('overdue_rial'))}")
    story.append(_para("خلاصه صاحبان بار", styles["h2"]))
    if owners:
        owner_header = ([_para("صاحب بار", styles["header"]), _para("تعداد پرونده", styles["header"]),
                         _para("جمع بدهی", styles["header"])]
                        + [_para(bucket_labels[key], styles["header"]) for key in buckets]
                        + [_para("سررسید گذشته", styles["header"]), _para("قدیمی‌ترین (روز)", styles["header"]),
                           *_followup_header(styles)])
        owner_rows = [owner_header]
        for owner in owners:
            owner_rows.append([_para(owner.get("owner_name") or "—", styles["cell_bold"]),
                               _para(f"{int(owner.get('case_count') or 0):,}", styles["cell"]),
                               _para(f"{int(owner.get('debt_rial') or 0):,}", styles["cell_bold"])]
                              + [_para(f"{int(owner.get('buckets', {}).get(key) or 0):,}", styles["cell"]) for key in buckets]
                              + [_para(f"{int(owner.get('overdue_rial') or 0):,}", styles["cell"]),
                                 _para(f"{int(owner.get('oldest_days') or 0):,}", styles["cell"]),
                                 *_followup_cells(owner, styles)])
        total_row = ([_para("جمع", styles["cell_bold"]),
                      _para(f"{int(owner_totals.get('case_count') or 0):,}", styles["cell_bold"]),
                      _para(f"{int(owner_totals.get('debt_rial') or 0):,}", styles["cell_bold"])]
                     + [_para(f"{int(owner_totals.get('buckets', {}).get(key) or 0):,}", styles["cell_bold"]) for key in buckets]
                     + [_para(f"{int(owner_totals.get('overdue_rial') or 0):,}", styles["cell_bold"]), _para("—", styles["cell"]),
                        _para("—", styles["cell"]), _para("—", styles["cell"]), _para("—", styles["cell"])])
        owner_rows.append(total_row)
        column_count = len(buckets) + 8
        first = 0.20
        rest = (1 - first) / (column_count - 1)
        story.append(_rtl_table(owner_rows, _columns(usable, first, *([rest] * (column_count - 1))),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("پرونده بدهکاری وجود ندارد.", styles["body"]))
    story.append(Spacer(1, 8))
    story.append(_para(f"پرونده‌های بدهکار ({len(cases):,} مورد)", styles["h2"]))
    if cases:
        case_header = [
            _para("ردیف", styles["header"]), _para("شماره پرونده", styles["header"]),
            _para("پلاک کشنده", styles["header"]), _para("صاحب بار", styles["header"]),
            _para("تاریخ ورود", styles["header"]), _para("سن (روز)", styles["header"]),
            _para("بازه سنی", styles["header"]), _para("هزینه‌ها", styles["header"]),
            _para("واریزی‌ها", styles["header"]), _para("بدهی", styles["header"]),
            *_followup_header(styles),
        ]
        case_rows = [case_header]
        for number, row in enumerate(cases, start=1):
            case_rows.append([
                _para(str(number), styles["cell"]),
                _ltr_para(row.get("case_number") or "—", styles["cell"]),
                _ltr_para(row.get("tractor_plate") or "—", styles["cell"]),
                _para(row.get("owner_name") or "—", styles["cell"]),
                _para(row.get("entry_date_jalali") or "—", styles["cell"]),
                _para("—" if row.get("age_days") is None else f"{int(row['age_days']):,}", styles["cell"]),
                _para(bucket_labels.get(row.get("bucket"), row.get("bucket") or "—"), styles["cell"]),
                _para(f"{int(row.get('expenses_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('receipts_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('debt_rial') or 0):,}", styles["cell_bold"]),
                *_followup_cells(row, styles),
            ])
        story.append(_rtl_table(case_rows, _columns(usable, 0.045, 0.105, 0.08, 0.115, 0.075, 0.05, 0.08, 0.085, 0.08, 0.085, 0.085, 0.07, 0.045),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("پرونده بدهکاری وجود ندارد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_dashboard_pdf(report: dict, prepared_at: str) -> bytes:
    """Create one PDF with dashboard cards, period comparison and the 12-month trend chart."""
    buffer, styles, doc, usable = _document("گزارش داشبورد و مقایسه دوره‌ها", landscape_page=True)
    current = report.get("current") or {}
    previous = report.get("previous") or {}
    cards = report.get("cards") or {}
    trend = report.get("trend") or []
    period_kind = "سالانه (مقایسه با سال قبل)" if report.get("period") == "year" else "ماهانه (مقایسه با ماه قبل)"
    story = _report_header("گزارش داشبورد و مقایسه دوره‌ها", styles, [
        f"دوره فعلی: {current.get('label') or '—'} ({current.get('from_jalali') or '—'} تا {current.get('to_jalali') or '—'})",
        f"دوره مقایسه: {previous.get('label') or '—'} ({previous.get('from_jalali') or '—'} تا {previous.get('to_jalali') or '—'})",
        f"نوع مقایسه: {period_kind}",
        f"تاریخ مرجع: {report.get('anchor_jalali') or '—'} | تاریخ تهیه گزارش: {prepared_at}",
    ])
    story.append(_para("کارت‌های آماری و مقایسه دوره‌ها", styles["h2"]))
    def card_text(value, kind: str) -> str:
        return f"{int(value or 0):,}" if kind == "count" else _money(value)

    card_rows = [[_para("کارت آماری", styles["header"]),
                  _para(f"دوره فعلی ({current.get('label') or '—'})", styles["header"]),
                  _para(f"دوره قبل ({previous.get('label') or '—'})", styles["header"]),
                  _para("تغییر", styles["header"])]]
    for key, title, kind in CARD_SPECS:
        card = cards.get(key) or {}
        value = card.get("value")
        previous_value = card.get("previous")
        delta = card.get("delta_percent")
        if previous_value is None:
            previous_text = "—"
            delta_text = "—"
        else:
            previous_text = card_text(previous_value, kind)
            if delta is None:
                delta_text = "بدون مقایسه (دوره قبل صفر)"
            else:
                direction = "افزایش" if delta > 0 else "کاهش" if delta < 0 else "بدون تغییر"
                delta_text = f"{direction} {abs(float(delta)):,.1f}٪"
        card_rows.append([_para(title, styles["cell_bold"]), _para(card_text(value, kind), styles["cell_bold"]),
                          _para(previous_text, styles["cell"]), _para(delta_text, styles["cell"])])
    story.append(_rtl_table(card_rows, _columns(usable, 0.30, 0.25, 0.22, 0.23), header_bg="#1E3A8A"))
    story.append(Spacer(1, 3))
    story.append(_para("مطالبات باز مقدار فعلی است و با دوره قبل مقایسه نمی‌شود.", styles["subtitle"]))
    story.append(PageBreak())
    story.append(_para("نمودار روند ۱۲ ماه اخیر", styles["h2"]))
    story.append(_para("ماه‌ها بر اساس تقویم شمسی؛ مبالغ به ریال، سبز: واریزی‌ها، قرمز: هزینه‌ها، عدد زیر هر ماه: تعداد پرونده.", styles["subtitle"]))
    story.append(_DashboardTrendChart(trend, usable))
    story.append(Spacer(1, 6))
    story.append(_para("جزئیات روند ۱۲ ماه اخیر", styles["h2"]))
    if trend:
        trend_header = [_para("ماه", styles["header"]), _para("تعداد پرونده", styles["header"]),
                        _para("هزینه‌ها (ریال)", styles["header"]), _para("واریزی‌ها (ریال)", styles["header"]),
                        _para("خالص (ریال)", styles["header"])]
        trend_rows = [trend_header]
        total_cases = total_expenses = total_receipts = 0
        for month in trend:
            count = int(month.get("case_count") or 0)
            expenses = int(month.get("expenses_rial") or 0)
            receipts = int(month.get("receipts_rial") or 0)
            total_cases += count
            total_expenses += expenses
            total_receipts += receipts
            trend_rows.append([_para(month.get("label") or "—", styles["cell"]),
                               _para(f"{count:,}", styles["cell"]),
                               _para(f"{expenses:,}", styles["cell"]),
                               _para(f"{receipts:,}", styles["cell"]),
                               _para(f"{receipts - expenses:,}", styles["cell"])])
        trend_rows.append([_para("جمع", styles["cell_bold"]), _para(f"{total_cases:,}", styles["cell_bold"]),
                           _para(f"{total_expenses:,}", styles["cell_bold"]),
                           _para(f"{total_receipts:,}", styles["cell_bold"]),
                           _para(f"{total_receipts - total_expenses:,}", styles["cell_bold"])])
        story.append(_rtl_table(trend_rows, _columns(usable, 0.22, 0.14, 0.22, 0.22, 0.20),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("داده‌ای برای نمودار روند وجود ندارد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_case_profit_pdf(report: dict, range_label: str, owner_label: str, prepared_at: str) -> bytes:
    """Create one PDF with per-case expenses, receipts, balance and profit margin."""
    buffer, styles, doc, usable = _document("گزارش سود و زیان پرونده‌ها", landscape_page=True)
    cases = report.get("cases") or []
    totals = report.get("totals") or {}

    def margin_text(value) -> str:
        return "—" if value is None else f"{float(value):,.1f}٪"

    story = _report_header("گزارش سود و زیان پرونده‌ها", styles, [
        f"بازه تاریخ ورود: {range_label}",
        f"صاحب بار: {owner_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"تعداد پرونده‌ها: {len(cases):,} | سودده: {int(totals.get('profit_case_count') or 0):,} | "
       f"زیان‌ده: {int(totals.get('loss_case_count') or 0):,} | تسویه: {int(totals.get('settled_case_count') or 0):,} | "
       f"جمع هزینه‌ها: {_money(totals.get('expenses_rial'))} | جمع واریزی‌ها: {_money(totals.get('receipts_rial'))} | "
       f"مانده نهایی: {_money(totals.get('balance_rial'))} | حاشیه سود: {margin_text(totals.get('margin_percent'))}")
    if cases:
        header = [
            _para("ردیف", styles["header"]), _para("شماره پرونده", styles["header"]),
            _para("پلاک", styles["header"]), _para("صاحب بار", styles["header"]),
            _para("تاریخ ورود", styles["header"]), _para("هزینه ثابت", styles["header"]),
            _para("هزینه متغیر", styles["header"]), _para("جمع هزینه‌ها", styles["header"]),
            _para("واریزی‌ها", styles["header"]), _para("مانده نهایی", styles["header"]),
            _para("حاشیه سود", styles["header"]), _para("وضعیت", styles["header"]),
            *_followup_header(styles),
        ]
        rows = [header]
        for number, row in enumerate(cases, start=1):
            rows.append([
                _para(str(number), styles["cell"]),
                _ltr_para(row.get("case_number") or "—", styles["cell"]),
                _ltr_para(row.get("tractor_plate") or "—", styles["cell"]),
                _para(row.get("owner_name") or "—", styles["cell"]),
                _para(row.get("entry_date_jalali") or "—", styles["cell"]),
                _para(f"{int(row.get('fixed_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('variable_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('expenses_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('receipts_rial') or 0):,}", styles["cell"]),
                _para(f"{int(row.get('balance_rial') or 0):,}", styles["cell_bold"]),
                _para(margin_text(row.get("margin_percent")), styles["cell"]),
                _para(row.get("status_label") or "—", styles["cell"]),
                *_followup_cells(row, styles),
            ])
        rows.append([
            _para("جمع", styles["cell_bold"]), _para("—", styles["cell"]), _para("—", styles["cell"]),
            _para("—", styles["cell"]), _para("—", styles["cell"]),
            _para(f"{int(totals.get('fixed_rial') or 0):,}", styles["cell_bold"]),
            _para(f"{int(totals.get('variable_rial') or 0):,}", styles["cell_bold"]),
            _para(f"{int(totals.get('expenses_rial') or 0):,}", styles["cell_bold"]),
            _para(f"{int(totals.get('receipts_rial') or 0):,}", styles["cell_bold"]),
            _para(f"{int(totals.get('balance_rial') or 0):,}", styles["cell_bold"]),
            _para(margin_text(totals.get("margin_percent")), styles["cell_bold"]), _para("—", styles["cell"]),
            _para("—", styles["cell"]), _para("—", styles["cell"]), _para("—", styles["cell"]),
        ])
        story.append(_rtl_table(rows, _columns(usable, 0.04, 0.105, 0.075, 0.07, 0.075, 0.065, 0.065, 0.07, 0.065, 0.075, 0.065, 0.06, 0.07, 0.055, 0.045),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه پرونده‌ای وجود ندارد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_case_breakdown_pdf(report: dict, prepared_at: str) -> bytes:
    """Create one PDF with the grouped case breakdown by the selected dimension."""
    buffer, styles, doc, usable = _document("گزارش تفکیکی پرونده‌ها", landscape_page=True)
    groups = report.get("groups") or []
    totals = report.get("totals") or {}
    dimension_label = report.get("dimension_label") or "گروه"
    filters = report.get("filters") or {}

    def number(value) -> str:
        return f"{int(value or 0):,}"

    meta_lines = [f"تفکیک بر اساس: {dimension_label}",
                  f"بازه تاریخ ورود: {report.get('range_label') or 'همه تاریخ‌ها'}"]
    if filters.get("q"):
        meta_lines.append(f"جست‌وجوی گروه: {filters['q']}")
    meta_lines.append(f"تاریخ تهیه گزارش: {prepared_at}")
    story = _report_header("گزارش تفکیکی پرونده‌ها", styles, meta_lines,
                           f"تعداد گروه‌ها: {number(totals.get('group_count'))} | تعداد پرونده‌ها: {number(totals.get('case_count'))} | "
                           f"جمع هزینه‌ها: {_money(totals.get('expenses_rial'))} | جمع واریزی‌ها: {_money(totals.get('receipts_rial'))} | "
                           f"مانده: {_money(totals.get('balance_rial'))} | میانگین هزینه هر پرونده: {_money(totals.get('avg_expense_rial'))}")
    if groups:
        header = [
            _para(dimension_label, styles["header"]), _para("تعداد پرونده", styles["header"]),
            _para("جمع هزینه", styles["header"]), _para("جمع واریزی", styles["header"]),
            _para("مانده", styles["header"]), _para("میانگین هزینه هر پرونده", styles["header"]),
        ]
        plate_dimension = report.get("dimension") == "tractor_plate"
        rows = [header]
        for group in groups:
            rows.append([
                _ltr_para(group.get("label") or "—", styles["cell_bold"]) if plate_dimension
                else _para(group.get("label") or "—", styles["cell_bold"]),
                _para(number(group.get("case_count")), styles["cell"]),
                _para(number(group.get("expenses_rial")), styles["cell"]),
                _para(number(group.get("receipts_rial")), styles["cell"]),
                _para(number(group.get("balance_rial")), styles["cell_bold"]),
                _para(number(group.get("avg_expense_rial")), styles["cell"]),
            ])
        rows.append([
            _para("جمع", styles["cell_bold"]),
            _para(number(totals.get("case_count")), styles["cell_bold"]),
            _para(number(totals.get("expenses_rial")), styles["cell_bold"]),
            _para(number(totals.get("receipts_rial")), styles["cell_bold"]),
            _para(number(totals.get("balance_rial")), styles["cell_bold"]),
            _para(number(totals.get("avg_expense_rial")), styles["cell_bold"]),
        ])
        story.append(_rtl_table(rows, _columns(usable, 0.30, 0.12, 0.16, 0.16, 0.14, 0.12),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("پرونده‌ای برای این تفکیک پیدا نشد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_expense_summary_pdf(rows: list[dict], group_label: str, range_label: str, prepared_at: str) -> bytes:
    """Create one PDF with the expense summary grouped by the selected dimension."""
    buffer, styles, doc, usable = _document("گزارش هزینه‌ها")
    total = sum(int(row.get("amount_rial") or 0) for row in rows)
    story = _report_header("گزارش هزینه‌ها", styles, [
        f"گروه‌بندی: {group_label}",
        f"بازه زمانی: {range_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"تعداد گروه‌ها: {len(rows):,} | جمع هزینه‌ها: {_money(total)}")
    if rows:
        header = [_para("گروه", styles["header"]), _para("مبلغ (ریال)", styles["header"]),
                  _para("سهم", styles["header"])]
        def share(value: int) -> str:
            return f"{value / total * 100:,.1f}٪" if total else "—"

        table_rows = [header]
        for row in rows:
            amount = int(row.get("amount_rial") or 0)
            table_rows.append([
                _para(row.get("group") or "—", styles["cell"]),
                _para(_number(amount), styles["cell"]),
                _para(share(amount), styles["cell"]),
            ])
        table_rows.append([_para("جمع", styles["cell_bold"]), _para(_number(total), styles["cell_bold"]),
                           _para(share(total), styles["cell_bold"])])
        story.append(_rtl_table(table_rows, _columns(usable, 0.56, 0.24, 0.20), header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه هزینه‌ای ثبت نشده است.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_owner_profit_pdf(rows: list[dict], range_label: str, prepared_at: str) -> bytes:
    """Create one PDF with each cargo owner's expenses, receipts and profit."""
    buffer, styles, doc, usable = _document("گزارش سود صاحب بار")
    expenses = sum(int(row.get("expenses_rial") or 0) for row in rows)
    receipts = sum(int(row.get("receipts_rial") or 0) for row in rows)
    profit = sum(int(row.get("profit_rial") or 0) for row in rows)
    story = _report_header("گزارش سود صاحب بار", styles, [
        f"بازه تاریخ ورود پرونده: {range_label}",
        f"تاریخ تهیه گزارش: {prepared_at}",
    ], f"تعداد صاحبان بار: {len(rows):,} | جمع هزینه‌ها: {_money(expenses)} | "
       f"جمع واریزی‌ها: {_money(receipts)} | جمع سود: {_money(profit)}")
    if rows:
        header = [_para("صاحب بار", styles["header"]), _para("تعداد پرونده", styles["header"]),
                  _para("جمع هزینه‌ها", styles["header"]), _para("جمع واریزی", styles["header"]),
                  _para("سود", styles["header"])]
        table_rows = [header]
        for row in rows:
            table_rows.append([
                _para(row.get("owner") or "—", styles["cell_bold"]),
                _para(_number(row.get("case_count")), styles["cell"]),
                _para(_number(row.get("expenses_rial")), styles["cell"]),
                _para(_number(row.get("receipts_rial")), styles["cell"]),
                _para(_number(row.get("profit_rial")), styles["cell_bold"]),
            ])
        table_rows.append([_para("جمع", styles["cell_bold"]), _para("—", styles["cell_bold"]),
                           _para(_number(expenses), styles["cell_bold"]), _para(_number(receipts), styles["cell_bold"]),
                           _para(_number(profit), styles["cell_bold"])])
        story.append(_rtl_table(table_rows, _columns(usable, 0.32, 0.14, 0.19, 0.19, 0.16),
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه پرونده‌ای وجود ندارد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()


def build_incomplete_documents_pdf(rows: list[dict], prepared_at: str) -> bytes:
    """Create one PDF with the expenses that still need their required attachment."""
    buffer, styles, doc, usable = _document("گزارش هزینه‌های فاقد سند اجباری")
    total = sum(int(row.get("amount_rial") or 0) for row in rows)
    story = _report_header("گزارش هزینه‌های فاقد سند اجباری", styles, [
        f"تاریخ تهیه گزارش: {prepared_at}",
        "مواردی که پیش از آماده‌سازی حسابداری باید تکمیل شوند.",
    ], f"تعداد موارد: {len(rows):,} | جمع مبلغ: {_money(total)}")
    if rows:
        header = [_para("ردیف", styles["header"]), _para("شماره پرونده", styles["header"]),
                  _para("عنوان هزینه", styles["header"]), _para("مبلغ (ریال)", styles["header"])]
        table_rows = [header]
        for number, row in enumerate(rows, start=1):
            table_rows.append([
                _para(str(number), styles["cell"]),
                _ltr_para(row.get("case_number") or "—", styles["cell"]),
                _para(row.get("category") or "—", styles["cell"]),
                _para(_number(row.get("amount_rial")), styles["cell"]),
            ])
        table_rows.append([_para("جمع", styles["cell_bold"]), _para("—", styles["cell_bold"]),
                           _para("—", styles["cell_bold"]), _para(_number(total), styles["cell_bold"])])
        story.append(_rtl_table(table_rows, _columns(usable, 0.08, 0.22, 0.44, 0.26), header_bg="#1E3A8A"))
    else:
        story.append(_para("مورد ناقصی وجود ندارد.", styles["body"]))
    _build_document(doc, story)
    return buffer.getvalue()
