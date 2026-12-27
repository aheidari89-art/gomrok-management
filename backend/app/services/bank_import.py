"""Parse bank statement files (Excel, CSV and text PDF) into normalized bank lines.

The parser returns one dict per statement row with a per-row error. It never
writes to the database; the router validates the account and skips duplicates.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
from datetime import date, datetime, time
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel
from pypdf import PdfReader

from app.services.jalali import app_tz, gregorian_to_jalali, jalali_to_gregorian, stored_local
from app.services.normalization import latin_digits as normalize_digits
from app.services.upload_guard import inspect_xlsx_archive

SUPPORTED_BANK_IMPORT_FORMATS = {".xlsx": "xlsx", ".csv": "csv", ".pdf": "pdf"}

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("تاریخ", "تاریخ تراکنش", "تاریخ عملیات", "تاریخ سند", "تاریخ ثبت",
             "date", "transaction date", "value date", "posting date"),
    "time": ("ساعت", "زمان", "time"),
    "description": ("شرح", "شرح تراکنش", "شرح عملیات", "توضیحات", "بابت",
                    "description", "details", "narrative"),
    "reference": ("پیگیری", "شماره پیگیری", "مرجع", "شماره مرجع", "شماره سند",
                  "شماره تراکنش", "reference", "ref", "tracking no", "tracking number", "document number"),
    "debit": ("برداشت", "بدهکار", "مبلغ برداشت", "debit", "withdrawal", "dr"),
    "credit": ("واریز", "بستانکار", "مبلغ واریز", "credit", "deposit", "cr"),
    "amount": ("مبلغ", "مبلغ تراکنش", "amount"),
    "direction": ("نوع", "نوع تراکنش", "گردش", "type", "direction"),
}

JALALI_DATE = re.compile(r"(?<!\d)(\d{4})[/-](\d{1,2})[/-](\d{1,2})(?!\d)")
PDF_DATE = re.compile(r"(?<!\d)((?:13|14)\d{2}[/-]\d{1,2}[/-]\d{1,2}|\d{4}[/-]\d{1,2}[/-]\d{1,2})(?!\d)")
PDF_TIME = re.compile(r"(?<!\d)(\d{1,2}:\d{2}(?::\d{2})?)(?!\d)")


class BankImportError(ValueError):
    """A file-level problem that should be shown to the user."""


class BankFileTypeError(BankImportError):
    """The uploaded bytes do not match the allowed bank statement format."""


def _clean_text(value) -> str:
    if value is None:
        return ""
    text = normalize_digits(value).replace("\u200c", " ").replace("ي", "ی").replace("ك", "ک")
    return re.sub(r"\s+", " ", text).strip()


def _compact(value) -> str:
    return re.sub(r"[\s\-_/:()\[\]،,.;]+", "", _clean_text(value).casefold())


def _header_field(value) -> str | None:
    text = _compact(value)
    if not text:
        return None
    for field, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            key = _compact(alias)
            if text == key or (len(key) >= 3 and key in text):
                return field
    return None


def _header_map(row) -> dict[str, int] | None:
    mapping: dict[str, int] = {}
    for index, cell in enumerate(row or []):
        field = _header_field(cell)
        if field and field not in mapping:
            mapping[field] = index
    if "date" not in mapping or not any(key in mapping for key in ("debit", "credit", "amount")):
        return None
    return mapping


def _find_table(rows: list[list]) -> tuple[int, dict[str, int]] | None:
    for index, row in enumerate(rows[:30]):
        mapping = _header_map(row)
        if mapping:
            return index, mapping
    return None


def _cell(row, mapping: dict[str, int], field: str):
    index = mapping.get(field)
    if index is None or index >= len(row):
        return None
    return row[index]


def _is_empty_row(row) -> bool:
    return not any(cell is not None and str(cell).strip() != "" for cell in row)


def _is_summary_row(row) -> bool:
    text = _compact(" ".join(_clean_text(cell) for cell in row if cell is not None))
    return text.startswith(("جمع", "جمعکل", "مانده", "total", "grandtotal", "subtotal", "sum"))


def _optional_text(value, limit: int) -> str | None:
    text = _clean_text(value)
    return text[:limit] if text else None


def _parse_time(value) -> tuple[int, int, int]:
    if isinstance(value, datetime):
        return value.hour, value.minute, value.second
    if isinstance(value, time):
        return value.hour, value.minute, value.second
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1:
        seconds = round(float(value) * 86400)
        return seconds // 3600, (seconds % 3600) // 60, seconds % 60
    text = normalize_digits(str(value)).strip()
    match = re.fullmatch(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
    if not match:
        raise ValueError("ساعت ردیف معتبر نیست")
    hour, minute, second = int(match.group(1)), int(match.group(2)), int(match.group(3) or 0)
    if hour > 23 or minute > 59 or second > 59:
        raise ValueError("ساعت ردیف معتبر نیست")
    return hour, minute, second


def _parse_datetime(value, time_value=None) -> datetime:
    if value is None or str(value).strip() == "":
        raise ValueError("تاریخ ردیف خالی است")
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, date):
        dt = datetime(value.year, value.month, value.day)
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            dt = from_excel(value)
        except Exception as exc:
            raise ValueError("تاریخ ردیف معتبر نیست") from exc
    else:
        text = normalize_digits(str(value)).strip()
        match = JALALI_DATE.fullmatch(text)
        if not match:
            # Also accept a date followed by a clock time in the same cell.
            date_time = re.fullmatch(r"(\d{4}[/-]\d{1,2}[/-]\d{1,2})[ T]+(\d{1,2}:\d{2}(?::\d{2})?)", text)
            if date_time:
                match = JALALI_DATE.fullmatch(date_time.group(1))
                if time_value is None:
                    time_value = date_time.group(2)
        if match:
            jy, jm, jd = (int(part) for part in match.groups())
            if 1300 <= jy <= 1500:
                if not (1 <= jm <= 12 and 1 <= jd <= 31):
                    raise ValueError("تاریخ شمسی ردیف معتبر نیست")
                gy, gm, gd = jalali_to_gregorian(jy, jm, jd)
                if gregorian_to_jalali(gy, gm, gd) != (jy, jm, jd):
                    raise ValueError("تاریخ شمسی ردیف معتبر نیست")
                dt = datetime(gy, gm, gd)
            else:
                try:
                    dt = datetime(jy, jm, jd)
                except ValueError as exc:
                    raise ValueError("تاریخ ردیف معتبر نیست") from exc
        else:
            try:
                dt = datetime.fromisoformat(text.replace("/", "-").replace("Z", "+00:00"))
            except ValueError as exc:
                raise ValueError("تاریخ ردیف معتبر نیست") from exc
    if time_value is not None and str(time_value).strip() != "":
        hour, minute, second = _parse_time(time_value)
        dt = dt.replace(hour=hour, minute=minute, second=second, microsecond=0)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=app_tz())
    return dt.astimezone(app_tz())


def _parse_amount(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError("مبلغ ردیف معتبر نیست")
    if isinstance(value, (int, float)):
        return int(round(value))
    text = normalize_digits(str(value)).strip()
    if not text:
        return None
    if text in {"-", "—", "–"}:
        return 0
    text = re.sub(r"(ریال|IRR|Rials?)", "", text, flags=re.I).strip()
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").replace(",", "").replace("٬", "").replace("،", "")
    text = re.sub(r"[\s\u200c\u00a0]", "", text).replace("−", "-")
    if text.startswith("-"):
        negative = True
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]
    if not re.fullmatch(r"\d+(?:\.\d+)?", text):
        raise ValueError(f"مبلغ «{value}» معتبر نیست")
    amount = int(round(float(text)))
    return -amount if negative else amount


def _direction_from_text(text: str | None) -> str | None:
    clean = _clean_text(text).casefold()
    compact = _compact(clean)
    if any(word in compact for word in ("برداشت", "بدهکار", "پرداخت")):
        return "debit"
    if any(word in compact for word in ("واریز", "بستانکار", "دریافت")):
        return "credit"
    words = set(re.findall(r"[a-z]+", clean))
    if words & {"debit", "withdrawal", "withdraw", "payment", "dr"}:
        return "debit"
    if words & {"credit", "deposit", "cr"}:
        return "credit"
    return None


def _parse_table_row(row, mapping: dict[str, int], row_number: int) -> dict:
    error: str | None = None
    occurred_at: datetime | None = None
    try:
        occurred_at = _parse_datetime(_cell(row, mapping, "date"), _cell(row, mapping, "time"))
    except ValueError as exc:
        error = str(exc)

    description = _optional_text(_cell(row, mapping, "description"), 2000)
    reference = _optional_text(_cell(row, mapping, "reference"), 80)
    debit = credit = 0
    try:
        debit_raw = _parse_amount(_cell(row, mapping, "debit")) if "debit" in mapping else None
        credit_raw = _parse_amount(_cell(row, mapping, "credit")) if "credit" in mapping else None
        amount_raw = _parse_amount(_cell(row, mapping, "amount")) if "amount" in mapping else None
        if debit_raw is not None or credit_raw is not None:
            debit, credit = abs(debit_raw or 0), abs(credit_raw or 0)
            if debit > 0 and credit > 0 and error is None:
                error = "مبلغ برداشت و واریز هم‌زمان معتبر نیست"
        elif amount_raw is not None:
            direction = _direction_from_text(_cell(row, mapping, "direction"))
            if direction == "debit":
                debit = abs(amount_raw)
            elif direction == "credit":
                credit = abs(amount_raw)
            elif amount_raw < 0:
                debit = abs(amount_raw)
            elif amount_raw > 0 and error is None:
                error = "نوع تراکنش در فایل مشخص نیست"
        if error is None and debit <= 0 and credit <= 0:
            error = "مبلغ برداشت یا واریز در ردیف نیست"
    except ValueError as exc:
        error = str(exc)
    return {"row": row_number, "occurred_at": occurred_at, "title": None, "description": description,
            "reference": reference, "debit_rial": int(debit), "credit_rial": int(credit), "error": error}


def _parse_table_rows(rows: list[list]) -> list[dict]:
    found = _find_table(rows)
    if not found:
        raise BankImportError("ستون‌های تاریخ، شرح و برداشت/واریز در فایل پیدا نشد")
    header_index, mapping = found
    parsed: list[dict] = []
    for index in range(header_index + 1, len(rows)):
        row = list(rows[index]) if rows[index] is not None else []
        if _is_empty_row(row) or _is_summary_row(row) or _header_map(row):
            continue
        date_value = _cell(row, mapping, "date")
        amount_values = [_cell(row, mapping, field) for field in ("debit", "credit", "amount") if field in mapping]
        if not _clean_text(date_value) and not any(cell not in (None, "") for cell in amount_values):
            continue
        parsed.append(_parse_table_row(row, mapping, index + 1))
    if not parsed:
        raise BankImportError("ردیفی برای ایمپورت در فایل پیدا نشد")
    return parsed


def _decode_csv_text(content: bytes) -> str:
    """Decode a text CSV strictly enough to reject binary files with a .csv extension."""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings = ("utf-16",)
    else:
        if b"\x00" in content:
            raise BankFileTypeError("محتوای فایل CSV معتبر نیست")
        encodings = ("utf-8-sig", "utf-8", "cp1256")
    text = None
    for encoding in encodings:
        try:
            text = content.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        raise BankFileTypeError("محتوای فایل CSV معتبر نیست")
    if any(ord(char) < 32 and char not in "\r\n\t" for char in text):
        raise BankFileTypeError("محتوای فایل CSV معتبر نیست")
    if not text.strip():
        raise BankImportError("فایل CSV خالی یا ناخوانا است")
    return text


def _parse_csv_statement(content: bytes) -> list[dict]:
    text = _decode_csv_text(content)
    try:
        delimiter = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|").delimiter
    except csv.Error:
        first_line = next((line for line in text.splitlines() if line.strip()), "")
        counts = {char: first_line.count(char) for char in ",;\t|"}
        delimiter = max(counts, key=counts.get) if max(counts.values()) > 0 else ","
    rows = [list(row) for row in csv.reader(io.StringIO(text), delimiter=delimiter)]
    return _parse_table_rows(rows)


def _parse_xlsx_statement(content: bytes) -> list[dict]:
    try:
        inspect_xlsx_archive(content)
    except zipfile.BadZipFile as exc:
        raise BankFileTypeError("محتوای فایل Excel معتبر نیست") from exc
    except OverflowError as exc:
        raise BankImportError("حجم یا تعداد ورودی‌های فایل Excel بیش از حد مجاز است") from exc
    try:
        workbook = load_workbook(io.BytesIO(content), data_only=True, read_only=True)
    except Exception as exc:
        raise BankImportError("فایل Excel خوانده نشد یا معتبر نیست") from exc
    try:
        for sheet in workbook.worksheets:
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
            if _find_table(rows):
                return _parse_table_rows(rows)
        raise BankImportError("ستون‌های تاریخ، شرح و برداشت/واریز در فایل Excel پیدا نشد")
    finally:
        workbook.close()


def _parse_pdf_line(line: str, line_number: int) -> dict | None:
    date_match = PDF_DATE.search(line)
    if not date_match:
        return None
    start, end = date_match.span()
    tail = line[end:]
    time_match = re.match(r"\s+(\d{1,2}:\d{2}(?::\d{2})?)", tail)
    time_text = None
    if time_match:
        time_text = time_match.group(1)
        tail = tail[time_match.end():]
    remainder = f"{line[:start]} {tail}".strip()
    tokens = remainder.split()
    amount_start = len(tokens)
    while amount_start > 0 and _is_numeric_token(tokens[amount_start - 1]):
        amount_start -= 1
    amount_tokens = tokens[amount_start:]
    if not amount_tokens:
        return None
    try:
        numbers = [int(_parse_amount(token) or 0) for token in amount_tokens]
    except ValueError:
        numbers = []
    error: str | None = None
    occurred_at: datetime | None = None
    try:
        occurred_at = _parse_datetime(date_match.group(1), time_text)
    except ValueError as exc:
        error = str(exc)

    direction = _direction_from_text(" ".join(tokens[:amount_start]))
    side_candidates = numbers[:-1] if len(numbers) >= 2 else numbers
    nonzero_sides = [value for value in side_candidates if value != 0]
    debit = credit = 0
    if len(nonzero_sides) == 1:
        side_value = nonzero_sides[0]
        amount = abs(side_value)
        if direction == "debit":
            debit = amount
        elif direction == "credit":
            credit = amount
        elif side_value < 0:
            debit = amount
        elif error is None:
            error = "نوع برداشت یا واریز در ردیف PDF مشخص نشد"
    elif error is None:
        error = "مبلغ برداشت یا واریز در ردیف PDF مشخص نیست"

    text_tokens = tokens[:amount_start]
    reference = None
    description_tokens = []
    for token in text_tokens:
        clean = token.strip(".,;:()[]")
        if reference is None and re.search(r"[A-Za-z]", clean) and re.search(r"\d", clean) and len(clean) >= 4:
            reference = clean[:80]
            continue
        description_tokens.append(token)
    description = _optional_text(" ".join(description_tokens), 2000)
    return {"row": line_number, "occurred_at": occurred_at, "title": None, "description": description,
            "reference": reference, "debit_rial": debit, "credit_rial": credit, "error": error}


def _is_numeric_token(token: str) -> bool:
    text = normalize_digits(token).strip(".,;:()[]")
    if text in {"-", "—", "–"}:
        return False
    text = text.replace(",", "").replace("٬", "").replace("،", "")
    if text.startswith(("+", "-")):
        text = text[1:]
    return bool(re.fullmatch(r"\d+(?:\.\d+)?", text))


def _parse_pdf_statement(content: bytes) -> list[dict]:
    if not content.startswith(b"%PDF-"):
        raise BankFileTypeError("محتوای فایل PDF معتبر نیست")
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise BankImportError("فایل PDF رمزگذاری شده است و خوانده نشد") from exc
        texts = []
        for page in reader.pages:
            try:
                texts.append(page.extract_text() or "")
            except Exception:
                texts.append("")
    except BankImportError:
        raise
    except Exception as exc:
        raise BankImportError("فایل PDF خوانده نشد یا معتبر نیست") from exc
    text = "\n".join(texts)
    if not text.strip():
        raise BankImportError("فایل PDF متن قابل خواندن ندارد؛ فقط PDF متنی پشتیبانی می‌شود")
    parsed: list[dict] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = re.sub(r"\s+", " ", _clean_text(raw_line)).strip()
        if not line:
            continue
        row = _parse_pdf_line(line, line_number)
        if row is not None:
            parsed.append(row)
    if not parsed:
        raise BankImportError("ردیف تراکنشی در PDF متن پیدا نشد")
    return parsed


def parse_statement(content: bytes, filename: str) -> tuple[str, list[dict]]:
    """Parse an uploaded statement file and return (format, rows)."""
    extension = Path(filename or "").suffix.lower()
    if extension not in SUPPORTED_BANK_IMPORT_FORMATS:
        raise BankImportError("فقط فایل‌های Excel (xlsx)، CSV و PDF متنی مجاز است")
    file_format = SUPPORTED_BANK_IMPORT_FORMATS[extension]
    if file_format == "xlsx":
        return file_format, _parse_xlsx_statement(content)
    if file_format == "csv":
        return file_format, _parse_csv_statement(content)
    return file_format, _parse_pdf_statement(content)


def row_fingerprint(occurred_at: datetime, debit_rial: int, credit_rial: int,
                    reference: str | None, description: str | None) -> tuple:
    """Key used to skip rows already saved for the same bank account."""
    if not isinstance(occurred_at, datetime):
        occurred_at = datetime.min
    at = stored_local(occurred_at)
    return (at.strftime("%Y-%m-%dT%H:%M"), int(debit_rial or 0), int(credit_rial or 0),
            (reference or "").strip().casefold(), (description or "").strip().casefold())
