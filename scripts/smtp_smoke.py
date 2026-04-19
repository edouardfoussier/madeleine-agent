"""Fast diagnostic for the live Gmail SMTP path.

Run:
    uv run python scripts/smtp_smoke.py

Reads the same settings as the app (``SMTP_LIVE=true`` → Gmail path) and
sends a single minimal email. Bypasses the agent so you can tell apart
an SMTP/auth problem from an LLM/tool problem.
"""

from __future__ import annotations

import sys

from app.config import get_settings
from app.integrations.smtp import send_email


def main() -> int:
    s = get_settings()
    print(f"SMTP_LIVE = {s.smtp_live}")
    if s.smtp_live:
        print(f"→ using Gmail : GMAIL_USER={s.gmail_user!r}, "
              f"app password len={len(s.gmail_app_password)} (expected 16)")
    else:
        print("→ using Mailtrap sandbox (SMTP_LIVE=false)")

    if s.smtp_test_redirect_to:
        print(f"→ SMTP_TEST_REDIRECT_TO={s.smtp_test_redirect_to} "
              "(outbound emails will be redirected)")

    to = s.smtp_test_redirect_to or s.gmail_user or "test@example.com"
    try:
        result = send_email(
            to=to,
            subject="Test smoke depuis scripts/smtp_smoke.py",
            body="Si tu lis ça dans ta boîte, SMTP live fonctionne. Félicitations.",
        )
    except Exception as exc:
        print(f"\n❌ SMTP failed: {type(exc).__name__}: {exc}")
        return 1

    print("\n✅ SMTP succeeded.")
    for k, v in result.items():
        print(f"  {k} = {v!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
