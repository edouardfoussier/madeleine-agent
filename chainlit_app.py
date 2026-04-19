"""Chainlit entry point — conversational UI for Madeleine.

Run with:
    uv run chainlit run chainlit_app.py -w

Features:
- Per-session agent with persistent in-memory checkpointer (thread_id = Chainlit session id)
- Streaming: tokens stream to the UI as the LLM generates
- Tool calls rendered as collapsible steps with name + pretty-printed JSON
- Starter prompts that mirror the 3 mandatory test scenarios
"""

from __future__ import annotations

import json
import logging
import uuid

import chainlit as cl
from chainlit.input_widget import Select
from langchain_core.messages import AIMessageChunk, HumanMessage

from app.agent import build_agent, default_config
from app.config import get_settings
from app.llm import build_llm_for_provider
from app.observability.langfuse_setup import get_langfuse_callbacks

# Provider labels shown in the Chainlit chat settings dropdown. Order matters —
# the first entry is the default. ``initial_index = 0`` → Anthropic (Claude Haiku)
# is used by default on a fresh session.
PROVIDER_CHOICES: list[tuple[str, str]] = [
    ("anthropic", "Anthropic — Claude Haiku 4.5 (défaut, ~3 s)"),
    ("openai",    "OpenAI — GPT-4.1 mini (~4 s)"),
    ("gemma",     "Gemma 4 26B MoE — self-hosted DGX Spark (~12 s)"),
]

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Starters — prefilled suggestions mirroring the 3 mandatory test scenarios
# ─────────────────────────────────────────────────────────────────────────────

@cl.set_starters
async def set_starters() -> list[cl.Starter]:
    return [
        cl.Starter(
            label="🥐 Ventes de la semaine dernière",
            message="Combien de croissants j'ai vendu la semaine dernière ?",
        ),
        cl.Starter(
            label="🧈 Stock de beurre",
            message="Il me reste combien de beurre ? Faut que je commande ?",
        ),
        cl.Starter(
            label="✉️ Commande de Farine chez Dupont",
            message="Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont.",
        ),
        cl.Starter(
            label="🥖 Production prévue demain",
            message="Qu'est-ce que je dois pétrir demain matin ? Donne-moi une prévision.",
        ),
        cl.Starter(
            label="📈 Graphique des ventes",
            message="Fais-moi un graphique de l'évolution des ventes de croissants.",
        ),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_chat_start
async def on_chat_start() -> None:
    """Boot a fresh session.

    Mounts the Chainlit chat settings panel (top-right gear) with a model
    selector so the user can switch LLM provider without restarting the app.
    Ideal for the demo — Madeleine gets Haiku by default, the reviewer can
    flip to Gemma local or GPT-4.1 mini in one click.
    """
    await cl.ChatSettings(
        [
            Select(
                id="model",
                label="Modèle IA",
                values=[label for _, label in PROVIDER_CHOICES],
                initial_index=0,
            ),
        ]
    ).send()
    await _init_session(provider=PROVIDER_CHOICES[0][0])


@cl.on_settings_update
async def on_settings_update(settings_update: dict) -> None:
    """Swap the LLM (and reset the conversation) when the user picks a new model."""
    label = settings_update.get("model") or PROVIDER_CHOICES[0][1]
    provider = _provider_from_label(label)
    await _init_session(provider=provider)
    await cl.Message(
        content=f"_Modèle changé : **{label}**. Nouvelle conversation démarrée._",
        author="system",
    ).send()


def _provider_from_label(label: str) -> str:
    for provider, lbl in PROVIDER_CHOICES:
        if lbl == label:
            return provider
    return PROVIDER_CHOICES[0][0]


async def _init_session(provider: str) -> None:
    """(Re)build the agent for the given provider and reset the thread."""
    model = build_llm_for_provider(provider)  # type: ignore[arg-type]
    agent = build_agent(model=model)
    thread_id = str(uuid.uuid4())

    cl.user_session.set("agent", agent)
    cl.user_session.set("thread_id", thread_id)
    cl.user_session.set("provider", provider)

    logger.info("Session (re)started thread_id=%s llm=%s", thread_id, provider)


@cl.on_message
async def on_message(message: cl.Message) -> None:
    agent = cl.user_session.get("agent")
    thread_id = cl.user_session.get("thread_id")
    if agent is None or thread_id is None:
        await cl.Message(content="Session non initialisée, veuillez rafraîchir.").send()
        return

    config = default_config(thread_id=thread_id)
    # Own the Langfuse callback so we can recover the trace_id post-stream and
    # attach it to feedback actions (👍 / 👎). Empty list when Langfuse is off.
    lf_callbacks = get_langfuse_callbacks()
    if lf_callbacks:
        config["callbacks"] = lf_callbacks
    # ``author`` maps to ``public/avatars/<slug>.png`` (see Chainlit docs).
    answer = cl.Message(content="", author="Madeleine")

    try:
        # Stream messages from the LangGraph agent.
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
                        # Anthropic returns a list of content blocks; stream text parts only.
                        for part in msg_chunk.content:
                            if isinstance(part, dict) and part.get("type") == "text":
                                await answer.stream_token(part.get("text", ""))
            elif stream_mode == "updates":
                await _render_tool_updates(chunk)

        # Wire thumbs-up / thumbs-down feedback actions if Langfuse captured a
        # trace_id. Madeleine's click pushes a `user_feedback` score on that
        # trace, closing the loop with the same observability stack used for
        # evals. We pre-assign deterministic action ids so each button knows
        # its sibling's id and can mutually-remove on click (one vote per turn,
        # matching Chainlit's native feedback widget behaviour).
        trace_id = (
            getattr(lf_callbacks[0], "last_trace_id", None) if lf_callbacks else None
        )
        if trace_id:
            up_id = f"fb-up-{trace_id}"
            down_id = f"fb-down-{trace_id}"
            answer.actions = [
                cl.Action(
                    id=up_id,
                    name="feedback_up",
                    payload={"trace_id": trace_id, "value": 1, "sibling_id": down_id},
                    # label="Utile",
                    icon="thumbs-up",
                    tooltip="Cette réponse m'a aidée",
                ),
                cl.Action(
                    id=down_id,
                    name="feedback_down",
                    payload={"trace_id": trace_id, "value": 0, "sibling_id": up_id},
                    # label="Pas utile",
                    icon="thumbs-down",
                    tooltip="Cette réponse n'est pas bonne",
                ),
            ]

        await answer.send()

    except Exception as e:
        logger.exception("Agent crashed while handling message")
        await cl.Message(
            content=(
                "❌ **Une erreur est survenue pendant le traitement.**\n\n"
                f"```\n{type(e).__name__}: {e}\n```\n"
                "_La stack trace complète est dans le terminal où tourne Chainlit._"
            ),
            author="system",
        ).send()


# ─────────────────────────────────────────────────────────────────────────────
# Feedback actions — wired straight to Langfuse scores (no Chainlit data layer)
# ─────────────────────────────────────────────────────────────────────────────

@cl.action_callback("feedback_up")
async def _on_feedback_up(action: cl.Action) -> None:
    await _push_user_feedback(action, ack="Merci, c'est noté !")


@cl.action_callback("feedback_down")
async def _on_feedback_down(action: cl.Action) -> None:
    await _push_user_feedback(action, ack="Compris, je note la critique.")


async def _push_user_feedback(action: cl.Action, ack: str) -> None:
    """Create a `user_feedback` score on the trace this message belongs to,
    then remove BOTH thumb buttons (vote is one-shot per agent reply).

    The score lands on the same trace as the LLM-as-judge eval scores, so
    Madeleine's thumbs and the automated evaluation share a single dashboard.
    """
    payload = action.payload or {}
    trace_id = payload.get("trace_id")
    value = float(payload.get("value", 0))
    sibling_id = payload.get("sibling_id")

    if trace_id:
        try:
            from langfuse import get_client

            client = get_client()
            client.create_score(
                name="user_feedback",
                value=value,
                data_type="BOOLEAN",
                trace_id=trace_id,
                comment="Madeleine clicked thumbs-up" if value else "Madeleine clicked thumbs-down",
            )
            client.flush()
            logger.info("Pushed user_feedback=%s on trace %s", value, trace_id)
        except Exception as e:
            logger.warning("Could not push feedback to Langfuse: %s", e)

    # Remove the clicked button.
    await action.remove()
    # Remove its sibling so only one vote per reply (matches the native
    # Chainlit feedback widget behaviour). We rebuild a stub Action with the
    # sibling's id + same forId — Action.remove() simply emits a remove_action
    # event using those two fields, no DB lookup needed.
    if sibling_id and action.forId:
        sibling_stub = cl.Action(
            id=sibling_id,
            forId=action.forId,
            name="_sibling",
            payload={},
            label="",
        )
        try:
            await sibling_stub.remove()
        except Exception:
            pass

    await cl.Message(content=f"_{ack}_", author="system").send()


async def _render_tool_updates(update: dict) -> None:
    """Turn LangGraph node updates into Chainlit Step cards for tool calls.

    LangGraph emits updates keyed by node name. The tools node emits messages
    containing ``ToolMessage`` objects with ``.name`` and ``.content``. We
    pretty-print the output as a fenced JSON block when possible so the
    expander in the Chainlit UI is readable, not a wall of one-line dict.
    """
    for node_name, node_update in update.items():
        if node_name != "tools":
            continue
        for tm in node_update.get("messages", []) or []:
            name = getattr(tm, "name", "tool")
            content = getattr(tm, "content", "")
            status = getattr(tm, "status", None)
            # Keep the step name ASCII-only. Chainlit's avatar endpoint uses
            # ``^[a-zA-Z0-9_ .-]+$`` to build the image URL from the step
            # author — emojis trigger HTTP 400 and leave an empty grey circle.
            # Chainlit automatically prepends "Utilisé " via i18n in the UI.
            label = name
            if status and status != "success":
                label = f"{name} (status {status})"
            async with cl.Step(name=label, type="tool") as step:
                step.output = _format_tool_output(content)

            # If the tool output contains a Plotly spec (render_sales_chart →
            # ``{"type": "chart", "figure": {...}, "title": "..."}``), surface
            # the chart inline as a dedicated cl.Plotly element below the step.
            await _maybe_render_chart(content)


async def _maybe_render_chart(content: object) -> None:
    """If the tool output is a chart payload, render it as cl.Plotly inline.

    Tool-returned payload shape (produced by ``render_sales_chart``) ::

        {"type": "chart", "figure": {...plotly spec...}, "title": "...", ...}

    LangChain stringifies tool outputs, so ``content`` may arrive as a dict
    already OR as its ``str(repr())``. We parse either form.
    """
    payload = content
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (ValueError, json.JSONDecodeError):
            try:
                import ast as _ast
                payload = _ast.literal_eval(payload)
            except (ValueError, SyntaxError):
                return

    if not isinstance(payload, dict) or payload.get("type") != "chart":
        return
    figure_spec = payload.get("figure")
    if not figure_spec:
        return

    try:
        import plotly.graph_objects as go
        fig = go.Figure(figure_spec)
    except Exception:
        logger.exception("Could not rebuild Plotly figure from tool output")
        return

    await cl.Message(
        content=payload.get("summary") or "",
        author="Madeleine",
        elements=[cl.Plotly(name="sales_chart", figure=fig, display="inline")],
    ).send()


def _format_tool_output(content: object) -> str:
    """Render tool output as a readable Markdown code block.

    Tool functions return dicts/lists that LangChain stringifies with ``str()``
    (Python repr-like). We try to parse that back into JSON-like structure so
    Chainlit's markdown viewer shows a proper indented block.
    """
    if isinstance(content, (dict, list)):
        return _to_json_block(content)
    if isinstance(content, str):
        stripped = content.strip()
        try:
            parsed = json.loads(stripped)
            return _to_json_block(parsed)
        except (ValueError, json.JSONDecodeError):
            pass
        try:
            import ast
            parsed = ast.literal_eval(stripped)
            return _to_json_block(parsed)
        except (ValueError, SyntaxError):
            pass
        return _truncate(stripped, 4000)
    return _truncate(str(content), 4000)


def _to_json_block(value: object) -> str:
    pretty = json.dumps(value, ensure_ascii=False, indent=2, default=str, sort_keys=False)
    return f"```json\n{_truncate(pretty, 4000)}\n```"


def _truncate(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n… (tronqué, {len(s) - limit} caractères)"
