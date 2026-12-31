"""SQLAlchemy models — 11 tables with foreign keys."""
from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import (BigInteger, Boolean, DateTime, Float, ForeignKey, Index,
                        Integer, Numeric, String, Text, UniqueConstraint)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class Admin(Base):
    __tablename__ = "admins"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Member(Base):
    __tablename__ = "members"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    permissions: Mapped[str] = mapped_column(String(100), default="upload,task,history")
    added_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_active_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    activity_count: Mapped[int] = mapped_column(Integer, default=0)


class TelegramSession(Base):
    __tablename__ = "telegram_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    phone: Mapped[str] = mapped_column(String(32), unique=True)
    label: Mapped[str] = mapped_column(String(128), default="")
    session_enc: Mapped[str] = mapped_column(Text, default="")  # Fernet-encrypted
    api_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet "api_id:api_hash"; None = .env values
    status: Mapped[str] = mapped_column(String(20), default="connected")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    last_checked: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TargetBot(Base):
    __tablename__ = "target_bots"
    __table_args__ = (UniqueConstraint("owner_id", "username", name="uq_target_bot_owner_username"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(64))
    owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # Telegram user id of the owner
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class TaskConfiguration(Base):
    __tablename__ = "task_configurations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    target_bot_id: Mapped[int] = mapped_column(ForeignKey("target_bots.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(128))              # Task Name button
    description: Mapped[str] = mapped_column(Text, default="")
    menu_label: Mapped[str] = mapped_column(String(128))        # Task menu button
    task_type_label: Mapped[str] = mapped_column(String(128))   # Task type button
    final_option_label: Mapped[str] = mapped_column(String(128))
    col_a: Mapped[str] = mapped_column(String(3), default="A")
    col_b: Mapped[str] = mapped_column(String(3), default="B")
    col_c: Mapped[str] = mapped_column(String(3), default="C")  # only used by Tax configurations
    kind: Mapped[str] = mapped_column(String(10), default="task")  # "task" | "tax"
    success_keywords: Mapped[str] = mapped_column(Text, default="")
    fail_keywords: Mapped[str] = mapped_column(Text, default="")
    review_keywords: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExcelFile(Base):
    __tablename__ = "excel_files"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    filename: Mapped[str] = mapped_column(String(255))
    stored_path: Mapped[str] = mapped_column(String(500))
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    sheets: Mapped[str] = mapped_column(Text, default="")  # newline separated
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    uploaded_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class ExcelRow(Base):
    __tablename__ = "excel_rows"
    __table_args__ = (Index("ix_excel_rows_file_sheet", "excel_file_id", "sheet_name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    excel_file_id: Mapped[int] = mapped_column(ForeignKey("excel_files.id", ondelete="CASCADE"))
    sheet_name: Mapped[str] = mapped_column(String(255))
    row_number: Mapped[int] = mapped_column(Integer)
    value_a: Mapped[str] = mapped_column(Text, default="")
    value_b: Mapped[str] = mapped_column(Text, default="")
    value_c: Mapped[str] = mapped_column(Text, default="")
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True)
    error: Mapped[str] = mapped_column(String(255), default="")


class TaskSession(Base):
    __tablename__ = "task_sessions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[int | None] = mapped_column(ForeignKey("telegram_sessions.id", ondelete="SET NULL"), nullable=True)
    target_bot_id: Mapped[int | None] = mapped_column(ForeignKey("target_bots.id", ondelete="SET NULL"), nullable=True)
    config_id: Mapped[int | None] = mapped_column(ForeignKey("task_configurations.id", ondelete="SET NULL"), nullable=True)
    excel_file_id: Mapped[int | None] = mapped_column(ForeignKey("excel_files.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(10), default="task")  # "task" | "tax"
    session_label: Mapped[str] = mapped_column(String(128), default="")
    bot_username: Mapped[str] = mapped_column(String(64), default="")
    config_name: Mapped[str] = mapped_column(String(128), default="")
    excel_name: Mapped[str] = mapped_column(String(255), default="")
    sheet_name: Mapped[str] = mapped_column(String(255), default="")
    start_row: Mapped[int] = mapped_column(Integer, default=1)
    total: Mapped[int] = mapped_column(Integer, default=0)
    current_row: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    last_response: Mapped[str] = mapped_column(Text, default="")
    run_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    created_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskResult(Base):
    __tablename__ = "task_results"
    __table_args__ = (UniqueConstraint("task_id", "row_number", name="uq_task_row"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task_sessions.id", ondelete="CASCADE"), index=True)
    row_number: Mapped[int] = mapped_column(Integer)
    value_a: Mapped[str] = mapped_column(Text, default="")
    value_b: Mapped[str] = mapped_column(Text, default="")
    value_c: Mapped[str] = mapped_column(Text, default="")
    # pending | processing | success | failed | review | skipped
    status: Mapped[str] = mapped_column(String(20), default="pending")
    message: Mapped[str] = mapped_column(String(500), default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class TaskHistory(Base):
    __tablename__ = "task_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int] = mapped_column(ForeignKey("task_sessions.id", ondelete="CASCADE"), unique=True)
    owner_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # who started the task
    kind: Mapped[str] = mapped_column(String(10), default="task")  # "task" | "tax"
    bot_username: Mapped[str] = mapped_column(String(64), default="")
    session_label: Mapped[str] = mapped_column(String(128), default="")
    excel_name: Mapped[str] = mapped_column(String(255), default="")
    sheet_name: Mapped[str] = mapped_column(String(255), default="")
    total_rows: Mapped[int] = mapped_column(Integer, default=0)
    success_rows: Mapped[int] = mapped_column(Integer, default=0)
    failed_rows: Mapped[int] = mapped_column(Integer, default=0)
    review_rows: Mapped[int] = mapped_column(Integer, default=0)
    skipped_rows: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    final_status: Mapped[str] = mapped_column(String(20), default="")


class ErrorLog(Base):
    __tablename__ = "error_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("task_sessions.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(50))
    message: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


# ---------------- wallet, deposits and plans ----------------
class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class WalletUser(Base):
    __tablename__ = "wallet_users"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    username: Mapped[str] = mapped_column(String(64), default="")
    full_name: Mapped[str] = mapped_column(String(128), default="")
    balance: Mapped[Decimal] = mapped_column(Numeric(12, 2), default=Decimal("0"))
    plan_name: Mapped[str] = mapped_column(String(64), default="")
    plan_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    notified_expiring: Mapped[bool] = mapped_column(Boolean, default=False)
    notified_expired: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class PaymentMethod(Base):
    __tablename__ = "payment_methods"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    details: Mapped[str] = mapped_column(Text, default="")  # where to send money + instructions
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Deposit(Base):
    __tablename__ = "deposits"
    __table_args__ = (Index("ix_deposits_user", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    method_name: Mapped[str] = mapped_column(String(64), default="")
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    trx_id: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | approved | rejected
    decided_by: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class WalletTx(Base):
    __tablename__ = "wallet_txs"
    __table_args__ = (Index("ix_wallet_txs_user", "user_id"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    kind: Mapped[str] = mapped_column(String(16))  # deposit | plan | adjust | grant
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2))  # signed
    balance_after: Mapped[Decimal] = mapped_column(Numeric(12, 2))
    note: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
