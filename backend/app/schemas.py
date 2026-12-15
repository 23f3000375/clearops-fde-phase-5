"""Strict Pydantic v2 schemas for ClearOps Phase 5 LangGraph Agent, HITL & Episodic Memory."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

RoleType = Literal["SUBMITTER", "APPROVER", "ADMIN"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH"]
WorkflowStatus = Literal["RUNNING", "WAITING_APPROVAL", "COMPLETED", "REJECTED", "FAILED"]
HumanResumeDecision = Literal["APPROVE", "MODIFY_AND_APPROVE", "REJECT"]


# ---------------------------------------------------------------------------
# Auth Schemas
# ---------------------------------------------------------------------------
class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=4, max_length=128)


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: RoleType
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserRead


# ---------------------------------------------------------------------------
# Agent Run, Tool Step & HITL Resume Schemas
# ---------------------------------------------------------------------------
class SampleScenario(BaseModel):
    id: str
    title: str
    subtitle: str
    expected_risk: RiskLevel
    expected_path: str
    raw_input: str


class StepLogEntry(BaseModel):
    step_number: int
    node_name: str
    tool_name: str
    status: str = "OK"
    input_summary: str
    output_summary: str
    duration_ms: float


class RunAgentRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    scenario_id: Optional[str] = Field(default=None, description="Optional 1-click sample scenario ID")
    raw_input: Optional[str] = Field(
        default=None,
        max_length=6000,
        description="Free-text or JSON invoice submission when scenario_id is not used",
    )


class HumanDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    decision: HumanResumeDecision
    feedback: str = Field(..., min_length=3, max_length=1000, description="Mandatory audit & agent feedback")
    modified_amount: Optional[float] = Field(
        default=None,
        gt=0.0,
        description="Optional overridden payout amount when decision == MODIFY_AND_APPROVE",
    )
    modified_note: Optional[str] = Field(
        default=None,
        max_length=1000,
        description="Optional edited ERP memo or vendor email message",
    )
    save_to_memory: bool = Field(
        default=True,
        description="If true, persists human feedback into AgentMemory for future runs on this vendor",
    )


class WorkflowRunRead(BaseModel):
    id: int
    thread_id: str
    submitter_id: int
    submitter_email: str
    scenario_id: Optional[str] = None
    raw_input: str
    status: WorkflowStatus
    current_node: str
    risk_level: RiskLevel
    vendor_name: Optional[str] = None
    invoice_number: Optional[str] = None
    amount: float
    currency: str
    extracted_invoice: Dict[str, Any]
    vendor_check: Dict[str, Any]
    policy_check: Dict[str, Any]
    recalled_memories: List[Dict[str, Any]]
    pending_action: Dict[str, Any]
    step_logs: List[StepLogEntry]
    human_decision: Optional[str] = None
    human_feedback: Optional[str] = None
    decided_by_email: Optional[str] = None
    decided_by_role: Optional[str] = None
    final_result: Dict[str, Any]
    checkpoint_next_nodes: List[str] = Field(default_factory=list)
    step_count: int
    total_duration_ms: float
    created_at: datetime
    updated_at: datetime


# ---------------------------------------------------------------------------
# Episodic Memory & Action Log Schemas
# ---------------------------------------------------------------------------
class MemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)

    vendor_name: str = Field(..., min_length=2, max_length=255)
    memory_type: Literal["VENDOR_RULE", "HUMAN_FEEDBACK", "RISK_ALERT", "APPROVER_PREFERENCE"] = "VENDOR_RULE"
    require_manual_review: bool = Field(
        default=True,
        description="If true, future invoices from this vendor force HITL pause regardless of amount",
    )
    note: str = Field(..., min_length=5, max_length=1000)


class MemoryEntryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    vendor_name: str
    memory_type: str
    require_manual_review: bool
    note: str
    source_thread_id: Optional[str] = None
    created_by_email: str
    created_by_role: str
    created_at: datetime


class ActionLogRead(BaseModel):
    id: int
    thread_id: str
    action_type: str
    vendor_name: str
    invoice_number: str
    amount: float
    currency: str
    status: str
    external_reference: str
    summary: str
    payload: Dict[str, Any]
    triggered_by_email: str
    approved_by_email: str
    created_at: datetime
