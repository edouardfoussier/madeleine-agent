"""OpenAI Realtime API integration for Madeleine's voice-first mode.

Why a dedicated package instead of shoving it into ``app/agent.py``?
- The Realtime API is speech-to-speech and event-driven — a very different
  control flow from the ReAct loop the text agent uses.
- Tool execution is still shared (``app.tools.ALL_TOOLS``) so both the text
  agent and the voice agent stay in sync; only the orchestrator differs.
- Keeps the LLM-dependency (OpenAI) isolated so the rest of ``app/`` stays
  provider-agnostic and the existing tests keep running offline.
"""

from app.realtime.openai_realtime import (
    RealtimeConnectionError,
    RealtimeSession,
    VoiceCallbacks,
    is_available,
)

__all__ = [
    "RealtimeConnectionError",
    "RealtimeSession",
    "VoiceCallbacks",
    "is_available",
]
