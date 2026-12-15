# ClearOps — Phase 5: Agentic Workflows (LangGraph, SQLite HITL Checkpoints & Episodic Memory)

> **Enterprise AI Invoice, Expense Policy & Approval Copilot** · **7-Phase Forward Deployed Engineering (FDE) Build**
>
> **Phase 5 Deliverable:** A stateful, multi-step **Autonomous Expense & Invoice Resolution Agent** built with **LangGraph (`StateGraph`)**, persistent **SQLite Checkpointing (`SqliteSaver` + `interrupt_before`)**, **JWT + RBAC Human-in-the-Loop (HITL) Approval Gates**, **Episodic Long-Term Vendor Memory (`AgentMemory`)**, immutable **Outbound Action Audit Logs (`ActionLog`)**, and a 4-tab live workbench.

![ClearOps Phase 5 LangGraph Telemetry](docs/assets/phase5_langgraph_telemetry.png)

## 7-Phase FDE Product Roadmap & Live Ecosystem

| Phase | Engineering Focus | Repository & Live Portal | Status |
| :--- | :--- | :--- | :--- |
| **Phase 1** | Customer Discovery, Messy Indian/Global Invoice Audit & KPIs | [Repo](https://github.com/23f3000375/clearops-fde) · [Live Portal](https://23f3000375.github.io/clearops-fde/) | Completed |
| **Phase 2** | Rapid Prototype — Multimodal Extraction & Deterministic Validation | [Repo](https://github.com/23f3000375/clearops-fde-phase-2) · [Live App](https://23f3000375.github.io/clearops-fde-phase-2/) | Completed |
| **Phase 3** | Enterprise Integration — DB, JWT RBAC, Idempotency & ERP Webhooks | [Repo](https://github.com/23f3000375/clearops-fde-phase-3) · [Live App](https://23f3000375.github.io/clearops-fde-phase-3/) | Completed |
| **Phase 4** | Permission-Aware Enterprise Policy RAG, Citations & Observability | [Repo](https://github.com/23f3000375/clearops-fde-phase-4) · [Live App](https://23f3000375.github.io/clearops-fde-phase-4/) | Completed |
| **Phase 5** | **Agentic Workflows — LangGraph, SQLite HITL Checkpoints & Memory** | **`clearops-fde-phase-5` (This Repository)** | **Completed** |
| **Phase 6** | Automated Evaluation Harness, Adversarial Red-Teaming & CI Gates | Upcoming Milestone | Planned |
| **Phase 7** | Production Hardening, SLOs, Canary Rollout & FDE Handover Runbook | Upcoming Milestone | Planned |

## Architecture: Stateful LangGraph StateMachine & HITL Checkpointing

Unlike fragile prompt-loop agents, ClearOps Phase 5 compiles a deterministic `StateGraph(AgentState)` backed by `langgraph-checkpoint-sqlite` (`SqliteSaver` in WAL mode) with `interrupt_before=["human_approval_gate"]`.

```mermaid
flowchart LR
    START(["START"]) --> N1["intake_and_extract (extract_invoice_fields)"]
    N1 --> N2["investigate_context (vendor + policy + AgentMemory)"]
    N2 --> N3["plan_and_route (risk_level & proposed_action)"]
    N3 -->|"LOW risk & <= INR 25,000 & verified & no memory hold"| N5["execute_action (ERP Payout / Vendor Notice)"]
    N3 -->|"MEDIUM/HIGH risk, > INR 25,000, missing GSTIN, duplicate, or Memory Hold"| N4["human_approval_gate (PAUSED in SQLite)"]
    N4 -->|"Resumed by APPROVER / ADMIN"| N5
    N5 --> END_NODE(["END"])
```

### Human-in-the-Loop (HITL) Pause & Resume Sequence

```mermaid
sequenceDiagram
    participant Sub as Submitter (JWT)
    participant API as FastAPI /api/v1/agent
    participant LG as LangGraph + SqliteSaver
    participant Mem as SQLite AgentMemory & ActionLog
    participant App as Approver / Admin (JWT)

    Sub->>API: POST /api/v1/agent/run (INR 88,500 or Flagged Vendor)
    API->>LG: graph.invoke(initial_state, thread_id)
    LG->>Mem: Lookup Vendor Master + Policy + recall_vendor_memories()
    LG-->>API: Paused at interrupt_before=["human_approval_gate"]
    API-->>Sub: 201 Created (status="WAITING_APPROVAL", thread_id)
    Sub->>API: POST /api/v1/agent/runs/{thread_id}/resume
    API-->>Sub: 403 Forbidden (RBAC Guard: requires APPROVER or ADMIN)
    App->>API: POST /api/v1/agent/runs/{thread_id}/resume (MODIFY_AND_APPROVE / REJECT)
    API->>LG: graph.update_state(...) + graph.invoke(None, thread_id)
    LG->>Mem: Write immutable ActionLog + optional AgentMemory rule
    API-->>App: 200 OK (status="COMPLETED" or "REJECTED")
```

## Structured Agent Tools, Guardrails & RBAC Safety Matrix

| Tool / Operation | Graph Node | Purpose & Deterministic Guardrails | RBAC Execution Policy |
| :--- | :--- | :--- | :--- |
| `extract_invoice_fields` | `intake_and_extract` | Parses JSON or messy free-text bills via `gemini-2.5-flash` (with deterministic regex parser in `DEMO_MODE=true`). | All authenticated roles |
| `lookup_vendor_and_duplicates` | `investigate_context` | Checks `Vendor` trust tier (`VERIFIED`, `WATCHLIST`, `FLAGGED`) and alphanumeric-normalized invoice numbers (`QSM-26-104` vs `QSM/26/104`). | Automated inside graph |
| `check_expense_policy` | `investigate_context` | Validates arithmetic (`subtotal + tax == amount`), 15-char Indian GSTIN (`POL-TAX-2026-V2 §2.1`), disallowed items, and `INR 25,000` Tier-1 fast-track ceiling. | Automated inside graph |
| `recall_agent_memory` | `investigate_context` | Queries SQLite `agent_memories` for vendor-specific or `GLOBAL` operational rules and manual-review holds. | Automated inside graph |
| `hitl_checkpoint_resume` | `human_approval_gate` | Resumes paused SQLite checkpoint with `APPROVE`, `MODIFY_AND_APPROVE` (amount/memo override), or `REJECT` + mandatory audit feedback. | **`APPROVER` & `ADMIN` only** (`403` for `SUBMITTER`, `409` on replay) |
| `dispatch_erp_payout` | `execute_action` | Books ERP payout voucher (`ERP-PAY-2026-XXXXXX`), updates vendor ledger history, and records immutable `ActionLog`. | Auto on `LOW` risk (`<= INR 25,000`), else requires HITL resume |
| `send_vendor_communication` | `execute_action` | Dispatches structured vendor `CLARIFICATION_HOLD` or `REJECTION` notice (`VND-MSG-XXXXXX`) and writes `ActionLog`. | Requires HITL confirmation |

### Production Reliability Controls
- **Loop & Recursion Ceiling**: Every run enforces `MAX_GRAPH_STEPS = 8` alongside LangGraph `recursion_limit` so cyclic retries can never run unbounded.
- **Thread-Safe SQLite Checkpointing**: `SqliteSaver` uses `check_same_thread=False`, `PRAGMA journal_mode=WAL;`, and a re-entrant `threading.RLock()` around `invoke`, `get_state`, and `update_state` so concurrent FastAPI workers never hit SQLite lock contention.
- **Row-Level Visibility Isolation**: `SUBMITTER` accounts can view only their own submitted threads and triggered actions; `APPROVER` and `ADMIN` accounts have org-wide audit visibility.

## Repository Structure

```text
clearops-fde-phase-5/
├── backend/
│   ├── app/
│   │   ├── __init__.py
│   │   ├── config.py             # Env settings (DATABASE_URL, CHECKPOINT_DB_PATH, JWT_SECRET, GEMINI_API_KEY, DEMO_MODE)
│   │   ├── database.py           # SQLAlchemy 2.0 setup (SQLite WAL default, PostgreSQL ready)
│   │   ├── models.py             # ORM tables: User, Vendor, WorkflowRun, AgentMemory, ActionLog
│   │   ├── schemas.py            # Strict Pydantic v2 request/response contracts
│   │   ├── auth.py               # Bcrypt + JWT auth and require_roles(...) RBAC dependency
│   │   ├── tools.py              # 5 structured agent tools with per-step latency & I/O telemetry
│   │   ├── memory.py             # Episodic vendor memory recall, persistence, and filtering
│   │   ├── graph.py              # LangGraph StateGraph + SqliteSaver + interrupt_before HITL resume
│   │   ├── samples.py            # 4 realistic end-to-end Indian & enterprise invoice scenarios
│   │   ├── seed.py               # Idempotent startup seeder (3 RBAC users, 4 vendors, 3 memories)
│   │   └── main.py               # FastAPI REST API (/auth, /agent/run, /resume, /memory, /actions)
│   ├── scripts/
│   │   └── verify_agent_workflows.py
│   ├── tests/
│   │   └── test_phase5.py        # 6 end-to-end pytest tests covering checkpoints, RBAC & memory
│   ├── requirements.txt
│   ├── .env.example
│   └── Dockerfile                # Non-root port 7860 container for Render / Hugging Face Spaces
├── docs/
│   └── assets/
│       └── phase5_langgraph_telemetry.png
├── frontend/
│   ├── index.html
│   ├── styles.css
│   └── app.js
├── index.html                    # Root GitHub Pages live workbench entrypoint
└── README.md
```

## Local Quickstart (100% Free-Tier Friendly)

```bash
cd backend
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# macOS / Linux:      source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env

# 1. Run the automated pytest verification suite (6/6 tests)
pytest -v

# 2. Run the CLI LangGraph checkpoint & memory verification harness
python scripts/verify_agent_workflows.py

# 3. Start the FastAPI server on http://localhost:8000
uvicorn app.main:app --reload --port 8000
```

Open `frontend/index.html` (or `http://localhost:8000/docs` for Swagger UI). By default, `DEMO_MODE=true` runs every LangGraph branch, SQLite checkpoint pause/resume, RBAC guard, and episodic memory recall deterministically without requiring an external API key. Set `GEMINI_API_KEY=...` and `DEMO_MODE=false` in `.env` to enable live **Google Gemini 2.5 Flash** unstructured extraction and rationale generation.

### Seeded Demo Accounts (Password: `demo123`)
- **Submitter**: `submitter@clearops.dev` (`SUBMITTER` — can launch runs and view own threads; blocked `403` from HITL resume & memory writes)
- **Approver**: `approver@clearops.dev` (`APPROVER` — full org visibility, HITL resume/modify/reject, and vendor memory management)
- **Admin**: `admin@clearops.dev` (`ADMIN` — full org visibility, HITL escalation approvals, memory management, and audit logs)

## 4 FDE Verification Walkthroughs

1. **Autonomous Low-Risk Fast-Track (`Scenario 1`)**: Run *Apex CloudWorks `#ACW-2026-812` (`INR 18,880`)* -> Verified GSTIN `29AABCA8472K1Z8`, zero duplicates, `<= INR 25,000` -> Routes directly from `plan_and_route` to `execute_action` and books an `ERP-PAY-2026-*` voucher (`COMPLETED`).
2. **HITL Checkpoint Pause, `SUBMITTER` 403 Block & `MODIFY_AND_APPROVE` (`Scenario 2`)**: Run *Apex CloudWorks `#ACW-2026-905` (`INR 88,500`)* -> Exceeds `INR 25,000` ceiling -> Pauses at `human_approval_gate` (`WAITING_APPROVAL`). Switch to `Submitter` in **Human Approval Inbox (HITL)** and click **Verify 403 RBAC Block** (`HTTP 403`). Switch to `Approver`, override payout amount to `78000`, and click **Modify & Approve Payout** -> Resumes from SQLite checkpoint and books `INR 78,000` voucher.
3. **Flagged Vendor + Normalized Duplicate & Memory Recall (`Scenario 3`)**: Run *QuickScale Media `#QSM-26-104`* -> Matches historical paid `QSM/26/104` AND recalls `RISK_ALERT` from `AgentMemory` -> Classifies `HIGH` risk and pauses. Click **Reject & Notify Vendor** with memory persistence enabled -> Dispatches `REJECTION` notice (`VND-MSG-*`) and writes `[REJECT]` feedback to `AgentMemory`.
4. **Dynamic Episodic Memory Test (`BluSmart INR 6,490`)**: Open **Agent Memory**, save the pre-filled **BluSmart Corporate Mobility** manual-review hold rule, then click **One-Click FDE Test: Load BluSmart INR 6,490 Bill in Run Tab** and run the agent -> Even though `INR 6,490 <= INR 25,000` with a valid GSTIN, the newly recalled `AgentMemory` hold elevates risk to `MEDIUM` and pauses the workflow at `human_approval_gate`!

## License

MIT License. Built as Phase 5 of the ClearOps 7-Week Forward Deployed Engineering (FDE) Enterprise AI series.
