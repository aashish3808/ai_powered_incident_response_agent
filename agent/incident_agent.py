"""Core AI incident response agent — backend-agnostic agentic loop."""
from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from datetime import datetime, timezone

from agent.backends.base import LLMBackend, LLMTurn
from agent.tools import datadog, diagnostics, kubernetes, prometheus
from config import config
from models.alert import Alert
from models.report import IncidentReport

logger = logging.getLogger(__name__)

# ── Tool registry ─────────────────────────────────────────────────────────────

_ALL_TOOL_DEFS: list[dict] = (
    prometheus.TOOL_DEFINITIONS
    + datadog.TOOL_DEFINITIONS
    + diagnostics.TOOL_DEFINITIONS
    + kubernetes.TOOL_DEFINITIONS
)

_ALL_HANDLERS: dict = {
    **prometheus.TOOL_HANDLERS,
    **datadog.TOOL_HANDLERS,
    **diagnostics.TOOL_HANDLERS,
    **kubernetes.TOOL_HANDLERS,
}

# ── JSON schema for the structured report ─────────────────────────────────────

_REPORT_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
        "impact_summary": {"type": "string"},
        "affected_services": {"type": "array", "items": {"type": "string"}},
        "investigation_timeline": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "timestamp": {"type": "string"},
                    "finding": {"type": "string"},
                },
                "required": ["timestamp", "finding"],
                "additionalProperties": False,
            },
        },
        "root_cause_hypotheses": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "hypothesis": {"type": "string"},
                    "likelihood": {"type": "string", "enum": ["high", "medium", "low"]},
                    "supporting_evidence": {"type": "array", "items": {"type": "string"}},
                    "confidence_score": {"type": "number"},
                },
                "required": ["hypothesis", "likelihood", "supporting_evidence", "confidence_score"],
                "additionalProperties": False,
            },
        },
        "immediate_actions": {"type": "array", "items": {"type": "string"}},
        "long_term_recommendations": {"type": "array", "items": {"type": "string"}},
        "tools_used": {"type": "array", "items": {"type": "string"}},
        "investigation_duration_seconds": {"type": "number"},
    },
    "required": [
        "title", "severity", "impact_summary", "affected_services",
        "investigation_timeline", "root_cause_hypotheses",
        "immediate_actions", "long_term_recommendations",
    ],
    "additionalProperties": False,
}


# ── Backend factory ────────────────────────────────────────────────────────────

def _create_backend() -> LLMBackend:
    backend_name = config.LLM_BACKEND.lower()

    if backend_name == "anthropic":
        from agent.backends.anthropic_backend import AnthropicBackend
        if not config.ANTHROPIC_API_KEY:
            raise RuntimeError("ANTHROPIC_API_KEY is not set. Add it to your .env file.")
        b = AnthropicBackend()

    elif backend_name in ("ollama", "openai_compatible", "vllm", "lmstudio", "llamacpp"):
        from agent.backends.ollama_backend import OllamaBackend
        b = OllamaBackend()
        logger.info(
            "Using local backend '%s' at %s (model: %s)",
            backend_name, config.OLLAMA_BASE_URL, config.OLLAMA_MODEL,
        )

    elif backend_name == "bedrock":
        from agent.backends.bedrock_backend import BedrockBackend
        b = BedrockBackend()

    else:
        raise ValueError(
            f"Unknown LLM_BACKEND={config.LLM_BACKEND!r}. "
            "Valid options: 'anthropic', 'ollama', 'vllm', 'lmstudio', 'llamacpp', 'bedrock'."
        )

    b.set_tools(_ALL_TOOL_DEFS)
    return b


# ── Main agent ────────────────────────────────────────────────────────────────

class IncidentAgent:
    async def investigate(self, alert: Alert) -> IncidentReport:
        start = time.monotonic()
        logger.info("Investigation started: %s — %s [backend=%s]",
                    alert.id, alert.title, config.LLM_BACKEND)

        backend = _create_backend()
        tools_used: list[str] = []

        # Kick off the investigation
        now = datetime.now(timezone.utc).isoformat()
        initial_message = (
            f"Current UTC time: {now}\n\n"
            f"{alert.to_context()}\n\n"
            "Investigate this incident thoroughly using the available tools, "
            "then summarise your findings and root cause analysis."
        )

        turn = await backend.send(initial_message)

        for iteration in range(config.MAX_AGENT_ITERATIONS - 1):
            if turn.stop_reason == "end_turn":
                break

            if turn.stop_reason != "tool_use":
                logger.warning("Unexpected stop_reason %r — stopping loop.", turn.stop_reason)
                break

            # Execute all tool calls concurrently
            tool_results = await _execute_tool_calls(turn.tool_calls, tools_used)
            turn = await backend.send(tool_results)

        duration = time.monotonic() - start
        logger.info("Investigation loop complete for %s in %.1fs", alert.id, duration)

        report = await _build_report(
            backend=backend,
            alert=alert,
            tools_used=tools_used,
            duration=duration,
        )

        logger.info(
            "Report ready for %s: severity=%s, hypotheses=%d, tools=%d",
            alert.id, report.severity,
            len(report.root_cause_hypotheses), len(report.tools_used),
        )
        return report


# ── Helpers ────────────────────────────────────────────────────────────────────

async def _execute_tool_calls(tool_calls, tools_used: list[str]) -> list[dict]:
    """Run all tool calls concurrently; return tool_result dicts."""
    async def run_one(tc):
        if tc.name not in tools_used:
            tools_used.append(tc.name)

        logger.info("Tool call: %s(%s)", tc.name, json.dumps(tc.input)[:120])
        handler = _ALL_HANDLERS.get(tc.name)
        if handler is None:
            result = f"Unknown tool: {tc.name}"
        else:
            try:
                result = handler(tc.input)
                if inspect.isawaitable(result):
                    result = await result
                result = str(result)
            except Exception as e:
                result = f"Tool {tc.name} raised: {e}"

        logger.debug("Tool %s → %s", tc.name, result[:200])
        return {"tool_use_id": tc.id, "content": result}

    return list(await asyncio.gather(*(run_one(tc) for tc in tool_calls)))


async def _build_report(
    backend: LLMBackend,
    alert: Alert,
    tools_used: list[str],
    duration: float,
) -> IncidentReport:
    """Extract a structured report from the conversation via a focused JSON call."""
    investigation_summary = backend.get_text_history()

    prompt = (
        f"Based on the following incident investigation, produce a structured JSON report.\n\n"
        f"Original Alert:\n{alert.to_context()}\n\n"
        f"Investigation Summary:\n{investigation_summary}\n\n"
        f"Tools used: {', '.join(tools_used) if tools_used else 'none'}\n"
        f"Investigation duration: {duration:.1f} seconds"
    )

    try:
        raw_json = await backend.generate_report_json(prompt, _REPORT_SCHEMA)
        data = json.loads(raw_json)
        data["tools_used"] = tools_used
        data["investigation_duration_seconds"] = round(duration, 2)
        return IncidentReport(**data)
    except Exception as e:
        logger.error("Structured report extraction failed: %s", e, exc_info=True)

    # Graceful fallback
    return IncidentReport(
        title=alert.title,
        severity=alert.severity.value,
        impact_summary=f"Investigation completed for {alert.service}. Review logs for details.",
        affected_services=[alert.service],
        investigation_timeline=[],
        root_cause_hypotheses=[],
        immediate_actions=["Review investigation logs."],
        long_term_recommendations=[],
        tools_used=tools_used,
        investigation_duration_seconds=round(duration, 2),
    )
