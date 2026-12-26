"""Data health check: find inconsistent rows and auto-fix simple leftovers.

Read-only checks cover orphan expenses/receipts, invalid amounts, undefined bank
accounts, negative account balances, suspected duplicate expenses, movements on
closed cases, stale bank reconciliation links and follow-ups whose case or owner
no longer exists. The simple fix removes only the two safe leftovers: stale
reconciliation links and orphan follow-ups.
"""
from __future__ import annotations

from collections import Counter
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.models import (BankAccount, BankLine, BankReconciliation, CargoOwner, Expense, Receipt,
                        ReceivableFollowUp, TruckCase, User, utcnow)
from app.services.audit import log_action
from app.services.jalali import jalali_date, local_time, stored_local
from app.services.receivables_followup import NO_OWNER_KEY, TARGET_CASE, TARGET_OWNER

# (key, Persian label, fixable automatically)
KINDS: tuple[tuple[str, str, bool], ...] = (
    ("ORPHAN_EXPENSE", "هزینه بدون پرونده", False),
    ("ORPHAN_RECEIPT", "واریزی بدون پرونده", False),
    ("BAD_AMOUNT", "مبلغ نامعتبر", False),
    ("UNDEFINED_ACCOUNT", "حساب بانکی تعریف‌نشده", False),
    ("NEGATIVE_BALANCE", "مانده منفی حساب", False),
    ("DUPLICATE_EXPENSE", "هزینه تکراری مشکوک", False),
    ("CLOSED_CASE_MOVEMENT", "هزینه یا واریزی روی پرونده بسته", False),
    ("STALE_RECONCILIATION", "تطبیق بانکی بی‌اعتبار", True),
    ("ORPHAN_FOLLOWUP", "پیگیری بدون پرونده یا صاحب بار", True),
)
KIND_LABELS = {key: label for key, label, _fixable in KINDS}
FIXABLE_KINDS = {key for key, _label, fixable in KINDS if fixable}
ENTITY_LABELS = {
    "Expense": "هزینه",
    "Receipt": "واریزی",
    "BankLine": "ردیف بانکی",
    "BankAccount": "حساب بانکی",
    "BankReconciliation": "تطبیق بانکی",
    "ReceivableFollowUp": "پیگیری مطالبات",
}


def _issue(kind: str, entity_type: str, entity_id: str, reference: str | None, message: str) -> dict:
    return {
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "fixable": kind in FIXABLE_KINDS,
        "entity_type": entity_type,
        "entity_label": ENTITY_LABELS.get(entity_type, entity_type),
        "entity_id": entity_id,
        "reference": reference,
        "message": message,
    }


def _stale_reconciliation_links(db: Session) -> list[BankReconciliation]:
    """Links whose withdrawal line or expense is deleted, invalid or orphan."""
    valid_lines = select(BankLine.id).where(
        BankLine.is_deleted.is_(False), BankLine.debit_rial > 0, BankLine.credit_rial <= 0)
    valid_expenses = select(Expense.id).where(
        Expense.is_deleted.is_(False), Expense.amount_rial > 0,
        Expense.truck_case_id.in_(select(TruckCase.id)))
    return list(db.scalars(select(BankReconciliation).where(or_(
        BankReconciliation.bank_line_id.not_in(valid_lines),
        BankReconciliation.expense_id.not_in(valid_expenses))).order_by(BankReconciliation.id)).all())


def _orphan_followups(db: Session) -> list[ReceivableFollowUp]:
    case_ids = select(TruckCase.id)
    owner_ids = select(CargoOwner.id)
    stmt = select(ReceivableFollowUp).where(or_(
        and_(ReceivableFollowUp.target_type == TARGET_CASE,
             ReceivableFollowUp.target_key.not_in(case_ids)),
        and_(ReceivableFollowUp.target_type == TARGET_OWNER,
             ReceivableFollowUp.target_key != NO_OWNER_KEY,
             ReceivableFollowUp.target_key.not_in(owner_ids)),
        ReceivableFollowUp.target_type.not_in((TARGET_CASE, TARGET_OWNER)),
    )).order_by(ReceivableFollowUp.target_type, ReceivableFollowUp.target_key)
    return list(db.scalars(stmt).all())


def _bank_movements(bank_lines: list[BankLine]) -> dict[str, int]:
    movements: dict[str, int] = {}
    for line in bank_lines:
        account = (line.bank_account or "").strip()
        movements[account] = (movements.get(account, 0)
                              + int(line.credit_rial or 0) - int(line.debit_rial or 0))
    return movements


def check_data_health(db: Session) -> dict:
    """Return every suspicious row grouped by kind; does not change the database."""
    accounts = db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all()
    account_titles = {account.account_title.strip() for account in accounts}
    case_rows = db.execute(select(TruckCase.id, TruckCase.case_number, TruckCase.status)).all()
    case_numbers = {row.id: row.case_number for row in case_rows}
    closed_cases = {row.id: row.case_number for row in case_rows if row.status == "CLOSED"}
    expenses = db.scalars(select(Expense).where(Expense.is_deleted.is_(False))
                          .order_by(Expense.occurred_at, Expense.id)).all()
    receipts = db.scalars(select(Receipt).where(Receipt.is_deleted.is_(False))
                          .order_by(Receipt.occurred_at, Receipt.id)).all()
    bank_lines = db.scalars(select(BankLine).where(BankLine.is_deleted.is_(False))
                            .order_by(BankLine.occurred_at, BankLine.id)).all()
    movement_groups = (("Expense", expenses), ("Receipt", receipts))
    issues: list[dict] = []

    def case_ref(case_id: str | None) -> str | None:
        return (case_numbers.get(case_id) or case_id) if case_id else None

    # Orphan case links and movements on closed cases.
    for entity_type, items in movement_groups:
        label = ENTITY_LABELS[entity_type]
        orphan_kind = "ORPHAN_EXPENSE" if entity_type == "Expense" else "ORPHAN_RECEIPT"
        for item in items:
            if item.truck_case_id not in case_numbers:
                issues.append(_issue(orphan_kind, entity_type, item.id, case_ref(item.truck_case_id),
                                     f"این {label} به پرونده‌ای وصل است که در سامانه وجود ندارد"))
            if item.truck_case_id in closed_cases:
                issues.append(_issue("CLOSED_CASE_MOVEMENT", entity_type, item.id,
                                     closed_cases[item.truck_case_id],
                                     f"این {label} روی پرونده بسته‌شده ثبت شده است"))

    # Invalid amounts.
    for expense in expenses:
        if int(expense.amount_rial or 0) <= 0:
            issues.append(_issue("BAD_AMOUNT", "Expense", expense.id, case_ref(expense.truck_case_id),
                                 "مبلغ هزینه صفر یا منفی است"))
    for receipt in receipts:
        amount = int(receipt.amount_rial or 0)
        usd = float(receipt.amount_usd or 0)
        if amount < 0 or usd < 0 or (amount == 0 and usd <= 0):
            issues.append(_issue("BAD_AMOUNT", "Receipt", receipt.id, case_ref(receipt.truck_case_id),
                                 "مبلغ واریزی صفر یا نامعتبر است"))
    for line in bank_lines:
        debit, credit = int(line.debit_rial or 0), int(line.credit_rial or 0)
        message = None
        if debit < 0 or credit < 0:
            message = "مبلغ برداشت یا واریز منفی است"
        elif debit <= 0 and credit <= 0:
            message = "مبلغ برداشت و واریز هر دو خالی است"
        elif debit > 0 and credit > 0:
            message = "برداشت و واریز هم‌زمان ثبت شده است"
        if message:
            issues.append(_issue("BAD_AMOUNT", "BankLine", line.id, line.bank_account, message))

    # Undefined bank accounts (a bank line must always name an account).
    for entity_type, items in (("Expense", expenses), ("Receipt", receipts), ("BankLine", bank_lines)):
        for item in items:
            account = (item.bank_account or "").strip()
            if not account:
                if entity_type == "BankLine":
                    issues.append(_issue("UNDEFINED_ACCOUNT", entity_type, item.id,
                                         item.reference or None, "حساب بانکی این ردیف تعیین نشده است"))
                continue
            if account in account_titles:
                continue
            reference = account if entity_type == "BankLine" else case_ref(item.truck_case_id)
            issues.append(_issue("UNDEFINED_ACCOUNT", entity_type, item.id, reference,
                                 f"حساب بانکی «{account}» در فهرست حساب‌ها تعریف نشده است"))

    # Negative account balances.
    movements = _bank_movements(bank_lines)
    for account in accounts:
        balance = int(account.opening_balance_rial or 0) + movements.get(account.account_title.strip(), 0)
        if balance < 0:
            issues.append(_issue("NEGATIVE_BALANCE", "BankAccount", account.id, account.account_title,
                                 f"مانده این حساب {balance:,} ریال منفی است؛ "
                                 "احتمالاً واریزی ثبت نشده یا هزینه به حساب اشتباه خورده است"))

    # Suspected duplicate expenses: same case, amount, date, category and description.
    seen_expenses: set[tuple] = set()
    for expense in expenses:
        amount = int(expense.amount_rial or 0)
        if amount <= 0:
            continue
        key = (expense.truck_case_id, amount, stored_local(expense.occurred_at).date(),
               (expense.category_name_snapshot or "").strip(), (expense.description or "").strip())
        if key in seen_expenses:
            issues.append(_issue("DUPLICATE_EXPENSE", "Expense", expense.id, case_ref(expense.truck_case_id),
                                 "این هزینه با رکورد دیگری در همین پرونده یکسان است "
                                 "(همان مبلغ، تاریخ، دسته و شرح)"))
        else:
            seen_expenses.add(key)

    stale_links = _stale_reconciliation_links(db)
    line_ids = {link.bank_line_id for link in stale_links}
    line_accounts = dict(db.execute(select(BankLine.id, BankLine.bank_account)
                                    .where(BankLine.id.in_(line_ids))).all()) if line_ids else {}
    for link in stale_links:
        reference = line_accounts.get(link.bank_line_id) or link.bank_line_id
        issues.append(_issue("STALE_RECONCILIATION", "BankReconciliation", link.id, reference,
                             "این تطبیق به خط بانکی یا هزینه حذف‌شده یا نامعتبر وصل است"))

    for record in _orphan_followups(db):
        if record.target_type == TARGET_CASE:
            message = "پیگیری مربوط به پرونده‌ای است که در سامانه وجود ندارد"
        elif record.target_type == TARGET_OWNER:
            message = "پیگیری مربوط به صاحب باری است که در سامانه وجود ندارد"
        else:
            message = "نوع پیگیری نامعتبر است"
        issues.append(_issue("ORPHAN_FOLLOWUP", "ReceivableFollowUp",
                             f"{record.target_type}:{record.target_key}", record.target_key, message))

    kind_order = {key: index for index, (key, _label, _fixable) in enumerate(KINDS)}
    ordered = sorted(issues, key=lambda item: (kind_order[item["kind"]],
                                               str(item.get("reference") or ""),
                                               str(item.get("entity_id") or "")))
    counts_by_kind = Counter(issue["kind"] for issue in issues)
    counts = [{"key": key, "label": label, "fixable": fixable, "count": counts_by_kind.get(key, 0)}
              for key, label, fixable in KINDS]
    now = utcnow()
    return {
        "checked_at_jalali": f"{jalali_date(now)} {local_time(now)}",
        "summary": {
            "total_count": len(ordered),
            "fixable_count": sum(1 for issue in ordered if issue["fixable"]),
        },
        "counts": counts,
        "issues": ordered,
    }


def fix_simple_health_issues(db: Session, user: User) -> dict:
    """Remove stale reconciliation links and follow-ups left after deleting a case or owner."""
    stale_links = _stale_reconciliation_links(db)
    orphan_followups = _orphan_followups(db)
    for link in stale_links:
        db.delete(link)
    for record in orphan_followups:
        db.delete(record)
    fixed_count = len(stale_links) + len(orphan_followups)
    if fixed_count:
        log_action(db, user.id, "FIX_DATA_HEALTH", "DataHealth", "simple", None,
                   {"reconciliation_links": len(stale_links), "followups": len(orphan_followups)})
        db.commit()
    return {"fixed_count": fixed_count, "reconciliation_links_removed": len(stale_links),
            "followups_removed": len(orphan_followups)}
