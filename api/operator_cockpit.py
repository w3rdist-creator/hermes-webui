"""Mobile/operator cockpit status for hosted Hermex deployments.

This endpoint is intentionally read-only. It answers one practical question for a
phone-facing control surface: "if I tap this, what backend/source of truth will
it touch?" Keep payloads compact and sanitized; never include tokens, auth
material, process command lines, or raw environment values.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from typing import Any


def _checked_at() -> str:
    return datetime.now(timezone.utc).isoformat()


def _cron_proxy_state() -> dict[str, Any]:
    try:
        from api.cron_proxy import cron_proxy_status_payload

        return cron_proxy_status_payload()
    except Exception as exc:
        return {
            "enabled": False,
            "source_of_truth": "local_webui",
            "upstream_url_configured": False,
            "upstream_auth_configured": False,
            "status": "error",
            "error": type(exc).__name__,
        }


def _is_recurring_cron(job: dict[str, Any]) -> bool:
    schedule = job.get("schedule") if isinstance(job, dict) else None
    kind = schedule.get("kind") if isinstance(schedule, dict) else None
    return kind in {"cron", "interval"}


def _has_unlimited_repeat(job: dict[str, Any]) -> bool:
    repeat = job.get("repeat") if isinstance(job, dict) else None
    return isinstance(repeat, dict) and repeat.get("times") is None


def _cron_needs_attention(job: dict[str, Any]) -> bool:
    return (
        _is_recurring_cron(job)
        and _has_unlimited_repeat(job)
        and job.get("enabled") is False
        and job.get("state") == "completed"
        and not job.get("next_run_at")
    ) or (
        _is_recurring_cron(job)
        and not job.get("next_run_at")
        and (job.get("state") == "error" or job.get("last_status") == "error")
    )


def _normalise_cron_jobs(raw_jobs: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_jobs, list):
        return []
    return [dict(job) for job in raw_jobs if isinstance(job, dict)]


def _local_cron_jobs_for_api() -> list[dict[str, Any]]:
    from cron.jobs import list_jobs
    from api.profiles import cron_profile_context
    from api.routes import _cron_jobs_for_api

    with cron_profile_context():
        return _cron_jobs_for_api(list_jobs(include_disabled=True))


def _cron_jobs_snapshot() -> dict[str, Any]:
    proxy = _cron_proxy_state()
    source = str(proxy.get("source_of_truth") or "local_webui")
    try:
        if proxy.get("enabled"):
            from api.cron_proxy import fetch_upstream_json

            payload = fetch_upstream_json("/api/crons")
            jobs = _normalise_cron_jobs(payload.get("jobs") if isinstance(payload, dict) else [])
        else:
            jobs = _normalise_cron_jobs(_local_cron_jobs_for_api())
    except Exception as exc:
        return {
            "source": source,
            "status": "error",
            "total": 0,
            "active": 0,
            "paused": 0,
            "disabled": 0,
            "error": 0,
            "needs_attention": 0,
            "error_code": type(exc).__name__,
        }

    counts = Counter()
    for job in jobs:
        if job.get("state") == "paused":
            counts["paused"] += 1
        elif job.get("enabled") is False:
            counts["disabled"] += 1
        else:
            counts["active"] += 1
        if job.get("state") == "error" or job.get("last_status") == "error":
            counts["error"] += 1
        if _cron_needs_attention(job):
            counts["needs_attention"] += 1
    return {
        "source": source,
        "status": "ok",
        "total": len(jobs),
        "active": counts["active"],
        "paused": counts["paused"],
        "disabled": counts["disabled"],
        "error": counts["error"],
        "needs_attention": counts["needs_attention"],
    }


def _run_snapshot() -> dict[str, Any]:
    try:
        from api import config as live_config

        with live_config.ACTIVE_RUNS_LOCK:
            runs = list((live_config.ACTIVE_RUNS or {}).values())
        return {"source": "webui_runtime", "active_runs": len(runs)}
    except Exception as exc:
        return {"source": "webui_runtime", "active_runs": 0, "status": "error", "error_code": type(exc).__name__}


def _kanban_snapshot() -> dict[str, Any]:
    try:
        from api.kanban_bridge import BOARD_COLUMNS, _board_payload
        from urllib.parse import urlparse

        payload = _board_payload(urlparse("http://local/api/kanban/board"))
        columns = payload.get("columns") if isinstance(payload, dict) else []
        counts: dict[str, int] = {name: 0 for name in BOARD_COLUMNS}
        total = 0
        for col in columns or []:
            if not isinstance(col, dict):
                continue
            name = str(col.get("name") or "")
            tasks = col.get("tasks") if isinstance(col.get("tasks"), list) else []
            counts[name] = len(tasks)
            if name != "archived":
                total += len(tasks)
        return {
            "source": "kanban_board",
            "status": "ok",
            "total": total,
            "ready": counts.get("ready", 0),
            "running": counts.get("running", 0),
            "blocked": counts.get("blocked", 0),
        }
    except Exception as exc:
        return {
            "source": "kanban_board",
            "status": "unavailable",
            "total": 0,
            "ready": 0,
            "running": 0,
            "blocked": 0,
            "error_code": type(exc).__name__,
        }


def _gateway_snapshot() -> dict[str, Any]:
    try:
        from api.routes import _gateway_status_payload

        data = _gateway_status_payload()
        return {
            "source": "gateway_status",
            "configured": bool(data.get("configured")),
            "running": bool(data.get("running")),
            "health_status": ((data.get("health") or {}) if isinstance(data.get("health"), dict) else {}).get("status"),
        }
    except Exception as exc:
        return {"source": "gateway_status", "configured": False, "running": False, "error_code": type(exc).__name__}


def _payload_status(parts: dict[str, Any]) -> str:
    crons = parts.get("crons") or {}
    kanban = parts.get("kanban") or {}
    gateway = parts.get("gateway") or {}
    if crons.get("needs_attention") or crons.get("error") or kanban.get("blocked"):
        return "attention"
    if crons.get("status") == "error" or kanban.get("status") == "unavailable" or gateway.get("configured") and not gateway.get("running"):
        return "degraded"
    return "ok"


def build_operator_cockpit_payload() -> dict[str, Any]:
    cron_proxy = _cron_proxy_state()
    executor = str(cron_proxy.get("source_of_truth") or "local_webui")
    work = {
        "crons": _cron_jobs_snapshot(),
        "todos": {
            "source": "current_session",
            "label": "Current Plan",
            "note": "Session-local todo state is rendered in the browser from the active conversation.",
        },
        "kanban": _kanban_snapshot(),
        "active_runs": _run_snapshot(),
        "gateway": _gateway_snapshot(),
    }
    return {
        "status": _payload_status(work),
        "checked_at": _checked_at(),
        "topology": {
            "control_surface": "hosted_webui",
            "executor": executor,
            "cron_proxy": cron_proxy,
        },
        "work": work,
        "actions_available": {
            "cron_mutations": executor,
            "todos": "current_session",
            "kanban": "kanban_board",
            "active_runs": "webui_runtime",
        },
    }
