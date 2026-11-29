"""Typed application settings, loaded from environment / .env."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

_REPO_ROOT = Path(__file__).resolve().parents[4]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(_REPO_ROOT / ".env", ".env"), extra="ignore", case_sensitive=False
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    chaos_enabled: bool = False

    # OpenAI
    openai_api_key: str = ""
    llm_model: str = "gpt-5.4-mini"
    llm_fallback_model: str = "gpt-4.1-mini"
    llm_judge_model: str = "gpt-5.4-mini"  # grounding verifier: accuracy > cost
    llm_classifier_model: str = "gpt-5.4-nano"
    embedding_model: str = "text-embedding-3-small"
    embedding_dim: int = 1536
    realtime_model: str = "gpt-realtime"
    realtime_voice: str = "alloy"
    realtime_transcription_model: str = "gpt-4o-mini-transcribe"
    voice_max_session_s: int = 300

    # Infra
    database_url: str = "postgresql://support:change-me@127.0.0.1:5440/support"
    redis_url: str = "redis://:change-me-too@127.0.0.1:6380/0"
    data_dir: Path = Field(default=_REPO_ROOT / "data")

    # Guardrails
    retrieval_min_similarity: float = 0.32
    confidence_answer_threshold: float = 0.75
    confidence_escalate_threshold: float = 0.50

    # Rate limits
    rate_limit_messages_per_min: int = 20
    rate_limit_voice_sessions_per_10min: int = 3
    session_cost_budget_usd: float = 1.00
    daily_cost_budget_usd: float = 10.0  # all sessions, per UTC day; 0 = unlimited

    @property
    def policies_dir(self) -> Path:
        return self.data_dir / "policies"

    @property
    def seed_dir(self) -> Path:
        return self.data_dir / "seed"


@lru_cache
def get_settings() -> Settings:
    return Settings()
