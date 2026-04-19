"""LLM factory.

The agent is LLM-provider-agnostic. At startup we pick the primary provider
from the ``LLM_PROVIDER`` env var. If a fallback is configured, the primary
model is wrapped in a ``with_fallbacks`` Runnable so tool calls silently
failover (e.g. Gemma server off → Claude Haiku takes over).
"""

from __future__ import annotations

import logging
from typing import Literal

from langchain_anthropic import ChatAnthropic
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_openai import ChatOpenAI

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)

Provider = Literal["gemma", "anthropic", "openai"]


def _build(provider: Provider, settings: Settings) -> BaseChatModel:
    """Instantiate a BaseChatModel for the given provider."""
    if provider == "gemma":
        if not settings.gemma_api_base:
            raise ValueError("GEMMA_API_BASE must be set for provider=gemma")
        # Second attempt at ``extra_body={"think": False}`` (Gemma 4 MoE
        # Q4_K_M / llama.cpp). Quick chat is indeed 10× faster — but the
        # evals showed a clean split: every scenario that requires a tool
        # call returns an empty assistant message, every scenario without
        # tools works. The "thinking" block is exactly where Gemma 4
        # deliberates over tool selection and formats the JSON args; skipping
        # it breaks the ReAct loop. Since this app is tool-heavy by design,
        # keep thinking ON. A dedicated chat-only branch of the app could
        # re-enable it.
        return ChatOpenAI(
            model=settings.gemma_model,
            api_key=settings.gemma_api_key or "dummy",
            base_url=settings.gemma_api_base,
            temperature=0.3,
            timeout=60,
            max_retries=1,
        )
    if provider == "anthropic":
        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY must be set for provider=anthropic")
        return ChatAnthropic(
            model_name=settings.anthropic_model,
            api_key=settings.anthropic_api_key,
            temperature=0.3,
            timeout=60,
            max_retries=2,
            stop=None,
        )
    if provider == "openai":
        if not settings.openai_api_key:
            raise ValueError("OPENAI_API_KEY must be set for provider=openai")
        return ChatOpenAI(
            model=settings.openai_model,
            api_key=settings.openai_api_key,
            temperature=0.3,
            timeout=60,
            max_retries=2,
        )
    raise ValueError(f"Unknown provider: {provider}")


def build_llm_for_provider(provider: Provider, settings: Settings | None = None) -> BaseChatModel:
    """Build a model for an *explicit* provider, bypassing the env default.

    Used by the UI to let users switch model on the fly (Chainlit chat settings).
    """
    return _build(provider, settings or get_settings())


def get_llm(settings: Settings | None = None) -> BaseChatModel:
    """Return the configured LLM, with fallback wired in if configured.

    We keep the return type as BaseChatModel so LangGraph's create_react_agent
    can call ``.bind_tools(...)`` cleanly. The fallback is applied on the
    *bound* runnable via ``model.with_fallbacks([...])`` at the agent level
    when needed; here we just pick the primary.
    """
    settings = settings or get_settings()
    primary: Provider = settings.llm_provider
    try:
        model = _build(primary, settings)
        logger.info("LLM primary=%s model=%s", primary, _model_name(primary, settings))
        return model
    except Exception:
        fallback = settings.llm_fallback_provider
        if fallback and fallback != primary:
            logger.warning(
                "LLM primary=%s failed to initialize, falling back to %s",
                primary,
                fallback,
                exc_info=True,
            )
            return _build(fallback, settings)  # type: ignore[arg-type]
        raise


def _model_name(provider: Provider, settings: Settings) -> str:
    return {
        "gemma": settings.gemma_model,
        "anthropic": settings.anthropic_model,
        "openai": settings.openai_model,
    }[provider]
