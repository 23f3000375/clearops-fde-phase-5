"""End-to-end pytest suite verifying ClearOps Phase 5 LangGraph state machine, SQLite checkpoint HITL pause/resume, RBAC, and Episodic Memory."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest

# Isolated temporary SQLite DBs for deterministic test runs
_TMP_DIR = tempfile.mkdtemp(prefix="clearops_p5_test_")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP_DIR) / 'test_app.db'}"
os.environ["CHECKPOINT_DB_PATH"] = str(Path(_TMP_DIR) / "test_checkpoints.sqlite")
os.environ["DEMO_MODE"] = "true"

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


@pytest.fixture(scope="module")
def client() -> TestClient:
    with TestClient(app) as c:
        yield c


def _auth_header(client: TestClient, email: str, password: str = "demo123") -> dict:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_health_and_samples(client: TestClient) -> None:
    h = client.get("/health")
    assert h.status_code == 200
    body = h.json()
    assert body["status"] == "ok"
    assert body["orchestrator"] == "langgraph-stategraph-sqlitesaver"
    assert body["seeded_vendors"] >= 4
    assert body["active_memories"] >= 3

    sub_hdr = _auth_header(client, "submitter@clearops.dev")
    samples = client.get("/api/v1/agent/samples", headers=sub_hdr)
    assert samples.status_code == 200
    assert len(samples.json()) == 4


def test_scenario1_low_risk_autonomous_payout(client: TestClient) -> None:
    """Scenario 1 (<= INR 25,000, verified vendor, valid GSTIN) completes autonomously without HITL pause."""
    sub_hdr = _auth_header(client, "submitter@clearops.dev")
    resp = client.post(
        "/api/v1/agent/run",
        headers=sub_hdr,
        json={"scenario_id": "scenario_low_risk_auto"},
    )
    assert resp.status_code == 201, resp.text
    run = resp.json()
    assert run["status"] == "COMPLETED"
    assert run["risk_level"] == "LOW"
    assert run["current_node"] == "END"
    assert run["checkpoint_next_nodes"] == []
    assert run["final_result"]["action_executed"] == "DISPATCH_ERP_PAYOUT"
    assert run["final_result"]["reference"].startswith("ERP-PAY-")
    tool_names = [s["tool_name"] for s in run["step_logs"]]
    assert "extract_invoice_fields" in tool_names
    assert "lookup_vendor_and_duplicates" in tool_names
    assert "check_expense_policy" in tool_names
    assert "recall_agent_memory" in tool_names
    assert "dispatch_erp_payout" in tool_names


def test_scenario2_high_value_hitl_pause_rbac_and_modify_approve(client: TestClient) -> None:
    """Scenario 2 (INR 88,500 > INR 25,000) pauses at human_approval_gate; SUBMITTER gets 403 on resume; APPROVER modifies & approves."""
    sub_hdr = _auth_header(client, "submitter@clearops.dev")
    app_hdr = _auth_header(client, "approver@clearops.dev")

    resp = client.post(
        "/api/v1/agent/run",
        headers=sub_hdr,
        json={"scenario_id": "scenario_high_value_hitl"},
    )
    assert resp.status_code == 201, resp.text
    paused = resp.json()
    thread_id = paused["thread_id"]
    assert paused["status"] == "WAITING_APPROVAL"
    assert paused["current_node"] == "human_approval_gate"
    assert paused["risk_level"] == "MEDIUM"
    assert "human_approval_gate" in paused["checkpoint_next_nodes"]

    # RBAC Guard: SUBMITTER cannot approve/resume their own or any paused thread
    forbidden = client.post(
        f"/api/v1/agent/runs/{thread_id}/resume",
        headers=sub_hdr,
        json={
            "decision": "APPROVE",
            "feedback": "Trying to self-approve high-value GPU bill",
        },
    )
    assert forbidden.status_code == 403

    # APPROVER resumes with MODIFY_AND_APPROVE (caps payout at INR 78,000)
    resumed = client.post(
        f"/api/v1/agent/runs/{thread_id}/resume",
        headers=app_hdr,
        json={
            "decision": "MODIFY_AND_APPROVE",
            "modified_amount": 78000.00,
            "modified_note": "Approved capped Q1 GPU pilot allocation (INR 78,000).",
            "feedback": "Capped GPU cluster spend to Q1 pre-approved budget.",
            "save_to_memory": False,
        },
    )
    assert resumed.status_code == 200, resumed.text
    done = resumed.json()
    assert done["status"] == "COMPLETED"
    assert done["human_decision"] == "MODIFY_AND_APPROVE"
    assert done["decided_by_email"] == "approver@clearops.dev"
    assert done["final_result"]["action_executed"] == "DISPATCH_ERP_PAYOUT"
    assert done["final_result"]["payload"]["approved_payout_amount"] == 78000.00

    # Double-resume conflict check (409)
    replay = client.post(
        f"/api/v1/agent/runs/{thread_id}/resume",
        headers=app_hdr,
        json={"decision": "APPROVE", "feedback": "Duplicate resume attempt"},
    )
    assert replay.status_code == 409


def test_scenario3_flagged_duplicate_memory_recall_and_reject(client: TestClient) -> None:
    """Scenario 3 (QuickScale Media FLAGGED + duplicate QSM-26-104 vs QSM/26/104) recalls memory, pauses, and logs rejection + memory."""
    sub_hdr = _auth_header(client, "submitter@clearops.dev")
    adm_hdr = _auth_header(client, "admin@clearops.dev")

    resp = client.post(
        "/api/v1/agent/run",
        headers=sub_hdr,
        json={"scenario_id": "scenario_flagged_duplicate"},
    )
    assert resp.status_code == 201
    run = resp.json()
    assert run["status"] == "WAITING_APPROVAL"
    assert run["risk_level"] == "HIGH"
    assert run["vendor_check"]["duplicate_suspected"] is True
    assert len(run["recalled_memories"]) >= 1

    rej = client.post(
        f"/api/v1/agent/runs/{run['thread_id']}/resume",
        headers=adm_hdr,
        json={
            "decision": "REJECT",
            "feedback": "Confirmed duplicate of QSM/26/104 paid in prior cycle; block payout and notify vendor.",
            "save_to_memory": True,
        },
    )
    assert rej.status_code == 200
    rej_body = rej.json()
    assert rej_body["status"] == "REJECTED"
    assert rej_body["final_result"]["action_executed"] == "SEND_VENDOR_COMMUNICATION"
    assert rej_body["final_result"]["payload"]["notice_kind"] == "REJECTION"


def test_scenario4_missing_gstin_policy_violation_and_clarification_notice(client: TestClient) -> None:
    """Scenario 4 (GST charged without 15-char GSTIN) triggers HIGH risk pause and dispatches clarification hold on APPROVE."""
    adm_hdr = _auth_header(client, "admin@clearops.dev")
    sub_hdr = _auth_header(client, "submitter@clearops.dev")

    # Run as ADMIN to also verify SUBMITTER row-level visibility isolation
    adm_run = client.post(
        "/api/v1/agent/run",
        headers=adm_hdr,
        json={"scenario_id": "scenario_policy_missing_gstin"},
    )
    assert adm_run.status_code == 201
    paused = adm_run.json()
    assert paused["status"] == "WAITING_APPROVAL"
    assert paused["risk_level"] == "HIGH"
    assert paused["policy_check"]["policy_compliant"] is False

    # SUBMITTER cannot view ADMIN's thread
    sub_peek = client.get(f"/api/v1/agent/runs/{paused['thread_id']}", headers=sub_hdr)
    assert sub_peek.status_code == 403

    # ADMIN approves dispatching the vendor GSTIN clarification hold notice
    resumed = client.post(
        f"/api/v1/agent/runs/{paused['thread_id']}/resume",
        headers=adm_hdr,
        json={
            "decision": "APPROVE",
            "feedback": "Send official GSTIN clarification hold notice before releasing funds.",
            "save_to_memory": False,
        },
    )
    assert resumed.status_code == 200
    assert resumed.json()["status"] == "COMPLETED"
    assert resumed.json()["final_result"]["action_executed"] == "SEND_VENDOR_COMMUNICATION"
    assert resumed.json()["final_result"]["payload"]["notice_kind"] == "CLARIFICATION_HOLD"


def test_dynamic_episodic_memory_alters_future_agent_routing(client: TestClient) -> None:
    """Adding a vendor AgentMemory rule causes an otherwise low-risk verified invoice (INR 6,490) to pause for HITL review!"""
    sub_hdr = _auth_header(client, "submitter@clearops.dev")
    app_hdr = _auth_header(client, "approver@clearops.dev")

    blusmart_payload = (
        "Vendor: BluSmart Corporate Mobility\n"
        "Invoice No: BLU-9955\n"
        "Date: 2026-12-15\n"
        "Category: GROUND_TRANSPORT\n"
        "GSTIN: 29AABCB9912K1Z2\n"
        "Subtotal: INR 5500.00\n"
        "GST: INR 990.00\n"
        "Total Payable: INR 6490.00\n"
        "Notes: Airport client executive fleet transfers"
    )

    # 1. Before memory rule: BluSmart INR 6,490 is LOW risk and auto-executes!
    r1 = client.post("/api/v1/agent/run", headers=sub_hdr, json={"raw_input": blusmart_payload})
    assert r1.status_code == 201
    assert r1.json()["status"] == "COMPLETED"
    assert r1.json()["risk_level"] == "LOW"

    # 2. Approver adds an episodic AgentMemory rule requiring manual trip-sheet review for BluSmart
    mem_resp = client.post(
        "/api/v1/memory",
        headers=app_hdr,
        json={
            "vendor_name": "BluSmart Corporate Mobility",
            "memory_type": "VENDOR_RULE",
            "require_manual_review": True,
            "note": "Dec 2026 Audit Hold: Pause all BluSmart Corporate Mobility bills to verify passenger trip manifest.",
        },
    )
    assert mem_resp.status_code == 201
    mem_id = mem_resp.json()["id"]

    # 3. Next BluSmart invoice (new invoice number BLU-9956, same low INR 6,490) recalls the memory and PAUSES!
    r2 = client.post(
        "/api/v1/agent/run",
        headers=sub_hdr,
        json={"raw_input": blusmart_payload.replace("BLU-9955", "BLU-9956")},
    )
    assert r2.status_code == 201
    r2_body = r2.json()
    assert r2_body["status"] == "WAITING_APPROVAL"
    assert r2_body["risk_level"] == "MEDIUM"
    assert any("BluSmart" in m["vendor_name"] for m in r2_body["recalled_memories"])

    # Clean up added memory rule & verify ActionLog endpoint
    del_resp = client.delete(f"/api/v1/memory/{mem_id}", headers=app_hdr)
    assert del_resp.status_code == 200

    actions = client.get("/api/v1/actions", headers=app_hdr)
    assert actions.status_code == 200
    assert len(actions.json()) >= 4
