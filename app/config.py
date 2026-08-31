from __future__ import annotations

from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    bot_token: str = Field(alias="BOT_TOKEN")
    bot_mode: Literal["polling", "webhook"] = Field(default="polling", alias="BOT_MODE")
    webhook_url: str = Field(default="", alias="WEBHOOK_URL")
    webhook_secret: str = Field(default="", alias="WEBHOOK_SECRET")
    webhook_host: str = Field(default="0.0.0.0", alias="WEBHOOK_HOST")
    webhook_port: int = Field(default=8080, alias="WEBHOOK_PORT")
    # Outbound Telegram access when api.telegram.org is blocked on the host
    telegram_api_base_url: str = Field(default="", alias="TELEGRAM_API_BASE_URL")
    telegram_bot_proxy: str = Field(default="", alias="TELEGRAM_BOT_PROXY")
    # NoDecode: empty ADMIN_IDS= must not be JSON-decoded by pydantic-settings
    admin_ids: Annotated[list[int], NoDecode] = Field(default_factory=list, alias="ADMIN_IDS")

    database_url: str = Field(
        default="sqlite+aiosqlite:///./data/manacalc.db",
        alias="DATABASE_URL",
    )
    redis_url: str = Field(default="", alias="REDIS_URL")

    scryfall_user_agent: str = Field(
        default="ManaCalcBot/0.1 (contact@example.com)",
        alias="SCRYFALL_USER_AGENT",
    )
    scryfall_min_interval_ms: int = Field(default=100, alias="SCRYFALL_MIN_INTERVAL_MS")
    scryfall_base_url: str = Field(
        default="https://api.scryfall.com",
        alias="SCRYFALL_BASE_URL",
    )

    sim_default_runs: int = Field(default=5000, alias="SIM_DEFAULT_RUNS")
    sim_max_runs: int = Field(default=20000, alias="SIM_MAX_RUNS")
    sim_max_concurrent: int = Field(default=2, alias="SIM_MAX_CONCURRENT")

    enable_manabase_builder: bool = Field(default=False, alias="ENABLE_MANABASE_BUILDER")
    enable_ai_advice: bool = Field(default=False, alias="ENABLE_AI_ADVICE")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

    # RouterAI (OpenAI-compatible). Prefer ROUTERAI_*; OPENAI_* kept as fallback.
    routerai_api_key: str = Field(default="", alias="ROUTERAI_API_KEY")
    routerai_base_url: str = Field(
        default="https://routerai.ru/api/v1",
        alias="ROUTERAI_BASE_URL",
    )
    routerai_default_model: str = Field(
        default="openai/gpt-4o-mini",
        alias="ROUTERAI_DEFAULT_MODEL",
    )
    routerai_models: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["openai/gpt-4o-mini"],
        alias="ROUTERAI_MODELS",
    )
    routerai_reasoning_model: str = Field(
        default="openai/gpt-4o",
        alias="ROUTERAI_REASONING_MODEL",
    )
    routerai_reasoning_models: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["openai/gpt-4o"],
        alias="ROUTERAI_REASONING_MODELS",
    )
    ai_max_tokens: int = Field(default=1200, alias="AI_MAX_TOKENS")
    ai_user_daily_limit: int = Field(default=20, alias="AI_USER_DAILY_LIMIT")
    card_analysis_concurrency: int = Field(default=1, alias="CARD_ANALYSIS_CONCURRENCY")
    card_analysis_max_per_job: int = Field(default=400, alias="CARD_ANALYSIS_MAX_PER_JOB")
    # Markdown export of card intelligence (parallel to DB) for manual review
    card_intel_docs_dir: str = Field(
        default="docs/card_intelligence",
        alias="CARD_INTEL_DOCS_DIR",
    )

    # Meta — magic.gg (Spicerack shut down May 2026; SPICERACK_* ignored)
    magicgg_base_url: str = Field(
        default="https://magic.gg",
        alias="MAGICGG_BASE_URL",
    )
    meta_magicgg_ranked_weeks: int = Field(default=4, alias="META_MAGICGG_RANKED_WEEKS")
    meta_magicgg_paper_pages: int = Field(default=3, alias="META_MAGICGG_PAPER_PAGES")
    # Deprecated
    spicerack_base_url: str = Field(
        default="https://api.spicerack.gg",
        alias="SPICERACK_BASE_URL",
    )
    spicerack_api_key: str = Field(default="", alias="SPICERACK_API_KEY")
    meta_sync_interval_hours: int = Field(default=12, alias="META_SYNC_INTERVAL_HOURS")
    meta_lookback_days: int = Field(default=30, alias="META_LOOKBACK_DAYS")

    log_level: str = Field(default="INFO", alias="LOG_LEVEL")
    log_json: bool = Field(default=False, alias="LOG_JSON")

    max_upload_bytes: int = Field(default=2_097_152, alias="MAX_UPLOAD_BYTES")

    @field_validator("admin_ids", mode="before")
    @classmethod
    def parse_admin_ids(cls, value: object) -> list[int]:
        if value is None or value == "":
            return []
        if isinstance(value, list):
            return [int(v) for v in value]
        if isinstance(value, int):
            return [value]
        text = str(value).strip()
        if not text:
            return []
        return [int(part.strip()) for part in text.split(",") if part.strip()]

    @field_validator("routerai_models", mode="before")
    @classmethod
    def parse_routerai_models(cls, value: object) -> list[str]:
        if value is None or value == "":
            return ["openai/gpt-4o-mini"]
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        text = str(value).strip()
        if not text:
            return ["openai/gpt-4o-mini"]
        return [part.strip() for part in text.split(",") if part.strip()]

    @field_validator("routerai_reasoning_models", mode="before")
    @classmethod
    def parse_routerai_reasoning_models(cls, value: object) -> list[str]:
        if value is None or value == "":
            return ["openai/gpt-4o"]
        if isinstance(value, list):
            return [str(v).strip() for v in value if str(v).strip()]
        text = str(value).strip()
        if not text:
            return ["openai/gpt-4o"]
        return [part.strip() for part in text.split(",") if part.strip()]

    @property
    def is_webhook(self) -> bool:
        return self.bot_mode == "webhook"

    @property
    def effective_ai_api_key(self) -> str:
        return self.routerai_api_key or self.openai_api_key

    @property
    def effective_ai_model(self) -> str:
        return self.routerai_default_model or self.openai_model


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
