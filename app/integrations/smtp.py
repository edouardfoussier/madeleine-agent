"""SMTP sender.

Two modes:
- **Sandbox (default)** — Mailtrap. Safe for the demo: emails never leave.
- **Live** — Gmail. Requires an app password. Enable with ``SMTP_LIVE=true``.

Mails are sent as **multipart/alternative** : a plain-text part (the raw body)
plus an HTML part (markdown rendered to HTML). Gmail/Outlook/etc. prefer the
HTML view, old/CLI clients fall back to plain text.
"""

from __future__ import annotations

import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from app.config import Settings, get_settings

logger = logging.getLogger(__name__)


_HTML_WRAPPER = """\
<!doctype html>
<html>
<head><meta charset="utf-8"></head>
<body style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', \
Helvetica, Arial, sans-serif; color: #2a2a2a; line-height: 1.5;">
{content}
</body>
</html>"""


def _render_markdown_to_html(body: str) -> str | None:
    """Render a markdown body to a styled HTML fragment for mail clients.

    Returns ``None`` if the lib is missing at runtime (we fall back to
    plain-text only rather than crash).
    """
    try:
        import markdown  # type: ignore
    except ImportError:
        logger.info("markdown lib not available — sending plain-text only")
        return None
    html_fragment = markdown.markdown(
        body,
        extensions=["extra", "sane_lists", "nl2br"],
        output_format="html5",
    )
    return _HTML_WRAPPER.format(content=html_fragment)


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

    # Test redirect: if SMTP_TEST_REDIRECT_TO is set, override the recipient
    # and surface the original destination in the subject + body footer so
    # nothing ever leaves to an unintended inbox during testing.
    original_to = to
    redirected = False
    if s.smtp_test_redirect_to:
        to = s.smtp_test_redirect_to
        subject = f"[TEST → {original_to}] {subject}"
        body = (
            f"{body}\n\n"
            "----\n"
            f"[TEST] Destinataire original : {original_to}\n"
            "Cet email a été redirigé vers cette adresse par "
            "SMTP_TEST_REDIRECT_TO dans .env (mode dev)."
        )
        redirected = True

    msg = EmailMessage()
    msg["From"] = from_addr
    msg["To"] = to
    msg["Subject"] = subject
    msg["Message-ID"] = make_msgid(domain="chez-madeleine.fr")
    if reply_to:
        msg["Reply-To"] = reply_to
    # Plain-text part first (set_content) — fallback for CLI / old clients.
    msg.set_content(body)
    # HTML part — what Gmail/Outlook/etc. actually render.
    html_body = _render_markdown_to_html(body)
    if html_body:
        msg.add_alternative(html_body, subtype="html")

    logger.info(
        "Sending email to=%s%s subject=%s via host=%s live=%s",
        to,
        f" (original={original_to})" if redirected else "",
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
        "original_to": original_to if redirected else to,
        "redirected": redirected,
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
