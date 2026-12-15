"""CLI verification harness for ClearOps Phase 5 LangGraph Agentic Workflows, SQLite Checkpoints, RBAC & Memory."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="clearops_p5_verify_")
os.environ["DATABASE_URL"] = f"sqlite:///{Path(_TMP) / 'verify_app.db'}"
os.environ["CHECKPOINT_DB_PATH"] = str(Path(_TMP) / "verify_checkpoints.sqlite")
os.environ["DEMO_MODE"] = "true"

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _login(client: TestClient, email: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"email": email, "password": "demo123"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def run_verification() -> list[dict]:
    records: list[dict] = []
    with TestClient(app) as client:
        sub = _login(client, "submitter@clearops.dev")
        apr = _login(client, "approver@clearops.dev")
        adm = _login(client, "admin@clearops.dev")

        # 1. Scenario 1: Low-risk auto-approve
        r1 = client.post("/api/v1/agent/run", headers=sub, json={"scenario_id": "scenario_low_risk_auto"}).json()
        assert r1["status"] == "COMPLETED" and r1["risk_level"] == "LOW"
        records.append({
            "label": "S1: Verified <=25k\n(Auto ERP Payout)",
            "risk": r1["risk_level"],
            "steps": r1["step_count"],
            "latency_ms": r1["total_duration_ms"],
            "memories": len(r1["recalled_memories"]),
            "outcome": "AUTO_COMPLETED",
        })

        # 2. Scenario 2: High-value HITL pause -> RBAC 403 -> Modify & Approve
        r2_p = client.post("/api/v1/agent/run", headers=sub, json={"scenario_id": "scenario_high_value_hitl"}).json()
        assert r2_p["status"] == "WAITING_APPROVAL"
        rbac_code = client.post(
            f"/api/v1/agent/runs/{r2_p['thread_id']}/resume",
            headers=sub,
            json={"decision": "APPROVE", "feedback": "Self-approve attempt"},
        ).status_code
        assert rbac_code == 403
        r2 = client.post(
            f"/api/v1/agent/runs/{r2_p['thread_id']}/resume",
            headers=apr,
            json={
                "decision": "MODIFY_AND_APPROVE",
                "modified_amount": 78000.0,
                "modified_note": "Capped GPU pilot budget",
                "feedback": "Approved capped Q1 GPU spend (INR 78,000).",
                "save_to_memory": False,
            },
        ).json()
        assert r2["status"] == "COMPLETED"
        records.append({
            "label": "S2: High-Value 88.5k\n(HITL Modify->78k)",
            "risk": r2["risk_level"],
            "steps": r2["step_count"],
            "latency_ms": r2["total_duration_ms"],
            "memories": len(r2["recalled_memories"]),
            "outcome": "HITL_MODIFIED",
        })

        # 3. Scenario 3: Flagged duplicate + Memory recall -> Reject + Memory write
        r3_p = client.post("/api/v1/agent/run", headers=sub, json={"scenario_id": "scenario_flagged_duplicate"}).json()
        assert r3_p["status"] == "WAITING_APPROVAL" and r3_p["vendor_check"]["duplicate_suspected"] is True
        r3 = client.post(
            f"/api/v1/agent/runs/{r3_p['thread_id']}/resume",
            headers=adm,
            json={
                "decision": "REJECT",
                "feedback": "Duplicate of QSM/26/104 blocked; vendor notified.",
                "save_to_memory": True,
            },
        ).json()
        assert r3["status"] == "REJECTED"
        records.append({
            "label": "S3: Flagged Duplicate\n(HITL Reject+Mem)",
            "risk": r3["risk_level"],
            "steps": r3["step_count"],
            "latency_ms": r3["total_duration_ms"],
            "memories": len(r3["recalled_memories"]),
            "outcome": "HITL_REJECTED",
        })

        # 4. Scenario 4: Missing GSTIN policy breach -> Approve vendor hold notice
        r4_p = client.post("/api/v1/agent/run", headers=sub, json={"scenario_id": "scenario_policy_missing_gstin"}).json()
        assert r4_p["status"] == "WAITING_APPROVAL"
        r4 = client.post(
            f"/api/v1/agent/runs/{r4_p['thread_id']}/resume",
            headers=apr,
            json={
                "decision": "APPROVE",
                "feedback": "Send official GSTIN clarification hold notice.",
                "save_to_memory": False,
            },
        ).json()
        assert r4["status"] == "COMPLETED"
        records.append({
            "label": "S4: Missing GSTIN\n(HITL Hold Notice)",
            "risk": r4["risk_level"],
            "steps": r4["step_count"],
            "latency_ms": r4["total_duration_ms"],
            "memories": len(r4["recalled_memories"]),
            "outcome": "HITL_HOLD_NOTICE",
        })

        # 5. Dynamic Memory Recall Test: BluSmart INR 6,490 flips from AUTO -> HITL PAUSE after memory rule!
        blu_bill = (
            "Vendor: BluSmart Corporate Mobility\nInvoice No: BLU-9981\nDate: 2026-12-15\n"
            "Category: GROUND_TRANSPORT\nGSTIN: 29AABCB9912K1Z2\nSubtotal: INR 5500.00\n"
            "GST: INR 990.00\nTotal Payable: INR 6490.00\nNotes: Airport EV transfer"
        )
        client.post(
            "/api/v1/memory",
            headers=apr,
            json={
                "vendor_name": "BluSmart Corporate Mobility",
                "memory_type": "VENDOR_RULE",
                "require_manual_review": True,
                "note": "Audit Hold: Verify trip manifest on all BluSmart bills.",
            },
        )
        r5 = client.post("/api/v1/agent/run", headers=sub, json={"raw_input": blu_bill}).json()
        assert r5["status"] == "WAITING_APPROVAL" and r5["risk_level"] == "MEDIUM"
        records.append({
            "label": "S5: BluSmart 6.49k\n(New Memory->Pause)",
            "risk": r5["risk_level"],
            "steps": r5["step_count"],
            "latency_ms": r5["total_duration_ms"],
            "memories": len(r5["recalled_memories"]),
            "outcome": "PAUSED_BY_MEMORY",
        })

    print("ALL 5 LANGGRAPH + SQLITE CHECKPOINT + RBAC + MEMORY PROBES VERIFIED:")
    for rec in records:
        print(f"  - {rec['label'].replace(chr(10), ' ')} | risk={rec['risk']} | steps={rec['steps']} | {rec['latency_ms']:.2f} ms | outcome={rec['outcome']}")
    return records


if __name__ == "__main__":
    run_verification()
