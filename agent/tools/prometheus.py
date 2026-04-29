"""Prometheus query tools for metric investigation."""
from __future__ import annotations

import httpx

from config import config

_TIMEOUT = 30


async def _query(endpoint: str, params: dict) -> dict:
    async with httpx.AsyncClient() as client:
        resp = await client.get(
            f"{config.PROMETHEUS_URL}/api/v1/{endpoint}",
            params=params,
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.json()


def _format_instant_results(data: dict, query: str) -> str:
    if data["status"] != "success":
        return f"Query failed: {data.get('error', 'unknown error')}"

    results = data["data"]["result"]
    if not results:
        return f"No data for: {query}"

    lines = [f"Query: `{query}`"]
    for r in results[:25]:
        metric = r.get("metric", {})
        value = r.get("value", [None, "N/A"])[1]
        label_parts = [f'{k}="{v}"' for k, v in metric.items() if k != "__name__"]
        name = metric.get("__name__", "")
        label_str = "{" + ", ".join(label_parts) + "}" if label_parts else ""
        lines.append(f"  {name}{label_str} = {value}")
    if len(results) > 25:
        lines.append(f"  ... and {len(results) - 25} more series")
    return "\n".join(lines)


def _format_range_results(data: dict, query: str) -> str:
    if data["status"] != "success":
        return f"Query failed: {data.get('error', 'unknown error')}"

    results = data["data"]["result"]
    if not results:
        return f"No data for range query: {query}"

    lines = [f"Range Query: `{query}`"]
    for r in results[:10]:
        metric = r.get("metric", {})
        values = r.get("values", [])
        label_parts = [f'{k}="{v}"' for k, v in metric.items() if k != "__name__"]
        name = metric.get("__name__", "")
        label_str = "{" + ", ".join(label_parts) + "}" if label_parts else ""

        nums = []
        for v in values:
            try:
                n = float(v[1])
                if n == n:  # not NaN
                    nums.append(n)
            except (ValueError, IndexError):
                pass

        if nums:
            avg = sum(nums) / len(nums)
            lines.append(
                f"  {name}{label_str}: "
                f"min={min(nums):.4g}  max={max(nums):.4g}  avg={avg:.4g}  "
                f"latest={nums[-1]:.4g}  ({len(nums)} samples)"
            )
    return "\n".join(lines)


async def query_prometheus_instant(query: str, time: str = "") -> str:
    try:
        params: dict = {"query": query}
        if time:
            params["time"] = time
        data = await _query("query", params)
        return _format_instant_results(data, query)
    except httpx.RequestError as e:
        return f"Cannot reach Prometheus at {config.PROMETHEUS_URL}: {e}"
    except Exception as e:
        return f"Prometheus instant query error: {e}"


async def query_prometheus_range(query: str, start: str, end: str, step: str = "60s") -> str:
    try:
        data = await _query("query_range", {"query": query, "start": start, "end": end, "step": step})
        return _format_range_results(data, query)
    except httpx.RequestError as e:
        return f"Cannot reach Prometheus at {config.PROMETHEUS_URL}: {e}"
    except Exception as e:
        return f"Prometheus range query error: {e}"


TOOL_DEFINITIONS = [
    {
        "name": "query_prometheus_instant",
        "description": (
            "Execute a PromQL instant query against Prometheus to get current metric values. "
            "Use for checking live error rates, p99 latency, CPU/memory usage, request throughput, "
            "pod restarts, and other real-time metrics."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "PromQL expression, e.g. 'rate(http_requests_total{status=~\"5..\",service=\"checkout\"}[5m])'",
                },
                "time": {
                    "type": "string",
                    "description": "Optional RFC3339 or Unix timestamp. Defaults to now.",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "query_prometheus_range",
        "description": (
            "Execute a PromQL range query to see how metrics trended over a time window. "
            "Returns min/max/avg/latest statistics per series. "
            "Use to understand what changed in the 30–60 minutes leading up to the incident."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "PromQL expression"},
                "start": {"type": "string", "description": "Start time (RFC3339 or Unix timestamp)"},
                "end": {"type": "string", "description": "End time (RFC3339 or Unix timestamp)"},
                "step": {"type": "string", "description": "Resolution step, e.g. '30s', '5m'. Default: '60s'"},
            },
            "required": ["query", "start", "end"],
            "additionalProperties": False,
        },
    },
]

TOOL_HANDLERS = {
    "query_prometheus_instant": lambda a: query_prometheus_instant(a["query"], a.get("time", "")),
    "query_prometheus_range": lambda a: query_prometheus_range(
        a["query"], a["start"], a["end"], a.get("step", "60s")
    ),
}
