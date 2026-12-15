"""Long-term episodic memory store for vendor-specific overrides, risk notes, and preferences."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from .models import AgentMemory


def recall_vendor_memories(db: Session, vendor_name: Optional[str]) -> List[Dict[str, Any]]:
    """Retrieve stored AgentMemory entries matching `vendor_name` (case-insensitive substring) or `GLOBAL`."""
    all_entries = list(db.scalars(select(AgentMemory).order_by(desc(AgentMemory.created_at), desc(AgentMemory.id))))
    target = (vendor_name or "").strip().lower()

    matched: List[Dict[str, Any]] = []
    for entry in all_entries:
        ev = entry.vendor_name.strip().lower()
        is_global = ev == "global"
        is_vendor_match = bool(target) and (ev in target or target in ev)
        if is_global or is_vendor_match:
            matched.append(
                {
                    "id": entry.id,
                    "vendor_name": entry.vendor_name,
                    "memory_type": entry.memory_type,
                    "require_manual_review": entry.require_manual_review,
                    "note": entry.note,
                    "created_by_email": entry.created_by_email,
                    "created_by_role": entry.created_by_role,
                    "source_thread_id": entry.source_thread_id,
                    "created_at": entry.created_at.isoformat(),
                }
            )
    return matched[:8]


def save_vendor_memory(
    db: Session,
    vendor_name: str,
    note: str,
    created_by_email: str,
    created_by_role: str,
    memory_type: str = "VENDOR_RULE",
    require_manual_review: bool = True,
    source_thread_id: Optional[str] = None,
) -> AgentMemory:
    """Persist a new episodic memory rule or human review lesson for future agent runs."""
    row = AgentMemory(
        vendor_name=vendor_name.strip(),
        memory_type=memory_type,
        require_manual_review=require_manual_review,
        note=note.strip(),
        source_thread_id=source_thread_id,
        created_by_email=created_by_email,
        created_by_role=created_by_role,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def list_memories(db: Session, vendor_filter: Optional[str] = None) -> List[AgentMemory]:
    rows = list(db.scalars(select(AgentMemory).order_by(desc(AgentMemory.created_at), desc(AgentMemory.id))))
    if not vendor_filter or not vendor_filter.strip():
        return rows
    vf = vendor_filter.strip().lower()
    return [r for r in rows if vf in r.vendor_name.lower() or vf in r.note.lower()]
