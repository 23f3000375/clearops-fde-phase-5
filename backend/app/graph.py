"""LangGraph StateGraph with persistent SQLite checkpointing (`SqliteSaver`) & true HITL pause/resume.

Graph Topology:
  START
    -> intake_and_extract     (Tool: extract_invoice_fields)
    -> investigate_context    (Tools: lookup_vendor_and_duplicates, check_expense_policy + AgentMemory recall)
    -> plan_and_route         (Evaluates risk_level & drafts proposed_action with Gemini / deterministic planner)
    -> Conditional Edge:
         * LOW risk + <= INR 25,000 + policy compliant + verified vendor + no memory hold -> execute_action
         * Otherwise -> human_approval_gate [PAUSED via `interrupt_before=["human_approval_gate"]`]
    -> human_approval_gate    (Resumed by APPROVER / ADMIN with APPROVE, MODIFY_AND_APPROVE, or REJECT)
    -> execute_action         (Tools: dispatch_erp_payout or send_vendor_communication + optional AgentMemory write)
  END
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Literal, Optional, Tuple, TypedDict

import httpx
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .database import SessionLocal
from .memory import recall_vendor_memories, save_vendor_memory
from .models import WorkflowRun
from .tools import (
    check_expense_policy,
    dispatch_erp_payout,
    extract_invoice_fields,
    lookup_vendor_and_duplicates,
    send_vendor_communication,
)


class AgentState(TypedDict, total=False):
    thread_id: str
    submitted_by: str
    submitted_role: str
    raw_input: str
    extracted_invoice: Dict[str, Any]
    vendor_check: Dict[str, Any]
    policy_check: Dict[str, Any]
    recalled_memories: List[Dict[str, Any]]
    risk_level: Literal["LOW", "MEDIUM", "HIGH"]
    proposed_action: Dict[str, Any]
    human_decision: Optional[str]
    human_feedback: Optional[str]
    decided_by_email: Optional[str]
    decided_by_role: Optional[str]
    save_feedback_to_memory: bool
    final_result: Dict[str, Any]
    step_logs: List[Dict[str, Any]]
    step_count: int


_GRAPH_LOCK = threading.RLock()
_COMPILED_GRAPH: Any = None


def _generate_planner_justification(
    extracted: Dict[str, Any],
    vendor_check: Dict[str, Any],
    policy_check: Dict[str, Any],
    memories: List[Dict[str, Any]],
    risk_level: str,
    recommended_tool: str,
) -> str:
    """Use Gemini 2.5 Flash if configured (and DEMO_MODE=false), else crisp deterministic rationale."""
    v_name = extracted.get("vendor_name", "Vendor")
    inv_no = extracted.get("invoice_number", "INV")
    amt = float(extracted.get("amount") or 0.0)
    cur = extracted.get("currency", "INR")

    if settings.gemini_api_key and not settings.demo_mode:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
        prompt = (
            "Write a concise 2-sentence finance operations rationale explaining why this invoice was "
            f"classified as {risk_level} risk and why '{recommended_tool}' is proposed.\n"
            f"Invoice: {json.dumps(extracted)}\nVendor Check: {json.dumps(vendor_check)}\n"
            f"Policy Check: {json.dumps(policy_check)}\nMemories: {json.dumps(memories)}"
        )
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(
                    url,
                    params={"key": settings.gemini_api_key},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.1},
                    },
                )
            if resp.status_code == 200:
                cands = resp.json().get("candidates") or []
                if cands:
                    out = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", [])).strip()
                    if out:
                        return out
        except Exception:
            pass

    reasons: List[str] = []
    if vendor_check.get("duplicate_suspected"):
        reasons.append(f"suspected duplicate ({vendor_check.get('duplicate_reference')})")
    if vendor_check.get("trust_tier") == "FLAGGED":
        reasons.append("vendor is marked FLAGGED in Vendor Master")
    if not policy_check.get("policy_compliant"):
        reasons.extend(policy_check.get("violations", []))
    if not policy_check.get("within_auto_limit"):
        reasons.append(
            f"gross total {cur} {amt:,.2f} exceeds INR {settings.auto_approve_ceiling_inr:,.0f} autonomous fast-track limit"
        )
    mem_holds = [m["note"] for m in memories if m.get("require_manual_review")]
    if mem_holds:
        reasons.append(f"recalled AgentMemory rule requires manual review ('{mem_holds[0][:90]}')")

    if not reasons:
        return (
            f"Verified supplier {v_name} (#{inv_no}, {cur} {amt:,.2f}) passed 15-char GSTIN validation, "
            f"duplicate history checks, and Tier-1 spend policy caps; safe for autonomous ERP payout."
        )
    return f"Classified {risk_level} risk for {v_name} (#{inv_no}): " + "; ".join(reasons) + "."


# ---------------------------------------------------------------------------
# LangGraph Node Functions
# ---------------------------------------------------------------------------
def node_intake_and_extract(state: AgentState) -> Dict[str, Any]:
    step_num = int(state.get("step_count") or 0) + 1
    if step_num > settings.max_graph_steps:
        raise RuntimeError("Exceeded MAX_GRAPH_STEPS guardrail.")

    extracted, step_log = extract_invoice_fields(
        raw_input=state.get("raw_input", ""),
        step_number=step_num,
        node_name="intake_and_extract",
    )
    logs = list(state.get("step_logs") or [])
    logs.append(step_log)
    return {
        "extracted_invoice": extracted,
        "step_logs": logs,
        "step_count": step_num,
    }


def node_investigate_context(state: AgentState) -> Dict[str, Any]:
    step_num = int(state.get("step_count") or 0)
    extracted = state.get("extracted_invoice") or {}
    logs = list(state.get("step_logs") or [])

    db: Session = SessionLocal()
    try:
        step_num += 1
        vendor_check, v_log = lookup_vendor_and_duplicates(
            db=db,
            extracted_invoice=extracted,
            current_thread_id=state["thread_id"],
            step_number=step_num,
            node_name="investigate_context",
        )
        logs.append(v_log)

        step_num += 1
        policy_check, p_log = check_expense_policy(
            extracted_invoice=extracted,
            step_number=step_num,
            node_name="investigate_context",
        )
        logs.append(p_log)

        t_mem = time.perf_counter()
        step_num += 1
        memories = recall_vendor_memories(db=db, vendor_name=extracted.get("vendor_name"))
        mem_dt = round(max(0.2, (time.perf_counter() - t_mem) * 1000.0), 2)
        logs.append(
            {
                "step_number": step_num,
                "node_name": "investigate_context",
                "tool_name": "recall_agent_memory",
                "status": "OK",
                "input_summary": f"vendor='{extracted.get('vendor_name')}' (+ GLOBAL rules)",
                "output_summary": (
                    f"Recalled {len(memories)} memory note(s)"
                    + (f": '{memories[0]['note'][:110]}'" if memories else " (no prior holds)")
                ),
                "duration_ms": mem_dt,
            }
        )
    finally:
        db.close()

    return {
        "vendor_check": vendor_check,
        "policy_check": policy_check,
        "recalled_memories": memories,
        "step_logs": logs,
        "step_count": step_num,
    }


def node_plan_and_route(state: AgentState) -> Dict[str, Any]:
    t0 = time.perf_counter()
    step_num = int(state.get("step_count") or 0) + 1
    extracted = state.get("extracted_invoice") or {}
    vendor_check = state.get("vendor_check") or {}
    policy_check = state.get("policy_check") or {}
    memories = state.get("recalled_memories") or []
    logs = list(state.get("step_logs") or [])

    dup = bool(vendor_check.get("duplicate_suspected"))
    trust_tier = vendor_check.get("trust_tier", "UNREGISTERED")
    compliant = bool(policy_check.get("policy_compliant"))
    within_auto = bool(policy_check.get("within_auto_limit"))
    memory_hold = any(bool(m.get("require_manual_review")) for m in memories)

    if dup or trust_tier == "FLAGGED" or not compliant:
        risk_level: Literal["LOW", "MEDIUM", "HIGH"] = "HIGH"
    elif not within_auto or trust_tier != "VERIFIED" or memory_hold:
        risk_level = "MEDIUM"
    else:
        risk_level = "LOW"

    v_name = extracted.get("vendor_name", "Vendor")
    inv_no = extracted.get("invoice_number", "INV")
    amt = float(extracted.get("amount") or 0.0)
    cur = extracted.get("currency", "INR")

    if not compliant or dup:
        recommended_tool = "send_vendor_communication"
        issue_detail = (
            vendor_check.get("duplicate_reference")
            if dup
            else "; ".join(policy_check.get("violations") or ["Policy discrepancy"])
        )
        proposed_action = {
            "tool_to_execute": "send_vendor_communication",
            "action_label": "Place Hold & Send Vendor Clarification Notice",
            "payout_amount": amt,
            "currency": cur,
            "email_subject": f"Action Required: Hold on Invoice #{inv_no} ({v_name})",
            "note": f"Payment paused pending resolution: {issue_detail}",
            "requires_human_gate": True,
        }
    else:
        recommended_tool = "dispatch_erp_payout"
        proposed_action = {
            "tool_to_execute": "dispatch_erp_payout",
            "action_label": "Execute ERP Payout Voucher",
            "payout_amount": amt,
            "currency": cur,
            "email_subject": f"Remittance Advice: Invoice #{inv_no}",
            "note": f"Verified payout for {v_name} (#{inv_no}) — {cur} {amt:,.2f}.",
            "requires_human_gate": risk_level != "LOW",
        }

    rationale = _generate_planner_justification(
        extracted=extracted,
        vendor_check=vendor_check,
        policy_check=policy_check,
        memories=memories,
        risk_level=risk_level,
        recommended_tool=recommended_tool,
    )
    proposed_action["justification"] = rationale

    dt_ms = round(max(0.3, (time.perf_counter() - t0) * 1000.0), 2)
    gate_target = "AUTO -> execute_action" if risk_level == "LOW" else "PAUSE -> human_approval_gate"
    logs.append(
        {
            "step_number": step_num,
            "node_name": "plan_and_route",
            "tool_name": "risk_planner",
            "status": "OK",
            "input_summary": f"compliant={compliant}, dup={dup}, trust={trust_tier}, mem_hold={memory_hold}",
            "output_summary": f"risk_level={risk_level} | route={gate_target} | proposed={recommended_tool}",
            "duration_ms": dt_ms,
        }
    )

    return {
        "risk_level": risk_level,
        "proposed_action": proposed_action,
        "step_logs": logs,
        "step_count": step_num,
    }


def _route_after_plan(state: AgentState) -> Literal["execute_action", "human_approval_gate"]:
    proposed = state.get("proposed_action") or {}
    if state.get("risk_level") == "LOW" and not proposed.get("requires_human_gate", True):
        return "execute_action"
    return "human_approval_gate"


def node_human_approval_gate(state: AgentState) -> Dict[str, Any]:
    """Executed upon resume after human APPROVER/ADMIN updates checkpointed state."""
    t0 = time.perf_counter()
    step_num = int(state.get("step_count") or 0) + 1
    decision = state.get("human_decision") or "APPROVE"
    reviewer = state.get("decided_by_email") or "approver@clearops.dev"
    feedback = state.get("human_feedback") or ""
    logs = list(state.get("step_logs") or [])

    dt_ms = round(max(0.2, (time.perf_counter() - t0) * 1000.0), 2)
    logs.append(
        {
            "step_number": step_num,
            "node_name": "human_approval_gate",
            "tool_name": "hitl_checkpoint_resume",
            "status": "OK",
            "input_summary": f"Resumed from SQLite checkpoint by {reviewer}",
            "output_summary": f"Decision={decision} | Feedback='{feedback[:120]}'",
            "duration_ms": dt_ms,
        }
    )
    return {"step_logs": logs, "step_count": step_num}


def node_execute_action(state: AgentState) -> Dict[str, Any]:
    """Final execution node dispatching ERP payout or vendor notice and saving reusable memory."""
    step_num = int(state.get("step_count") or 0) + 1
    extracted = state.get("extracted_invoice") or {}
    proposed = state.get("proposed_action") or {}
    human_decision = state.get("human_decision")
    feedback = (state.get("human_feedback") or "").strip()
    submitter = state.get("submitted_by") or "submitter@clearops.dev"
    approver = state.get("decided_by_email") or "system-auto@clearops.dev"
    approver_role = state.get("decided_by_role") or "SYSTEM"
    logs = list(state.get("step_logs") or [])

    db: Session = SessionLocal()
    try:
        if human_decision == "REJECT":
            res_obj, act_log = send_vendor_communication(
                db=db,
                thread_id=state["thread_id"],
                extracted_invoice=extracted,
                notice_kind="REJECTION",
                subject=f"Invoice #{extracted.get('invoice_number')} Rejected by ClearOps Finance",
                message_body=feedback or proposed.get("note", "Rejected during HITL review."),
                triggered_by_email=submitter,
                approved_by_email=approver,
                step_number=step_num,
                node_name="execute_action",
            )
            res_obj["workflow_outcome"] = "REJECTED"
            logs.append(act_log)
        else:
            tool_choice = proposed.get("tool_to_execute", "dispatch_erp_payout")
            # If a human explicitly approved/modified a paused workflow, honor ERP payout unless it's a vendor hold notice they kept
            if human_decision in ("APPROVE", "MODIFY_AND_APPROVE") and tool_choice == "dispatch_erp_payout":
                payout_amt = float(proposed.get("payout_amount") or extracted.get("amount") or 0.0)
                memo = str(proposed.get("note") or feedback or "Approved payout")
                res_obj, act_log = dispatch_erp_payout(
                    db=db,
                    thread_id=state["thread_id"],
                    extracted_invoice=extracted,
                    payout_amount=payout_amt,
                    triggered_by_email=submitter,
                    approved_by_email=approver,
                    memo=memo,
                    step_number=step_num,
                    node_name="execute_action",
                )
                res_obj["workflow_outcome"] = "COMPLETED"
                logs.append(act_log)
            elif human_decision in ("APPROVE", "MODIFY_AND_APPROVE") and tool_choice == "send_vendor_communication":
                # Approver approved sending the drafted vendor hold / GSTIN correction communication
                res_obj, act_log = send_vendor_communication(
                    db=db,
                    thread_id=state["thread_id"],
                    extracted_invoice=extracted,
                    notice_kind="CLARIFICATION_HOLD",
                    subject=str(proposed.get("email_subject") or "Invoice Clarification Required"),
                    message_body=str(proposed.get("note") or feedback),
                    triggered_by_email=submitter,
                    approved_by_email=approver,
                    step_number=step_num,
                    node_name="execute_action",
                )
                res_obj["workflow_outcome"] = "COMPLETED"
                logs.append(act_log)
            else:
                # Autonomous LOW-risk execution
                payout_amt = float(proposed.get("payout_amount") or extracted.get("amount") or 0.0)
                res_obj, act_log = dispatch_erp_payout(
                    db=db,
                    thread_id=state["thread_id"],
                    extracted_invoice=extracted,
                    payout_amount=payout_amt,
                    triggered_by_email=submitter,
                    approved_by_email="system-auto@clearops.dev",
                    memo=str(proposed.get("justification") or "Autonomous Tier-1 payout"),
                    step_number=step_num,
                    node_name="execute_action",
                )
                res_obj["workflow_outcome"] = "COMPLETED"
                logs.append(act_log)

        # Persist long-term episodic memory if reviewer opted in with feedback
        if human_decision and feedback and state.get("save_feedback_to_memory", False):
            v_name = str(extracted.get("vendor_name") or "GLOBAL")
            mem_row = save_vendor_memory(
                db=db,
                vendor_name=v_name,
                note=f"[{human_decision}] {feedback}",
                created_by_email=approver,
                created_by_role=approver_role,
                memory_type="HUMAN_FEEDBACK",
                require_manual_review=(human_decision == "REJECT"),
                source_thread_id=state["thread_id"],
            )
            step_num += 1
            logs.append(
                {
                    "step_number": step_num,
                    "node_name": "execute_action",
                    "tool_name": "save_agent_memory",
                    "status": "OK",
                    "input_summary": f"vendor='{v_name}', decision={human_decision}",
                    "output_summary": f"Saved AgentMemory #{mem_row.id} for future runs on '{v_name}'.",
                    "duration_ms": 0.6,
                }
            )
    finally:
        db.close()

    return {
        "final_result": res_obj,
        "step_logs": logs,
        "step_count": step_num,
    }


def get_compiled_agent_graph() -> Any:
    """Singleton thread-safe builder for the compiled LangGraph StateGraph + SqliteSaver."""
    global _COMPILED_GRAPH
    with _GRAPH_LOCK:
        if _COMPILED_GRAPH is not None:
            return _COMPILED_GRAPH

        conn = sqlite3.connect(settings.checkpoint_db_path, check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL;")
        checkpointer = SqliteSaver(conn)
        checkpointer.setup()

        builder = StateGraph(AgentState)
        builder.add_node("intake_and_extract", node_intake_and_extract)
        builder.add_node("investigate_context", node_investigate_context)
        builder.add_node("plan_and_route", node_plan_and_route)
        builder.add_node("human_approval_gate", node_human_approval_gate)
        builder.add_node("execute_action", node_execute_action)

        builder.add_edge(START, "intake_and_extract")
        builder.add_edge("intake_and_extract", "investigate_context")
        builder.add_edge("investigate_context", "plan_and_route")
        builder.add_conditional_edges(
            "plan_and_route",
            _route_after_plan,
            {
                "execute_action": "execute_action",
                "human_approval_gate": "human_approval_gate",
            },
        )
        builder.add_edge("human_approval_gate", "execute_action")
        builder.add_edge("execute_action", END)

        _COMPILED_GRAPH = builder.compile(
            checkpointer=checkpointer,
            interrupt_before=["human_approval_gate"],
        )
        return _COMPILED_GRAPH


def _sync_state_to_workflow_run(
    db: Session,
    run_row: WorkflowRun,
    values: Dict[str, Any],
    next_nodes: List[str],
    elapsed_delta_ms: float,
) -> WorkflowRun:
    extracted = values.get("extracted_invoice") or {}
    step_logs = values.get("step_logs") or []
    final_res = values.get("final_result") or {}

    if "human_approval_gate" in next_nodes:
        status = "WAITING_APPROVAL"
        current_node = "human_approval_gate"
    elif final_res.get("workflow_outcome") == "REJECTED":
        status = "REJECTED"
        current_node = "END"
    else:
        status = "COMPLETED"
        current_node = "END"

    run_row.status = status
    run_row.current_node = current_node
    run_row.risk_level = str(values.get("risk_level") or "LOW")
    run_row.vendor_name = extracted.get("vendor_name")
    run_row.invoice_number = extracted.get("invoice_number")
    run_row.amount = float(extracted.get("amount") or 0.0)
    run_row.currency = str(extracted.get("currency") or "INR")
    run_row.extracted_invoice_json = json.dumps(extracted)
    run_row.vendor_check_json = json.dumps(values.get("vendor_check") or {})
    run_row.policy_check_json = json.dumps(values.get("policy_check") or {})
    run_row.recalled_memories_json = json.dumps(values.get("recalled_memories") or [])
    run_row.pending_action_json = json.dumps(values.get("proposed_action") or {})
    run_row.step_trace_json = json.dumps(step_logs)
    run_row.final_result_json = json.dumps(final_res)
    run_row.step_count = int(values.get("step_count") or len(step_logs))
    run_row.total_duration_ms = round(run_row.total_duration_ms + elapsed_delta_ms, 2)

    db.commit()
    db.refresh(run_row)
    return run_row


def start_agent_workflow(
    db: Session,
    submitter_id: int,
    submitter_email: str,
    submitter_role: str,
    raw_input: str,
    scenario_id: Optional[str] = None,
) -> Tuple[WorkflowRun, List[str]]:
    """Create a new LangGraph thread, execute until completion or `human_approval_gate` interrupt, and persist."""
    thread_id = f"thr_{uuid.uuid4().hex[:12]}"
    run_row = WorkflowRun(
        thread_id=thread_id,
        submitter_id=submitter_id,
        submitter_email=submitter_email,
        scenario_id=scenario_id,
        raw_input=raw_input,
        status="RUNNING",
        current_node="intake_and_extract",
        risk_level="LOW",
    )
    db.add(run_row)
    db.commit()
    db.refresh(run_row)

    initial_state: AgentState = {
        "thread_id": thread_id,
        "submitted_by": submitter_email,
        "submitted_role": submitter_role,
        "raw_input": raw_input,
        "step_logs": [],
        "step_count": 0,
    }
    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": settings.max_graph_steps + 4,
    }

    t0 = time.perf_counter()
    graph = get_compiled_agent_graph()
    with _GRAPH_LOCK:
        graph.invoke(initial_state, config=config)
        snapshot = graph.get_state(config)
        values = dict(snapshot.values)
        next_nodes = list(snapshot.next)

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    updated_row = _sync_state_to_workflow_run(db, run_row, values, next_nodes, dt_ms)
    return updated_row, next_nodes


def resume_agent_workflow(
    db: Session,
    run_row: WorkflowRun,
    decision: str,
    feedback: str,
    reviewer_email: str,
    reviewer_role: str,
    modified_amount: Optional[float] = None,
    modified_note: Optional[str] = None,
    save_to_memory: bool = True,
) -> Tuple[WorkflowRun, List[str]]:
    """Resume a paused `WAITING_APPROVAL` LangGraph thread from its persisted SQLite checkpoint."""
    config = {
        "configurable": {"thread_id": run_row.thread_id},
        "recursion_limit": settings.max_graph_steps + 4,
    }
    graph = get_compiled_agent_graph()

    t0 = time.perf_counter()
    with _GRAPH_LOCK:
        snapshot = graph.get_state(config)
        current_values = dict(snapshot.values)
        proposed = dict(current_values.get("proposed_action") or {})

        if decision == "MODIFY_AND_APPROVE":
            # If reviewer overrides amount or memo, switch to ERP payout with modified amount/note if positive
            if modified_amount is not None:
                proposed["payout_amount"] = round(float(modified_amount), 2)
                proposed["tool_to_execute"] = "dispatch_erp_payout"
            if modified_note:
                proposed["note"] = modified_note

        graph.update_state(
            config,
            {
                "human_decision": decision,
                "human_feedback": feedback,
                "decided_by_email": reviewer_email,
                "decided_by_role": reviewer_role,
                "proposed_action": proposed,
                "save_feedback_to_memory": save_to_memory,
            },
        )
        graph.invoke(None, config=config)
        after_snapshot = graph.get_state(config)
        after_values = dict(after_snapshot.values)
        next_nodes = list(after_snapshot.next)

    dt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    run_row.human_decision = decision
    run_row.human_feedback = feedback
    run_row.decided_by_email = reviewer_email
    run_row.decided_by_role = reviewer_role
    updated_row = _sync_state_to_workflow_run(db, run_row, after_values, next_nodes, dt_ms)
    return updated_row, next_nodes


def get_checkpoint_next_nodes(thread_id: str) -> List[str]:
    try:
        graph = get_compiled_agent_graph()
        with _GRAPH_LOCK:
            snap = graph.get_state({"configurable": {"thread_id": thread_id}})
            return list(snap.next) if snap else []
    except Exception:
        return []
