"""Chainlit entry point — *voice-first* Madeleine.

Run with:
    uv run chainlit run chainlit_app_voice.py -w

Design:
- Uses Chainlit's audio hooks (``on_audio_start / on_audio_chunk /
  on_audio_end``) to ferry PCM16 audio from the browser mic into an
  OpenAI Realtime WebSocket session (``app.realtime.openai_realtime``).
- Audio out from the model is streamed back via
  ``cl.context.emitter.send_audio_chunk`` — Chainlit's built-in 24 kHz
  PCM16 audio player handles playback.
- Tool calls execute exactly like in the text mode (same ``ALL_TOOLS``),
  so the evals/tests keep their meaning.
- If ``OPENAI_API_KEY`` is missing, we transparently fall back to the
  text-only LangGraph agent so the app still works.

Why a separate file and not a ``voice=true`` flag in ``chainlit_app.py``?
To keep the text path trivially runnable and debuggable, and to make the
voice-specific Chainlit config (``[features.audio] enabled = true``) an
opt-in rather than a silent behaviour change. A single Chainlit process
cannot mix two event-loop shapes cleanly.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import chainlit as cl
from langchain_core.messages import AIMessageChunk, HumanMessage

from app.agent import build_agent, default_config
from app.config import get_settings
from app.realtime import (
    RealtimeConnectionError,
    RealtimeSession,
    VoiceCallbacks,
    is_available,
)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Starters — same 4 as text mode so Madeleine can use them by tap OR by voice
# ─────────────────────────────────────────────────────────────────────────────

@cl.set_starters
async def set_starters() -> list[cl.Starter]:
    return [
        cl.Starter(
            label="🎙️ Ventes de la semaine",
            message="Combien de croissants j'ai vendu la semaine dernière ?",
        ),
        cl.Starter(
            label="🎙️ Stock de beurre",
            message="Il me reste combien de beurre ? Faut que je commande ?",
        ),
        cl.Starter(
            label="🎙️ Commande Dupont",
            message="Prépare-moi un mail pour commander 50kg de farine T65 chez Minoterie Dupont.",
        ),
        cl.Starter(
            label="🎙️ Production de demain",
            message="Qu'est-ce que je dois pétrir demain matin ? Donne-moi une prévision.",
        ),
    ]


# ─────────────────────────────────────────────────────────────────────────────
# Session lifecycle
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_chat_start
async def on_chat_start() -> None:
    """Greet Madeleine and prepare both the text fallback and voice paths.

    We build the text agent eagerly because (a) typed input and starters
    still go through it when ``OPENAI_API_KEY`` is absent, and (b) we use
    it as a safety net if the Realtime WebSocket fails mid-conversation.
    The voice session itself is lazy — it only opens when Madeleine clicks
    the mic icon, so we don't burn an OpenAI Realtime session per refresh.
    """
    settings = get_settings()
    agent = build_agent()
    thread_id = str(uuid.uuid4())
    cl.user_session.set("agent", agent)
    cl.user_session.set("thread_id", thread_id)
    cl.user_session.set("voice_session", None)
    cl.user_session.set("assistant_msg", None)

    voice_enabled = is_available(settings)
    logger.info(
        "Voice chat session thread_id=%s llm=%s voice_available=%s",
        thread_id, settings.llm_provider, voice_enabled,
    )

    intro = (
        "🎙️ **Bonjour Madeleine !** Mode vocal activé — appuie sur l'icône "
        "micro en bas de l'écran et parle-moi normalement. Je te réponds à la voix.\n\n"
        "_Tu peux aussi taper tes questions, comme en mode texte classique._"
    )
    if not voice_enabled:
        intro += (
            "\n\n⚠️ _Clé `OPENAI_API_KEY` absente — le micro va rester désactivé. "
            "Je te répondrai par écrit via Claude/Gemma en attendant._"
        )
    await cl.Message(content=intro, author="Madeleine").send()


@cl.on_chat_end
async def on_chat_end() -> None:
    """Best-effort cleanup so we don't leak WebSockets between refreshes."""
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is not None:
        logger.info("Closing voice session on chat end")
        try:
            await session.close()
        except Exception:
            logger.exception("Failed to close voice session cleanly")


# ─────────────────────────────────────────────────────────────────────────────
# Voice path — Chainlit audio hooks
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_audio_start
async def on_audio_start() -> bool:
    """Gate the mic: return True only once a Realtime session is ready.

    Chainlit calls this before forwarding any audio chunk. Returning False
    tells the UI to flip the mic back off and show the "voice unavailable"
    pill — much better than failing on the first chunk.
    """
    if not is_available():
        await cl.ErrorMessage(
            content=(
                "Pas de clé `OPENAI_API_KEY` configurée côté serveur — "
                "le mode voix a besoin du modèle `gpt-realtime`. "
                "Ajoute la clé dans `.env` et relance l'app."
            )
        ).send()
        return False

    existing: RealtimeSession | None = cl.user_session.get("voice_session")
    if existing is not None:
        return True  # mic resumed on an existing session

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
        on_error=_handle_error,
    )
    session = RealtimeSession(callbacks=callbacks)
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
    """Pipe one raw PCM16 chunk into the Realtime input buffer.

    Chainlit's default capture already delivers ``mimeType='pcm16'`` at
    24 kHz mono (see ``.chainlit/config.toml → [features.audio]``), which
    matches OpenAI's native Realtime format. No conversion needed.
    """
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is None:
        return
    try:
        await session.send_audio_chunk(chunk.data)
    except Exception:
        logger.exception("Dropping audio chunk — will try next one")


@cl.on_audio_end
async def on_audio_end() -> None:
    """User released the mic. Server VAD usually already triggered a response;
    this call is a safety-commit in case the browser cut audio early."""
    session: RealtimeSession | None = cl.user_session.get("voice_session")
    if session is None:
        return
    try:
        await session.commit_audio()
    except Exception:
        logger.exception("commit_audio failed (likely harmless with VAD on)")


# ─────────────────────────────────────────────────────────────────────────────
# Text path — typed input or starter click
# ─────────────────────────────────────────────────────────────────────────────

@cl.on_message
async def on_message(message: cl.Message) -> None:
    """Route typed messages. If a voice session is live, inject text into it
    so the reply comes back as speech. Otherwise fall back to the LangGraph
    text agent (same behaviour as ``chainlit_app.py``)."""
    voice_session: RealtimeSession | None = cl.user_session.get("voice_session")

    if voice_session is not None:
        try:
            cl.user_session.set("assistant_msg", None)
            await voice_session.send_text(message.content)
            return
        except Exception:
            logger.exception("Voice session failed on text injection, falling back to text agent")

    await _run_text_agent(message.content)


# ─────────────────────────────────────────────────────────────────────────────
# Realtime → Chainlit bridge callbacks
# ─────────────────────────────────────────────────────────────────────────────

async def _handle_audio_delta(pcm_bytes: bytes, item_id: str) -> None:
    """Forward one model audio delta to the browser's PCM player."""
    await cl.context.emitter.send_audio_chunk(
        {
            "track": item_id or "madeleine",
            "mimeType": "pcm16",
            "data": pcm_bytes,
        }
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
    """Fill the placeholder user bubble with what Whisper heard.

    The bubble was sent already on ``on_speech_stopped`` so the visual order
    stays « user » → « assistant », even though Whisper can take a second
    longer than the TTS of the assistant's first tokens.
    """
    transcript = (transcript or "").strip()
    placeholder: cl.Message | None = cl.user_session.get("pending_user_msg")
    cl.user_session.set("pending_user_msg", None)

    if placeholder is not None:
        placeholder.content = transcript or "_(inaudible)_"
        await placeholder.update()
        return

    # No placeholder → fallback: send a fresh bubble so we never lose the transcript
    if transcript:
        await cl.Message(
            content=transcript, author="Madeleine (voix)", type="user_message"
        ).send()


async def _handle_user_speech_started() -> None:
    """Barge-in: the user started talking while Madeleine was answering.
    Stop playback on the client so the voices don't overlap."""
    with _Silent():
        await cl.context.emitter.send_audio_interrupt()


async def _handle_user_speech_stopped() -> None:
    """Render a placeholder user bubble as soon as the user stops talking.

    Whisper transcription can take a beat (~500 ms), and the model can start
    streaming its reply transcript in parallel. Without this placeholder, the
    UI renders « Madeleine » replying BEFORE the user bubble, which feels
    backwards. We send an empty bubble now, fill it via
    ``_handle_user_transcript`` once Whisper is done.
    """
    msg = cl.Message(
        content="🎙️ …",
        author="Madeleine (voix)",
        type="user_message",
    )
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
    """Surface tool calls as Chainlit steps — same UX as text mode."""
    step = cl.Step(name=f"🔧 {name}", type="tool")
    step.input = _pretty_json(args)
    await step.send()
    pending: dict[str, cl.Step] = cl.user_session.get("voice_pending_tools") or {}
    pending[name] = step
    cl.user_session.set("voice_pending_tools", pending)


async def _handle_tool_finished(name: str, result: Any, ok: bool) -> None:
    pending: dict[str, cl.Step] = cl.user_session.get("voice_pending_tools") or {}
    step = pending.pop(name, None)
    cl.user_session.set("voice_pending_tools", pending)
    formatted = _pretty_json(result)
    if step is not None:
        step.output = formatted
        if not ok:
            step.is_error = True
        await step.update()
    else:
        async with cl.Step(name=f"🔧 {name}", type="tool") as fallback:
            fallback.output = formatted
            if not ok:
                fallback.is_error = True

    # Charts: render the Plotly figure inline so Madeleine SEES her graph in
    # voice mode too (not just hears "voici votre courbe"). Mirrors the text
    # app's ``_maybe_render_chart`` behaviour.
    if ok:
        await _maybe_render_chart(result)


async def _maybe_render_chart(content: Any) -> None:
    """If a tool returned a Plotly payload, emit a ``cl.Plotly`` element."""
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
        logger.exception("Could not rebuild Plotly figure in voice mode")
        return
    await cl.Message(
        content=payload.get("summary") or "",
        author="Madeleine",
        elements=[cl.Plotly(name="sales_chart", figure=fig, display="inline")],
    ).send()


async def _handle_error(message: str) -> None:
    await cl.ErrorMessage(content=f"❌ Erreur mode vocal : {message}").send()


# ─────────────────────────────────────────────────────────────────────────────
# Text-agent fallback (copied from chainlit_app.py, trimmed)
# ─────────────────────────────────────────────────────────────────────────────

async def _run_text_agent(user_text: str) -> None:
    agent = cl.user_session.get("agent")
    thread_id = cl.user_session.get("thread_id")
    if agent is None or thread_id is None:
        await cl.Message(content="Session non initialisée, veuillez rafraîchir.").send()
        return

    config = default_config(thread_id=thread_id)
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
        await answer.send()
    except Exception as e:
        logger.exception("Text agent crashed")
        await cl.Message(
            content=(
                "❌ **Erreur pendant le traitement.**\n\n"
                f"```\n{type(e).__name__}: {e}\n```"
            ),
            author="system",
        ).send()


async def _render_tool_updates(update: dict) -> None:
    for node_name, node_update in update.items():
        if node_name != "tools":
            continue
        for tm in node_update.get("messages", []) or []:
            name = getattr(tm, "name", "tool")
            content = getattr(tm, "content", "")
            status = getattr(tm, "status", None)
            label = f"🔧 {name}" if status in (None, "success") else f"⚠️ {name} (status={status})"
            async with cl.Step(name=label, type="tool") as step:
                step.output = _pretty_json(content)


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def _pretty_json(value: Any, limit: int = 4000) -> str:
    """Best-effort pretty JSON for Chainlit step cards."""
    try:
        if isinstance(value, (dict, list)):
            pretty = json.dumps(value, ensure_ascii=False, indent=2, default=str)
        elif isinstance(value, str):
            try:
                pretty = json.dumps(json.loads(value), ensure_ascii=False, indent=2)
            except (ValueError, TypeError):
                pretty = value
        else:
            pretty = str(value)
    except Exception:
        pretty = str(value)
    if len(pretty) > limit:
        pretty = pretty[:limit] + f"\n… (tronqué, {len(pretty) - limit} caractères)"
    return f"```json\n{pretty}\n```" if pretty.startswith(("{", "[")) else pretty


class _Silent:
    """Tiny helper: swallow exceptions so a UI bug never kills audio routing."""
    def __enter__(self) -> _Silent:
        return self
    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is not None:
            logger.debug("Silenced exception in voice callback: %s", exc)
        return True
