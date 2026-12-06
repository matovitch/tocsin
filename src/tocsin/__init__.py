"""One call, many notification backends."""

from __future__ import annotations

import hmac
import json
import logging
import os
import time
import tomllib
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

__all__ = ["Tocsin", "Results", "configure", "load", "pushover", "send", "verify", "webhook"]
__version__ = "0.2.0"

log = logging.getLogger("tocsin")

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"
TIMEOUT = 8
_ENV = {
    ("pushover", "token"): "PUSHOVER_TOKEN",
    ("pushover", "user"): "PUSHOVER_USER",
    ("webhook", "url"): "TOCSIN_WEBHOOK_URL",
    ("webhook", "secret"): "TOCSIN_WEBHOOK_SECRET",
}


class Results(dict):
    """Backend name → ``None`` (ok) or an error string."""

    @property
    def ok(self) -> bool:
        return not any(self.values())


def verify(body: bytes, signature: str | None, secret: str) -> bool:
    """Return True if ``signature`` is a valid ``X-Hub-Signature-256`` value (``sha256=<hex>`` HMAC-SHA256 of ``body``)."""
    expected = "sha256=" + hmac.new(secret.encode(), body, "sha256").hexdigest()
    try:
        return hmac.compare_digest(expected, (signature or "").strip())
    except Exception:
        return False


def _post(url: str, data: bytes, headers: dict[str, str]) -> None:
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    last: BaseException | None = None
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                response.read()
                return
        except Exception as exc:
            if isinstance(exc, urllib.error.HTTPError):
                exc.read()
                exc.close()
            last = exc
            # HTTPError is a URLError, so check it first: only 5xx is transient.
            if isinstance(exc, urllib.error.HTTPError):
                transient = exc.code >= 500
            else:
                transient = isinstance(exc, (TimeoutError, urllib.error.URLError, ConnectionError, OSError))
            if attempt == 1 and transient:
                time.sleep(0.5)
                continue
            raise last


def pushover(token: str, user: str, *, url: str = PUSHOVER_URL):
    """A backend that POSTs to the Pushover messages API."""

    def send(event: dict) -> None:
        fields = {
            "token": token,
            "user": user,
            "title": event["title"],
            "message": event["message"],
            "priority": str(event["priority"]),
        }
        if event.get("url"):
            fields["url"] = event["url"]
        if event.get("url_title"):
            fields["url_title"] = event["url_title"]
        if event["priority"] >= 2:
            fields["retry"], fields["expire"] = "60", "3600"
        _post(url, urllib.parse.urlencode(fields).encode(), {"Content-Type": "application/x-www-form-urlencoded"})

    send.__name__ = "pushover"
    return send


def webhook(url: str, secret: str):
    """A backend that POSTs signed JSON to ``url``."""

    def send(event: dict) -> None:
        payload = {
            "title": event["title"],
            "message": event["message"],
            "priority": event["priority"],
            "data": event.get("data") or {},
            "source": event.get("source"),
            "ts": event["ts"],
        }
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        sig = "sha256=" + hmac.new(secret.encode(), body, "sha256").hexdigest()
        _post(url, body, {"Content-Type": "application/json", "X-Hub-Signature-256": sig})

    send.__name__ = "webhook"
    return send


def _backends(cfg: dict) -> list:
    out = []
    push, hook = cfg.get("pushover") or {}, cfg.get("webhook") or {}
    if push.get("token") and push.get("user"):
        out.append(pushover(push["token"], push["user"], **({"url": push["url"]} if push.get("url") else {})))
    elif push.get("token") or push.get("user"):
        log.warning("tocsin: incomplete [pushover] config, skipping")
    if hook.get("url") and hook.get("secret"):
        out.append(webhook(hook["url"], hook["secret"]))
    elif hook.get("url") or hook.get("secret"):
        log.warning("tocsin: incomplete [webhook] config, skipping")
    return out


def _from_env() -> dict:
    cfg: dict = {}
    for (section, key), name in _ENV.items():
        if value := os.environ.get(name):
            cfg.setdefault(section, {})[key] = value
    return cfg


def _merge(base: dict, overlay: dict) -> dict:
    out = {key: dict(value) for key, value in base.items() if isinstance(value, dict)}
    for key, value in overlay.items():
        out.setdefault(key, {}).update(value)
    return out


def _find_config(path: str | os.PathLike | None = None) -> Path | None:
    if path is not None:
        return Path(path)
    if env := os.environ.get("TOCSIN_CONFIG"):
        return Path(env)
    for candidate in (Path("secrets.toml"), Path.home() / ".config" / "tocsin.toml"):
        if candidate.is_file():
            return candidate
    return None


class Tocsin:
    """A set of notification backends that share one :meth:`send`."""

    def __init__(self, *backends, source: str | None = None):
        self.backends = backends
        self.source = source

    @classmethod
    def from_toml(cls, path: str | os.PathLike, *, source: str | None = None) -> Tocsin:
        with open(path, "rb") as fh:
            return cls(*_backends(tomllib.load(fh)), source=source or os.environ.get("TOCSIN_SOURCE"))

    @classmethod
    def from_env(cls, *, source: str | None = None) -> Tocsin:
        return cls(*_backends(_from_env()), source=source or os.environ.get("TOCSIN_SOURCE"))

    @classmethod
    def load(cls, path: str | os.PathLike | None = None, *, source: str | None = None) -> Tocsin:
        """Build from a TOML file (if found) with environment values overlaid."""
        cfg: dict = {}
        if file := _find_config(path):
            try:
                with open(file, "rb") as fh:
                    cfg = tomllib.load(fh)
            except Exception as exc:
                log.warning("tocsin: could not read %s: %s", file, exc)
        return cls(*_backends(_merge(cfg, _from_env())), source=source or os.environ.get("TOCSIN_SOURCE"))

    def send(
        self,
        title: str,
        message: str,
        *,
        priority: int = 0,
        data: dict | None = None,
        url: str | None = None,
        url_title: str | None = None,
        source: str | None = None,
    ) -> Results:
        """Notify every configured backend. Never raises.

        Returns :class:`Results`: backend name → ``None`` on success or an
        error string on failure. Unconfigured backends are omitted.
        """
        event = {
            "title": title,
            "message": message,
            "priority": priority,
            "data": data,
            "url": url,
            "url_title": url_title,
            "source": self.source if source is None else source,
            "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        results = Results()
        for backend in self.backends:
            name = getattr(backend, "__name__", "backend")
            try:
                backend(event)
            except Exception as exc:
                error = f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else (str(exc) or type(exc).__name__)
                results[name] = error
                log.warning("tocsin: %s failed: %s", name, error)
            else:
                results[name] = None
        return results


_default: Tocsin | None = None


def configure(tocsin: Tocsin | None = None) -> Tocsin | None:
    """Set or clear the process-wide default used by :func:`send`."""
    global _default
    _default = tocsin
    return _default


def load(path: str | os.PathLike | None = None, *, source: str | None = None) -> Tocsin:
    """Load config and set it as the default for :func:`send`."""
    global _default
    _default = Tocsin.load(path, source=source)
    return _default


def send(title: str, message: str, **kwargs) -> Results:
    """Send with the default config (see :meth:`Tocsin.load`)."""
    global _default
    if _default is None:
        _default = Tocsin.load()
    return _default.send(title, message, **kwargs)
