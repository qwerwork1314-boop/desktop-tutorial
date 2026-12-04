"""API key lookup and redaction.

Keys are read only on the backend, from environment variables or the OS credential
store (Windows Credential Manager via `keyring`). They are never returned by the API,
never written to disk by this app, and every log record / error string passes through
`redact()`.
"""
from __future__ import annotations

import logging
import os
import re

KEYRING_SERVICE = "valorant-vod-coach"
ENV_NAMES = {"gemini": "GEMINI_API_KEY", "minimax": "MINIMAX_API_KEY"}

_GENERIC_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),                      # Google API key shape
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{12,}"),           # Authorization: Bearer xxx
    re.compile(r"(?i)(x-goog-api-key['\"]?\s*[:=]\s*['\"]?)[^\s'\",}]+"),
    re.compile(r"(?i)([?&]key=)[^&\s]+"),
    re.compile(r"sk-[A-Za-z0-9_\-]{12,}"),
]


def get_api_key(provider: str) -> str | None:
    env_name = ENV_NAMES.get(provider)
    if not env_name:
        return None
    value = os.environ.get(env_name, "").strip()
    if value:
        return value
    try:  # optional OS credential store
        import keyring  # type: ignore

        value = keyring.get_password(KEYRING_SERVICE, env_name)
        return value.strip() if value else None
    except Exception:
        return None


def key_source(provider: str) -> str:
    env_name = ENV_NAMES.get(provider, "")
    if os.environ.get(env_name, "").strip():
        return "env"
    try:
        import keyring  # type: ignore

        if keyring.get_password(KEYRING_SERVICE, env_name):
            return "keyring"
    except Exception:
        pass
    return "none"


def _known_keys() -> list[str]:
    out = []
    for p in ENV_NAMES:
        v = os.environ.get(ENV_NAMES[p], "").strip()
        if len(v) >= 6:
            out.append(v)
    return out


def redact(text: object, extra: list[str] | None = None) -> str:
    s = str(text)
    for k in _known_keys() + list(extra or []):
        if k and len(k) >= 6:
            s = s.replace(k, "***")
    for pat in _GENERIC_PATTERNS:
        if pat.groups:
            s = pat.sub(lambda m: m.group(1) + "***", s)
        else:
            s = pat.sub("***", s)
    return s


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        record.msg = redact(msg)
        record.args = ()
        return True


def install_log_redaction() -> None:
    f = RedactingFilter()
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx", "httpcore", "vodcoach"):
        lg = logging.getLogger(name)
        if not any(isinstance(x, RedactingFilter) for x in lg.filters):
            lg.addFilter(f)
        for h in lg.handlers:
            if not any(isinstance(x, RedactingFilter) for x in h.filters):
                h.addFilter(f)
    # httpx logs request URLs at INFO; keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
