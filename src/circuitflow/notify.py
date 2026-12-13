"""The message node — send a text to a chat/email channel.

HTTP channels (Slack, Discord, Teams, Telegram) run on urllib alone;
email rides stdlib smtplib. Credentials come from the environment, as
everywhere in this library — the file names the channel, the
environment supplies the secret:

    notify.send("Deploy finished", channel="slack")          # SLACK_WEBHOOK_URL
    notify.send(text, channel="telegram", chat_id="…")       # TELEGRAM_BOT_TOKEN
    notify.send(text, channel="email", to="ops@example.com") # SMTP_HOST etc.

A transport HTTP error returns ``{"ok": False, "status": …}`` (the
canvas's error-run shape); a missing credential is a named
CircuitFlowError — guessing a destination would be worse.
"""

from __future__ import annotations

import json
import os
import smtplib
import urllib.error
import urllib.request
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Union

from .debuglog import get_logger
from .models.base import CircuitFlowError

_log = get_logger("notify")

_WEBHOOK_ENV = {
    "slack": "SLACK_WEBHOOK_URL",
    "discord": "DISCORD_WEBHOOK_URL",
    "teams": "TEAMS_WEBHOOK_URL",
}


def _post_json(url: str, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return {"ok": 200 <= resp.status < 300, "status": resp.status}
    except urllib.error.HTTPError as exc:
        _log.warning("notify POST %s -> HTTP %s", url.split("?")[0][:60], exc.code)
        return {"ok": False, "status": exc.code,
                "error": exc.read().decode("utf-8", "replace")[:300]}
    except urllib.error.URLError as exc:
        return {"ok": False, "status": None, "error": str(exc)}


def _send_email(text: str, to: Union[str, List[str]], subject: Optional[str],
                host: Optional[str], port: int, username: Optional[str],
                password: Optional[str], sender: Optional[str]) -> Dict[str, Any]:
    host = host or os.environ.get("SMTP_HOST")
    if not host:
        raise CircuitFlowError(
            "email needs an SMTP host — host= or the SMTP_HOST environment variable")
    sender = sender or os.environ.get("SMTP_FROM") or username or "circuitflow@localhost"
    message = EmailMessage()
    message["Subject"] = subject or "CircuitFlow"
    message["From"] = sender
    message["To"] = ", ".join([to] if isinstance(to, str) else list(to))
    message.set_content(text)
    username = username or os.environ.get("SMTP_USER")
    password = password or os.environ.get("SMTP_PASSWORD")
    with smtplib.SMTP(host, port, timeout=30) as smtp:
        smtp.starttls()
        if username:
            smtp.login(username, password or "")
        smtp.send_message(message)
    return {"ok": True, "status": 250}


def send(text: str, channel: str = "slack", *, webhook_url: Optional[str] = None,
         chat_id: Optional[str] = None, to: Union[str, List[str], None] = None,
         subject: Optional[str] = None, host: Optional[str] = None, port: int = 587,
         username: Optional[str] = None, password: Optional[str] = None,
         sender: Optional[str] = None, timeout: float = 30) -> Dict[str, Any]:
    """Send `text` on `channel`; return {"ok", "channel", "status"}."""
    channel = channel.lower()
    result: Dict[str, Any]
    if channel in _WEBHOOK_ENV:
        url = webhook_url or os.environ.get(_WEBHOOK_ENV[channel])
        if not url:
            raise CircuitFlowError(
                "%s needs a webhook URL — webhook_url= or the %s environment "
                "variable" % (channel, _WEBHOOK_ENV[channel]))
        payload = {"content": text} if channel == "discord" else {"text": text}
        result = _post_json(url, payload, timeout)
    elif channel == "telegram":
        token = os.environ.get("TELEGRAM_BOT_TOKEN")
        chat = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
        if not token or not chat:
            raise CircuitFlowError(
                "telegram needs TELEGRAM_BOT_TOKEN and a chat id "
                "(chat_id= or TELEGRAM_CHAT_ID)")
        result = _post_json(
            "https://api.telegram.org/bot%s/sendMessage" % token,
            {"chat_id": chat, "text": text}, timeout)
    elif channel in ("email", "smtp", "mail"):
        recipients = to or os.environ.get("SMTP_TO")
        if not recipients:
            raise CircuitFlowError("email needs a recipient — to= or SMTP_TO")
        result = _send_email(text, recipients, subject, host, port,
                             username, password, sender)
    else:
        raise CircuitFlowError(
            "unsupported channel %r — supported: slack, discord, teams, "
            "telegram, email (WhatsApp/Twilio need a paid API leg; route "
            "them through an http.post to their API)" % channel)
    return {"channel": channel, **result}


__all__ = ["send"]
