"""Startup database seeder for demo users, 4 realistic vendors (including 1 flagged), and episodic memories."""

from __future__ import annotations

import json
from sqlalchemy import select
from sqlalchemy.orm import Session

from .auth import hash_password
from .models import AgentMemory, User, Vendor

DEMO_USERS = [
    ("submitter@clearops.dev", "Rohan Kulkarni (Submitter)", "demo123", "SUBMITTER"),
    ("approver@clearops.dev", "Priya Nair (Finance Approver)", "demo123", "APPROVER"),
    ("admin@clearops.dev", "Siddharth Menon (Admin)", "demo123", "ADMIN"),
]

SEED_VENDORS = [
    {
        "vendor_code": "VND-APEX-01",
        "name": "Apex CloudWorks Private Limited",
        "gstin": "29AABCA8472K1Z8",
        "category": "SAAS",
        "trust_tier": "VERIFIED",
        "historical_invoices": ["ACW-2026-701", "ACW-2026-755"],
        "risk_notes": "Primary Kubernetes & PostgreSQL cloud partner; clean GSTR-2B filing track record.",
    },
    {
        "vendor_code": "VND-BLUS-02",
        "name": "BluSmart Corporate Mobility",
        "gstin": "29AABCB9912K1Z2",
        "category": "GROUND_TRANSPORT",
        "trust_tier": "VERIFIED",
        "historical_invoices": ["BLU-9910"],
        "risk_notes": "Pre-approved airport EV fleet transfer partner.",
    },
    {
        "vendor_code": "VND-SRIS-03",
        "name": "Sri Sai Event Print & Logistics",
        "gstin": None,
        "category": "VENDOR_SERVICES",
        "trust_tier": "WATCHLIST",
        "historical_invoices": ["SS-301"],
        "risk_notes": "Local print vendor; frequently omits 15-character GSTIN on manual bills.",
    },
    {
        "vendor_code": "VND-QSM-04",
        "name": "QuickScale Media Agency",
        "gstin": "27AAJFQ4412M1Z5",
        "category": "VENDOR_SERVICES",
        "trust_tier": "FLAGGED",
        "historical_invoices": ["QSM/26/104", "QSM/26/089"],
        "risk_notes": "FLAGGED: Previously double-submitted the same invoice across email PDF and WhatsApp.",
    },
]

SEED_MEMORIES = [
    {
        "vendor_name": "QuickScale Media Agency",
        "memory_type": "RISK_ALERT",
        "require_manual_review": True,
        "note": "Past audit flag: QuickScale Media re-sends paid bills with hyphenated invoice numbers (e.g. QSM-26-104 vs QSM/26/104). Always pause for human SOW & duplicate verification.",
        "created_by_email": "approver@clearops.dev",
        "created_by_role": "APPROVER",
    },
    {
        "vendor_name": "Sri Sai Event Print & Logistics",
        "memory_type": "VENDOR_RULE",
        "require_manual_review": True,
        "note": "Do not release ERP payout if GST is charged without a printed 15-character GSTIN; send GST clarification notice first.",
        "created_by_email": "approver@clearops.dev",
        "created_by_role": "APPROVER",
    },
    {
        "vendor_name": "Apex CloudWorks Private Limited",
        "memory_type": "APPROVER_PREFERENCE",
        "require_manual_review": False,
        "note": "Monthly staging & database bills <= INR 25,000 with GSTIN 29AABCA8472K1Z8 are pre-authorized for autonomous payout.",
        "created_by_email": "admin@clearops.dev",
        "created_by_role": "ADMIN",
    },
]


def seed_phase5_data(db: Session) -> None:
    """Idempotently seed demo users, 4 vendors, and 3 episodic AgentMemory records."""
    if db.scalar(select(User).limit(1)) is None:
        for email, full_name, plain_pw, role in DEMO_USERS:
            db.add(
                User(
                    email=email,
                    full_name=full_name,
                    password_hash=hash_password(plain_pw),
                    role=role,
                    is_active=True,
                )
            )
        db.commit()

    if db.scalar(select(Vendor).limit(1)) is None:
        for v in SEED_VENDORS:
            db.add(
                Vendor(
                    vendor_code=v["vendor_code"],
                    name=v["name"],
                    gstin=v["gstin"],
                    category=v["category"],
                    trust_tier=v["trust_tier"],
                    historical_invoices_json=json.dumps(v["historical_invoices"]),
                    risk_notes=v["risk_notes"],
                )
            )
        db.commit()

    if db.scalar(select(AgentMemory).limit(1)) is None:
        for m in SEED_MEMORIES:
            db.add(
                AgentMemory(
                    vendor_name=m["vendor_name"],
                    memory_type=m["memory_type"],
                    require_manual_review=m["require_manual_review"],
                    note=m["note"],
                    created_by_email=m["created_by_email"],
                    created_by_role=m["created_by_role"],
                )
            )
        db.commit()
