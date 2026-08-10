from __future__ import annotations
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./data/researchbuddy.db")
    session_days: int = int(os.getenv("SESSION_DAYS", "30"))
    scheduler_enabled: bool = os.getenv("SCHEDULER_ENABLED", "true").lower() in {"1", "true", "yes"}
    verify_interval_hours: int = int(os.getenv("VERIFY_INTERVAL_HOURS", "12"))
    openalex_api_key: str = os.getenv("OPENALEX_API_KEY", "")
    crossref_mailto: str = os.getenv("CROSSREF_MAILTO", "")
    semantic_scholar_api_key: str = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
    brave_search_api_key: str = os.getenv("BRAVE_SEARCH_API_KEY", "")
    llm_api_base: str = os.getenv("LLM_API_BASE", "")
    llm_api_key: str = os.getenv("LLM_API_KEY", "")
    llm_model: str = os.getenv("LLM_MODEL", "")
    maintenance_token: str = os.getenv("MAINTENANCE_TOKEN", "")
    trust_proxy_headers: bool = os.getenv("TRUST_PROXY_HEADERS", "false").lower() in {"1", "true", "yes"}

settings = Settings()
