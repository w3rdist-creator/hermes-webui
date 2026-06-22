"""Hermex mobile operator cockpit regression coverage.

The hosted/mobile control surface must make source-of-truth routing visible so
operators can tell whether an action will touch Hostinger/WebUI state or the Mac
mini/Hermes executor. These tests pin the backend contract and the mobile-first
Work panel wiring.
"""

from __future__ import annotations

import json
import pathlib
from types import SimpleNamespace
from urllib.parse import urlparse


REPO_ROOT = pathlib.Path(__file__).parent.parent
INDEX_HTML = (REPO_ROOT / "static" / "index.html").read_text(encoding="utf-8")
PANELS_JS = (REPO_ROOT / "static" / "panels.js").read_text(encoding="utf-8")
STYLE_CSS = (REPO_ROOT / "static" / "style.css").read_text(encoding="utf-8")
ROUTES_PY = (REPO_ROOT / "api" / "routes.py").read_text(encoding="utf-8")
AUTH_PY = (REPO_ROOT / "api" / "auth.py").read_text(encoding="utf-8")


class _FakeHandler:
    def __init__(self):
        self.status = None
        self.sent_headers = []
        self.body = bytearray()
        self.wfile = self
        self.headers = {}

    def send_response(self, status):
        self.status = status

    def send_header(self, name, value):
        self.sent_headers.append((name, value))

    def end_headers(self):
        pass

    def write(self, data):
        self.body.extend(data)

    def json_body(self):
        return json.loads(bytes(self.body).decode("utf-8"))


def test_operator_cockpit_payload_exposes_safe_source_of_truth(monkeypatch):
    from api import operator_cockpit

    monkeypatch.setattr(
        operator_cockpit,
        "_cron_proxy_state",
        lambda: {
            "enabled": True,
            "source_of_truth": "upstream_executor",
            "upstream_url_configured": True,
            "upstream_auth_configured": True,
        },
    )
    monkeypatch.setattr(
        operator_cockpit,
        "_cron_jobs_snapshot",
        lambda: {
            "source": "upstream_executor",
            "total": 4,
            "active": 2,
            "paused": 1,
            "disabled": 1,
            "error": 1,
            "needs_attention": 1,
        },
    )
    monkeypatch.setattr(
        operator_cockpit,
        "_run_snapshot",
        lambda: {"active_runs": 3, "source": "webui_runtime"},
    )
    monkeypatch.setattr(
        operator_cockpit,
        "_kanban_snapshot",
        lambda: {"source": "kanban_board", "total": 5, "ready": 2, "running": 1, "blocked": 1},
    )
    monkeypatch.setattr(
        operator_cockpit,
        "_gateway_snapshot",
        lambda: {"configured": True, "running": True, "source": "gateway_status"},
    )

    payload = operator_cockpit.build_operator_cockpit_payload()

    assert payload["status"] == "attention"
    assert payload["topology"]["control_surface"] == "hosted_webui"
    assert payload["topology"]["executor"] == "upstream_executor"
    assert payload["topology"]["cron_proxy"]["enabled"] is True
    assert payload["work"]["crons"]["source"] == "upstream_executor"
    assert payload["work"]["todos"]["source"] == "current_session"
    assert payload["work"]["kanban"]["ready"] == 2
    assert payload["work"]["active_runs"]["active_runs"] == 3
    assert payload["actions_available"]["cron_mutations"] == "upstream_executor"
    rendered = repr(payload).lower()
    assert "password" not in rendered
    assert "token" not in rendered
    assert "secret" not in rendered


def test_operator_cockpit_route_registered_and_auth_gated(monkeypatch):
    assert 'parsed.path == "/api/operator/cockpit"' in ROUTES_PY
    assert "build_operator_cockpit_payload()" in ROUTES_PY
    assert '"/api/operator/cockpit"' not in AUTH_PY, "operator topology must not be public"

    monkeypatch.setenv("HERMES_WEBUI_PASSWORD", "test-password")
    from api import auth as _auth
    from api.auth import check_auth

    _auth._invalidate_password_hash_cache()
    handler = _FakeHandler()
    try:
        assert check_auth(handler, SimpleNamespace(path="/api/operator/cockpit", query="")) is False
        assert handler.status in (302, 401)
    finally:
        monkeypatch.delenv("HERMES_WEBUI_PASSWORD", raising=False)
        _auth._invalidate_password_hash_cache()


def test_operator_cockpit_route_returns_json(monkeypatch):
    from api import routes

    monkeypatch.setattr(
        routes,
        "build_operator_cockpit_payload",
        lambda: {"status": "ok", "checked_at": "now", "topology": {}, "work": {}, "actions_available": {}},
    )
    handler = _FakeHandler()
    assert routes.handle_get(handler, urlparse("http://example.test/api/operator/cockpit")) is True
    assert handler.json_body()["status"] == "ok"


def test_work_panel_is_mobile_first_operator_cockpit():
    assert 'data-panel="work"' in INDEX_HTML
    assert 'id="panelWork"' in INDEX_HTML
    assert 'Hermex Work' in INDEX_HTML
    assert "work: 'tab_work'" in PANELS_JS
    assert "if (nextPanel === 'work') await loadWorkCockpit" in PANELS_JS
    assert "async function loadWorkCockpit" in PANELS_JS
    assert "api('/api/operator/cockpit',{timeoutToast:false})" in PANELS_JS
    assert "switchPanel('tasks'" in PANELS_JS
    assert "switchPanel('todos'" in PANELS_JS
    assert "switchPanel('kanban'" in PANELS_JS
    assert "Source: Mac mini / upstream executor" in PANELS_JS
    assert ".work-cockpit-card" in STYLE_CSS
    assert ".work-cockpit-source" in STYLE_CSS
    assert "@media(max-width:640px)" in STYLE_CSS and ".work-cockpit-grid" in STYLE_CSS
