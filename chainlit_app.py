"""Chainlit entry point — conversational UI for Madeleine.

Run with:
    uv run chainlit run chainlit_app.py -w

Features:
- Per-session agent with persistent in-memory checkpointer (thread_id = Chainlit session id)
- Streaming: tokens stream to the UI as the LLM generates
- Tool calls rendered as collapsible steps with name + input + output
- Starter prompts that mirror the 3 mandatory test scenarios
"""

from __future__ import annotations

import logging
import uuid

import chainlit as cl
from langchain_core.messages import AIMessageChunk, HumanMessage

from app.agent import build_agent, default_config
from app.config import get_settings

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Starters — prefilled suggestions mirroring the 3 mandatory test scenarios
# ─────────────────────────────────────────────────────────────────────────────

@cl.set_starters
async def set_starters() -> list[cl.Starter]:
    return [
        cl.Starter(
            label="🥐 Ventes de la semaine",
            message="Combien de croissants j'ai vendu la semaine dernière ?",
        ),
        cl.Starter(
            label="🧈 Stock de beurre",
            message="Il me reste combien de beurre ? Faut que je commande ?",
        ),
        cl.Starter(
            label="✉️ Commande Dupont",
            message="Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont.",
        ),
        cl.Starter(
            label="🥖 Production de demain",
            message="Qu'est-ce que je dois pétrir demain matin ? Donne-moi une prévision.",
        ),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_chat_start
async def on_chat_start() -> None:
    settings = get_settings()
    agent = build_agent()
    thread_id = str(uuid.uuid4())

    cl.user_session.set("agent", agent)
    cl.user_session.set("thread_id", thread_id)

    logger.info("New chat session thread_id=%s llm=%s", thread_id, settings.llm_provider)


@cl.on_message
async def on_message(message: cl.Message) -> None:
    agent = cl.user_session.get("agent")
    thread_id = cl.user_session.get("thread_id")
    if agent is None or thread_id is None:
        await cl.Message(content="Session non initialisée, veuillez rafraîchir.").send()
        return

    config = default_config(thread_id=thread_id)
    answer = cl.Message(content="")

    # Stream messages from the LangGraph agent.
    # We listen to:
    # - ``messages`` stream mode → token-by-token streaming for AI messages
    # - ``updates`` stream mode → structured updates we turn into Chainlit steps
    async for stream_mode, chunk in agent.astream(
        {"messages": [HumanMessage(content=message.content)]},
        config=config,
        stream_mode=["messages", "updates"],
    ):
        if stream_mode == "messages":
            msg_chunk, _metadata = chunk
            if isinstance(msg_chunk, AIMessageChunk) and msg_chunk.content:
                if isinstance(msg_chunk.content, str):
                    await answer.stream_token(msg_chunk.content)
                else:
                    # Anthropic returns a list of content blocks; concat text parts only.
                    for part in msg_chunk.content:
                        if isinstance(part, dict) and part.get("type") == "text":
                            await answer.stream_token(part.get("text", ""))
        elif stream_mode == "updates":
            await _render_tool_updates(chunk)

    await answer.send()


async def _render_tool_updates(update: dict) -> None:
    """Turn LangGraph node updates into Chainlit Step cards for tool calls."""
    if "tools" not in update:
        return
    tool_messages = update["tools"].get("messages", [])
    for tm in tool_messages:
        step = cl.Step(name=f"🔧 {tm.name}", type="tool")
        step.input = getattr(tm, "tool_input", None)
        step.output = _truncate(str(tm.content), 4000)
        await step.send()


def _truncate(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n… (tronqué, {len(s) - limit} caractères)"
