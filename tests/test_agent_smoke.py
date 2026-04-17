"""High-level smoke test: the agent compiles with the fake settings."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.agent import build_agent


def test_agent_builds_with_all_tools():
    with patch("app.agent.get_llm", return_value=MagicMock()):
        agent = build_agent()
    # LangGraph exposes the compiled graph; we just check the object is truthy.
    assert agent is not None
