from datetime import datetime, timezone
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, BigInteger, Numeric, String, Text, UniqueConstraint, Index, false, func, true
from sqlalchemy.orm import Mapped, mapped_column, relationship
from app.db.base import Base


def utcnow():
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(160))
    mobile: Mapped[str | None] = mapped_column(String(30), nullable=True)
    role: Mapped[str] = mapped_column(String(30), default="RECORDER")
    # Human-readable unique ID shown to the admin (U-0001); the UUID stays the primary key.
    user_code: Mapped[str | None] = mapped_column(String(20), unique=True, nullable=True)
    # JSON list of menu modules this user may see; NULL = every module allowed for the role.
    allowed_modules: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_login: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Driver(Base):
    __tablename__ = "drivers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    full_name: Mapped[str] = mapped_column(String(160), index=True)
    mobile: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    national_code: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CargoOwner(Base):
    __tablename__ = "cargo_owners"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(180), index=True)
    mobile: Mapped[str | None] = mapped_column(String(30), nullable=True)
    economic_code: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    national_id: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ExpenseCategory(Base):
    __tablename__ = "expense_categories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    expense_type: Mapped[str] = mapped_column(String(20))
    default_amount_rial: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    amount_editable: Mapped[bool] = mapped_column(Boolean, default=True)
    requires_attachment: Mapped[bool] = mapped_column(Boolean, default=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class TruckCase(Base):
    __tablename__ = "truck_cases"
    __table_args__ = (Index("ix_cases_plate_entry", "tractor_plate", "entry_at"),
                      Index("ix_cases_created_entry", "created_by", "entry_at"),
                      Index("ix_cases_updated_at", "updated_at"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    case_number: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    tractor_plate: Mapped[str] = mapped_column(String(32), index=True)
    driver_id: Mapped[str | None] = mapped_column(ForeignKey("drivers.id"), nullable=True)
    cargo_owner_id: Mapped[str | None] = mapped_column(ForeignKey("cargo_owners.id"), nullable=True)
    entry_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    declaration_number: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    cargo_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    cargo_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="OPEN", index=True)
    # True after the case's accounting batch is delivered to the desktop: read-only except for the operations manager.
    sent_to_pc: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)
    driver: Mapped[Driver | None] = relationship()
    cargo_owner: Mapped[CargoOwner | None] = relationship()
    expenses: Mapped[list["Expense"]] = relationship(back_populates="truck_case")
    attachments: Mapped[list["Attachment"]] = relationship(back_populates="truck_case")


class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (UniqueConstraint("client_uuid", name="uq_expenses_client_uuid"),
                      Index("ix_expenses_case_active_date", "truck_case_id", "is_deleted", "occurred_at"),
                      Index("ix_expenses_updated_at", "updated_at"),
                      Index("ix_expenses_deleted_updated", "is_deleted", "updated_at"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    client_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    client_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    truck_case_id: Mapped[str] = mapped_column(ForeignKey("truck_cases.id"), index=True)
    category_id: Mapped[str | None] = mapped_column(ForeignKey("expense_categories.id"), nullable=True)
    category_name_snapshot: Mapped[str] = mapped_column(String(160))
    expense_type_snapshot: Mapped[str] = mapped_column(String(20))
    requires_attachment_snapshot: Mapped[bool] = mapped_column(Boolean, default=False)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    amount_rial: Mapped[int] = mapped_column(BigInteger)
    amount_usd: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    # Rial per USD at the time of the expense; used to fill amount_usd when it is empty.
    exchange_rate: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    bank_account: Mapped[str | None] = mapped_column(String(80), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)
    truck_case: Mapped[TruckCase] = relationship(back_populates="expenses")
    category: Mapped[ExpenseCategory | None] = relationship()


class Receipt(Base):
    __tablename__ = "receipts"
    __table_args__ = (UniqueConstraint("client_uuid", name="uq_receipts_client_uuid"),
                      Index("ix_receipts_case_active_date", "truck_case_id", "is_deleted", "occurred_at"),
                      Index("ix_receipts_updated_at", "updated_at"),
                      Index("ix_receipts_deleted_updated", "is_deleted", "updated_at"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    client_uuid: Mapped[str] = mapped_column(String(36), nullable=False)
    client_payload_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    truck_case_id: Mapped[str] = mapped_column(ForeignKey("truck_cases.id"), index=True)
    amount_rial: Mapped[int] = mapped_column(BigInteger, default=0)
    amount_usd: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    exchange_rate: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    receipt_type: Mapped[str] = mapped_column(String(30))
    bank_account: Mapped[str | None] = mapped_column(String(80), nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)


class BankAccount(Base):
    __tablename__ = "banks"
    __table_args__ = (UniqueConstraint("account_title", name="uq_banks_account_title"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    bank_name: Mapped[str] = mapped_column(String(120))
    account_title: Mapped[str] = mapped_column(String(120), index=True)
    account_number: Mapped[str | None] = mapped_column(String(60), nullable=True)
    sheba: Mapped[str | None] = mapped_column(String(40), nullable=True)
    card_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    account_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    holder_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    branch: Mapped[str | None] = mapped_column(String(120), nullable=True)
    opened_date_jalali: Mapped[str | None] = mapped_column(String(10), nullable=True)
    opening_balance_rial: Mapped[int] = mapped_column(BigInteger, default=0)
    opening_balance_usd: Mapped[float | None] = mapped_column(Numeric(18, 2), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)


class BankLine(Base):
    __tablename__ = "bank_lines"
    __table_args__ = (Index("ix_bank_lines_account_date", "bank_account", "occurred_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    bank_account: Mapped[str] = mapped_column(String(120))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    reference: Mapped[str | None] = mapped_column(String(80), nullable=True)
    # Truck case paid by this line; plain id so the statement survives a case deletion.
    truck_case_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    debit_rial: Mapped[int] = mapped_column(BigInteger, default=0)
    credit_rial: Mapped[int] = mapped_column(BigInteger, default=0)
    title: Mapped[str | None] = mapped_column(String(160), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_deleted: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    version: Mapped[int] = mapped_column(Integer, default=1)


class BankReconciliation(Base):
    """One matched expense of a withdrawal bank line; a line can cover several expenses of one case."""
    __tablename__ = "bank_reconciliations"
    __table_args__ = (Index("ix_bank_reconciliations_line", "bank_line_id"),
                      UniqueConstraint("expense_id", name="uq_bank_reconciliations_expense"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    bank_line_id: Mapped[str] = mapped_column(ForeignKey("bank_lines.id"))
    expense_id: Mapped[str] = mapped_column(ForeignKey("expenses.id"))
    match_type: Mapped[str] = mapped_column(String(10), default="AUTO")
    matched_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    matched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Attachment(Base):
    __tablename__ = "attachments"
    __table_args__ = (UniqueConstraint("truck_case_id", "expense_id", "checksum", name="uq_attachment_case_expense_checksum"),
                      Index("ix_attachment_case", "truck_case_id"), Index("ix_attachment_expense", "expense_id"),
                      Index("ix_attachments_uploaded_at", "uploaded_at"))
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    truck_case_id: Mapped[str] = mapped_column(ForeignKey("truck_cases.id"), index=True)
    expense_id: Mapped[str | None] = mapped_column(ForeignKey("expenses.id"), nullable=True)
    original_name: Mapped[str] = mapped_column(String(255))
    stored_name: Mapped[str] = mapped_column(String(255), unique=True)
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    checksum: Mapped[str] = mapped_column(String(64), index=True)
    uploaded_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    uploaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    sync_status: Mapped[str] = mapped_column(String(20), default="SYNCED")
    truck_case: Mapped[TruckCase] = relationship(back_populates="attachments")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    action: Mapped[str] = mapped_column(String(80), index=True)
    entity_type: Mapped[str] = mapped_column(String(80), index=True)
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    old_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    new_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)


class ExportBatch(Base):
    __tablename__ = "export_batches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    batch_number: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    method: Mapped[str] = mapped_column(String(20), default="ZIP")
    status: Mapped[str] = mapped_column(String(20), default="CREATED", index=True)
    created_by: Mapped[str] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    acknowledged_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), unique=True, index=True, nullable=True)
    archive_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    archive_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Accountant whose inbox receives this batch, and free-form tags (JSON list) for filtering.
    recipient_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    tags: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Sending an acknowledged batch to the desktop user; resent only by the operations manager.
    transferred_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    transferred_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    pc_acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    pc_acknowledged_by: Mapped[str | None] = mapped_column(String(36), nullable=True)


class ExportBatchItem(Base):
    __tablename__ = "export_batch_items"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    export_batch_id: Mapped[str] = mapped_column(ForeignKey("export_batches.id"), index=True)
    truck_case_id: Mapped[str] = mapped_column(ForeignKey("truck_cases.id"), index=True)
    bank_account: Mapped[str | None] = mapped_column(String(120), nullable=True)
    __table_args__ = (UniqueConstraint("export_batch_id", "truck_case_id", name="uq_batch_case"),)


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (Index("ix_user_sessions_user_active", "user_id", "revoked_at", "expires_at"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    refresh_token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class LoginThrottle(Base):
    __tablename__ = "login_throttles"
    key_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    failures: Mapped[int] = mapped_column(Integer, default=0)
    window_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class AppSetting(Base):
    """Key/value settings edited by the admin (e.g. which modules are shown)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SystemLabel(Base):
    """One editable title of a system (stored in that system's own database)."""
    __tablename__ = "system_labels"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(String(240))
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class ReceivableFollowUp(Base):
    """Collection follow-up for one case or one cargo owner: status, promise date and reminder.

    target_type is CASE or OWNER. target_key is the case id, the owner id or 'none'.
    Keys are plain ids so the follow-up survives a case or owner deletion.
    """
    __tablename__ = "receivable_followups"
    target_type: Mapped[str] = mapped_column(String(10), primary_key=True)
    target_key: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(20), default="NEW")
    promise_date_jalali: Mapped[str | None] = mapped_column(String(10), nullable=True)
    reminder: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SavedSearchFilter(Base):
    """Named global-search filters saved by one user."""
    __tablename__ = "saved_search_filters"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_saved_search_filter_user_name"),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    filters_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CaseDeletionRequest(Base):
    """Accountant asks to remove a trailer case; only an admin's approval deletes it."""
    __tablename__ = "case_deletion_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    # Plain id + snapshots so the request history survives the case being deleted.
    truck_case_id: Mapped[str] = mapped_column(String(36), index=True)
    case_number: Mapped[str] = mapped_column(String(40))
    tractor_plate: Mapped[str] = mapped_column(String(32))
    batch_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    requested_by: Mapped[str] = mapped_column(String(36), index=True)
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default="PENDING", index=True)
    decided_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    decision_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ErrorGroup(Base):
    """One distinct error (server, app, sync or slow request) with all its occurrences grouped together."""
    __tablename__ = "error_groups"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    fingerprint: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    source: Mapped[str] = mapped_column(String(20), index=True)
    message: Mapped[str] = mapped_column(String(500))
    path: Mapped[str] = mapped_column(String(300), default="")
    occurrence_count: Mapped[int] = mapped_column(Integer, default=1)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    resolved_by: Mapped[str | None] = mapped_column(String(36), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Latest occurrence context for the admin list; every occurrence stays in ErrorEvent.
    last_ref: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    last_user: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    last_user_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    last_device_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    last_app_version: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    last_system_info: Mapped[str | None] = mapped_column(String(300), nullable=True)


class AppSystem(Base):
    """One independent system/organization. Registry rows live in the main database."""
    __tablename__ = "systems"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    slug: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(160))
    # SQLAlchemy URL of this system's own database; for the default system it equals DATABASE_URL.
    database_url: Mapped[str] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class SystemMembership(Base):
    """Which users belong to a system and with which role (snapshot of the tenant user account)."""
    __tablename__ = "system_memberships"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    system_id: Mapped[str] = mapped_column(ForeignKey("systems.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    username: Mapped[str] = mapped_column(String(80))
    full_name: Mapped[str] = mapped_column(String(160))
    role: Mapped[str] = mapped_column(String(30), default="RECORDER", server_default="RECORDER")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
    __table_args__ = (
        UniqueConstraint("system_id", "user_id", name="uq_system_memberships_user"),
        UniqueConstraint("system_id", "username", name="uq_system_memberships_username"),
        # A username belongs to exactly one system, regardless of letter case and concurrent requests.
        Index("uq_system_memberships_username_global", "username", unique=True),
        Index("uq_system_memberships_username_ci", func.lower(username), unique=True),
    )


class ErrorEvent(Base):
    """One occurrence of an error with its tracking code, user, device, version and request context."""
    __tablename__ = "error_events"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    ref: Mapped[str] = mapped_column(String(20), unique=True, index=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("error_groups.id", ondelete="CASCADE"), index=True)
    source: Mapped[str] = mapped_column(String(20), index=True)
    message: Mapped[str] = mapped_column(String(500))
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    path: Mapped[str] = mapped_column(String(300), default="")
    method: Mapped[str | None] = mapped_column(String(10), nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    user_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    username: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    system_info: Mapped[str | None] = mapped_column(String(300), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    app_version: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    user_agent: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sync_info: Mapped[str | None] = mapped_column(Text, nullable=True)
    context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class ApiRateLimit(Base):
    """Shared fixed-window rate-limit counter for all API workers on PostgreSQL."""
    __tablename__ = "api_rate_limits"
    bucket: Mapped[str] = mapped_column(String(60), primary_key=True)
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    window_id: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    hits: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ReportSummary(Base):
    """Precomputed JSON summary of a report shared by all API workers of one system."""
    __tablename__ = "report_summaries"
    cache_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    expires_epoch: Mapped[int] = mapped_column(BigInteger, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExportJob(Base):
    """Queued heavy export, one queue per system database; a worker claims jobs with SKIP LOCKED."""
    __tablename__ = "export_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(40), nullable=False, default="accounting_export")
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="PENDING", index=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(100), nullable=True, unique=True)
    created_by: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    result: Mapped[str | None] = mapped_column(Text, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
