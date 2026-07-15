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

    enable_ai_advice: bool = Field(default=False, alias="ENABLE_AI_ADVICE")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")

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

    @property
    def is_webhook(self) -> bool:
        return self.bot_mode == "webhook"


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
