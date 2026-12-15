"""Four realistic end-to-end agent test scenarios for ClearOps Phase 5."""

from __future__ import annotations

import json
from typing import Dict, List

from .schemas import SampleScenario

SCENARIO_REGISTRY: Dict[str, SampleScenario] = {
    "scenario_low_risk_auto": SampleScenario(
        id="scenario_low_risk_auto",
        title="1. Low-Risk Verified Cloud Invoice (<= INR 25,000 -> Auto-Execute)",
        subtitle="Apex CloudWorks Pvt Ltd · Valid GSTIN · INR 18,880 · Zero duplicates -> Autonomous ERP Payout",
        expected_risk="LOW",
        expected_path="intake_and_extract -> investigate_context -> plan_and_route -> execute_action (COMPLETED)",
        raw_input=json.dumps(
            {
                "vendor_name": "Apex CloudWorks Private Limited",
                "vendor_tax_id": "29AABCA8472K1Z8",
                "invoice_number": "ACW-2026-812",
                "invoice_date": "2026-12-14",
                "category": "SAAS",
                "subtotal": 16000.00,
                "tax_amount": 2880.00,
                "amount": 18880.00,
                "currency": "INR",
                "description": "Monthly managed PostgreSQL & staging cluster hosting (Dec 2026)",
            },
            indent=2,
        ),
    ),
    "scenario_high_value_hitl": SampleScenario(
        id="scenario_high_value_hitl",
        title="2. High-Value Production Cluster Bill (INR 88,500 -> HITL Pause)",
        subtitle="Apex CloudWorks Pvt Ltd · Valid GSTIN · Exceeds INR 25,000 auto-limit -> Pauses at human_approval_gate",
        expected_risk="MEDIUM",
        expected_path="intake_and_extract -> investigate_context -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
        raw_input=json.dumps(
            {
                "vendor_name": "Apex CloudWorks Private Limited",
                "vendor_tax_id": "29AABCA8472K1Z8",
                "invoice_number": "ACW-2026-905",
                "invoice_date": "2026-12-15",
                "category": "SAAS",
                "subtotal": 75000.00,
                "tax_amount": 13500.00,
                "amount": 88500.00,
                "currency": "INR",
                "description": "Dedicated GPU inference node scale-up for Q1 enterprise pilot",
            },
            indent=2,
        ),
    ),
    "scenario_flagged_duplicate": SampleScenario(
        id="scenario_flagged_duplicate",
        title="3. Flagged Vendor + Suspected Duplicate Bill (HIGH Risk -> HITL Pause)",
        subtitle="QuickScale Media Agency (FLAGGED) · Resubmitted QSM-26-104 matching QSM/26/104 + Memory Alert",
        expected_risk="HIGH",
        expected_path="intake_and_extract -> investigate_context (Memory Hit!) -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
        raw_input=json.dumps(
            {
                "vendor_name": "QuickScale Media Agency",
                "vendor_tax_id": "27AAJFQ4412M1Z5",
                "invoice_number": "QSM-26-104",
                "invoice_date": "2026-12-15",
                "category": "VENDOR_SERVICES",
                "subtotal": 36000.00,
                "tax_amount": 6480.00,
                "amount": 42480.00,
                "currency": "INR",
                "description": "Paid performance ad creative sprint (WhatsApp forwarded copy)",
            },
            indent=2,
        ),
    ),
    "scenario_policy_missing_gstin": SampleScenario(
        id="scenario_policy_missing_gstin",
        title="4. Policy Violation: Tax Charged Without GSTIN (HIGH Risk -> HITL Pause)",
        subtitle="Sri Sai Event Print & Logistics · INR 19,500 · Missing 15-char GSTIN violates POL-TAX-2026-V2 §2.1",
        expected_risk="HIGH",
        expected_path="intake_and_extract -> investigate_context -> plan_and_route -> PAUSED (WAITING_APPROVAL)",
        raw_input=(
            "Vendor: Sri Sai Event Print & Logistics\n"
            "Invoice No: SS-419\n"
            "Date: 2026-12-15\n"
            "Category: VENDOR_SERVICES\n"
            "GSTIN: NONE (Not printed on bill)\n"
            "Subtotal: INR 16525.00\n"
            "GST Charged: INR 2975.00\n"
            "Total Payable: INR 19500.00\n"
            "Notes: Conference booth flex printing and venue transport."
        ),
    ),
}


def list_sample_scenarios() -> List[SampleScenario]:
    return list(SCENARIO_REGISTRY.values())


def get_scenario_by_id(scenario_id: str) -> SampleScenario:
    if scenario_id not in SCENARIO_REGISTRY:
        raise KeyError(f"Unknown scenario_id '{scenario_id}'")
    return SCENARIO_REGISTRY[scenario_id]
