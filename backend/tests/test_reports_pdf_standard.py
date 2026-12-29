"""Standard Persian report PDFs: correct RTL shaping, LTR identifiers and the simple report PDF exports."""
import io
from uuid import uuid4

import arabic_reshaper
import pytest
from bidi.algorithm import get_display
from conftest import make_case
from reportlab.platypus import PageBreak, SimpleDocTemplate

from app.services import reports_pdf

_STOCK_SHAPER = arabic_reshaper.ArabicReshaper()


def test_persian_text_is_shaped_and_reordered():
    for text in ("سلام دنیا", "علی رضایی", "گزارش هزینه‌ها", "می‌شود", "مبلغ 1,250,000 ریال"):
        assert reports_pdf._shape_text(text, False) == get_display(_STOCK_SHAPER.reshape(text))


def test_identifiers_keep_written_order():
    plate = "12ب345-67"
    assert reports_pdf._shape_text(plate, True) == _STOCK_SHAPER.reshape(plate)
    # A plate inside right-to-left text also stays in its written order.
    assert reports_pdf._shape_text(plate, False) == reports_pdf._shape_text(plate, True)
    # A hyphenated declaration number inside right-to-left text keeps its groups in order too.
    shaped = reports_pdf._shape_text("پرداخت پرونده 1405-784512", False)
    assert shaped.index("1405") < shaped.index("784512")
    # Plain right-to-left text is still reordered for reading.
    assert reports_pdf._shape_text("سلام دنیا", False) != _STOCK_SHAPER.reshape("سلام دنیا")


def test_plate_and_hyphenated_codes_are_isolated_in_rtl_text():
    shaped = reports_pdf._shape_text("پرداخت پرونده 1405-784512 برای پلاک 12ب345-67", False)
    assert "1405-784512" in shaped
    assert _STOCK_SHAPER.reshape("12ب345-67") in shaped
    # No internal placeholder may leak into the drawn text.
    assert "QZ" not in shaped

    # Latin codes with hyphens are not split by the numeric-code guard, and their digits do not move
    # to the other side of their letters.
    mixed = reports_pdf._shape_text("بسته TR-1405-000003 و مرجع TRX-1405-001 و کد EX-14051008-153228-802F5D", False)
    for code in ("TR-1405-000003", "TRX-1405-001", "EX-14051008-153228-802F5D"):
        assert mixed.count(code) == 1
    assert "1405-000003-TR" not in mixed


def test_long_codes_wrap_only_at_hyphen():
    reports_pdf._register_fonts()
    font, size = "Vazirmatn", 8
    code = "EX-14051008-153228-802F5D"
    prefix = "EX-14051008-153228-"
    max_width = reports_pdf._text_width(prefix, font, size, False)

    lines = reports_pdf._wrap_lines(code, font, size, max_width, False)
    assert lines == (prefix, "802F5D")
    assert all(reports_pdf._text_width(line, font, size, False) <= max_width for line in lines)

    # The same code after Persian words starts on a new line and still breaks at a hyphen.
    lines = reports_pdf._wrap_lines(f"پرداخت بسته {code}", font, size, max_width, False)
    assert lines == ("پرداخت بسته", prefix, "802F5D")

    # A long word without a hyphen still breaks within the width and gains no extra characters.
    long_word = "ABCDEFGHIJKLMNOPQRSTUVWXYZABCDEFGHIJ"
    pieces = reports_pdf._wrap_lines(long_word, font, size, max_width, False)
    assert len(pieces) > 1 and "".join(pieces) == long_word
    assert all(reports_pdf._text_width(piece, font, size, False) <= max_width for piece in pieces)


def test_columns_scale_to_usable_width():
    # Ratios that do not add up to one are scaled, so a table can never cross the page margins.
    widths = reports_pdf._columns(500, 2, 1)
    assert sum(widths) == pytest.approx(500)
    assert widths == [pytest.approx(500 * 2 / 3), pytest.approx(500 / 3)]


def test_numbered_canvas_footer_counts_all_pages():
    reports_pdf._register_fonts()
    calls: list[tuple[int, int]] = []

    class RecordingCanvas(reports_pdf._NumberedCanvas):
        def _draw_footer(self, page_no: int, total: int) -> None:
            calls.append((page_no, total))
            super()._draw_footer(page_no, total)

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer)
    body = reports_pdf._styles()["body"]
    story = [reports_pdf._para("صفحه اول", body), PageBreak(), reports_pdf._para("صفحه دوم", body)]
    doc.build(story, canvasmaker=RecordingCanvas)
    assert calls == [(1, 2), (2, 2)]
    assert buffer.getvalue().startswith(b"%PDF-")


def _assert_pdf(response):
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/pdf")
    assert response.content.startswith(b"%PDF-") and response.content.rstrip().endswith(b"%%EOF")
    assert len(response.content) > 5000
    assert ".pdf" in response.headers["content-disposition"]


def test_expense_owner_profit_and_incomplete_report_pdfs(client, admin_headers):
    case = make_case(client, admin_headers, tractor_plate="11-111ب11")
    category = client.post("/api/categories", headers=admin_headers, json={
        "name": "عوارض سنددار", "expense_type": "FIXED", "default_amount_rial": 125000,
        "amount_editable": False, "requires_attachment": True, "is_active": True, "sort_order": 1})
    assert category.status_code == 201, category.text
    expense = client.post("/api/expenses", headers=admin_headers, json={
        "client_uuid": str(uuid4()), "truck_case_id": case["id"], "category_id": category.json()["id"],
        "amount_rial": 125000, "occurred_at": "2026-11-10T11:00:00+03:30"})
    assert expense.status_code == 201, expense.text

    params = {"from_date": "2026-11-01T00:00:00+03:30", "to_date": "2026-11-30T23:59:59+03:30"}
    for path in ("/api/reports/expense-summary/export.pdf", "/api/reports/owner-profit/export.pdf",
                 "/api/reports/incomplete-documents/export.pdf"):
        _assert_pdf(client.get(path, headers=admin_headers, params=params))
    assert client.get("/api/reports/expense-summary/export.pdf").status_code == 401
