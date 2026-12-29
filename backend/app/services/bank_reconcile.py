"""Bank reconciliation: report, automatic matching and saved manual links."""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session, joinedload

from app.models import BankAccount, BankLine, BankReconciliation, Expense, TruckCase, User, utcnow
from app.services.audit import log_action
from app.services.report_limits import enforce_report_limit, validate_report_range
from app.services.jalali import jalali_date, sql_bound, stored_jalali_date, stored_local_time, stored_naive

AUTO_MATCH_MAX_DAYS = 7
MATCH_TYPE_LABELS = {"AUTO": "خودکار", "MANUAL": "دستی"}


def _days_apart(left: datetime, right: datetime) -> int:
    return abs((stored_naive(left).date() - stored_naive(right).date()).days)


def payment_case_number(title: str | None, description: str | None) -> str | None:
    """Read the case number from bank lines created by a trailer payment acknowledgement."""
    prefix, marker = "پرداخت هزینه تریلی ", " - بسته "
    description = description or ""
    if title != "پرداخت هزینه تریلی" or not description.startswith(prefix) or marker not in description:
        return None
    return description[len(prefix):description.index(marker)]


def _source_case_ids(db: Session, lines: list[BankLine]) -> dict[str, str]:
    """Case linked to each bank line, directly or through an older payment description."""
    numbers = {number for line in lines if not line.truck_case_id
               and (number := payment_case_number(line.title, line.description))}
    by_number = ({case.case_number: case.id for case in db.scalars(
        select(TruckCase).where(TruckCase.case_number.in_(numbers))).all()} if numbers else {})
    result: dict[str, str] = {}
    for line in lines:
        if line.truck_case_id:
            result[line.id] = line.truck_case_id
        else:
            number = payment_case_number(line.title, line.description)
            if number in by_number:
                result[line.id] = by_number[number]
    return result


def _expense_item(expense: Expense, case: TruckCase | None) -> dict:
    return {
        "id": expense.id,
        "case_id": expense.truck_case_id,
        "case_number": case.case_number if case else None,
        "tractor_plate": case.tractor_plate if case else None,
        "owner_name": case.cargo_owner.name if case and case.cargo_owner else None,
        "category_name": expense.category_name_snapshot,
        "expense_type": expense.expense_type_snapshot,
        "amount_rial": int(expense.amount_rial or 0),
        "date_jalali": stored_jalali_date(expense.occurred_at),
        "time": stored_local_time(expense.occurred_at),
        "description": expense.description,
        "bank_account": expense.bank_account,
    }


def _active_links(db: Session) -> list[BankReconciliation]:
    return list(db.scalars(
        select(BankReconciliation)
        .join(BankLine, BankReconciliation.bank_line_id == BankLine.id)
        .join(Expense, BankReconciliation.expense_id == Expense.id)
        .where(BankLine.is_deleted.is_(False), Expense.is_deleted.is_(False))
    ).all())


def _expenses_by_amount(expenses: list[Expense]) -> dict[int, list[Expense]]:
    index: dict[int, list[Expense]] = {}
    for expense in expenses:
        index.setdefault(int(expense.amount_rial or 0), []).append(expense)
    return index


def _expenses_by_case(expenses: list[Expense]) -> dict[str, list[Expense]]:
    index: dict[str, list[Expense]] = {}
    for expense in expenses:
        index.setdefault(expense.truck_case_id, []).append(expense)
    return index


def _match_rank(line: BankLine, expense: Expense, source_case_id: str | None = None) -> tuple[int, int, float] | None:
    """(account rank, day gap, second gap) for a compatible expense, or None when it cannot match."""
    if source_case_id and expense.truck_case_id != source_case_id:
        return None
    if expense.bank_account and line.bank_account and expense.bank_account != line.bank_account:
        return None
    days = _days_apart(line.occurred_at, expense.occurred_at)
    if days > AUTO_MATCH_MAX_DAYS:
        return None
    account_rank = 0 if expense.bank_account and expense.bank_account == line.bank_account else 1
    seconds = abs((stored_naive(line.occurred_at) - stored_naive(expense.occurred_at)).total_seconds())
    return account_rank, days, seconds


def _best_expense(line: BankLine, expenses_by_amount: dict[int, list[Expense]],
                  source_case_id: str | None = None) -> Expense | None:
    amount = int(line.debit_rial or 0)
    if amount <= 0:
        return None
    ranked = []
    for expense in expenses_by_amount.get(amount, []):
        rank = _match_rank(line, expense, source_case_id)
        if rank is not None:
            ranked.append((*rank, stored_naive(expense.occurred_at), expense.id, expense))
    if not ranked:
        return None
    ranked.sort(key=lambda item: item[:-1])
    return ranked[0][-1]


def _best_case_group(line: BankLine, expenses_by_case: dict[str, list[Expense]],
                     source_case_id: str | None = None) -> list[Expense]:
    """Best subset of at least two compatible expenses of one case that totals the withdrawal."""
    amount = int(line.debit_rial or 0)
    if amount <= 0:
        return []
    best: tuple[tuple, list[Expense]] | None = None
    for case_id, expenses in expenses_by_case.items():
        if source_case_id and case_id != source_case_id:
            continue
        candidates: list[tuple[Expense, int, tuple[int, int, float]]] = []
        for expense in expenses:
            value = int(expense.amount_rial or 0)
            if value <= 0 or value >= amount:
                continue
            rank = _match_rank(line, expense, source_case_id)
            if rank is not None:
                candidates.append((expense, value, rank))
        if len(candidates) < 2:
            continue
        # For each reachable sum keep only the subset with the closest account/date.
        states: dict[int, tuple[tuple, list[Expense]]] = {0: ((0, -1, -1, 0, ()), [])}
        for expense, value, rank in candidates:
            for current_sum, (key, subset) in list(states.items()):
                new_sum = current_sum + value
                if new_sum > amount:
                    continue
                worst = tuple(max(key[index], rank[index]) for index in range(3))
                new_subset = subset + [expense]
                new_key = (*worst, len(new_subset), tuple(sorted(item.id for item in new_subset)))
                existing = states.get(new_sum)
                if existing is None or new_key < existing[0]:
                    states[new_sum] = (new_key, new_subset)
        entry = states.get(amount)
        if not entry or len(entry[1]) < 2:
            continue
        key = (*entry[0][:4], case_id, entry[0][4])
        if best is None or key < best[0]:
            group = sorted(entry[1], key=lambda expense: (stored_naive(expense.occurred_at), expense.id))
            best = (key, group)
    return best[1] if best else []


def _suggest_match(line: BankLine, expenses_by_amount: dict[int, list[Expense]],
                   expenses_by_case: dict[str, list[Expense]],
                   source_case_id: str | None = None) -> list[Expense]:
    """Best single same-amount expense, or a same-case subset whose total equals the line."""
    single = _best_expense(line, expenses_by_amount, source_case_id)
    return [single] if single else _best_case_group(line, expenses_by_case, source_case_id)


def _report_lines(db: Session, bank_account: str | None, from_date: datetime | None,
                  to_date: datetime | None) -> list[BankLine]:
    stmt = select(BankLine).where(BankLine.is_deleted.is_(False), BankLine.debit_rial > 0)
    if bank_account:
        stmt = stmt.where(BankLine.bank_account == bank_account)
    if from_date:
        stmt = stmt.where(BankLine.occurred_at >= sql_bound(db, from_date))
    if to_date:
        stmt = stmt.where(BankLine.occurred_at <= sql_bound(db, to_date))
    return list(db.scalars(stmt.order_by(BankLine.occurred_at.desc(), BankLine.created_at.desc())).all())


def build_reconciliation_report(db: Session, bank_account: str | None = None,
                                from_date: datetime | None = None, to_date: datetime | None = None) -> dict:
    validate_report_range(from_date, to_date)
    all_accounts = db.scalars(select(BankAccount).order_by(BankAccount.bank_name, BankAccount.account_title)).all()
    available_accounts = [{"id": a.id, "account_title": a.account_title, "bank_name": a.bank_name} for a in all_accounts]
    lines = _report_lines(db, bank_account, from_date, to_date)
    enforce_report_limit(len(lines), "تراکنش بانکی")
    source_cases = _source_case_ids(db, lines)
    all_expenses = list(db.scalars(
        select(Expense).where(Expense.is_deleted.is_(False)).order_by(Expense.occurred_at.desc())).all())
    expenses_by_id = {expense.id: expense for expense in all_expenses}
    active_links = _active_links(db)
    links_by_line: dict[str, list[BankReconciliation]] = {}
    for link in active_links:
        links_by_line.setdefault(link.bank_line_id, []).append(link)
    matched_expense_ids = {link.expense_id for link in active_links}

    case_ids = {expense.truck_case_id for expense in all_expenses}
    case_ids.update(source_cases.values())
    cases = ({case.id: case for case in db.scalars(
        select(TruckCase).options(joinedload(TruckCase.cargo_owner)).where(TruckCase.id.in_(case_ids))).unique().all()}
        if case_ids else {})
    user_ids = {link.matched_by for link in active_links if link.matched_by}
    names = ({user.id: user.full_name for user in db.scalars(select(User).where(User.id.in_(user_ids))).all()}
             if user_ids else {})

    without_statement = [expense for expense in all_expenses if expense.id not in matched_expense_ids]
    if from_date:
        without_statement = [expense for expense in without_statement
                             if stored_naive(expense.occurred_at) >= stored_naive(from_date)]
    if to_date:
        without_statement = [expense for expense in without_statement
                             if stored_naive(expense.occurred_at) <= stored_naive(to_date)]
    enforce_report_limit(len(without_statement), "هزینه بدون صورت‌حساب")
    unmatched_by_amount = _expenses_by_amount(without_statement)
    unmatched_by_case = _expenses_by_case(without_statement)

    line_items = []
    for line in lines:
        links = sorted(links_by_line.get(line.id, []), key=lambda link: (link.matched_at, link.expense_id))
        matched_expenses = sorted(
            (expenses_by_id[link.expense_id] for link in links if link.expense_id in expenses_by_id),
            key=lambda expense: (stored_naive(expense.occurred_at), expense.id))
        expense_items = [_expense_item(expense, cases.get(expense.truck_case_id)) for expense in matched_expenses]
        link = links[0] if expense_items else None
        source_case_id = source_cases.get(line.id)
        source_case = cases.get(source_case_id) if source_case_id else None
        case_number = source_case.case_number if source_case else payment_case_number(line.title, line.description)
        suggested_ids = [expense.id for expense in _suggest_match(
            line, unmatched_by_amount, unmatched_by_case, source_case_id)] if not expense_items else []
        matched = bool(expense_items)
        line_items.append({
            "id": line.id,
            "bank_account": line.bank_account,
            "date_jalali": stored_jalali_date(line.occurred_at),
            "time": stored_local_time(line.occurred_at),
            "title": line.title,
            "description": line.description,
            "reason": line.reason,
            "reference": line.reference,
            "debit_rial": int(line.debit_rial or 0),
            "case_number": case_number,
            "status": "MATCHED" if matched else "NO_INVOICE",
            "status_label": "تطبیق‌شده" if matched else "بدون صورت‌حساب",
            "expenses": expense_items,
            "match_type": link.match_type if matched and link else None,
            "match_type_label": MATCH_TYPE_LABELS.get(link.match_type) if matched and link else None,
            "matched_by_name": names.get(link.matched_by) if matched and link else None,
            "matched_at_jalali": jalali_date(link.matched_at) if matched and link else None,
            "suggested_expense_ids": suggested_ids,
        })

    without_items = [_expense_item(expense, cases.get(expense.truck_case_id)) for expense in without_statement]
    matched_lines = [item for item in line_items if item["status"] == "MATCHED"]
    unmatched_lines = [item for item in line_items if item["status"] != "MATCHED"]
    summary = {
        "lines_count": len(line_items),
        "lines_total_rial": sum(item["debit_rial"] for item in line_items),
        "matched_lines_count": len(matched_lines),
        "matched_lines_total_rial": sum(item["debit_rial"] for item in matched_lines),
        "unmatched_lines_count": len(unmatched_lines),
        "unmatched_lines_total_rial": sum(item["debit_rial"] for item in unmatched_lines),
        "without_statement_count": len(without_items),
        "without_statement_total_rial": sum(item["amount_rial"] for item in without_items),
    }
    return {"available_accounts": available_accounts, "lines": line_items,
            "without_statement": without_items, "summary": summary}


def auto_match_reconciliations(db: Session, user: User, bank_account: str | None = None,
                               from_date: datetime | None = None, to_date: datetime | None = None) -> dict:
    active_links = _active_links(db)
    matched_line_ids = {link.bank_line_id for link in active_links}
    matched_expense_ids = {link.expense_id for link in active_links}
    lines = list(reversed(_report_lines(db, bank_account, from_date, to_date)))
    source_cases = _source_case_ids(db, lines)
    pending_expenses = [expense for expense in db.scalars(
        select(Expense).where(Expense.is_deleted.is_(False)).order_by(Expense.occurred_at)).all()
        if expense.id not in matched_expense_ids]
    pending_by_amount = _expenses_by_amount(pending_expenses)
    pending_by_case = _expenses_by_case(pending_expenses)
    now = utcnow()
    matched_count = 0
    matched_total = 0
    for line in lines:
        if line.id in matched_line_ids:
            continue
        group = _suggest_match(line, pending_by_amount, pending_by_case, source_cases.get(line.id))
        if not group:
            continue
        for expense in group:
            db.add(BankReconciliation(id=str(uuid4()), bank_line_id=line.id, expense_id=expense.id,
                                      match_type="AUTO", matched_by=user.id, matched_at=now))
            pending_by_amount[int(expense.amount_rial or 0)].remove(expense)
            pending_by_case[expense.truck_case_id].remove(expense)
        matched_line_ids.add(line.id)
        matched_count += 1
        matched_total += int(line.debit_rial or 0)
    unmatched_count = sum(1 for line in lines if line.id not in matched_line_ids)
    if matched_count:
        log_action(db, user.id, "RECONCILE_AUTO", "BankLine", bank_account or "all", None,
                   {"matched_count": matched_count, "matched_total_rial": matched_total,
                    "bank_account": bank_account, "from_date": from_date.isoformat() if from_date else None,
                    "to_date": to_date.isoformat() if to_date else None})
        db.commit()
    return {"matched_count": matched_count, "matched_total_rial": matched_total,
            "unmatched_count": unmatched_count}


def manual_match_reconciliation(db: Session, user: User, bank_line_id: str, expense_ids: list[str]) -> dict:
    line = db.get(BankLine, bank_line_id)
    if not line or line.is_deleted:
        raise HTTPException(404, "ردیف صورتحساب یافت نشد")
    if int(line.debit_rial or 0) <= 0:
        raise HTTPException(422, "فقط ردیف‌های برداشت قابل تطبیق با هزینه هستند")
    unique_ids = list(dict.fromkeys(expense_ids))
    if not unique_ids:
        raise HTTPException(422, "حداقل یک هزینه برای تطبیق انتخاب کنید")
    expenses: list[Expense] = []
    for expense_id in unique_ids:
        expense = db.get(Expense, expense_id)
        if not expense or expense.is_deleted:
            raise HTTPException(404, "هزینه یافت نشد")
        expenses.append(expense)
    if len({expense.truck_case_id for expense in expenses}) > 1:
        raise HTTPException(422, "همه هزینه‌های یک تطبیق باید مربوط به یک پرونده باشند")
    active_links = _active_links(db)
    if any(link.bank_line_id == line.id for link in active_links):
        raise HTTPException(409, "این ردیف بانکی قبلاً تطبیق شده است؛ ابتدا تطبیق را حذف کنید")
    if any(link.expense_id in unique_ids for link in active_links):
        raise HTTPException(409, "این هزینه قبلاً به یک ردیف بانکی متصل شده است")
    # Remove only stale links left by deleted rows; an active link was rejected above.
    db.execute(delete(BankReconciliation).where(or_(
        BankReconciliation.bank_line_id == line.id,
        BankReconciliation.expense_id.in_(unique_ids))))
    db.flush()
    now = utcnow()
    for expense in expenses:
        db.add(BankReconciliation(id=str(uuid4()), bank_line_id=line.id, expense_id=expense.id,
                                  match_type="MANUAL", matched_by=user.id, matched_at=now))
    total = sum(int(expense.amount_rial or 0) for expense in expenses)
    log_action(db, user.id, "RECONCILE_MANUAL", "BankLine", line.id, None,
               {"expense_ids": unique_ids, "match_type": "MANUAL", "amount_rial": total,
                "bank_account": line.bank_account})
    db.commit()
    return {"bank_line_id": line.id, "expense_ids": unique_ids, "match_type": "MANUAL",
            "matched_at": now.isoformat(), "bank_account": line.bank_account, "amount_rial": total}


def unmatch_reconciliation(db: Session, user: User, bank_line_id: str) -> dict:
    links = db.scalars(select(BankReconciliation).where(BankReconciliation.bank_line_id == bank_line_id)).all()
    if not links:
        raise HTTPException(404, "تطبیق فعالی برای این ردیف یافت نشد")
    old = [{"expense_id": link.expense_id, "match_type": link.match_type} for link in links]
    for link in links:
        db.delete(link)
    log_action(db, user.id, "UNRECONCILE", "BankLine", bank_line_id, {"links": old}, None)
    db.commit()
    return {"bank_line_id": bank_line_id, "removed_count": len(links)}
