"""FastAPI application entrypoint for ClearOps Phase 5: LangGraph Agentic Workflows & HITL."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from typing import AsyncGenerator, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from .auth import create_access_token, get_current_user, require_roles, verify_password
from .config import settings
from .database import SessionLocal, get_db, init_db_tables
from .graph import (
    get_checkpoint_next_nodes,
    get_compiled_agent_graph,
    resume_agent_workflow,
    start_agent_workflow,
)
from .memory import list_memories, save_vendor_memory
from .models import ActionLog, AgentMemory, User, Vendor, WorkflowRun
from .samples import get_scenario_by_id, list_sample_scenarios
from .schemas import (
    ActionLogRead,
    HumanDecisionRequest,
    LoginRequest,
    MemoryCreateRequest,
    MemoryEntryRead,
    RunAgentRequest,
    SampleScenario,
    StepLogEntry,
    TokenResponse,
    UserRead,
    WorkflowRunRead,
)
from .seed import seed_phase5_data


def _serialize_workflow_run(row: WorkflowRun, next_nodes: Optional[List[str]] = None) -> WorkflowRunRead:
    if next_nodes is None:
        next_nodes = get_checkpoint_next_nodes(row.thread_id) if row.status == "WAITING_APPROVAL" else []

    raw_steps = json.loads(row.step_trace_json or "[]")
    steps = [StepLogEntry(**s) for s in raw_steps]

    return WorkflowRunRead(
        id=row.id,
        thread_id=row.thread_id,
        submitter_id=row.submitter_id,
        submitter_email=row.submitter_email,
        scenario_id=row.scenario_id,
        raw_input=row.raw_input,
        status=row.status,  # type: ignore[arg-type]
        current_node=row.current_node,
        risk_level=row.risk_level,  # type: ignore[arg-type]
        vendor_name=row.vendor_name,
        invoice_number=row.invoice_number,
        amount=row.amount,
        currency=row.currency,
        extracted_invoice=json.loads(row.extracted_invoice_json or "{}"),
        vendor_check=json.loads(row.vendor_check_json or "{}"),
        policy_check=json.loads(row.policy_check_json or "{}"),
        recalled_memories=json.loads(row.recalled_memories_json or "[]"),
        pending_action=json.loads(row.pending_action_json or "{}"),
        step_logs=steps,
        human_decision=row.human_decision,
        human_feedback=row.human_feedback,
        decided_by_email=row.decided_by_email,
        decided_by_role=row.decided_by_role,
        final_result=json.loads(row.final_result_json or "{}"),
        checkpoint_next_nodes=next_nodes,
        step_count=row.step_count,
        total_duration_ms=row.total_duration_ms,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _serialize_action_log(row: ActionLog) -> ActionLogRead:
    return ActionLogRead(
        id=row.id,
        thread_id=row.thread_id,
        action_type=row.action_type,
        vendor_name=row.vendor_name,
        invoice_number=row.invoice_number,
        amount=row.amount,
        currency=row.currency,
        status=row.status,
        external_reference=row.external_reference,
        summary=row.summary,
        payload=json.loads(row.payload_json or "{}"),
        triggered_by_email=row.triggered_by_email,
        approved_by_email=row.approved_by_email,
        created_at=row.created_at,
    )


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncGenerator[None, None]:
    init_db_tables()
    db = SessionLocal()
    try:
        seed_phase5_data(db)
    finally:
        db.close()
    get_compiled_agent_graph()
    yield


app = FastAPI(
    title=settings.app_name,
    version="5.0.0",
    description=(
        "Stateful LangGraph Expense & Invoice Resolution Agent with SQLite Checkpointing (`SqliteSaver`), "
        "Human-in-the-Loop (`interrupt_before`) Approval Gate, RBAC Enforcement, and Episodic Vendor Memory."
    ),
    lifespan=lifespan,
)

allow_creds = settings.cors_origins != ["*"]
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=allow_creds,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", tags=["System"])
def health_check(db: Session = Depends(get_db)) -> dict:
    vendor_count = len(list(db.scalars(select(Vendor.id))))
    memory_count = len(list(db.scalars(select(AgentMemory.id))))
    waiting_count = len(
        list(db.scalars(select(WorkflowRun.id).where(WorkflowRun.status == "WAITING_APPROVAL")))
    )
    return {
        "status": "ok",
        "phase": "Phase 5 — Agentic Workflows (LangGraph + SQLite Checkpoints + HITL + Memory)",
        "orchestrator": "langgraph-stategraph-sqlitesaver",
        "demo_mode": settings.demo_mode,
        "gemini_configured": bool(settings.gemini_api_key),
        "auto_approve_ceiling_inr": settings.auto_approve_ceiling_inr,
        "max_graph_steps": settings.max_graph_steps,
        "seeded_vendors": vendor_count,
        "active_memories": memory_count,
        "waiting_approval_threads": waiting_count,
    }


# ---------------------------------------------------------------------------
# Authentication Endpoints
# ---------------------------------------------------------------------------
@app.post("/api/v1/auth/login", response_model=TokenResponse, tags=["Auth"])
def login(req: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == req.email.lower()))
    if user is None or not verify_password(req.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account disabled.")

    token = create_access_token(user)
    return TokenResponse(
        access_token=token,
        expires_in_seconds=settings.jwt_expire_minutes * 60,
        user=UserRead.model_validate(user),
    )


@app.get("/api/v1/auth/me", response_model=UserRead, tags=["Auth"])
def get_me(current_user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(current_user)


# ---------------------------------------------------------------------------
# LangGraph Agent Execution & HITL Resume Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/v1/agent/samples", response_model=List[SampleScenario], tags=["Agent"])
def get_agent_samples(_current_user: User = Depends(get_current_user)) -> List[SampleScenario]:
    return list_sample_scenarios()


@app.post(
    "/api/v1/agent/run",
    response_model=WorkflowRunRead,
    status_code=status.HTTP_201_CREATED,
    tags=["Agent"],
)
def run_agent(
    req: RunAgentRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    scenario_id: Optional[str] = None
    raw_payload: str = ""

    if req.scenario_id:
        try:
            scen = get_scenario_by_id(req.scenario_id)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        scenario_id = scen.id
        raw_payload = req.raw_input.strip() if (req.raw_input and req.raw_input.strip()) else scen.raw_input
    elif req.raw_input and req.raw_input.strip():
        raw_payload = req.raw_input.strip()
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Provide either a valid 'scenario_id' or non-empty 'raw_input'.",
        )

    run_row, next_nodes = start_agent_workflow(
        db=db,
        submitter_id=current_user.id,
        submitter_email=current_user.email,
        submitter_role=current_user.role,
        raw_input=raw_payload,
        scenario_id=scenario_id,
    )
    return _serialize_workflow_run(run_row, next_nodes=next_nodes)


@app.get("/api/v1/agent/runs", response_model=List[WorkflowRunRead], tags=["Agent"])
def list_agent_runs(
    status_filter: Optional[str] = Query(default=None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[WorkflowRunRead]:
    stmt = select(WorkflowRun).order_by(desc(WorkflowRun.created_at), desc(WorkflowRun.id))
    if current_user.role.upper() == "SUBMITTER":
        stmt = stmt.where(WorkflowRun.submitter_id == current_user.id)
    if status_filter:
        stmt = stmt.where(WorkflowRun.status == status_filter.strip().upper())

    rows = list(db.scalars(stmt))
    return [_serialize_workflow_run(r) for r in rows]


@app.get("/api/v1/agent/runs/{thread_id}", response_model=WorkflowRunRead, tags=["Agent"])
def get_agent_run(
    thread_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    row = db.scalar(select(WorkflowRun).where(WorkflowRun.thread_id == thread_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Workflow thread '{thread_id}' not found.")
    if current_user.role.upper() == "SUBMITTER" and row.submitter_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="RBAC restriction: SUBMITTER can only inspect their own submitted workflow threads.",
        )
    return _serialize_workflow_run(row)


@app.post("/api/v1/agent/runs/{thread_id}/resume", response_model=WorkflowRunRead, tags=["Agent HITL"])
def resume_paused_agent_run(
    thread_id: str,
    req: HumanDecisionRequest,
    current_user: User = Depends(require_roles("APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> WorkflowRunRead:
    row = db.scalar(select(WorkflowRun).where(WorkflowRun.thread_id == thread_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Workflow thread '{thread_id}' not found.")
    if row.status != "WAITING_APPROVAL":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Workflow thread '{thread_id}' cannot be resumed because status is '{row.status}' (expected 'WAITING_APPROVAL').",
        )

    updated_row, next_nodes = resume_agent_workflow(
        db=db,
        run_row=row,
        decision=req.decision,
        feedback=req.feedback,
        reviewer_email=current_user.email,
        reviewer_role=current_user.role,
        modified_amount=req.modified_amount,
        modified_note=req.modified_note,
        save_to_memory=req.save_to_memory,
    )
    return _serialize_workflow_run(updated_row, next_nodes=next_nodes)


# ---------------------------------------------------------------------------
# Episodic Agent Memory Endpoints
# ---------------------------------------------------------------------------
@app.get("/api/v1/memory", response_model=List[MemoryEntryRead], tags=["Memory"])
def get_memories(
    vendor: Optional[str] = Query(default=None),
    _current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[MemoryEntryRead]:
    rows = list_memories(db, vendor_filter=vendor)
    return [MemoryEntryRead.model_validate(r) for r in rows]


@app.post(
    "/api/v1/memory",
    response_model=MemoryEntryRead,
    status_code=status.HTTP_201_CREATED,
    tags=["Memory"],
)
def add_memory(
    req: MemoryCreateRequest,
    current_user: User = Depends(require_roles("APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> MemoryEntryRead:
    row = save_vendor_memory(
        db=db,
        vendor_name=req.vendor_name,
        note=req.note,
        created_by_email=current_user.email,
        created_by_role=current_user.role,
        memory_type=req.memory_type,
        require_manual_review=req.require_manual_review,
    )
    return MemoryEntryRead.model_validate(row)


@app.delete("/api/v1/memory/{memory_id}", tags=["Memory"])
def delete_memory(
    memory_id: int,
    _current_user: User = Depends(require_roles("APPROVER", "ADMIN")),
    db: Session = Depends(get_db),
) -> dict:
    row = db.scalar(select(AgentMemory).where(AgentMemory.id == memory_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Memory entry #{memory_id} not found.")
    db.delete(row)
    db.commit()
    return {"deleted_id": memory_id, "status": "deleted"}


# ---------------------------------------------------------------------------
# Executed Outbound Actions Audit Log Endpoint
# ---------------------------------------------------------------------------
@app.get("/api/v1/actions", response_model=List[ActionLogRead], tags=["Actions Audit"])
def list_executed_actions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> List[ActionLogRead]:
    stmt = select(ActionLog).order_by(desc(ActionLog.created_at), desc(ActionLog.id))
    if current_user.role.upper() == "SUBMITTER":
        stmt = stmt.where(ActionLog.triggered_by_email == current_user.email)
    rows = list(db.scalars(stmt))
    return [_serialize_action_log(r) for r in rows]
