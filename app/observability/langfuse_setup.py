"""Langfuse observability wiring.

Optional. When ``LANGFUSE_ENABLED=false`` (or keys are missing) we return an
empty callback list so the agent still works without observability.

Uses Langfuse v3+ API: the ``Langfuse`` singleton is initialized once with
explicit credentials, then ``CallbackHandler()`` picks it up from the global
client registry.
"""

from __future__ import annotations

import atexit
import logging
from typing import Any

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

_initialized = False


def _init_langfuse_once(s: Settings) -> bool:
    """Initialize the Langfuse singleton. Returns True if usable."""
    global _initialized
    if _initialized:
        return True

    try:
        from langfuse import Langfuse
    except ImportError:
        logger.warning("langfuse package not installed — skipping observability.")
        return False

    try:
        client = Langfuse(
            public_key=s.langfuse_public_key,
            secret_key=s.langfuse_secret_key,
            host=s.langfuse_host,
        )
        # auth_check returns True when keys+host are valid; don't hard-fail
        # on a network hiccup — the handler will retry on real events.
        try:
            ok = client.auth_check()
            if ok:
                logger.info(
                    "Langfuse ready (host=%s, project=%s)",
                    s.langfuse_host, s.langfuse_public_key[:10] + "…",
                )
            else:
                logger.warning(
                    "Langfuse auth_check failed — check PUBLIC/SECRET keys and HOST."
                )
        except Exception as e:
            logger.warning("Langfuse auth_check raised: %s (continuing)", e)

        atexit.register(_flush_on_exit)
        _initialized = True
        return True
    except Exception:
        logger.exception("Failed to initialize Langfuse — continuing without observability")
        return False


def _flush_on_exit() -> None:
    """Flush pending events so short-lived scripts don't drop traces."""
    try:
        from langfuse import get_client
        get_client().flush()
    except Exception:
        pass


def get_langfuse_callbacks(settings: Settings | None = None) -> list[Any]:
    """Return LangChain callbacks that push traces to Langfuse (or [])."""
    s = settings or get_settings()
    if not s.langfuse_enabled:
        return []
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        logger.warning("LANGFUSE_ENABLED=true but keys missing — skipping.")
        return []

    if not _init_langfuse_once(s):
        return []

    try:
        from langfuse.langchain import CallbackHandler
        return [CallbackHandler()]
    except Exception:
        logger.exception("Failed to build Langfuse CallbackHandler")
        return []
