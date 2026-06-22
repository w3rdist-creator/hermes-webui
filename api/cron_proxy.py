"""Optional server-side proxy for cron API requests.

Hosted/mobile WebUI deployments can point their Tasks panel at the Mac-mini
Hermes executor while keeping the hosted UI as the browser-facing surface.
Set HERMEX_CRON_UPSTREAM_URL and HERMEX_CRON_UPSTREAM_PASSWORD in the hosted
WebUI environment to enable this for /api/crons* endpoints.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.parse
import urllib.request
import http.cookiejar
from typing import Any

from api.helpers import j

logger = logging.getLogger(__name__)

_UPSTREAM_URL_ENV = "HERMEX_CRON_UPSTREAM_URL"
_UPSTREAM_PASSWORD_ENV = "HERMEX_CRON_UPSTREAM_PASSWORD"
_UPSTREAM_TIMEOUT_ENV = "HERMEX_CRON_UPSTREAM_TIMEOUT"


def cron_proxy_enabled() -> bool:
    """Return True when cron API requests should be served by an upstream WebUI."""
    return bool(_upstream_base_url() and os.environ.get(_UPSTREAM_PASSWORD_ENV, ""))


def cron_proxy_status_payload() -> dict[str, Any]:
    """Return sanitized cron proxy topology for operator dashboards."""
    upstream_url_configured = bool(_upstream_base_url())
    upstream_auth_configured = bool(os.environ.get(_UPSTREAM_PASSWORD_ENV, ""))
    enabled = upstream_url_configured and upstream_auth_configured
    return {
        "enabled": enabled,
        "source_of_truth": "upstream_executor" if enabled else "local_webui",
        "upstream_url_configured": upstream_url_configured,
        "upstream_auth_configured": upstream_auth_configured,
        "timeout_seconds": _timeout(),
    }


def _upstream_base_url() -> str:
    raw = os.environ.get(_UPSTREAM_URL_ENV, "").strip().rstrip("/")
    if not raw:
        return ""
    parsed = urllib.parse.urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        logger.warning("Ignoring invalid %s value", _UPSTREAM_URL_ENV)
        return ""
    return raw


def _timeout() -> float:
    try:
        return max(1.0, min(60.0, float(os.environ.get(_UPSTREAM_TIMEOUT_ENV, "12"))))
    except (TypeError, ValueError):
        return 12.0


def _json_from_response(raw: bytes) -> Any:
    if not raw:
        return {}
    return json.loads(raw.decode("utf-8", errors="replace"))


def _login_opener(base_url: str) -> urllib.request.OpenerDirector:
    password = os.environ.get(_UPSTREAM_PASSWORD_ENV, "")
    if not password:
        raise RuntimeError(f"{_UPSTREAM_PASSWORD_ENV} is not configured")
    cookie_jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
    body = json.dumps({"password": password}).encode("utf-8")
    req = urllib.request.Request(
        base_url + "/api/auth/login",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with opener.open(req, timeout=_timeout()) as resp:
        if resp.status >= 400:
            raise RuntimeError(f"upstream login failed with HTTP {resp.status}")
        resp.read()
    return opener


def _proxy_url(base_url: str, parsed) -> str:
    # ``parsed`` is urllib.parse.urlsplit(handler.path). Keep the exact path and
    # query so /api/crons/output?job_id=... and friends proxy transparently.
    path = parsed.path or "/api/crons"
    query = ("?" + parsed.query) if parsed.query else ""
    return base_url + path + query


def fetch_upstream_json(path: str, method: str = "GET", body: dict | None = None) -> Any:
    """Return JSON from the configured upstream WebUI after server-side auth.

    Used by read-only operator dashboards that need the same source-of-truth data
    as proxied /api/crons* routes without exposing upstream credentials to the
    browser.
    """
    base_url = _upstream_base_url()
    if not base_url:
        raise RuntimeError("cron upstream URL is not configured")
    opener = _login_opener(base_url)
    clean_path = path if path.startswith("/") else "/" + path
    data = None
    headers = {"Accept": "application/json"}
    if method.upper() != "GET":
        data = json.dumps(body or {}).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        base_url + clean_path,
        data=data,
        headers=headers,
        method=method.upper(),
    )
    with opener.open(req, timeout=_timeout()) as resp:
        return _json_from_response(resp.read())


def proxy_cron_request(handler, method: str, parsed, body: dict | None = None) -> None:
    """Proxy an authenticated /api/crons* request to the configured upstream.

    The browser remains authenticated to the hosted WebUI. The hosted backend
    performs its own server-side login to the Mac-mini WebUI and returns the
    upstream JSON/status to the browser. Secrets are never sent to the client.
    """
    base_url = _upstream_base_url()
    if not base_url:
        return j(handler, {"error": "cron upstream URL is not configured"}, status=503)
    try:
        opener = _login_opener(base_url)
        data = None
        headers = {"Accept": "application/json"}
        if method.upper() != "GET":
            data = json.dumps(body or {}).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(
            _proxy_url(base_url, parsed),
            data=data,
            headers=headers,
            method=method.upper(),
        )
        with opener.open(req, timeout=_timeout()) as resp:
            raw = resp.read()
            payload = _json_from_response(raw)
            return j(handler, payload, status=resp.status)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = _json_from_response(raw)
        except Exception:
            payload = {"error": f"cron upstream returned HTTP {exc.code}"}
        return j(handler, payload, status=exc.code)
    except Exception as exc:
        logger.warning("Cron upstream proxy failed: %s", exc)
        return j(handler, {"error": "cron upstream unavailable"}, status=502)
