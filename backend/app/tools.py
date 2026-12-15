"""Five structured ClearOps agent tools with deterministic timing & I/O step telemetry.

Tools:
  1. extract_invoice_fields       — Parses messy text or JSON invoice input (Gemini 2.5 Flash or deterministic parser)
  2. lookup_vendor_and_duplicates — Checks Vendor trust tier + normalized invoice-number duplicate history
  3. check_expense_policy         — Enforces Indian 15-char GSTIN rules, category caps, and spend tiers
  4. dispatch_erp_payout          — Commits approved ERP payout voucher into ActionLog & updates vendor ledger
  5. send_vendor_communication    — Sends structured vendor hold/clarification/rejection notice & logs ActionLog
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from .config import settings
from .models import ActionLog, Vendor, WorkflowRun

INDIAN_GSTIN_RE = re.compile(
    r"^(0[1-9]|[12][0-9]|3[0-8]|97|99)[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$"
)


def _norm_alnum(val: Optional[str]) -> str:
    return re.sub(r"[^A-Z0-9]", "", (val or "").upper())


def _build_step_log(
    step_num: int,
    node_name: str,
    tool_name: str,
    input_summary: str,
    output_summary: str,
    t0: float,
    status: str = "OK",
) -> Dict[str, Any]:
    elapsed_ms = round(max(0.2, (time.perf_counter() - t0) * 1000.0), 2)
    return {
        "step_number": step_num,
        "node_name": node_name,
        "tool_name": tool_name,
        "status": status,
        "input_summary": input_summary[:260],
        "output_summary": output_summary[:320],
        "duration_ms": elapsed_ms,
    }


def extract_invoice_fields(
    raw_input: str,
    step_number: int = 1,
    node_name: str = "intake_and_extract",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Tool 1: Extract canonical invoice JSON from structured JSON or messy raw text."""
    t0 = time.perf_counter()
    cleaned = (raw_input or "").strip()

    # 1. Try direct JSON parse if structured payload was supplied
    parsed_obj: Optional[Dict[str, Any]] = None
    if cleaned.startswith("{"):
        try:
            candidate = json.loads(cleaned)
            if isinstance(candidate, dict):
                parsed_obj = candidate
        except json.JSONDecodeError:
            parsed_obj = None

    # 2. Optional live Gemini 2.5 Flash extraction for unstructured text when key is set & DEMO_MODE=false
    if parsed_obj is None and settings.gemini_api_key and not settings.demo_mode:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{settings.gemini_model}:generateContent"
        prompt = (
            "Extract JSON with keys: vendor_name, vendor_tax_id (or null), invoice_number, invoice_date, "
            "category (SAAS|VENDOR_SERVICES|HOTEL|MEALS|GROUND_TRANSPORT|AIRFARE), subtotal (float), "
            "tax_amount (float), amount (float), currency (INR|USD|EUR), description.\n\n"
            f"<raw_invoice>\n{cleaned[:4000]}\n</raw_invoice>"
        )
        try:
            with httpx.Client(timeout=settings.llm_timeout_seconds) as client:
                resp = client.post(
                    url,
                    params={"key": settings.gemini_api_key},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                    },
                )
            if resp.status_code == 200:
                cands = resp.json().get("candidates") or []
                if cands:
                    txt = "".join(p.get("text", "") for p in cands[0].get("content", {}).get("parts", []))
                    parsed_obj = json.loads(txt)
        except Exception:
            parsed_obj = None

    # 3. Deterministic regex / heuristic extraction fallback for free-text inputs
    if parsed_obj is None:
        vendor_m = re.search(r"(?:vendor|supplier|merchant|from)\s*[:\-]\s*(.+)", cleaned, re.I)
        inv_m = re.search(r"(?:invoice\s*(?:no|number|#)?|bill\s*no)\s*[:\-]\s*([A-Za-z0-9/\-_]+)", cleaned, re.I)
        gst_m = re.search(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", cleaned.upper())
        tot_m = re.search(r"\b(?:total\s*payable|grand\s*total|total|amount)\b\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$|₹)?\s*([0-9,]+\.?\d*)", cleaned, re.I)
        sub_m = re.search(r"(?:subtotal|taxable)\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$|₹)?\s*([0-9,]+\.?\d*)", cleaned, re.I)
        tax_m = re.search(r"(?:gst\s*charged|gst|igst|tax)\s*[:\-]?\s*(?:INR|Rs\.?|USD|\$|₹)?\s*([0-9,]+\.?\d*)", cleaned, re.I)
        cat_m = re.search(r"(?:category)\s*[:\-]\s*([A-Za-z_]+)", cleaned, re.I)
        date_m = re.search(r"\b(\d{4}-\d{2}-\d{2}|\d{2}/\d{2}/\d{4})\b", cleaned)

        def _num(m: Optional[re.Match[str]]) -> float:
            if not m:
                return 0.0
            try:
                return float(m.group(1).replace(",", ""))
            except ValueError:
                return 0.0

        total_val = _num(tot_m)
        tax_val = _num(tax_m)
        sub_val = _num(sub_m) or max(0.0, round(total_val - tax_val, 2))
        if total_val == 0.0 and sub_val > 0.0:
            total_val = round(sub_val + tax_val, 2)

        currency = "USD" if ("USD" in cleaned.upper() or "$" in cleaned) and "INR" not in cleaned.upper() else "INR"
        first_line = next((ln.strip() for ln in cleaned.splitlines() if ln.strip()), "Unknown Vendor")

        parsed_obj = {
            "vendor_name": vendor_m.group(1).strip() if vendor_m else first_line[:80],
            "vendor_tax_id": gst_m.group(1) if gst_m else None,
            "invoice_number": inv_m.group(1).strip() if inv_m else f"INV-{abs(hash(cleaned)) % 9000 + 1000}",
            "invoice_date": date_m.group(1) if date_m else "2026-12-15",
            "category": (cat_m.group(1).strip().upper() if cat_m else "VENDOR_SERVICES"),
            "subtotal": sub_val,
            "tax_amount": tax_val,
            "amount": total_val if total_val > 0 else 15000.0,
            "currency": currency,
            "description": cleaned[:240],
        }

    raw_gst = parsed_obj.get("vendor_tax_id")
    if isinstance(raw_gst, str) and raw_gst.strip().upper() in ("", "NONE", "NULL", "MISSING", "N/A"):
        raw_gst = None

    amt = float(parsed_obj.get("amount") or parsed_obj.get("total_amount") or 0.0)
    tax_amt = float(parsed_obj.get("tax_amount") or 0.0)
    sub_amt = float(parsed_obj.get("subtotal") or max(0.0, round(amt - tax_amt, 2)))

    extracted = {
        "vendor_name": str(parsed_obj.get("vendor_name") or "Unknown Vendor").strip(),
        "vendor_tax_id": str(raw_gst).strip().upper() if raw_gst else None,
        "invoice_number": str(parsed_obj.get("invoice_number") or "INV-UNSPECIFIED").strip(),
        "invoice_date": str(parsed_obj.get("invoice_date") or "2026-12-15").strip(),
        "category": str(parsed_obj.get("category") or "VENDOR_SERVICES").strip().upper(),
        "subtotal": round(sub_amt, 2),
        "tax_amount": round(tax_amt, 2),
        "amount": round(amt, 2),
        "currency": str(parsed_obj.get("currency") or "INR").strip().upper(),
        "description": str(parsed_obj.get("description") or "").strip(),
    }

    log = _build_step_log(
        step_num=step_number,
        node_name=node_name,
        tool_name="extract_invoice_fields",
        input_summary=f"Raw payload ({len(cleaned)} chars)",
        output_summary=(
            f"Extracted {extracted['vendor_name']} | #{extracted['invoice_number']} | "
            f"{extracted['currency']} {extracted['amount']:,.2f} | GSTIN={extracted['vendor_tax_id'] or 'MISSING'}"
        ),
        t0=t0,
    )
    return extracted, log


def lookup_vendor_and_duplicates(
    db: Session,
    extracted_invoice: Dict[str, Any],
    current_thread_id: str,
    step_number: int = 2,
    node_name: str = "investigate_context",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Tool 2: Inspect master Vendor trust tier and check normalized duplicate invoice history."""
    t0 = time.perf_counter()
    v_name = extracted_invoice.get("vendor_name", "")
    inv_no = extracted_invoice.get("invoice_number", "")
    norm_inv = _norm_alnum(inv_no)

    vendors = list(db.scalars(select(Vendor)))
    matched_vendor: Optional[Vendor] = None
    for v in vendors:
        if v.name.lower() == v_name.lower() or v.name.lower() in v_name.lower() or v_name.lower() in v.name.lower():
            matched_vendor = v
            break

    duplicate_suspected = False
    duplicate_reference: Optional[str] = None
    trust_tier = "UNREGISTERED"
    vendor_notes = "New / unverified supplier not yet in master directory."

    if matched_vendor is not None:
        trust_tier = matched_vendor.trust_tier
        vendor_notes = matched_vendor.risk_notes or f"Registered vendor ({matched_vendor.vendor_code})"
        try:
            hist_list: List[str] = json.loads(matched_vendor.historical_invoices_json or "[]")
        except Exception:
            hist_list = []
        for old_inv in hist_list:
            if norm_inv and _norm_alnum(old_inv) == norm_inv:
                duplicate_suspected = True
                duplicate_reference = f"Matches historical paid invoice '{old_inv}' in Vendor Master"
                break

    # Also check prior completed or pending WorkflowRuns
    if not duplicate_suspected and norm_inv:
        prior_runs = list(
            db.scalars(
                select(WorkflowRun).where(
                    WorkflowRun.thread_id != current_thread_id,
                    WorkflowRun.status.in_(("COMPLETED", "WAITING_APPROVAL")),
                )
            )
        )
        for pr in prior_runs:
            if pr.vendor_name and pr.vendor_name.lower() == v_name.lower() and _norm_alnum(pr.invoice_number) == norm_inv:
                duplicate_suspected = True
                duplicate_reference = f"Matches active/completed workflow thread '{pr.thread_id}' (#{pr.invoice_number})"
                break

    result = {
        "vendor_registered": matched_vendor is not None,
        "vendor_code": matched_vendor.vendor_code if matched_vendor else None,
        "trust_tier": trust_tier,
        "master_gstin": matched_vendor.gstin if matched_vendor else None,
        "duplicate_suspected": duplicate_suspected,
        "duplicate_reference": duplicate_reference,
        "vendor_notes": vendor_notes,
    }

    log = _build_step_log(
        step_num=step_number,
        node_name=node_name,
        tool_name="lookup_vendor_and_duplicates",
        input_summary=f"vendor='{v_name}', invoice_no='{inv_no}'",
        output_summary=(
            f"trust_tier={trust_tier}, duplicate_suspected={duplicate_suspected}"
            + (f" ({duplicate_reference})" if duplicate_reference else "")
        ),
        t0=t0,
    )
    return result, log


def check_expense_policy(
    extracted_invoice: Dict[str, Any],
    step_number: int = 3,
    node_name: str = "investigate_context",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Tool 3: Deterministic expense & Indian GST policy rule evaluation."""
    t0 = time.perf_counter()
    amt = float(extracted_invoice.get("amount") or 0.0)
    tax = float(extracted_invoice.get("tax_amount") or 0.0)
    sub = float(extracted_invoice.get("subtotal") or 0.0)
    cur = str(extracted_invoice.get("currency") or "INR").upper()
    gstin = extracted_invoice.get("vendor_tax_id")
    cat = str(extracted_invoice.get("category") or "VENDOR_SERVICES").upper()
    desc = str(extracted_invoice.get("description") or "").lower()

    inr_equiv = amt if cur == "INR" else round(amt * 84.5, 2)
    violations: List[str] = []
    warnings: List[str] = []

    # 1. Arithmetic sanity check
    if sub > 0 and abs((sub + tax) - amt) > 0.50:
        violations.append(
            f"Arithmetic mismatch: subtotal ({sub:,.2f}) + tax ({tax:,.2f}) != total ({amt:,.2f})."
        )

    # 2. Indian 15-character GSTIN statutory compliance
    if cur == "INR":
        if not gstin:
            if tax > 0:
                violations.append(
                    f"Statutory GST violation [POL-TAX-2026-V2 §2.1]: Tax ({cur} {tax:,.2f}) charged without a 15-char Vendor GSTIN."
                )
            elif amt > 5000.0 and cat != "AIRFARE":
                violations.append(
                    f"Missing mandatory Vendor GSTIN on domestic INR bill > INR 5,000 ({cur} {amt:,.2f}) [POL-TAX-2026-V2 §2.1]."
                )
        elif not INDIAN_GSTIN_RE.match(str(gstin).strip().upper()):
            violations.append(f"Malformed 15-character Indian GSTIN '{gstin}' [POL-TAX-2026-V2 §2.1].")

    # 3. Disallowed items & category caps
    if any(k in desc for k in ("alcohol", "beer", "wine", "minibar", "laundry", "spa")):
        violations.append("Disallowed personal/alcohol/minibar item detected [POL-EXP-2026-V3 §1.1].")

    if cat == "HOTEL" and cur == "INR" and amt > 7500.0:
        violations.append(f"Hotel amount (INR {amt:,.2f}) exceeds INR 7,500/night Metro cap [POL-EXP-2026-V3 §1.3].")

    # 4. Spend Tier Thresholds
    if inr_equiv > 100000.0:
        spend_tier = "TIER_3_ADMIN_ESCALATION"
        warnings.append(f"INR {inr_equiv:,.2f} exceeds INR 1,00,000 Tier-2 cap [POL-APP-2026-V4 §3.1].")
    elif inr_equiv > settings.auto_approve_ceiling_inr:
        spend_tier = "TIER_2_APPROVER_HITL"
        warnings.append(
            f"INR {inr_equiv:,.2f} exceeds INR {settings.auto_approve_ceiling_inr:,.0f} autonomous fast-track limit [POL-APP-2026-V4 §3.1]."
        )
    else:
        spend_tier = "TIER_1_FAST_TRACK"

    compliant = len(violations) == 0
    result = {
        "policy_compliant": compliant,
        "inr_equivalent": inr_equiv,
        "spend_tier": spend_tier,
        "within_auto_limit": inr_equiv <= settings.auto_approve_ceiling_inr,
        "violations": violations,
        "warnings": warnings,
    }

    log = _build_step_log(
        step_num=step_number,
        node_name=node_name,
        tool_name="check_expense_policy",
        input_summary=f"{cur} {amt:,.2f}, cat={cat}, gstin={gstin or 'NONE'}",
        output_summary=(
            f"policy_compliant={compliant}, tier={spend_tier}, violations={len(violations)}, warnings={len(warnings)}"
        ),
        t0=t0,
    )
    return result, log


def dispatch_erp_payout(
    db: Session,
    thread_id: str,
    extracted_invoice: Dict[str, Any],
    payout_amount: float,
    triggered_by_email: str,
    approved_by_email: str,
    memo: str,
    step_number: int = 5,
    node_name: str = "execute_action",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Tool 4: Execute approved ERP voucher creation and append immutable ActionLog."""
    t0 = time.perf_counter()
    voucher_ref = f"ERP-PAY-2026-{uuid.uuid4().hex[:6].upper()}"
    v_name = str(extracted_invoice.get("vendor_name") or "Vendor")
    inv_no = str(extracted_invoice.get("invoice_number") or "INV")
    cur = str(extracted_invoice.get("currency") or "INR")

    payload = {
        "voucher_reference": voucher_ref,
        "vendor_name": v_name,
        "vendor_tax_id": extracted_invoice.get("vendor_tax_id"),
        "invoice_number": inv_no,
        "approved_payout_amount": round(payout_amount, 2),
        "currency": cur,
        "memo": memo,
        "approved_by": approved_by_email,
    }

    summary = f"Booked ERP payout voucher {voucher_ref} for {v_name} (#{inv_no}) — {cur} {payout_amount:,.2f}."
    action_row = ActionLog(
        thread_id=thread_id,
        action_type="DISPATCH_ERP_PAYOUT",
        vendor_name=v_name,
        invoice_number=inv_no,
        amount=round(payout_amount, 2),
        currency=cur,
        status="EXECUTED",
        external_reference=voucher_ref,
        summary=summary,
        payload_json=json.dumps(payload),
        triggered_by_email=triggered_by_email,
        approved_by_email=approved_by_email,
    )
    db.add(action_row)

    # Record invoice number in Vendor master history so subsequent resubmissions trigger duplicate guard
    vendor_row = db.scalar(select(Vendor).where(Vendor.name == v_name))
    if vendor_row is not None:
        try:
            hist = json.loads(vendor_row.historical_invoices_json or "[]")
        except Exception:
            hist = []
        if inv_no not in hist:
            hist.append(inv_no)
            vendor_row.historical_invoices_json = json.dumps(hist)

    db.commit()

    log = _build_step_log(
        step_num=step_number,
        node_name=node_name,
        tool_name="dispatch_erp_payout",
        input_summary=f"vendor='{v_name}', inv='#{inv_no}', amount={cur} {payout_amount:,.2f}",
        output_summary=summary,
        t0=t0,
    )
    return {"action_executed": "DISPATCH_ERP_PAYOUT", "reference": voucher_ref, "summary": summary, "payload": payload}, log


def send_vendor_communication(
    db: Session,
    thread_id: str,
    extracted_invoice: Dict[str, Any],
    notice_kind: str,
    subject: str,
    message_body: str,
    triggered_by_email: str,
    approved_by_email: str,
    step_number: int = 5,
    node_name: str = "execute_action",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Tool 5: Dispatch structured vendor hold/clarification/rejection notice and record ActionLog."""
    t0 = time.perf_counter()
    msg_ref = f"VND-MSG-{uuid.uuid4().hex[:6].upper()}"
    v_name = str(extracted_invoice.get("vendor_name") or "Vendor")
    inv_no = str(extracted_invoice.get("invoice_number") or "INV")
    amt = float(extracted_invoice.get("amount") or 0.0)
    cur = str(extracted_invoice.get("currency") or "INR")

    payload = {
        "message_reference": msg_ref,
        "notice_kind": notice_kind,
        "vendor_name": v_name,
        "invoice_number": inv_no,
        "subject": subject,
        "body": message_body,
        "reviewed_by": approved_by_email,
    }
    summary = f"Sent vendor {notice_kind} notice ({msg_ref}) to {v_name} regarding invoice #{inv_no}."

    db.add(
        ActionLog(
            thread_id=thread_id,
            action_type="SEND_VENDOR_COMMUNICATION",
            vendor_name=v_name,
            invoice_number=inv_no,
            amount=round(amt, 2),
            currency=cur,
            status="EXECUTED",
            external_reference=msg_ref,
            summary=summary,
            payload_json=json.dumps(payload),
            triggered_by_email=triggered_by_email,
            approved_by_email=approved_by_email,
        )
    )
    db.commit()

    log = _build_step_log(
        step_num=step_number,
        node_name=node_name,
        tool_name="send_vendor_communication",
        input_summary=f"vendor='{v_name}', kind='{notice_kind}', subject='{subject[:60]}'",
        output_summary=summary,
        t0=t0,
    )
    return {"action_executed": "SEND_VENDOR_COMMUNICATION", "reference": msg_ref, "summary": summary, "payload": payload}, log
