"""OpenAI Realtime session wrapper, reusing the agent's existing tools.

This module wraps the OpenAI Realtime API (speech-to-speech via WebSocket)
in a small, callback-driven class that Chainlit can drive from its audio
hooks. Key design points:

- **Same tools as the text agent.** We pull ``ALL_TOOLS`` from
  ``app.tools`` and translate each LangChain ``BaseTool`` into the OpenAI
  function schema via ``convert_to_openai_function``. This means voice and
  text stay behaviourally aligned and the existing unit tests / evals still
  reflect what the voice agent can do.

- **Instructions reuse the existing system prompt.** ``build_system_prompt``
  gives us a time-aware persona; we just append a short voice-specific
  addendum ("you are now on a hands-free voice channel, reply concisely").

- **PCM16 mono 24 kHz everywhere.** That's both Chainlit's default
  (``features.audio.sample_rate = 24000`` + ``mimeType = "pcm16"`` on the
  wire) and OpenAI's Realtime raw ``audio/pcm`` format. Zero re-sampling,
  zero re-encoding.

- **Server VAD.** We let the Realtime server handle turn-taking by default.
  When the user interrupts, we forward ``input_audio_buffer.speech_started``
  to the UI so Chainlit can stop the current playback (barge-in).

- **Callbacks, not return values.** The event stream is pushed to
  ``VoiceCallbacks`` because multiple concurrent things happen (audio out,
  text transcript, tool calls). The Chainlit entry point binds these to
  emitter/Message calls.

- **No hard dependency on Chainlit.** The module only depends on ``openai``
  and our tools, so it's trivially unit-testable and can be reused from a
  different UI later.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import os
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from langchain_core.tools import BaseTool
from langchain_core.utils.function_calling import convert_to_openai_function

from app.config import Settings, get_settings
from app.prompts import build_system_prompt
from app.tools import ALL_TOOLS

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# Constants — expose so callers can reference them without hard-coding
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_MODEL = "gpt-realtime"
"""Current GA speech-to-speech model (as of 2025-08, verified Apr 2026).

Older preview slug ``gpt-4o-realtime-preview`` also works but is being phased
out — we prefer the GA model and let users override via env."""

DEFAULT_VOICE = "marin"
"""OpenAI recommends ``marin`` or ``cedar`` for best quality on GA; others
available: ``alloy, ash, ballad, coral, echo, sage, shimmer, verse``."""

SAMPLE_RATE_HZ = 24_000
"""Matches Chainlit's default (``features.audio.sample_rate``) and OpenAI's
native Realtime PCM rate — no resampling needed on either side."""

VOICE_PROMPT_ADDENDUM = """

## Mode vocal (tu es actuellement au téléphone avec Madeleine)
- Tu parles, tu n'écris pas. Garde des phrases courtes et naturelles.
- Pas de listes Markdown ni de tableaux : énonce les 2-3 chiffres les plus \
utiles à l'oral, jamais plus.
- Quand tu appelles un outil, préviens brièvement (« je regarde ça… ») pour \
combler le silence, puis restitue les résultats à l'oral.
- Les confirmations avant action irréversible restent obligatoires, mais \
formule-les comme une question orale simple (« je vous envoie ? »).
"""


# ─────────────────────────────────────────────────────────────────────────────
# Public API
# ─────────────────────────────────────────────────────────────────────────────

class RealtimeConnectionError(RuntimeError):
    """Raised when we cannot establish or maintain a Realtime session.

    Wraps the underlying error so the Chainlit entry point can fall back to
    the text agent with a single ``except``.
    """


AsyncBytesCallback = Callable[[bytes, str], Awaitable[None]]
AsyncTextCallback = Callable[[str], Awaitable[None]]
AsyncToolCallback = Callable[[str, dict[str, Any]], Awaitable[None]]
AsyncToolResultCallback = Callable[[str, Any, bool], Awaitable[None]]
AsyncPlainCallback = Callable[[], Awaitable[None]]
AsyncErrorCallback = Callable[[str], Awaitable[None]]


@dataclass
class VoiceCallbacks:
    """Async hooks the session calls as events stream in from OpenAI.

    All fields are optional — any ``None`` is skipped. Any exception raised
    inside a callback is logged but does not crash the session (we want the
    audio stream to stay alive even if the UI lags on a single step).
    """

    on_audio_delta: AsyncBytesCallback | None = None
    """Receives (pcm16_bytes, response_item_id). The item_id is stable across
    deltas for a given model utterance, so UIs can use it as a "track" key to
    group playback + interrupt it cleanly."""

    on_assistant_transcript_delta: AsyncTextCallback | None = None
    """Text transcript of the assistant's spoken response, streamed token-ish."""

    on_assistant_transcript_done: AsyncTextCallback | None = None
    """Fired once per assistant turn with the final transcript."""

    on_user_transcript_done: AsyncTextCallback | None = None
    """Fired when the server finishes transcribing user audio. Useful to
    surface what Madeleine actually said in the UI."""

    on_speech_started: AsyncPlainCallback | None = None
    """User started speaking — UIs should stop any current playback (barge-in)."""

    on_speech_stopped: AsyncPlainCallback | None = None
    on_response_started: AsyncPlainCallback | None = None
    on_response_completed: AsyncPlainCallback | None = None

    on_tool_started: AsyncToolCallback | None = None
    """Receives (tool_name, arguments). Called just before we execute the
    local tool function, so the UI can show a spinner/step."""

    on_tool_finished: AsyncToolResultCallback | None = None
    """Receives (tool_name, result, ok). ``ok=False`` means the tool raised."""

    on_error: AsyncErrorCallback | None = None


@dataclass
class RealtimeSession:
    """One speech-to-speech conversation with ``gpt-realtime``.

    Lifecycle::

        session = RealtimeSession(callbacks=...)
        await session.start()
        # forward user audio from Chainlit
        await session.send_audio_chunk(pcm16_bytes)
        # … server VAD triggers response automatically …
        # later, when the Chainlit session ends:
        await session.close()

    The heavy lifting happens in a background ``asyncio.Task`` that consumes
    the WebSocket event stream and fans events out to the callbacks.
    """

    callbacks: VoiceCallbacks = field(default_factory=VoiceCallbacks)
    tools: Sequence[BaseTool] = field(default_factory=lambda: list(ALL_TOOLS))
    settings: Settings | None = None
    model: str | None = None
    voice: str = DEFAULT_VOICE
    extra_instructions: str = ""

    # runtime state — populated by ``start()``
    _connection_cm: Any = field(default=None, init=False, repr=False)
    _connection: Any = field(default=None, init=False, repr=False)
    _reader_task: asyncio.Task[None] | None = field(default=None, init=False, repr=False)
    _tools_by_name: dict[str, BaseTool] = field(default_factory=dict, init=False, repr=False)
    _closed: bool = field(default=False, init=False, repr=False)
    # Track how many bytes of audio are still pending commit. OpenAI rejects
    # ``input_audio_buffer.commit`` with ``buffer too small`` when less than
    # 100 ms (≈4800 bytes at 24 kHz PCM16 mono) sit unsent — which is exactly
    # what happens when the user clicks the mic to stop before saying anything.
    _pending_audio_bytes: int = field(default=0, init=False, repr=False)
    # Flipped to True between ``response.created`` and ``response.done`` events
    # so ``send_text`` only cancels when there's actually something to cancel.
    # Without this, typing a follow-up while Madeleine is idle raises the
    # benign "Cancellation failed: no active response found" server error.
    _response_in_flight: bool = field(default=False, init=False, repr=False)

    # ────────────────────────────────────────
    # Lifecycle
    # ────────────────────────────────────────

    async def start(self) -> None:
        """Open the WebSocket and configure the session with tools + prompt."""
        settings = self.settings or get_settings()
        api_key = settings.openai_api_key or os.getenv("OPENAI_API_KEY", "")
        if not api_key:
            raise RealtimeConnectionError(
                "OPENAI_API_KEY is not set — cannot open a Realtime voice session."
            )

        model = (
            self.model
            or getattr(settings, "openai_realtime_model", "")
            or os.getenv("OPENAI_REALTIME_MODEL", DEFAULT_MODEL)
        )
        voice = self.voice or getattr(settings, "openai_realtime_voice", "") or DEFAULT_VOICE
        self.voice = voice
        self._tools_by_name = {t.name: t for t in self.tools}

        # Import locally so the module is still importable when ``openai`` is
        # not installed (e.g. in the minimal text-only deployment).
        try:
            from openai import AsyncOpenAI
        except ImportError as exc:  # pragma: no cover — dep is declared
            raise RealtimeConnectionError(
                "The ``openai`` package is required for voice mode. "
                "Run ``uv add openai`` to install."
            ) from exc

        client = AsyncOpenAI(api_key=api_key)
        logger.info("Opening OpenAI Realtime connection model=%s voice=%s", model, self.voice)

        try:
            self._connection_cm = client.realtime.connect(model=model)
            self._connection = await self._connection_cm.__aenter__()
        except Exception as exc:  # pragma: no cover — network
            raise RealtimeConnectionError(
                f"Failed to open Realtime WebSocket ({type(exc).__name__}): {exc}"
            ) from exc

        await self._configure_session()
        self._reader_task = asyncio.create_task(
            self._event_loop(), name="openai-realtime-reader"
        )

    async def close(self) -> None:
        """Cancel the reader task and close the WebSocket."""
        self._closed = True
        if self._reader_task is not None:
            self._reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._reader_task
            self._reader_task = None
        if self._connection_cm is not None:
            with contextlib.suppress(Exception):
                await self._connection_cm.__aexit__(None, None, None)
            self._connection_cm = None
            self._connection = None

    async def __aenter__(self) -> RealtimeSession:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.close()

    # ────────────────────────────────────────
    # Sending — called from Chainlit audio hooks
    # ────────────────────────────────────────

    async def send_audio_chunk(self, pcm16_bytes: bytes) -> None:
        """Forward one PCM16 mono 24 kHz chunk to the Realtime input buffer."""
        if not pcm16_bytes or self._connection is None:
            return
        audio_b64 = base64.b64encode(pcm16_bytes).decode("ascii")
        await self._connection.input_audio_buffer.append(audio=audio_b64)
        self._pending_audio_bytes += len(pcm16_bytes)

    async def commit_audio(self) -> None:
        """No-op under server VAD — OpenAI auto-commits when the user stops.

        Chainlit's ``on_audio_end`` fires every time the user clicks the mic
        button to stop. We keep the call path for future deployments that
        may switch to manual turn detection, but under ``server_vad`` (our
        default) we MUST NOT forward a commit ourselves. Two failure modes
        we were hitting:

        1. Mic clicked without speaking → the buffer is empty server-side
           even if we sent a few hundred ms of silence — ``buffer too
           small`` error.
        2. Mic clicked right after the VAD already auto-committed a turn →
           the buffer has been consumed — same error.

        With VAD on, there is literally nothing for us to commit, ever.
        """
        logger.debug(
            "commit_audio called (server_vad=on → no-op, %d bytes pending since reset)",
            self._pending_audio_bytes,
        )
        self._pending_audio_bytes = 0

    async def send_text(self, text: str) -> None:
        """Inject a text message (used for starter buttons and typed input).

        Cancels any in-flight response first — otherwise OpenAI returns
        ``Conversation already has an active response in progress`` when the
        user types while Madeleine is still speaking. We only call cancel if
        we *know* a response is live (``_response_in_flight``), so idle typing
        doesn't raise the benign "no active response found" server error.
        """
        if self._connection is None or not text.strip():
            return
        if self._response_in_flight:
            with contextlib.suppress(Exception):
                await self._connection.response.cancel()
        await self._connection.conversation.item.create(
            item={
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            }
        )
        await self._connection.response.create()

    async def interrupt(self) -> None:
        """Cancel any in-flight response (user barged in or UI reset)."""
        if self._connection is None:
            return
        with contextlib.suppress(Exception):
            await self._connection.response.cancel()

    # ────────────────────────────────────────
    # Internal — session configuration + event loop
    # ────────────────────────────────────────

    async def _configure_session(self) -> None:
        """Send the initial ``session.update`` with prompt, tools, audio format."""
        instructions = build_system_prompt(settings=self.settings) + VOICE_PROMPT_ADDENDUM
        if self.extra_instructions:
            instructions += "\n\n" + self.extra_instructions

        tool_specs = [
            {
                "type": "function",
                "name": fn["name"],
                "description": fn.get("description", ""),
                "parameters": fn.get("parameters", {"type": "object", "properties": {}}),
            }
            for fn in (convert_to_openai_function(t) for t in self.tools)
        ]

        # Speech rate — 1.0 (default) feels slow for French boulangère fast
        # talk. 1.15-1.25 is natural, 1.5 is the OpenAI cap. Configurable
        # via .env (OPENAI_REALTIME_SPEED) for demo tuning.
        s = self.settings or get_settings()
        speed = max(0.5, min(1.5, getattr(s, "openai_realtime_speed", 1.2) or 1.2))

        session_cfg: dict[str, Any] = {
            "type": "realtime",
            "instructions": instructions,
            "output_modalities": ["audio"],
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": SAMPLE_RATE_HZ},
                    "turn_detection": {"type": "server_vad"},
                    "transcription": {"model": "whisper-1"},
                },
                "output": {
                    "format": {"type": "audio/pcm", "rate": SAMPLE_RATE_HZ},
                    "voice": self.voice,
                    "speed": speed,
                },
            },
            "tools": tool_specs,
            "tool_choice": "auto",
        }
        assert self._connection is not None
        await self._connection.session.update(session=session_cfg)
        logger.info(
            "Realtime session configured with %d tools, voice=%s, speed=%.2f",
            len(tool_specs), self.voice, speed,
        )

    async def _event_loop(self) -> None:
        """Consume server events until the connection closes."""
        assert self._connection is not None
        try:
            async for event in self._connection:
                try:
                    await self._dispatch(event)
                except Exception:
                    logger.exception("Error dispatching realtime event: %s",
                                     getattr(event, "type", "?"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Realtime event loop crashed")
            await self._safe_cb(self.callbacks.on_error, f"{type(exc).__name__}: {exc}")
        finally:
            logger.info("Realtime event loop finished")

    async def _dispatch(self, event: Any) -> None:
        """Route a single server event to the right callback / side-effect."""
        etype = getattr(event, "type", "")

        # Audio OUT (the model speaking)
        if etype == "response.output_audio.delta":
            pcm = base64.b64decode(event.delta)
            item_id = getattr(event, "item_id", "") or ""
            await self._safe_cb(self.callbacks.on_audio_delta, pcm, item_id)
            return

        # Transcript of the model's speech (progressive)
        if etype == "response.output_audio_transcript.delta":
            await self._safe_cb(self.callbacks.on_assistant_transcript_delta, event.delta)
            return
        if etype == "response.output_audio_transcript.done":
            await self._safe_cb(self.callbacks.on_assistant_transcript_done,
                                 getattr(event, "transcript", ""))
            return

        # Transcript of the user's audio input
        if etype == "conversation.item.input_audio_transcription.completed":
            await self._safe_cb(self.callbacks.on_user_transcript_done,
                                 getattr(event, "transcript", "") or "")
            return

        # Turn-taking events — UIs use these for barge-in + "listening…" state
        if etype == "input_audio_buffer.speech_started":
            await self._safe_cb(self.callbacks.on_speech_started)
            return
        if etype == "input_audio_buffer.speech_stopped":
            # Server VAD has already committed the turn — reset our counter so
            # a follow-up ``commit_audio`` (from on_audio_end) doesn't try to
            # re-commit an already-processed buffer.
            self._pending_audio_bytes = 0
            await self._safe_cb(self.callbacks.on_speech_stopped)
            return
        if etype == "response.created":
            self._response_in_flight = True
            await self._safe_cb(self.callbacks.on_response_started)
            return

        # Response completion — this is where we detect function calls.
        # ``response.done`` carries the whole output list, so we can pick out
        # any ``function_call`` items and execute them here.
        if etype == "response.done":
            self._response_in_flight = False
            response = getattr(event, "response", None)
            output = getattr(response, "output", []) if response is not None else []
            handled_tool = False
            for item in output or []:
                if getattr(item, "type", "") == "function_call":
                    handled_tool = True
                    await self._run_tool_call(item)
            if not handled_tool:
                await self._safe_cb(self.callbacks.on_response_completed)
            return

        if etype == "error":
            err = getattr(event, "error", None)
            msg = str(getattr(err, "message", None) or err or "unknown realtime error")
            # Benign races we'd rather not surface as red banners :
            #   - "no active response found" : a cancel raced past a completion.
            #   - "input_audio_buffer_commit_empty" : mic stop with no speech.
            # They're harmless to the UX, so we log and swallow.
            benign = (
                "no active response" in msg.lower()
                or "buffer too small" in msg.lower()
                or "input_audio_buffer_commit_empty" in msg.lower()
            )
            if benign:
                logger.debug("Swallowed benign realtime error: %s", msg)
                return
            logger.warning("Realtime server error: %s", msg)
            await self._safe_cb(self.callbacks.on_error, msg)
            return

        logger.debug("Unhandled realtime event type=%s", etype)

    async def _run_tool_call(self, item: Any) -> None:
        """Execute a LangChain tool and feed the result back to the model."""
        name = getattr(item, "name", "") or ""
        call_id = getattr(item, "call_id", "") or ""
        raw_args = getattr(item, "arguments", "") or "{}"

        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
        except json.JSONDecodeError:
            logger.warning("Tool %s received invalid JSON arguments: %s", name, raw_args)
            args = {}

        tool = self._tools_by_name.get(name)
        await self._safe_cb(self.callbacks.on_tool_started, name, args)

        if tool is None:
            err_msg = f"Outil inconnu côté agent: {name!r}"
            logger.warning(err_msg)
            await self._send_tool_output(call_id, {"error": err_msg})
            await self._safe_cb(self.callbacks.on_tool_finished, name, err_msg, False)
            return

        try:
            # BaseTool.ainvoke handles both sync and async tool implementations.
            result = await tool.ainvoke(args)
        except Exception as exc:  # user-level exception — capture for the LLM
            logger.exception("Tool %s raised", name)
            result = {"error": f"{type(exc).__name__}: {exc}"}
            await self._safe_cb(self.callbacks.on_tool_finished, name, result, False)
        else:
            await self._safe_cb(self.callbacks.on_tool_finished, name, result, True)

        await self._send_tool_output(call_id, result)

    async def _send_tool_output(self, call_id: str, output: Any) -> None:
        """Feed the tool result back and trigger a follow-up response."""
        if self._connection is None:
            return
        try:
            payload = output if isinstance(output, str) else json.dumps(
                output, ensure_ascii=False, default=str
            )
        except (TypeError, ValueError):
            payload = str(output)

        await self._connection.conversation.item.create(
            item={
                "type": "function_call_output",
                "call_id": call_id,
                "output": payload,
            }
        )
        await self._connection.response.create()

    # ────────────────────────────────────────
    # Helpers
    # ────────────────────────────────────────

    @staticmethod
    async def _safe_cb(cb: Callable[..., Awaitable[None]] | None, *args: Any) -> None:
        if cb is None:
            return
        try:
            await cb(*args)
        except Exception:  # never let a UI bug kill the audio stream
            logger.exception("Voice callback raised")


def is_available(settings: Settings | None = None) -> bool:
    """Cheap capability check — used by the Chainlit entry for fallback logic."""
    s = settings or get_settings()
    return bool(s.openai_api_key or os.getenv("OPENAI_API_KEY"))
