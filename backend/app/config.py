"""Environment configuration for ClearOps Phase 5 Agentic Workflows."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import List

from dotenv import load_dotenv

load_dotenv()


def _as_bool(raw: str | None, default: bool = True) -> bool:
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _normalize_db_url(raw_url: str | None) -> str:
    url = (raw_url or "").strip()
    if not url:
        return "sqlite:///./clearops_agent.db"
    if url.startswith("postgres://"):
        return "postgresql://" + url[len("postgres://") :]
    return url


@dataclass(frozen=True)
class Settings:
    app_name: str
    database_url: str
    checkpoint_db_path: str
    jwt_secret: str
    jwt_algorithm: str
    jwt_expire_minutes: int
    gemini_api_key: str
    gemini_model: str
    demo_mode: bool
    cors_origins: List[str]
    auto_approve_ceiling_inr: float
    max_graph_steps: int
    llm_timeout_seconds: float


def load_settings() -> Settings:
    raw_cors = os.getenv("CORS_ORIGINS", "*").strip()
    cors_list = ["*"] if (not raw_cors or raw_cors == "*") else [x.strip() for x in raw_cors.split(",") if x.strip()]

    return Settings(
        app_name="ClearOps Phase 5 — LangGraph Autonomous Invoice & HITL Agent API",
        database_url=_normalize_db_url(os.getenv("DATABASE_URL", "sqlite:///./clearops_agent.db")),
        checkpoint_db_path=os.getenv("CHECKPOINT_DB_PATH", "./clearops_checkpoints.sqlite").strip(),
        jwt_secret=os.getenv("JWT_SECRET", "clearops-phase5-agent-jwt-secret-change-in-prod-2026"),
        jwt_algorithm="HS256",
        jwt_expire_minutes=int(os.getenv("JWT_EXPIRE_MINUTES", "720")),
        gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip(),
        demo_mode=_as_bool(os.getenv("DEMO_MODE", "true"), default=True),
        cors_origins=cors_list,
        auto_approve_ceiling_inr=float(os.getenv("AUTO_APPROVE_CEILING_INR", "25000.0")),
        max_graph_steps=int(os.getenv("MAX_GRAPH_STEPS", "8")),
        llm_timeout_seconds=float(os.getenv("LLM_TIMEOUT_SECONDS", "22.0")),
    )


settings = load_settings()
