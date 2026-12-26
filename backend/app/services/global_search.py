"""Global read-only search across cases, expenses, receipts and bank data.

The search scans the visible data in Python so digit/letter normalization and
date/amount filters behave the same on SQLite and PostgreSQL. Saved filters are
stored per user.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import (BankAccount, BankLine, Expense, Receipt, SavedSearchFilter,
                        TruckCase, User, utcnow)
from app.services.jalali import (gregorian_to_jalali, jalali_to_gregorian, stored_jalali_date,
                                 stored_local, stored_local_time)

MAX_RESULTS = 400

SEARCH_SCOPES: tuple[tuple[str, str], ...] = (
    ("all", "همه بخش‌ها"),
    ("cases", "پرونده‌ها"),
    ("expenses", "هزینه‌ها"),
    ("receipts", "واریزی‌ها"),
    ("bank-lines", "صورتحساب بانکی"),
    ("bank-accounts", "حساب‌های بانکی"),
)
SCOPE_KEYS = tuple(key for key, _label in SEARCH_SCOPES)

KIND_LABELS = {
    "CASE": "پرونده",
    "EXPENSE": "هزینه",
    "RECEIPT": "واریزی",
    "BANK_LINE": "تراکنش بانکی",
    "BANK_ACCOUNT": "حساب بانکی",
}
CASE_STATUS_LABELS = {
    "OPEN": "باز",
    "IN_PROGRESS": "در حال ترخیص",
    "READY_FOR_ACCOUNTING": "آماده حسابداری",
    "EXPORTED": "ارسال‌شده",
    "CLOSED": "بسته‌شده",
}
RECEIPT_TYPE_LABELS = {
    "CASH": "نقدی",
    "CARD": "کارت",
    "CHEQUE": "چک",
    "TRANSFER": "انتقال بانکی",
}

_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


class SearchValidationError(ValueError):
    """A user-facing search filter validation error."""


def _clean_digits(value: str | None) -> str:
    return (value or "").translate(_DIGITS)


def normalize_search_text(value: str | None) -> str:
    text = _clean_digits(value).replace("ي", "ی").replace("ك", "ک").replace("ة", "ه").casefold()
    return " ".join(text.split())


_ZERO_WIDTH = "\u200b\u200c\u200d\u200e\u200f\ufeff"


def _compact(value: str | None) -> str:
    text = normalize_search_text(value)
    return "".join(ch for ch in text if not ch.isspace() and ch not in "-–—_/\\" and ch not in _ZERO_WIDTH)


def normalize_jalali_filter_date(value: str | None, label: str) -> str | None:
    """Return a normalized 1405/08/01 Jalali date or None for an empty value."""
    if value is None:
        return None
    text = _clean_digits(str(value)).strip().replace("-", "/")
    if not text:
        return None
    parts = text.split("/")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise SearchValidationError(f"{label} باید به شکل ۱۴۰۵/۰۸/۰۱ باشد")
    jy, jm, jd = (int(part) for part in parts)
    if not (1300 <= jy <= 1500 and 1 <= jm <= 12 and 1 <= jd <= 31):
        raise SearchValidationError(f"{label} معتبر نیست")
    try:
        gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
        if gregorian_to_jalali(gy, gm, gd) != (jy, jm, jd):
            raise SearchValidationError(f"{label} معتبر نیست")
    except (ValueError, OverflowError) as exc:
        raise SearchValidationError(f"{label} معتبر نیست") from exc
    return f"{jy:04d}/{jm:02d}/{jd:02d}"


def _jalali_to_date(value: str | None, label: str) -> date | None:
    normalized = normalize_jalali_filter_date(value, label)
    if not normalized:
        return None
    jy, jm, jd = (int(part) for part in normalized.split("/"))
    return date(*jalali_to_gregorian(jy, jm, jd))


def _snippet(label: str, value: str | None) -> str:
    text = f"{label}: {value or ''}".strip()
    return text if len(text) <= 140 else text[:137] + "…"


def _match_needle(value: str | None, needle: str) -> bool:
    return not needle or needle in _compact(value)


def _matching_field(fields: list[tuple[str, str | None]], needle: str) -> str | None:
    if not needle:
        return None
    for label, value in fields:
        if value and needle in _compact(value):
            return _snippet(label, value)
    return None


class _FilterState:
    def __init__(self, filters: dict):
        self.q = normalize_search_text(filters.get("q"))
        self.q_needle = _compact(self.q)
        self.scope = (filters.get("scope") or "all").strip().lower()
        if self.scope not in SCOPE_KEYS:
            raise SearchValidationError("بخش جست‌وجو معتبر نیست")
        self.case_number = _compact(filters.get("case_number"))
        self.plate = _compact(filters.get("plate"))
        self.owner = _compact(filters.get("owner"))
        self.account = _compact(filters.get("account"))
        self.date_from = _jalali_to_date(filters.get("date_from"), "از تاریخ")
        self.date_to = _jalali_to_date(filters.get("date_to"), "تا تاریخ")
        self.amount_min = filters.get("amount_min")
        self.amount_max = filters.get("amount_max")
        if self.amount_min is not None and self.amount_min < 0:
            raise SearchValidationError("کمینه مبلغ نباید منفی باشد")
        if self.amount_max is not None and self.amount_max < 0:
            raise SearchValidationError("بیشینه مبلغ نباید منفی باشد")
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise SearchValidationError("از تاریخ نباید بعد از تا تاریخ باشد")
        if self.amount_min is not None and self.amount_max is not None and self.amount_min > self.amount_max:
            raise SearchValidationError("کمینه مبلغ نباید بیشتر از بیشینه باشد")
        self.has_date_filter = bool(self.date_from or self.date_to)
        self.has_amount_filter = self.amount_min is not None or self.amount_max is not None
        self.has_case_filter = bool(self.case_number or self.plate or self.owner)

    def wants(self, kind: str) -> bool:
        return self.scope == "all" or {
            "CASE": "cases", "EXPENSE": "expenses", "RECEIPT": "receipts",
            "BANK_LINE": "bank-lines", "BANK_ACCOUNT": "bank-accounts",
        }[kind] == self.scope

    def date_matches(self, value: datetime | None) -> bool:
        if not self.has_date_filter:
            return True
        day = stored_local(value).date() if value is not None else None
        if day is None:
            return False
        if self.date_from and day < self.date_from:
            return False
        if self.date_to and day > self.date_to:
            return False
        return True

    def amount_matches(self, *values: int) -> bool:
        if not self.has_amount_filter:
            return True
        if not values:
            return False
        for value in values:
            if self.amount_min is not None and value < self.amount_min:
                continue
            if self.amount_max is not None and value > self.amount_max:
                continue
            return True
        return False

    def case_matches(self, case_number: str | None, plate: str | None, owner: str | None) -> bool:
        if not self.has_case_filter:
            return True
        return (_match_needle(case_number, self.case_number) and
                _match_needle(plate, self.plate) and
                _match_needle(owner, self.owner))


def _visible_cases(db: Session, user: User) -> list[TruckCase]:
    stmt = select(TruckCase).options(joinedload(TruckCase.driver), joinedload(TruckCase.cargo_owner))
    if user.role == "RECORDER":
        stmt = stmt.where(TruckCase.created_by == user.id)
    elif user.role == "ACCOUNTING":
        stmt = stmt.where(or_(TruckCase.status.in_(["READY_FOR_ACCOUNTING", "EXPORTED", "CLOSED"]),
                              TruckCase.created_by == user.id))
    return db.scalars(stmt.order_by(TruckCase.entry_at.desc())).unique().all()


def _case_result(case: TruckCase, state: _FilterState) -> dict | None:
    owner_name = case.cargo_owner.name if case.cargo_owner else None
    driver_name = case.driver.full_name if case.driver else None
    if not state.case_matches(case.case_number, case.tractor_plate, owner_name):
        return None
    if state.account:
        return None
    if state.has_amount_filter:
        return None
    if not state.date_matches(case.entry_at):
        return None
    date_jalali, time_text = stored_jalali_date(case.entry_at), stored_local_time(case.entry_at)
    fields = [
        ("شماره پرونده", case.case_number),
        ("پلاک", case.tractor_plate),
        ("راننده", driver_name),
        ("صاحب بار", owner_name),
        ("شماره اظهارنامه", case.declaration_number),
        ("نوع کالا", case.cargo_type),
        ("شرح کالا", case.cargo_description),
        ("یادداشت", case.notes),
        ("وضعیت", CASE_STATUS_LABELS.get(case.status, case.status)),
        ("تاریخ ورود", date_jalali),
    ]
    snippet = _matching_field(fields, state.q_needle)
    if state.q_needle and snippet is None:
        return None
    subtitle = " · ".join(text for text in (case.tractor_plate, owner_name, driver_name) if text)
    if not snippet:
        snippet = _snippet("نوع کالا", case.cargo_type) if case.cargo_type else ""
    return {
        "kind": "CASE", "kind_label": KIND_LABELS["CASE"], "id": case.id,
        "reference": case.declaration_number, "title": f"پرونده {case.case_number}",
        "subtitle": subtitle or "—",
        "snippet": snippet,
        "date_jalali": date_jalali, "time": time_text,
        "amount_rial": None, "case_id": case.id, "case_number": case.case_number,
        "plate": case.tractor_plate, "owner_name": owner_name, "account": None,
        "status": case.status, "status_label": CASE_STATUS_LABELS.get(case.status, case.status),
    }


def _linked_case_result(case: TruckCase | None, **extra) -> dict:
    owner_name = case.cargo_owner.name if case and case.cargo_owner else None
    return {
        "case_id": case.id if case else None,
        "case_number": case.case_number if case else None,
        "plate": case.tractor_plate if case else None,
        "owner_name": owner_name,
        **extra,
    }


def _expense_result(expense: Expense, case: TruckCase, state: _FilterState) -> dict | None:
    owner_name = case.cargo_owner.name if case.cargo_owner else None
    if not state.case_matches(case.case_number, case.tractor_plate, owner_name):
        return None
    if not _match_needle(expense.bank_account, state.account):
        return None
    if not state.date_matches(expense.occurred_at):
        return None
    if not state.amount_matches(expense.amount_rial):
        return None
    date_jalali, time_text = stored_jalali_date(expense.occurred_at), stored_local_time(expense.occurred_at)
    fields = [
        ("دسته هزینه", expense.category_name_snapshot),
        ("توضیح", expense.description),
        ("مبلغ", str(expense.amount_rial)),
        ("تاریخ", date_jalali),
        ("حساب بانکی", expense.bank_account),
        ("شماره پرونده", case.case_number),
        ("پلاک", case.tractor_plate),
        ("صاحب بار", owner_name),
        ("راننده", case.driver.full_name if case.driver else None),
    ]
    snippet = _matching_field(fields, state.q_needle)
    if state.q_needle and snippet is None:
        return None
    subtitle = " · ".join(text for text in (case.case_number, case.tractor_plate, owner_name, expense.bank_account) if text)
    return _linked_case_result(
        case, kind="EXPENSE", kind_label=KIND_LABELS["EXPENSE"], id=expense.id,
        reference=case.case_number, title=expense.category_name_snapshot or "هزینه",
        subtitle=subtitle or "—",
        snippet=snippet or (_snippet("توضیح", expense.description) if expense.description else ""),
        date_jalali=date_jalali, time=time_text,
        amount_rial=expense.amount_rial, account=expense.bank_account,
        status=expense.expense_type_snapshot,
        status_label="ثابت" if expense.expense_type_snapshot == "FIXED" else "متغیر",
    )


def _receipt_result(receipt: Receipt, case: TruckCase, state: _FilterState) -> dict | None:
    owner_name = case.cargo_owner.name if case.cargo_owner else None
    if not state.case_matches(case.case_number, case.tractor_plate, owner_name):
        return None
    if not _match_needle(receipt.bank_account, state.account):
        return None
    if not state.date_matches(receipt.occurred_at):
        return None
    if not state.amount_matches(receipt.amount_rial):
        return None
    date_jalali, time_text = stored_jalali_date(receipt.occurred_at), stored_local_time(receipt.occurred_at)
    type_label = RECEIPT_TYPE_LABELS.get(receipt.receipt_type, receipt.receipt_type)
    fields = [
        ("نوع واریزی", type_label),
        ("توضیح", receipt.description),
        ("مبلغ", str(receipt.amount_rial)),
        ("تاریخ", date_jalali),
        ("حساب بانکی", receipt.bank_account),
        ("شماره پرونده", case.case_number),
        ("پلاک", case.tractor_plate),
        ("صاحب بار", owner_name),
    ]
    snippet = _matching_field(fields, state.q_needle)
    if state.q_needle and snippet is None:
        return None
    subtitle = " · ".join(text for text in (case.case_number, case.tractor_plate, owner_name, receipt.bank_account) if text)
    return _linked_case_result(
        case, kind="RECEIPT", kind_label=KIND_LABELS["RECEIPT"], id=receipt.id,
        reference=case.case_number, title=f"واریزی {type_label}",
        subtitle=subtitle or "—",
        snippet=snippet or (_snippet("توضیح", receipt.description) if receipt.description else ""),
        date_jalali=date_jalali, time=time_text,
        amount_rial=receipt.amount_rial, account=receipt.bank_account,
        status=receipt.receipt_type, status_label=type_label,
    )


def _bank_line_result(line: BankLine, case: TruckCase | None, state: _FilterState) -> dict | None:
    if state.has_case_filter:
        if case is None:
            return None
        owner_name = case.cargo_owner.name if case.cargo_owner else None
        if not state.case_matches(case.case_number, case.tractor_plate, owner_name):
            return None
    if not _match_needle(line.bank_account, state.account):
        return None
    if not state.date_matches(line.occurred_at):
        return None
    amounts = [amount for amount in (line.debit_rial or 0, line.credit_rial or 0) if amount > 0] or [0]
    if not state.amount_matches(*amounts):
        return None
    date_jalali, time_text = stored_jalali_date(line.occurred_at), stored_local_time(line.occurred_at)
    fields = [
        ("حساب بانکی", line.bank_account),
        ("عنوان", line.title),
        ("شرح", line.description),
        ("دلیل", line.reason),
        ("مرجع", line.reference),
        ("برداشت", str(line.debit_rial) if line.debit_rial else None),
        ("واریز", str(line.credit_rial) if line.credit_rial else None),
        ("تاریخ", date_jalali),
        ("شماره پرونده", case.case_number if case else None),
        ("پلاک", case.tractor_plate if case else None),
        ("صاحب بار", case.cargo_owner.name if case and case.cargo_owner else None),
    ]
    snippet = _matching_field(fields, state.q_needle)
    if state.q_needle and snippet is None:
        return None
    title = line.title or line.description or "تراکنش بانکی"
    parts = [line.bank_account]
    if case is not None:
        parts.extend([case.case_number, case.tractor_plate])
    if line.debit_rial:
        parts.append("برداشت")
    elif line.credit_rial:
        parts.append("واریز")
    default_snippet = _snippet("شرح", line.description or line.reason) if (line.description or line.reason) else ""
    return _linked_case_result(
        case, kind="BANK_LINE", kind_label=KIND_LABELS["BANK_LINE"], id=line.id,
        reference=line.reference or (case.case_number if case else None),
        title=title, subtitle=" · ".join(part for part in parts if part) or "—",
        snippet=snippet or default_snippet,
        date_jalali=date_jalali, time=time_text,
        amount_rial=line.debit_rial or line.credit_rial, account=line.bank_account,
        status="DEBIT" if line.debit_rial else "CREDIT",
        status_label="برداشت" if line.debit_rial else "واریز",
        debit_rial=line.debit_rial, credit_rial=line.credit_rial,
    )


def _bank_account_result(account: BankAccount, state: _FilterState) -> dict | None:
    if state.has_case_filter or state.has_date_filter or state.has_amount_filter:
        return None
    combined_account = " ".join(text for text in (account.account_title, account.bank_name,
                                                  account.account_number, account.sheba) if text)
    if not _match_needle(combined_account, state.account):
        return None
    fields = [
        ("حساب بانکی", account.account_title),
        ("بانک", account.bank_name),
        ("شماره حساب", account.account_number),
        ("شبا", account.sheba),
        ("شماره کارت", account.card_number),
        ("صاحب حساب", account.holder_name),
        ("شعبه", account.branch),
        ("نوع حساب", account.account_type),
        ("یادداشت", account.note),
    ]
    snippet = _matching_field(fields, state.q_needle)
    if state.q_needle and snippet is None:
        return None
    subtitle = " · ".join(text for text in (account.bank_name, account.account_number, account.holder_name) if text)
    return {
        "kind": "BANK_ACCOUNT", "kind_label": KIND_LABELS["BANK_ACCOUNT"], "id": account.id,
        "reference": account.account_number or account.sheba, "title": account.account_title,
        "subtitle": subtitle or "—",
        "snippet": snippet or (_snippet("شبا", account.sheba) if account.sheba else ""),
        "date_jalali": None, "time": None, "amount_rial": None,
        "case_id": None, "case_number": None, "plate": None, "owner_name": None,
        "account": account.account_title, "status": "ACTIVE" if account.is_active else "INACTIVE",
        "status_label": "فعال" if account.is_active else "غیرفعال",
    }


def _search_filters_dict(filters: dict) -> dict:
    """Normalized filter values returned in the response and saved with a filter."""
    return {
        "q": str(filters.get("q") or "").strip(),
        "scope": (str(filters.get("scope") or "all").strip().lower()),
        "case_number": str(filters.get("case_number") or "").strip(),
        "plate": str(filters.get("plate") or "").strip(),
        "owner": str(filters.get("owner") or "").strip(),
        "account": str(filters.get("account") or "").strip(),
        "date_from": normalize_jalali_filter_date(filters.get("date_from"), "از تاریخ"),
        "date_to": normalize_jalali_filter_date(filters.get("date_to"), "تا تاریخ"),
        "amount_min": filters.get("amount_min"),
        "amount_max": filters.get("amount_max"),
    }


def run_global_search(db: Session, user: User, filters: dict, limit: int = MAX_RESULTS) -> dict:
    state = _FilterState(filters)
    normalized_filters = _search_filters_dict(filters)
    visible_cases = _visible_cases(db, user)
    case_map = {case.id: case for case in visible_cases}
    results: list[dict] = []
    counts = {kind: 0 for kind in KIND_LABELS}
    total_count = 0

    def collect(kind: str, row: dict | None) -> None:
        nonlocal total_count
        if row is None:
            return
        counts[kind] += 1
        total_count += 1
        if len(results) < limit:
            results.append(row)

    if state.wants("CASE"):
        for case in visible_cases:
            collect("CASE", _case_result(case, state))

    if state.wants("EXPENSE"):
        rows = db.scalars(select(Expense).where(Expense.is_deleted.is_(False)).order_by(Expense.occurred_at.desc())).all()
        for expense in rows:
            case = case_map.get(expense.truck_case_id)
            if case is None:
                continue
            collect("EXPENSE", _expense_result(expense, case, state))

    if state.wants("RECEIPT"):
        rows = db.scalars(select(Receipt).where(Receipt.is_deleted.is_(False)).order_by(Receipt.occurred_at.desc())).all()
        for receipt in rows:
            case = case_map.get(receipt.truck_case_id)
            if case is None:
                continue
            collect("RECEIPT", _receipt_result(receipt, case, state))

    if state.wants("BANK_LINE"):
        rows = db.scalars(select(BankLine).where(BankLine.is_deleted.is_(False)).order_by(BankLine.occurred_at.desc())).all()
        for line in rows:
            case = case_map.get(line.truck_case_id) if line.truck_case_id else None
            collect("BANK_LINE", _bank_line_result(line, case, state))

    if state.wants("BANK_ACCOUNT"):
        rows = db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all()
        for account in rows:
            collect("BANK_ACCOUNT", _bank_account_result(account, state))

    account_titles: set[str] = set()
    for row in db.scalars(select(BankAccount.account_title)).all():
        if row:
            account_titles.add(row)
    for model in (Expense, Receipt):
        for value in db.scalars(select(model.bank_account).where(model.bank_account.is_not(None))).all():
            if value:
                account_titles.add(value)
    for value in db.scalars(select(BankLine.bank_account).where(BankLine.bank_account.is_not(None))).all():
        if value:
            account_titles.add(value)
    owner_names = sorted({case.cargo_owner.name for case in visible_cases if case.cargo_owner and case.cargo_owner.name})
    return {
        "filters": normalized_filters,
        "scopes": [{"key": key, "label": label} for key, label in SEARCH_SCOPES],
        "kind_labels": KIND_LABELS,
        "limit": limit,
        "total_count": total_count,
        "truncated": total_count > len(results),
        "counts": counts,
        "results": results,
        "available_accounts": sorted(account_titles),
        "available_owners": owner_names,
    }


def saved_filter_dict(row: SavedSearchFilter) -> dict:
    try:
        filters = json.loads(row.filters_json)
    except (TypeError, ValueError):
        filters = {}
    return {"id": row.id, "name": row.name, "filters": filters, "updated_at": row.updated_at}


def save_saved_filter(db: Session, user: User, name: str, filters: dict) -> SavedSearchFilter:
    row = db.scalar(select(SavedSearchFilter).where(SavedSearchFilter.user_id == user.id,
                                                    SavedSearchFilter.name == name))
    now = utcnow()
    payload = json.dumps(filters, ensure_ascii=False, sort_keys=True)
    if row:
        row.filters_json = payload
        row.updated_at = now
    else:
        row = SavedSearchFilter(id=str(uuid4()), user_id=user.id, name=name, filters_json=payload,
                                created_at=now, updated_at=now)
        db.add(row)
    db.commit()
    db.refresh(row)
    return row


def delete_saved_filter(db: Session, user: User, filter_id: str) -> bool:
    row = db.get(SavedSearchFilter, filter_id)
    if row is None or row.user_id != user.id:
        return False
    db.delete(row)
    db.commit()
    return True
