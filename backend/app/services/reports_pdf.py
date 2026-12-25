"""Build the cases + expenses report as a standard A4 PDF with Persian text."""
from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

import arabic_reshaper
from bidi.algorithm import get_display
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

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


def fa(value) -> str:
    """Shape and reorder Persian text so ReportLab draws it right to left."""
    text = "" if value is None else str(value).replace("\r", " ").replace("\n", " ")
    text = escape(text)
    try:
        return get_display(arabic_reshaper.reshape(text))
    except Exception:
        return text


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


def _para(text, style: ParagraphStyle) -> Paragraph:
    return Paragraph(fa(text), style)


def _money(value) -> str:
    return f"{int(value or 0):,} ریال"


def _rtl_table(logical_rows: list[list], logical_widths: list[float], header_bg: str | None = None) -> Table:
    """A table whose first logical column sits on the right side of the page."""
    data = [list(reversed(row)) for row in logical_rows]
    table = Table(data, colWidths=list(reversed(logical_widths)), repeatRows=1)
    commands = [
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#9CA3AF")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 4),
        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]
    if header_bg:
        commands.append(("BACKGROUND", (0, 0), (-1, 0), colors.HexColor(header_bg)))
    table.setStyle(TableStyle(commands))
    return table


def _footer(canvas, doc) -> None:
    canvas.saveState()
    canvas.setFont("Vazirmatn", 7.5)
    canvas.setFillColor(colors.HexColor("#6B7280"))
    canvas.drawRightString(A4[0] - 18 * mm, 9 * mm, fa("سامانه جامع مدیریت عملیات گمرکی"))
    canvas.drawString(18 * mm, 9 * mm, fa(f"صفحه {doc.page}"))
    canvas.restoreState()


def build_cases_report_pdf(cases: list[dict], range_label: str, prepared_at: str) -> bytes:
    """Create one PDF with every selected case and its complete expense list."""
    _register_fonts()
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm, bottomMargin=18 * mm,
        title="گزارش پرونده‌ها و هزینه‌ها", author="GOMROK SOFT", creator="GOMROK SOFT",
    )
    usable = A4[0] - 36 * mm
    total_expenses = sum(int(c.get("total_expenses_rial") or 0) for c in cases)
    total_expense_count = sum(int(c.get("expense_count") or 0) for c in cases)
    story = [
        _para("گزارش پرونده‌ها و هزینه‌ها", styles["title"]),
        _para("سامانه جامع مدیریت عملیات گمرکی", styles["subtitle"]),
        Spacer(1, 4),
        _para(f"بازه زمانی: {range_label}", styles["body"]),
        _para(f"تاریخ تهیه گزارش: {prepared_at}", styles["body"]),
        _para(f"تعداد پرونده‌ها: {len(cases):,} | تعداد هزینه‌ها: {total_expense_count:,} | "
              f"جمع هزینه‌ها: {_money(total_expenses)}", styles["totals"]),
        Spacer(1, 8),
    ]

    info_widths = [usable * 0.15, usable * 0.35, usable * 0.15, usable * 0.35]
    expense_widths = [usable * w for w in (0.06, 0.24, 0.09, 0.17, 0.26, 0.18)]
    for index, case in enumerate(cases):
        if index:
            story.append(PageBreak())
        story.append(_para(f"پرونده {case.get('case_number') or ''}", styles["h2"]))
        info_rows = [
            [_para("شماره پرونده", styles["cell_bold"]), _para(case.get("case_number") or "—", styles["cell"]),
             _para("پلاک کشنده", styles["cell_bold"]), _para(case.get("tractor_plate") or "—", styles["cell"])],
            [_para("تاریخ ورود", styles["cell_bold"]),
             _para(f"{case.get('date_jalali') or '—'} {case.get('time') or ''}".strip(), styles["cell"]),
             _para("وضعیت", styles["cell_bold"]),
             _para(STATUS_LABELS.get(case.get("status"), case.get("status") or "—"), styles["cell"])],
            [_para("راننده", styles["cell_bold"]), _para(case.get("driver_name") or "—", styles["cell"]),
             _para("صاحب بار", styles["cell_bold"]), _para(case.get("owner_name") or "—", styles["cell"])],
            [_para("شماره اظهارنامه", styles["cell_bold"]), _para(case.get("declaration_number") or "—", styles["cell"]),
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

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()


def build_bank_report_pdf(report: dict, range_label: str, account_label: str, prepared_at: str) -> bytes:
    """Create one PDF with account balances and the filtered bank statement lines."""
    _register_fonts()
    styles = _styles()
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm, bottomMargin=18 * mm,
        title="گزارش حساب‌های بانکی", author="GOMROK SOFT", creator="GOMROK SOFT",
    )
    usable = A4[0] - 36 * mm
    accounts = report.get("accounts") or []
    lines = report.get("lines") or []
    totals = report.get("totals") or {}
    story = [
        _para("گزارش حساب‌های بانکی", styles["title"]),
        _para("سامانه جامع مدیریت عملیات گمرکی", styles["subtitle"]),
        Spacer(1, 4),
        _para(f"بازه زمانی: {range_label}", styles["body"]),
        _para(f"حساب: {account_label}", styles["body"]),
        _para(f"تاریخ تهیه گزارش: {prepared_at}", styles["body"]),
        _para(f"تعداد حساب‌ها: {len(accounts):,} | تعداد تراکنش‌ها: {len(lines):,} | "
              f"جمع واریز بازه: {_money(totals.get('period_credit_rial'))} | "
              f"جمع برداشت بازه: {_money(totals.get('period_debit_rial'))} | "
              f"جمع مانده فعلی: {_money(totals.get('balance_rial'))}", styles["totals"]),
        Spacer(1, 8),
        _para("خلاصه حساب‌ها", styles["h2"]),
    ]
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
                _para(account.get("account_number") or "—", styles["cell"]),
                _para(f"{int(account.get('opening_balance_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('period_credit_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('period_debit_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('closing_balance_rial') or 0):,}", styles["cell"]),
                _para(f"{int(account.get('balance_rial') or 0):,}", styles["cell_bold"]),
            ])
        story.append(_rtl_table(account_rows, [usable * w for w in (0.18, 0.12, 0.11, 0.11, 0.11, 0.11, 0.13, 0.13)],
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
                _para(line.get("reference") or "—", styles["cell"]),
                _para(f"{int(line.get('debit_rial') or 0):,}" if line.get("debit_rial") else "—", styles["cell"]),
                _para(f"{int(line.get('credit_rial') or 0):,}" if line.get("credit_rial") else "—", styles["cell"]),
                _para(f"{int(line.get('balance_after_rial') or 0):,}", styles["cell"]),
            ])
        story.append(_rtl_table(line_rows, [usable * w for w in (0.05, 0.09, 0.06, 0.14, 0.24, 0.09, 0.10, 0.10, 0.13)],
                                header_bg="#1E3A8A"))
    else:
        story.append(_para("در این بازه تراکنشی ثبت نشده است.", styles["body"]))
    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)
    return buffer.getvalue()
