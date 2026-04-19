"""Langfuse smoke test.

Verifies that:
1. LANGFUSE_* env vars are set
2. Auth with Langfuse succeeds
3. A trivial LLM call is captured as a trace

Run with:
    uv run python -m scripts.langfuse_smoke

After it exits, open https://cloud.langfuse.com (or your self-hosted host)
→ Tracing → you should see a trace named "langfuse-smoke-test".
"""

from __future__ import annotations

import sys

from app.config import get_settings


def main() -> int:
    s = get_settings()

    print("─" * 60)
    print(f"LANGFUSE_ENABLED    = {s.langfuse_enabled}")
    print(f"LANGFUSE_HOST       = {s.langfuse_host}")
    print(f"LANGFUSE_PUBLIC_KEY = {(s.langfuse_public_key or '')[:12]}…")
    print(f"LANGFUSE_SECRET_KEY = {'set' if s.langfuse_secret_key else 'EMPTY'}")
    print("─" * 60)

    if not (s.langfuse_enabled and s.langfuse_public_key and s.langfuse_secret_key):
        print("❌ LANGFUSE_ENABLED=true et les 2 clés sont requises dans .env.")
        return 1

    from langfuse import Langfuse
    client = Langfuse(
        public_key=s.langfuse_public_key,
        secret_key=s.langfuse_secret_key,
        host=s.langfuse_host,
    )

    print("🔑 auth_check … ", end="", flush=True)
    ok = client.auth_check()
    print("OK ✅" if ok else "FAIL ❌")
    if not ok:
        return 1

    from app.agent import build_agent, default_config
    from langchain_core.messages import HumanMessage

    print("🤖 Running a trivial agent turn (one tool call)…")
    agent = build_agent()
    cfg = default_config(thread_id="langfuse-smoke-test")
    # Tag the trace so it's easy to find in the UI.
    cfg["metadata"] = {"langfuse_session_id": "smoke", "langfuse_tags": ["smoke-test"]}
    cfg["run_name"] = "langfuse-smoke-test"

    result = agent.invoke(
        {"messages": [HumanMessage(content="Il me reste combien de beurre ?")]},
        config=cfg,
    )
    last = result["messages"][-1].content
    if isinstance(last, list):
        last = " ".join(p.get("text", "") for p in last if isinstance(p, dict))
    print("\nAgent says:")
    print("  " + (last[:300] if last else "<empty>"))

    print("\n🚿 Flushing Langfuse buffer …")
    client.flush()

    print("\n✅ Done. Open the Langfuse UI → Traces, you should see:")
    print(f"   - name: langfuse-smoke-test")
    print(f"   - tag:  smoke-test, madeleine-agent")
    print(f"   - URL:  {s.langfuse_host}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
