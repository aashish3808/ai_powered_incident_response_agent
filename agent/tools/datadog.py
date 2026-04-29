"""Datadog metrics and logs query tools."""
from __future__ import annotations

import time

import httpx

from config import config

_TIMEOUT = 30


def _headers() -> dict[str, str]:
    return {
        "DD-API-KEY": config.DATADOG_API_KEY,
        "DD-APPLICATION-KEY": config.DATADOG_APP_KEY,
        "Content-Type": "application/json",
    }


def _base_url() -> str:
    return f"https://api.{config.DATADOG_SITE}"


def _dd_available() -> bool:
    return bool(config.DATADOG_API_KEY and config.DATADOG_APP_KEY)


async def query_datadog_metrics(query: str, from_ts: int, to_ts: int) -> str:
    if not _dd_available():
        return "Datadog is not configured (DATADOG_API_KEY / DATADOG_APP_KEY missing)."
    try:
        async with httpx.AsyncClient() as client:
            resp = await client.get(
                f"{_base_url()}/api/v1/query",
                headers=_headers(),
                params={"query": query, "from": from_ts, "to": to_ts},
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()

        series = data.get("series", [])
        if not series:
            return f"No Datadog metrics returned for: {query}"

        lines = [f"Datadog Metrics: `{query}`"]
        for s in series[:10]:
            metric_name = s.get("metric", "unknown")
            scope = s.get("scope", "")
            pointlist = s.get("pointlist", [])
            if pointlist:
                vals = [p[1] for p in pointlist if p[1] is not None]
                if vals:
                    lines.append(
                        f"  {metric_name}{{{scope}}}: "
                        f"min={min(vals):.4g}  max={max(vals):.4g}  "
                        f"avg={sum(vals)/len(vals):.4g}  latest={vals[-1]:.4g}"
                    )
        return "\n".join(lines)
    except httpx.HTTPStatusError as e:
        return f"Datadog API error {e.response.status_code}: {e.response.text[:300]}"
    except httpx.RequestError as e:
        return f"Cannot reach Datadog API: {e}"
    except Exception as e:
        return f"Datadog metrics query error: {e}"


async def search_datadog_logs(query: str, from_ts: str, to_ts: str, limit: int = 50) -> str:
    if not _dd_available():
        return "Datadog is not configured (DATADOG_API_KEY / DATADOG_APP_KEY missing)."
    try:
        body = {
            "filter": {"query": query, "from": from_ts, "to": to_ts},
            "sort": "timestamp",
            "page": {"limit": min(limit, 100)},
        }
        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{_base_url()}/api/v2/logs/events/search",
                headers=_headers(),
                json=body,
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            data = resp.json()

        logs = data.get("data", [])
        if not logs:
            return f"No Datadog logs found for query: {query}"

        lines = [f"Datadog Logs ({len(logs)} results) for: `{query}`"]
        for entry in logs[:20]:
            attrs = entry.get("attributes", {})
            ts = attrs.get("timestamp", "")
            service = attrs.get("service", "")
            status = attrs.get("status", "")
            msg = attrs.get("message", "")[:200]
            lines.append(f"  [{ts}] [{service}] [{status}] {msg}")

        if len(logs) > 20:
            lines.append(f"  ... {len(logs) - 20} more entries")
        return "\n".join(lines)
    except httpx.HTTPStatusError as e:
        return f"Datadog API error {e.response.status_code}: {e.response.text[:300]}"
    except httpx.RequestError as e:
        return f"Cannot reach Datadog API: {e}"
    except Exception as e:
        return f"Datadog logs query error: {e}"


async def get_datadog_monitor_status(monitor_id: str = "", tags: str = "") -> str:
    if not _dd_available():
        return "Datadog is not configured (DATADOG_API_KEY / DATADOG_APP_KEY missing)."
    try:
        async with httpx.AsyncClient() as client:
            if monitor_id:
                resp = await client.get(
                    f"{_base_url()}/api/v1/monitor/{monitor_id}",
                    headers=_headers(),
                    timeout=_TIMEOUT,
                )
            else:
                params: dict = {"monitor_tags": tags} if tags else {}
                resp = await client.get(
                    f"{_base_url()}/api/v1/monitor",
                    headers=_headers(),
                    params=params,
                    timeout=_TIMEOUT,
                )
            resp.raise_for_status()
            data = resp.json()

        monitors = data if isinstance(data, list) else [data]
        if not monitors:
            return "No monitors found."

        lines = [f"Datadog Monitors ({len(monitors)} found):"]
        for m in monitors[:15]:
            name = m.get("name", "unknown")
            overall = m.get("overall_state", "Unknown")
            mtype = m.get("type", "")
            lines.append(f"  [{overall}] {name} ({mtype})")
        return "\n".join(lines)
    except httpx.HTTPStatusError as e:
        return f"Datadog API error {e.response.status_code}: {e.response.text[:300]}"
    except Exception as e:
        return f"Datadog monitor query error: {e}"


TOOL_DEFINITIONS = [
    {
        "name": "query_datadog_metrics",
        "description": (
            "Query Datadog metrics for a time window. "
            "Returns statistical summary (min/max/avg/latest) per series. "
            "Use Datadog metric syntax, e.g. 'avg:system.cpu.user{service:checkout}'."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Datadog metric query string"},
                "from_ts": {"type": "integer", "description": "Start Unix timestamp (seconds)"},
                "to_ts": {"type": "integer", "description": "End Unix timestamp (seconds)"},
            },
            "required": ["query", "from_ts", "to_ts"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_datadog_logs",
        "description": (
            "Search Datadog logs using the standard log search syntax. "
            "Use to find error messages, stack traces, and unusual patterns around the incident time."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Datadog log search query, e.g. 'service:checkout status:error'",
                },
                "from_ts": {
                    "type": "string",
                    "description": "Start time in ISO 8601 or relative notation, e.g. 'now-1h'",
                },
                "to_ts": {
                    "type": "string",
                    "description": "End time in ISO 8601 or 'now'",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max log entries to return (default 50, max 100)",
                },
            },
            "required": ["query", "from_ts", "to_ts"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_datadog_monitor_status",
        "description": (
            "Retrieve the current status of Datadog monitors. "
            "Useful for identifying which monitors are currently alerting."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "monitor_id": {
                    "type": "string",
                    "description": "Specific monitor ID to retrieve (optional)",
                },
                "tags": {
                    "type": "string",
                    "description": "Filter by monitor tags, e.g. 'service:checkout,env:production'",
                },
            },
            "additionalProperties": False,
        },
    },
]

TOOL_HANDLERS = {
    "query_datadog_metrics": lambda a: query_datadog_metrics(a["query"], a["from_ts"], a["to_ts"]),
    "search_datadog_logs": lambda a: search_datadog_logs(
        a["query"], a["from_ts"], a["to_ts"], a.get("limit", 50)
    ),
    "get_datadog_monitor_status": lambda a: get_datadog_monitor_status(
        a.get("monitor_id", ""), a.get("tags", "")
    ),
}
