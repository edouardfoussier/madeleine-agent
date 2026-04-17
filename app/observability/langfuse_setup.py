"""Langfuse observability wiring.

Langfuse is optional — if ``LANGFUSE_ENABLED=false`` we return a no-op
callback so the agent still works without keys. When enabled, traces are
pushed to Langfuse cloud or a self-hosted instance.
"""

from __future__ import annotations

import logging
from typing import Any

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def get_langfuse_callbacks(settings: Settings | None = None) -> list[Any]:
    s = settings or get_settings()
    if not s.langfuse_enabled:
        return []
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        logger.warning("LANGFUSE_ENABLED=true but keys missing — skipping.")
        return []
    try:
        from langfuse.langchain import CallbackHandler

        handler = CallbackHandler(
            public_key=s.langfuse_public_key,
            secret_key=s.langfuse_secret_key,
            host=s.langfuse_host,
        )
        logger.info("Langfuse callback ready (host=%s)", s.langfuse_host)
        return [handler]
    except Exception:
        logger.exception("Failed to initialize Langfuse — continuing without observability")
        return []
