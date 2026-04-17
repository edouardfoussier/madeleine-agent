"""LangChain/LangGraph agent — assembly.

We use the high-level ``create_agent`` (LangChain v1.0+ API, replaces the
legacy ``langgraph.prebuilt.create_react_agent``): it gives us a clean
ReAct loop (model ↔ tools) with streaming, checkpointing and message-history
support out of the box.

Rationale for this choice (documented in README):
- Matches AI Sisters' advertised stack ("LangGraph / LangChain")
- Stateful by design (MemorySaver checkpointer) — useful to extend to voice
- Mature, battle-tested, ecosystem-friendly (Chainlit, LangSmith/Langfuse)
- Single-agent / multi-tool is its sweet spot — no over-engineering
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from typing import Any

from langchain.agents import create_agent
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import SystemMessage
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver

from app.config import get_settings
from app.llm import get_llm
from app.observability.langfuse_setup import get_langfuse_callbacks
from app.prompts import build_system_prompt
from app.tools import ALL_TOOLS

logger = logging.getLogger(__name__)


def build_agent(
    model: BaseChatModel | None = None,
    tools: Iterable | None = None,
    checkpointer: MemorySaver | None = None,
) -> Any:
    """Compile the LangGraph agent."""
    model = model or get_llm()
    tools = list(tools) if tools is not None else ALL_TOOLS
    checkpointer = checkpointer or MemorySaver()

    system_prompt = build_system_prompt()
    logger.debug("System prompt length: %d chars", len(system_prompt))

    agent = create_agent(
        model=model,
        tools=tools,
        system_prompt=SystemMessage(content=system_prompt),
        checkpointer=checkpointer,
    )
    logger.info(
        "Agent ready with %d tools: %s",
        len(tools),
        ", ".join(t.name for t in tools),
    )
    return agent


def default_config(thread_id: str = "default") -> RunnableConfig:
    """Build a RunnableConfig wired with observability callbacks."""
    s = get_settings()
    return RunnableConfig(
        configurable={"thread_id": thread_id},
        callbacks=get_langfuse_callbacks(s),
        recursion_limit=25,
        tags=["madeleine-agent", f"llm:{s.llm_provider}"],
    )
