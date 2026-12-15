"""SQLAlchemy 2.0 ORM tables: User, Vendor, WorkflowRun, AgentMemory, ActionLog."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    """Authenticated ClearOps operator (`SUBMITTER`, `APPROVER`, `ADMIN`)."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Vendor(Base):
    """Master vendor directory with GSTIN, trust tier (`VERIFIED` | `WATCHLIST` | `FLAGGED`), and historical invoices."""

    __tablename__ = "vendors"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor_code: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    gstin: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    category: Mapped[str] = mapped_column(String(64), default="VENDOR_SERVICES", nullable=False)
    trust_tier: Mapped[str] = mapped_column(String(32), default="VERIFIED", nullable=False)
    historical_invoices_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    risk_notes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class WorkflowRun(Base):
    """Tracks a stateful LangGraph invoice resolution thread, step trace, and HITL checkpoint status."""

    __tablename__ = "workflow_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    submitter_id: Mapped[int] = mapped_column(Integer, ForeignKey("users.id"), index=True, nullable=False)
    submitter_email: Mapped[str] = mapped_column(String(255), index=True, nullable=False)
    scenario_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    raw_input: Mapped[str] = mapped_column(Text, nullable=False)

    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)  # WAITING_APPROVAL | COMPLETED | REJECTED
    current_node: Mapped[str] = mapped_column(String(64), nullable=False)
    risk_level: Mapped[str] = mapped_column(String(16), default="LOW", nullable=False)

    vendor_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True, index=True)
    invoice_number: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="INR", nullable=False)

    extracted_invoice_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    vendor_check_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    policy_check_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    recalled_memories_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    pending_action_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    step_trace_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)

    human_decision: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    human_feedback: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    decided_by_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    decided_by_role: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)

    final_result_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    step_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    total_duration_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class AgentMemory(Base):
    """Long-term episodic memory storing vendor-specific rules, past overrides, and approver preferences."""

    __tablename__ = "agent_memories"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    vendor_name: Mapped[str] = mapped_column(String(255), index=True, nullable=False)  # Vendor name or 'GLOBAL'
    memory_type: Mapped[str] = mapped_column(String(64), default="VENDOR_RULE", nullable=False)
    require_manual_review: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    source_thread_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_by_email: Mapped[str] = mapped_column(String(255), nullable=False)
    created_by_role: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ActionLog(Base):
    """Immutable audit log of executed outbound agent tools (ERP payouts & vendor communications)."""

    __tablename__ = "action_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    thread_id: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    vendor_name: Mapped[str] = mapped_column(String(255), nullable=False)
    invoice_number: Mapped[str] = mapped_column(String(128), nullable=False)
    amount: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    currency: Mapped[str] = mapped_column(String(12), default="INR", nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    external_reference: Mapped[str] = mapped_column(String(128), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    payload_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    triggered_by_email: Mapped[str] = mapped_column(String(255), nullable=False)
    approved_by_email: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
