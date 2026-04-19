"""Central runtime settings, loaded from the environment via pydantic-settings."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # LLM provider selection
    llm_provider: Literal["gemma", "anthropic", "openai"] = "anthropic"
    llm_fallback_provider: Literal["gemma", "anthropic", "openai", ""] = "anthropic"

    gemma_model: str = "gemma-4-26b-moe"
    anthropic_model: str = "claude-haiku-4-5"
    openai_model: str = "gpt-4.1-mini"

    # OpenAI Realtime voice branch (chainlit_app_voice.py) only.
    openai_realtime_model: str = "gpt-realtime"
    openai_realtime_voice: str = "marin"   # "cedar" and "marin" are the GA voices
    # Speech speed (0.5 = slow, 1.0 = natural-slow, 1.2 = default here, 1.5 = cap).
    openai_realtime_speed: float = 1.2

    anthropic_api_key: str = ""
    openai_api_key: str = ""

    gemma_api_key: str = ""
    gemma_api_base: str = ""

    # Notion
    notion_token: str = ""
    notion_db_stock: str = ""
    notion_db_catalog: str = ""
    notion_db_sales: str = ""
    notion_db_orders: str = ""

    # Weather
    # Default = Bormes-les-Mimosas (Var, Provence) — Madeleine is in a village, not a big city.
    openweather_api_key: str = ""
    bakery_lat: float = 43.1496
    bakery_lon: float = 6.3417
    bakery_city: str = "Bormes-les-Mimosas"

    # SMTP
    smtp_host: str = "sandbox.smtp.mailtrap.io"
    smtp_port: int = 2525
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "Madeleine Croûton <bonjour@chez-madeleine.fr>"
    smtp_live: bool = False
    gmail_user: str = ""
    gmail_app_password: str = ""
    # If set (non-empty), every outgoing email is redirected to this address
    # instead of the supplier's one from Notion — lets you test live Gmail
    # sends on your own inbox without ever spamming a fake/unknown domain.
    smtp_test_redirect_to: str = ""

    # Langfuse
    langfuse_enabled: bool = False
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "https://cloud.langfuse.com"

    # Business context (bakery)
    bakery_name: str = "Chez Madeleine - Boulangerie Artisanale"
    bakery_owner: str = "Madeleine Croûton"
    bakery_location: str = "Saint-Germain-des-Croissants"

    @property
    def using_mailtrap_sandbox(self) -> bool:
        return "mailtrap" in self.smtp_host.lower() and not self.smtp_live


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
