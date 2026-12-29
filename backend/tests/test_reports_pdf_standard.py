"""Standard Persian report PDFs: correct RTL shaping, LTR identifiers and the simple report PDF exports."""
from uuid import uuid4

import arabic_reshaper
from bidi.algorithm import get_display
from conftest import make_case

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
