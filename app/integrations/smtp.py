"""SMTP sender.

Two modes:
- **Sandbox (default)** — Mailtrap. Safe for the demo: emails never leave.
- **Live** — Gmail. Requires an app password. Enable with ``SMTP_LIVE=true``.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


def send_email(
    to: str,
    subject: str,
    body: str,
    *,
    reply_to: str | None = None,
    settings: Settings | None = None,
) -> dict[str, str]:
    """Send an email via the configured SMTP server.

    Returns a dict describing the send (useful for the tool response).
    Raises ``smtplib.SMTPException`` on protocol-level errors.
    """
    s = settings or get_settings()

    host, port, user, password, from_addr = _resolve_smtp_config(s)

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain="chez-madeleine.fr")
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)

    logger.info(
        "Sending email to=%s subject=%s via host=%s live=%s",
        to,
        subject,
        host,
        s.smtp_live,
    )

    with smtplib.SMTP(host, port, timeout=15) as server:
        server.ehlo()
        try:
            server.starttls()
            server.ehlo()
        except smtplib.SMTPException:
            logger.debug("STARTTLS not supported by %s, continuing in plain", host)
        if user and password:
            server.login(user, password)
        server.send_message(msg)

    return {
        "host": host,
        "mode": "live" if s.smtp_live else "sandbox",
        "to": to,
        "subject": subject,
        "message_id": msg["Message-ID"],
    }


def _resolve_smtp_config(s: Settings) -> tuple[str, int, str, str, str]:
    """Return (host, port, user, password, from_addr) based on SMTP_LIVE."""
    if s.smtp_live:
        if not s.gmail_user or not s.gmail_app_password:
            raise RuntimeError(
                "SMTP_LIVE=true requires GMAIL_USER and GMAIL_APP_PASSWORD in .env"
            )
        from_addr = formataddr(("Madeleine Croûton (via assistant IA)", s.gmail_user))
        return "smtp.gmail.com", 587, s.gmail_user, s.gmail_app_password, from_addr
    return s.smtp_host, s.smtp_port, s.smtp_user, s.smtp_password, s.smtp_from
