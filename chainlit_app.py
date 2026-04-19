"""Chainlit entry point — text + optional voice, single app.

Run:
    uv run chainlit run chainlit_app.py -w

Two modes, one entry :

- **Text** (default, always works) — Madeleine types, the LangGraph agent
  replies token-by-token. Model is picked in the top-right chat settings
  dropdown (Anthropic / OpenAI / Gemma).
- **Voice** (opt-in, requires ``OPENAI_API_KEY``) — Madeleine clicks the mic
  icon in the composer, speaks, and gets a streamed spoken reply. Wires
  into OpenAI Realtime via ``app.realtime.openai_realtime``, reusing the
  **exact same 9 tools** as text mode so behaviour stays aligned.

If ``OPENAI_API_KEY`` is missing, clicking the mic shows a graceful error
instead of crashing. The text flow is 100% unchanged, so anyone without
an OpenAI key still gets a perfectly working assistant.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import chainlit as cl
from chainlit.input_widget import Select
from langchain_core.messages import AIMessageChunk, HumanMessage

from app.agent import build_agent, default_config
from app.config import get_settings
from app.llm import build_llm_for_provider
from app.observability.langfuse_setup import get_langfuse_callbacks
from app.realtime import (
    RealtimeConnectionError,
    RealtimeSession,
    VoiceCallbacks,
    is_available as voice_is_available,
)

# LLM provider labels shown in the Chainlit chat-settings dropdown. Order
# matters — ``initial_index = 0`` → Anthropic (Claude Haiku) is used by
# default on a fresh session. Voice mode always talks to OpenAI Realtime
# regardless of what's picked here.
PROVIDER_CHOICES: list[tuple[str, str]] = [
    ("anthropic", "Anthropic — Claude Haiku 4.5 (défaut, ~3 s)"),
    ("openai",    "OpenAI — GPT-4.1 mini (~4 s)"),
    ("gemma",     "Gemma 4 26B MoE — self-hosted DGX Spark (~12 s)"),
]

# OpenAI Realtime voices. Selection restricted to the four that sound most
# like a 55-ish female baker. Default ``marin`` is the GA-quality warm voice
# OpenAI recommends; the 3 others give Madeleine a different vibe for demos.
VOICE_CHOICES: list[tuple[str, str]] = [
    ("marin",   "Marin — chaleureuse, naturelle (défaut)"),
    ("sage",    "Sage — posée, mûre"),
    ("shimmer", "Shimmer — claire, dynamique"),
    ("coral",   "Coral — jeune, enjouée"),
]

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Starters — homepage tiles mirroring the brief + two bonus scenarios
# ─────────────────────────────────────────────────────────────────────────────

_STARTERS_FR: list[cl.Starter] = [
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

_STARTERS_EN: list[cl.Starter] = [
    cl.Starter(
        label="🥐 Last week's sales",
        message="How many croissants did I sell last week?",
    ),
    cl.Starter(
        label="🧈 Butter stock",
        message="How much butter do I have left? Should I reorder?",
    ),
    cl.Starter(
        label="✉️ Order flour from Dupont",
        message="Draft an email to order 50kg of T65 flour from Minoterie Dupont.",
    ),
    cl.Starter(
        label="🥖 Tomorrow's baking plan",
        message="What should I bake tomorrow morning? Give me a forecast.",
    ),
    cl.Starter(
        label="📈 Sales chart",
        message="Show me a chart of croissant sales over time.",
    ),
]


@cl.set_starters
async def set_starters(
    user: cl.User | None = None,  # noqa: ARG001 — kept for Chainlit's signature
    language: str | None = None,
) -> list[cl.Starter]:
    """Language-aware starter pills.

    Chainlit passes the browser's detected language (``fr-FR``, ``en-US``, …).
    We serve English starters to anyone whose browser is not French — simple
    and accurate enough without a real i18n stack.
    """
    if language and not language.lower().startswith("fr"):
        return _STARTERS_EN
    return _STARTERS_FR


# ─────────────────────────────────────────────────────────────────────────────
# Lifecycle
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_chat_start
async def on_chat_start() -> None:
    """Boot a fresh session.

    Mounts the Chainlit chat-settings panel (top-right gear) with a model
    selector so the user can switch LLM provider without restarting the app.
    No greeting banner — the starters UI is the homepage. Voice is handled
    lazily on mic click.
    """
    await cl.ChatSettings(
        [
            Select(
                id="model",
                label="Modèle IA (texte)",
                values=[label for _, label in PROVIDER_CHOICES],
                initial_index=0,
            ),
            Select(
                id="voice",
                label="Voix (mode vocal)",
                values=[label for _, label in VOICE_CHOICES],
                initial_index=0,
            ),
        ]
    ).send()
    await _init_session(
        provider=PROVIDER_CHOICES[0][0], voice=VOICE_CHOICES[0][0]
    )


@cl.on_settings_update
async def on_settings_update(settings_update: dict) -> None:
    """Apply the new model / voice chosen from the chat settings panel.

    Switching the **text model** resets the conversation (new thread_id).
    Switching the **voice** only takes effect the next time the user opens
    a voice session (click the mic) — Realtime doesn't hot-swap voice
    mid-session.
    """
    model_label = settings_update.get("model") or PROVIDER_CHOICES[0][1]
    voice_label = settings_update.get("voice") or VOICE_CHOICES[0][1]
    provider = _provider_from_label(model_label)
    voice = _voice_from_label(voice_label)

    previous_provider = cl.user_session.get("provider")
    previous_voice = cl.user_session.get("voice") or VOICE_CHOICES[0][0]

    if provider != previous_provider:
        await _init_session(provider=provider, voice=voice)
        await cl.Message(
            content=f"_Modèle changé : **{model_label}**. Nouvelle conversation démarrée._",
            author="system",
        ).send()
        return

    if voice != previous_voice:
        cl.user_session.set("voice", voice)
        await cl.Message(
            content=(
                f"_Voix changée : **{voice_label}**. "
                "Re-clique le micro pour l'appliquer à la prochaine session vocale._"
            ),
            author="system",
        ).send()


@cl.on_chat_end
async def on_chat_end() -> None:
    """Best-effort voice cleanup so a WebSocket doesn't outlive the page."""
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is not None:
        try:
            await session.close()
        except Exception:
            logger.exception("Failed to close voice session cleanly")


def _provider_from_label(label: str) -> str:
    for provider, lbl in PROVIDER_CHOICES:
        if lbl == label:
            return provider
    return PROVIDER_CHOICES[0][0]


def _voice_from_label(label: str) -> str:
    for voice, lbl in VOICE_CHOICES:
        if lbl == label:
            return voice
    return VOICE_CHOICES[0][0]


async def _init_session(provider: str, voice: str = "marin") -> None:
    """(Re)build the text agent for the given provider and reset the thread."""
    model = build_llm_for_provider(provider)  # type: ignore[arg-type]
    agent = build_agent(model=model)
    thread_id = str(uuid.uuid4())

    cl.user_session.set("agent", agent)
    cl.user_session.set("thread_id", thread_id)
    cl.user_session.set("provider", provider)
    cl.user_session.set("voice", voice)
    cl.user_session.set("voice_session", None)   # voice is opt-in per mic click
    cl.user_session.set("assistant_msg", None)
    cl.user_session.set("pending_user_msg", None)
    cl.user_session.set("voice_pending_tools", {})

    logger.info(
        "Session (re)started thread_id=%s llm=%s voice=%s", thread_id, provider, voice
    )


# ─────────────────────────────────────────────────────────────────────────────
# Text path — typed input, or starter click
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_message
async def on_message(message: cl.Message) -> None:
    """Route a typed message.

    If a voice session is currently open (user clicked the mic), inject the
    text into it so the reply comes back as speech. Otherwise run the plain
    LangGraph text agent.
    """
    voice_session: RealtimeSession | None = cl.user_session.get("voice_session")
    if voice_session is not None:
        try:
            cl.user_session.set("assistant_msg", None)
            await voice_session.send_text(message.content)
            return
        except Exception:
            logger.exception("Voice session failed on text injection — falling back to text agent")

    await _run_text_agent(message.content)


async def _run_text_agent(user_text: str) -> None:
    agent = cl.user_session.get("agent")
    thread_id = cl.user_session.get("thread_id")
    if agent is None or thread_id is None:
        await cl.Message(content="Session non initialisée, veuillez rafraîchir.").send()
        return

    config = default_config(thread_id=thread_id)
    # Own the Langfuse callback so we can recover the trace_id post-stream and
    # attach it to feedback actions. Empty list when Langfuse is off.
    lf_callbacks = get_langfuse_callbacks()
    if lf_callbacks:
        config["callbacks"] = lf_callbacks
    answer = cl.Message(content="", author="Madeleine")

    try:
        async for stream_mode, chunk in agent.astream(
            {"messages": [HumanMessage(content=user_text)]},
            config=config,
            stream_mode=["messages", "updates"],
        ):
            if stream_mode == "messages":
                msg_chunk, _meta = chunk
                if isinstance(msg_chunk, AIMessageChunk) and msg_chunk.content:
                    if isinstance(msg_chunk.content, str):
                        await answer.stream_token(msg_chunk.content)
                    else:
                        for part in msg_chunk.content:
                            if isinstance(part, dict) and part.get("type") == "text":
                                await answer.stream_token(part.get("text", ""))
            elif stream_mode == "updates":
                await _render_tool_updates(chunk)

        # Feedback actions (👍 / 👎) wired to Langfuse scores.
        trace_id = (
            getattr(lf_callbacks[0], "last_trace_id", None) if lf_callbacks else None
        )
        if trace_id:
            up_id = f"fb-up-{trace_id}"
            down_id = f"fb-down-{trace_id}"
            answer.actions = [
                cl.Action(
                    id=up_id, name="feedback_up",
                    payload={"trace_id": trace_id, "value": 1, "sibling_id": down_id},
                    icon="thumbs-up",
                    tooltip="Cette réponse m'a aidée",
                ),
                cl.Action(
                    id=down_id, name="feedback_down",
                    payload={"trace_id": trace_id, "value": 0, "sibling_id": up_id},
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
# Voice path — Chainlit audio hooks (opt-in, needs OPENAI_API_KEY)
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_audio_start
async def on_audio_start() -> bool:
    """Gate the mic: only open a Realtime session if we have an OpenAI key."""
    if not voice_is_available():
        await cl.ErrorMessage(
            content=(
                "Mode vocal indisponible : configure `OPENAI_API_KEY` dans `.env` "
                "et relance l'app pour parler en voix. Le mode texte continue de "
                "fonctionner normalement."
            )
        ).send()
        return False

    existing: RealtimeSession | None = cl.user_session.get("voice_session")
    if existing is not None:
        return True  # mic resumed on an already-open session

    callbacks = VoiceCallbacks(
        on_audio_delta=_handle_audio_delta,
        on_assistant_transcript_delta=_handle_transcript_delta,
        on_assistant_transcript_done=_handle_transcript_done,
        on_user_transcript_done=_handle_user_transcript,
        on_speech_started=_handle_user_speech_started,
        on_speech_stopped=_handle_user_speech_stopped,
        on_response_started=_handle_response_started,
        on_response_completed=_handle_response_completed,
        on_tool_started=_handle_tool_started,
        on_tool_finished=_handle_tool_finished,
        on_error=_handle_voice_error,
    )
    chosen_voice = cl.user_session.get("voice") or VOICE_CHOICES[0][0]
    session = RealtimeSession(callbacks=callbacks, voice=chosen_voice)
    try:
        await session.start()
    except RealtimeConnectionError as exc:
        logger.error("Failed to start voice session: %s", exc)
        await cl.ErrorMessage(
            content=f"Impossible d'ouvrir la ligne vocale : {exc}"
        ).send()
        return False

    cl.user_session.set("voice_session", session)
    cl.user_session.set("assistant_msg", None)
    logger.info("Voice session open")
    return True


@cl.on_audio_chunk
async def on_audio_chunk(chunk: cl.InputAudioChunk) -> None:
    """Pipe one raw PCM16 24 kHz chunk from the browser into Realtime."""
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is None:
        return
    try:
        await session.send_audio_chunk(chunk.data)
    except Exception:
        logger.exception("Dropping audio chunk — will try next one")


@cl.on_audio_end
async def on_audio_end() -> None:
    """Mic released. Under server-VAD this is a no-op (see commit_audio doc)."""
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is None:
        return
    try:
        await session.commit_audio()
    except Exception:
        logger.exception("commit_audio failed (harmless under server_vad)")


# ─────────────────────────────────────────────────────────────────────────────
# Voice callbacks — bridge RealtimeSession events to Chainlit UI
# ─────────────────────────────────────────────────────────────────────────────

async def _handle_audio_delta(pcm_bytes: bytes, item_id: str) -> None:
    """Forward one model audio delta to the browser's PCM player."""
    await cl.context.emitter.send_audio_chunk(
        {"track": item_id or "madeleine", "mimeType": "pcm16", "data": pcm_bytes}
    )


async def _ensure_assistant_msg() -> cl.Message:
    msg: cl.Message | None = cl.user_session.get("assistant_msg")
    if msg is None:
        msg = cl.Message(content="", author="Madeleine")
        cl.user_session.set("assistant_msg", msg)
    return msg


async def _handle_transcript_delta(delta: str) -> None:
    if not delta:
        return
    msg = await _ensure_assistant_msg()
    await msg.stream_token(delta)


async def _handle_transcript_done(full: str) -> None:
    msg: cl.Message | None = cl.user_session.get("assistant_msg")
    if msg is None:
        if full:
            await cl.Message(content=full, author="Madeleine").send()
        return
    await msg.send()
    cl.user_session.set("assistant_msg", None)


async def _handle_user_transcript(transcript: str) -> None:
    """Fill the placeholder user bubble with what Whisper heard."""
    transcript = (transcript or "").strip()
    placeholder: cl.Message | None = cl.user_session.get("pending_user_msg")
    cl.user_session.set("pending_user_msg", None)
    if placeholder is not None:
        placeholder.content = transcript or "_(inaudible)_"
        await placeholder.update()
        return
    # No placeholder → send a fresh bubble so we never lose the transcript.
    if transcript:
        await cl.Message(
            content=transcript, author="Madeleine (voix)", type="user_message"
        ).send()


async def _handle_user_speech_started() -> None:
    """Barge-in : stop playback on the client so the two voices don't overlap."""
    try:
        await cl.context.emitter.send_audio_interrupt()
    except Exception:
        logger.debug("send_audio_interrupt failed (probably fine)")


async def _handle_user_speech_stopped() -> None:
    """Render the placeholder user bubble as soon as the user stops talking.

    Whisper can take ~500 ms to transcribe while the model starts streaming
    its reply transcript immediately. Without this placeholder the UI would
    render « Madeleine » replying BEFORE the user bubble, which reads wrong.
    The bubble is filled in ``_handle_user_transcript`` when Whisper is done.
    """
    # Minimal "typing indicator" placeholder — filled in with the Whisper
    # transcript by ``_handle_user_transcript``. No emoji so it blends with
    # the rest of the UI (avatar + author label already signal voice input).
    msg = cl.Message(content="…", author="Madeleine (voix)", type="user_message")
    await msg.send()
    cl.user_session.set("pending_user_msg", msg)


async def _handle_response_started() -> None:
    cl.user_session.set("assistant_msg", None)


async def _handle_response_completed() -> None:
    msg: cl.Message | None = cl.user_session.get("assistant_msg")
    if msg is not None and msg.content:
        await msg.send()
        cl.user_session.set("assistant_msg", None)


async def _handle_tool_started(name: str, args: dict[str, Any]) -> None:
    """Surface voice-mode tool calls as Chainlit steps — same UX as text."""
    step = cl.Step(name=name, type="tool")
    step.input = _format_tool_output(args)
    await step.send()
    pending: dict[str, cl.Step] = cl.user_session.get("voice_pending_tools") or {}
    pending[name] = step
    cl.user_session.set("voice_pending_tools", pending)


async def _handle_tool_finished(name: str, result: Any, ok: bool) -> None:
    pending: dict[str, cl.Step] = cl.user_session.get("voice_pending_tools") or {}
    step = pending.pop(name, None)
    cl.user_session.set("voice_pending_tools", pending)
    formatted = _format_tool_output(result)
    if step is not None:
        step.output = formatted
        if not ok:
            step.is_error = True
        await step.update()
    else:
        async with cl.Step(name=name, type="tool") as fallback:
            fallback.output = formatted
            if not ok:
                fallback.is_error = True
    # Share the chart-rendering path with text mode.
    if ok:
        await _maybe_render_chart(result)


async def _handle_voice_error(message: str) -> None:
    await cl.ErrorMessage(content=f"❌ Erreur mode vocal : {message}").send()


# ─────────────────────────────────────────────────────────────────────────────
# Feedback actions — wired straight to Langfuse scores (no data layer)
# ─────────────────────────────────────────────────────────────────────────────

@cl.action_callback("feedback_up")
async def _on_feedback_up(action: cl.Action) -> None:
    await _push_user_feedback(action, ack="Merci, c'est noté !")


@cl.action_callback("feedback_down")
async def _on_feedback_down(action: cl.Action) -> None:
    await _push_user_feedback(action, ack="Compris, je note la critique.")


async def _push_user_feedback(action: cl.Action, ack: str) -> None:
    """Create a ``user_feedback`` score on the trace this message belongs to,
    then remove BOTH thumb buttons (vote is one-shot per agent reply).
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

    await action.remove()
    if sibling_id and action.forId:
        sibling_stub = cl.Action(
            id=sibling_id, forId=action.forId, name="_sibling", payload={}, label="",
        )
        try:
            await sibling_stub.remove()
        except Exception:
            pass
    await cl.Message(content=f"_{ack}_", author="system").send()


# ─────────────────────────────────────────────────────────────────────────────
# Tool-call rendering — text agent (voice mode uses _handle_tool_*)
# ─────────────────────────────────────────────────────────────────────────────

async def _render_tool_updates(update: dict) -> None:
    """Turn LangGraph node updates into Chainlit Step cards for tool calls."""
    for node_name, node_update in update.items():
        if node_name != "tools":
            continue
        for tm in node_update.get("messages", []) or []:
            name = getattr(tm, "name", "tool")
            content = getattr(tm, "content", "")
            status = getattr(tm, "status", None)
            label = name
            if status and status != "success":
                label = f"{name} (status {status})"
            async with cl.Step(name=label, type="tool") as step:
                step.output = _format_tool_output(content)
            await _maybe_render_chart(content)


async def _maybe_render_chart(content: object) -> None:
    """If the tool output is a chart payload, render it as cl.Plotly inline."""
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
    """Render tool output (dict/list/string) as a readable JSON code block."""
    if isinstance(content, (dict, list)):
        return _to_json_block(content)
    if isinstance(content, str):
        stripped = content.strip()
        try:
            return _to_json_block(json.loads(stripped))
        except (ValueError, json.JSONDecodeError):
            pass
        try:
            import ast
            return _to_json_block(ast.literal_eval(stripped))
        except (ValueError, SyntaxError):
            pass
        return _truncate(stripped, 4000)
    return _truncate(str(content), 4000)


def _to_json_block(value: object) -> str:
    pretty = json.dumps(value, ensure_ascii=False, indent=2, default=str, sort_keys=False)
    return f"```json\n{_truncate(pretty, 4000)}\n```"


def _truncate(s: str, limit: int) -> str:
    return s if len(s) <= limit else s[:limit] + f"\n… (tronqué, {len(s) - limit} caractères)"
