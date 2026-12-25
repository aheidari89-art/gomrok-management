from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field, field_validator


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=80)
    password: str = Field(min_length=1, max_length=200)

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        return value.strip().lower()


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=40, max_length=200)


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=80)
    password: str = Field(min_length=1, max_length=200)
    full_name: str = Field(min_length=2, max_length=160)
    mobile: str | None = Field(default=None, max_length=30)
    role: str = Field(default="RECORDER", max_length=30)
    allowed_modules: list[str] | None = None

    @field_validator("username")
    @classmethod
    def normalize_username(cls, value):
        value = value.strip().lower()
        if not value.replace("_", "").replace("-", "").isalnum():
            raise ValueError("نام کاربری فقط می‌تواند شامل حروف، عدد، خط تیره و زیرخط باشد")
        return value

class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=2, max_length=160)
    mobile: str | None = Field(default=None, max_length=30)
    role: str | None = Field(default=None, max_length=30)
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=1, max_length=200)
    allowed_modules: list[str] | None = None


class PasswordChangeIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=200)
    new_password: str = Field(min_length=1, max_length=200)


class ModuleRule(BaseModel):
    enabled: bool = True
    # None = every user whose role can use the module; a list limits it to those user ids.
    users: list[str] | None = None


class ModulesIn(BaseModel):
    modules: dict[str, ModuleRule]


class BackupSettingsIn(BaseModel):
    auto_enabled: bool = False
    interval_hours: int = Field(24, ge=1, le=720)
    keep_count: int = Field(10, ge=1, le=365)
    folder: str = Field("./var/backups", min_length=1, max_length=500)
    mirror_folder: str = Field("", max_length=500)
    include_documents: bool = True


class AuditRetentionIn(BaseModel):
    """How many days audit rows stay in the live database for quick access."""
    retention_days: int = Field(..., ge=30, le=3650)


class ClientErrorIn(BaseModel):
    message: str = Field(..., max_length=500)
    detail: str = Field("", max_length=4000)
    path: str = Field("", max_length=300)


class DriverIn(BaseModel):
    id: str | None = Field(default=None, max_length=36)
    full_name: str = Field(min_length=2, max_length=160)
    mobile: str | None = Field(default=None, max_length=30)
    national_code: str | None = Field(default=None, max_length=20)
    notes: str | None = None


class OwnerIn(BaseModel):
    id: str | None = Field(default=None, max_length=36)
    name: str = Field(min_length=2, max_length=180)
    mobile: str | None = Field(default=None, max_length=30)
    economic_code: str | None = Field(default=None, max_length=30)
    national_id: str | None = Field(default=None, max_length=30)
    notes: str | None = None


class DriverUpdate(BaseModel):
    full_name: str = Field(min_length=2, max_length=160)
    mobile: str | None = Field(default=None, max_length=30)
    national_code: str | None = Field(default=None, max_length=20)
    notes: str | None = None


class OwnerUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    mobile: str | None = Field(default=None, max_length=30)
    economic_code: str | None = Field(default=None, max_length=30)
    national_id: str | None = Field(default=None, max_length=30)
    notes: str | None = None


class CaseIn(BaseModel):
    id: str | None = Field(default=None, max_length=36)
    tractor_plate: str = Field(min_length=3, max_length=32)
    driver_id: str | None = Field(default=None, max_length=36)
    cargo_owner_id: str | None = Field(default=None, max_length=36)
    entry_at: datetime
    declaration_number: str | None = Field(default=None, max_length=80)
    cargo_type: str | None = Field(default=None, max_length=80)
    cargo_description: str | None = None
    notes: str | None = None

    @field_validator("entry_at")
    @classmethod
    def timezone_required(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("entry_at باید شامل timezone باشد")
        return value


class CaseUpdate(BaseModel):
    tractor_plate: str | None = Field(default=None, min_length=3, max_length=32)
    driver_id: str | None = Field(default=None, max_length=36)
    cargo_owner_id: str | None = Field(default=None, max_length=36)
    entry_at: datetime | None = None
    declaration_number: str | None = Field(default=None, max_length=80)
    cargo_type: str | None = Field(default=None, max_length=80)
    cargo_description: str | None = None
    notes: str | None = None
    version: int

    @field_validator("tractor_plate", "entry_at", mode="before")
    @classmethod
    def not_nullable(cls, value, info):
        # The fields are optional (omit to keep), but the DB columns are NOT NULL:
        # an explicit null must be a 422, never a 500 from the database.
        if value is None:
            raise ValueError(f"{info.field_name} نمی‌تواند خالی باشد")
        return value

    @field_validator("entry_at")
    @classmethod
    def timezone_required(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("entry_at باید شامل timezone باشد")
        return value


class CategoryIn(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    expense_type: str = Field(max_length=20)
    default_amount_rial: int | None = Field(default=None, ge=0)
    amount_editable: bool = True
    requires_attachment: bool = False
    is_active: bool = True
    sort_order: int = 0
    description: str | None = None
    effective_from: datetime | None = None

    @field_validator("expense_type")
    @classmethod
    def valid_type(cls, v):
        if v not in {"FIXED", "VARIABLE"}:
            raise ValueError("expense_type باید FIXED یا VARIABLE باشد")
        return v


class ExpenseIn(BaseModel):
    client_uuid: str = Field(min_length=1, max_length=36)
    truck_case_id: str = Field(min_length=1, max_length=36)
    category_id: str = Field(min_length=1, max_length=36)
    amount_rial: int = Field(ge=0)
    amount_usd: float | None = Field(default=None, ge=0)
    exchange_rate: float | None = Field(default=None, gt=0)
    bank_account: str | None = Field(default=None, max_length=80)
    occurred_at: datetime
    description: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def timezone_required(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at باید شامل timezone باشد")
        return value


class ExpenseUpdate(BaseModel):
    amount_rial: int = Field(ge=0)
    amount_usd: float | None = Field(default=None, ge=0)
    exchange_rate: float | None = Field(default=None, gt=0)
    bank_account: str | None = Field(default=None, max_length=80)
    description: str | None = None
    version: int


class BankIn(BaseModel):
    bank_name: str = Field(min_length=1, max_length=120)
    account_title: str = Field(min_length=1, max_length=120)
    account_number: str | None = Field(default=None, max_length=60)
    sheba: str | None = Field(default=None, max_length=40)
    card_number: str | None = Field(default=None, max_length=30)
    account_type: str | None = Field(default=None, max_length=40)
    holder_name: str | None = Field(default=None, max_length=160)
    branch: str | None = Field(default=None, max_length=120)
    opened_date_jalali: str | None = Field(default=None, max_length=10)
    opening_balance_rial: int = Field(default=0, ge=0)
    opening_balance_usd: float | None = Field(default=None, ge=0)
    is_active: bool = True
    note: str | None = None


class BankUpdate(BaseModel):
    bank_name: str | None = Field(default=None, min_length=1, max_length=120)
    account_title: str | None = Field(default=None, min_length=1, max_length=120)
    account_number: str | None = Field(default=None, max_length=60)
    sheba: str | None = Field(default=None, max_length=40)
    card_number: str | None = Field(default=None, max_length=30)
    account_type: str | None = Field(default=None, max_length=40)
    holder_name: str | None = Field(default=None, max_length=160)
    branch: str | None = Field(default=None, max_length=120)
    opened_date_jalali: str | None = Field(default=None, max_length=10)
    opening_balance_rial: int | None = Field(default=None, ge=0)
    opening_balance_usd: float | None = Field(default=None, ge=0)
    is_active: bool | None = None
    note: str | None = None
    version: int


class BankLineIn(BaseModel):
    bank_account: str = Field(min_length=1, max_length=120)
    occurred_at: datetime
    description: str | None = None
    reference: str | None = Field(default=None, max_length=80)
    debit_rial: int = Field(default=0, ge=0)
    credit_rial: int = Field(default=0, ge=0)
    title: str | None = Field(default=None, max_length=160)
    reason: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def timezone_required(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at باید شامل timezone باشد")
        return value


class BankLineUpdate(BaseModel):
    bank_account: str | None = Field(default=None, min_length=1, max_length=120)
    occurred_at: datetime | None = None
    description: str | None = None
    reference: str | None = Field(default=None, max_length=80)
    debit_rial: int | None = Field(default=None, ge=0)
    credit_rial: int | None = Field(default=None, ge=0)
    title: str | None = Field(default=None, max_length=160)
    reason: str | None = None
    version: int

    @field_validator("occurred_at")
    @classmethod
    def timezone_required(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at باید شامل timezone باشد")
        return value


class ReceiptIn(BaseModel):
    client_uuid: str = Field(min_length=1, max_length=36)
    truck_case_id: str = Field(min_length=1, max_length=36)
    amount_rial: int = Field(default=0, ge=0)
    amount_usd: float | None = Field(default=None, ge=0)
    exchange_rate: float | None = Field(default=None, gt=0)
    receipt_type: str = Field(min_length=1, max_length=30)
    bank_account: str | None = Field(default=None, max_length=80)
    occurred_at: datetime
    description: str | None = None

    @field_validator("occurred_at")
    @classmethod
    def timezone_required(cls, value):
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("occurred_at باید شامل timezone باشد")
        return value


class ReceiptUpdate(BaseModel):
    amount_rial: int = Field(ge=0)
    amount_usd: float | None = Field(default=None, ge=0)
    exchange_rate: float | None = Field(default=None, gt=0)
    receipt_type: str = Field(min_length=1, max_length=30)
    bank_account: str | None = Field(default=None, max_length=80)
    occurred_at: datetime | None = None
    description: str | None = None
    version: int

    @field_validator("occurred_at")
    @classmethod
    def timezone_required(cls, value):
        if value is not None and (value.tzinfo is None or value.utcoffset() is None):
            raise ValueError("occurred_at باید شامل timezone باشد")
        return value


class StatusIn(BaseModel):
    version: int
    target: str = Field(max_length=40)
    note: str | None = None
    no_pending_local_operations: bool = False


class AckPaymentIn(BaseModel):
    case_id: str = Field(min_length=1, max_length=36)
    bank_account: str = Field(min_length=1, max_length=120)


class AckIn(BaseModel):
    notes: str | None = None
    payments: list[AckPaymentIn] = Field(default_factory=list)


class ExportIn(BaseModel):
    case_ids: list[str]
    recipient_id: str
    tags: list[str] = []
    notes: str | None = Field(default=None, max_length=1000)


class DeletionRequestIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)
    batch_id: str | None = None


class DeletionDecisionIn(BaseModel):
    approve: bool
    note: str | None = Field(default=None, max_length=1000)


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SingleUserLockIn(BaseModel):
    """Turn the single-user app lock on or off; the owner's current password confirms either change."""
    enabled: bool
    current_password: str = Field(min_length=1, max_length=200)
