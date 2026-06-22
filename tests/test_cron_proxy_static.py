"""Static contracts for optional hosted cron proxy mode."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ROUTES = (ROOT / "api" / "routes.py").read_text(encoding="utf-8")
PROXY = (ROOT / "api" / "cron_proxy.py").read_text(encoding="utf-8")


def test_cron_proxy_helper_env_contract():
    assert "HERMEX_CRON_UPSTREAM_URL" in PROXY
    assert "HERMEX_CRON_UPSTREAM_PASSWORD" in PROXY
    assert "def cron_proxy_enabled" in PROXY
    assert "def proxy_cron_request" in PROXY
    assert "/api/auth/login" in PROXY
    assert "password" in PROXY


def test_get_cron_routes_proxy_before_local_handlers():
    marker = '# ── Cron API (GET) ──'
    start = ROUTES.index(marker)
    block = ROUTES[start:ROUTES.index('# ── Skills API (GET) ──', start)]
    assert 'parsed.path.startswith("/api/crons")' in block
    assert 'proxy_cron_request(handler, "GET", parsed)' in block
    assert block.index('cron_proxy_enabled') < block.index('from cron.jobs import list_jobs')


def test_post_cron_routes_proxy_before_local_handlers():
    marker = '# ── Cron API (POST) ──'
    start = ROUTES.index(marker)
    block = ROUTES[start:ROUTES.index('# ── Git workspace ops (POST) ──', start)]
    assert 'parsed.path.startswith("/api/crons")' in block
    assert 'proxy_cron_request(handler, "POST", parsed, body)' in block
    assert block.index('cron_proxy_enabled') < block.index('if parsed.path == "/api/crons/create"')
