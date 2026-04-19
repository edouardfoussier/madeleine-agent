"""Offline smoke tests for the OpenAI Realtime wrapper.

We never open a real WebSocket here — the goal is to lock in the two things
that *must* stay in sync between voice and text modes:

1. ``RealtimeSession`` exposes the same tools as ``ALL_TOOLS``, and the
   function schemas translate cleanly into the shape OpenAI Realtime expects.
2. ``is_available()`` correctly reports when voice is off (no API key).

Anything involving the network is mocked via an in-process fake connection.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from app.realtime import RealtimeConnectionError, RealtimeSession, is_available
from app.realtime.openai_realtime import DEFAULT_MODEL, DEFAULT_VOICE, SAMPLE_RATE_HZ
from app.tools import ALL_TOOLS


def _clear_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Force OPENAI_API_KEY empty both in env AND in settings cache.

    Just ``delenv`` is not enough because pydantic-settings re-reads the
    project-local .env file, which almost always has the key set.
    """
    monkeypatch.setenv("OPENAI_API_KEY", "")
    from app.config import get_settings
    get_settings.cache_clear()


def test_is_available_false_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_openai_key(monkeypatch)
    assert is_available() is False


def test_is_available_true_with_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    from app.config import get_settings
    get_settings.cache_clear()
    try:
        assert is_available() is True
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_start_raises_without_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_openai_key(monkeypatch)
    session = RealtimeSession()
    with pytest.raises(RealtimeConnectionError):
        await session.start()


@pytest.mark.asyncio
async def test_session_configures_all_tools_and_audio_format(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The realtime session must push the 8 LangChain tools into `session.update`
    with the exact OpenAI function-call shape and the Chainlit-compatible audio
    format (PCM16 24 kHz on both input AND output)."""
    monkeypatch.setenv("OPENAI_API_KEY", "sk-fake")
    from app.config import get_settings
    get_settings.cache_clear()

    captured: dict[str, Any] = {}

    fake_session = AsyncMock()
    async def _capture_session_update(*, session: dict) -> None:
        captured["session"] = session
    fake_session.update.side_effect = _capture_session_update

    fake_conn = AsyncMock()
    fake_conn.session = fake_session
    fake_conn.__aiter__.return_value = iter([])  # event loop exits cleanly

    class _FakeConnMgr:
        async def __aenter__(self) -> Any:
            return fake_conn
        async def __aexit__(self, *a: Any) -> None:
            return None

    class _FakeRealtime:
        def connect(self, *, model: str) -> _FakeConnMgr:
            captured["model"] = model
            return _FakeConnMgr()

    class _FakeClient:
        def __init__(self, *a: Any, **kw: Any) -> None:
            self.realtime = _FakeRealtime()

    with patch("openai.AsyncOpenAI", _FakeClient):
        session = RealtimeSession()
        await session.start()
        await session.close()

    assert captured["model"] == DEFAULT_MODEL
    cfg = captured["session"]
    assert cfg["type"] == "realtime"
    # Regression lock: OpenAI Realtime API requires `rate` on BOTH input and
    # output. Shipping without the output rate made every session fail with
    # ``Missing required parameter: 'session.audio.output.format.rate'`` and
    # knocked out every tool call. Never again.
    assert cfg["audio"]["input"]["format"] == {"type": "audio/pcm", "rate": SAMPLE_RATE_HZ}
    assert cfg["audio"]["output"]["format"] == {"type": "audio/pcm", "rate": SAMPLE_RATE_HZ}
    assert cfg["audio"]["output"]["voice"] == DEFAULT_VOICE
    assert cfg["output_modalities"] == ["audio"]
    assert cfg["tool_choice"] == "auto"

    tool_names_in_cfg = {t["name"] for t in cfg["tools"]}
    assert tool_names_in_cfg == {t.name for t in ALL_TOOLS}, (
        "Every LangChain tool must be exposed to the Realtime model — "
        "voice and text modes must stay behaviourally aligned."
    )
    for spec in cfg["tools"]:
        assert spec["type"] == "function"
        assert spec["description"]
        assert "parameters" in spec
