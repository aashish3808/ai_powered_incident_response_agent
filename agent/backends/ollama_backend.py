"""
OpenAI-compatible local LLM backend.

Works with any server that exposes the OpenAI chat-completions API:
  - Ollama      (default, http://localhost:11434)
  - vLLM        (http://localhost:8000)
  - LM Studio   (http://localhost:1234)
  - llama.cpp   (http://localhost:8080)

Tool/function calling requires a model that supports it, e.g.:
  Ollama:  llama3.1, mistral-nemo, qwen2.5, hermes3, command-r
  vLLM:    any model with --enable-auto-tool-choice
"""
from __future__ import annotations

import json
import logging
import re
import uuid

import httpx

from agent.backends.base import LLMBackend, LLMTurn, ToolCall
from config import config

logger = logging.getLogger(__name__)

_TIMEOUT = 600  # local models can be slow; 3B may take 5+ min per turn

_SYSTEM_PROMPT = (
    "You are an expert SRE (Site Reliability Engineer) AI agent specializing in autonomous "
    "incident response and root cause analysis. Investigate production incidents systematically "
    "using the provided tools.\n\n"
    "Investigation phases:\n"
    "1. Triage – confirm the alert is real, identify the affected service.\n"
    "2. Metrics – check error rates, latency, saturation; compare to the prior hour.\n"
    "3. Logs – search for ERROR/FATAL messages, stack traces, timeouts.\n"
    "4. Infrastructure – pod health, restarts, OOMKills, recent deployments.\n"
    "5. Synthesis – form 2–4 ranked hypotheses with evidence and confidence scores.\n\n"
    "Be methodical. Every hypothesis must cite specific numbers or log excerpts. "
    "Do not repeat tool calls you have already made."
)


def _anthropic_tools_to_openai(tools: list[dict]) -> list[dict]:
    """Convert Anthropic tool definitions to OpenAI function-call format."""
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("input_schema", {"type": "object", "properties": {}}),
            },
        }
        for t in tools
    ]


def _extract_json_block(text: str) -> str:
    """Pull the first JSON object out of a string."""
    s = text.strip()
    # Strip markdown fences
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    s = s.strip()
    # Find the outermost { ... } span
    start = s.find("{")
    if start == -1:
        return s
    depth = 0
    for i, ch in enumerate(s[start:], start):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return s[start : i + 1]
    return s[start:]


def _repair_json(raw: str) -> str:
    """Best-effort repair of common small-model JSON output issues."""
    s = _extract_json_block(raw)
    # Remove trailing commas before } or ]  (extremely common with 3B models)
    s = re.sub(r",\s*([}\]])", r"\1", s)
    # Replace Python-style True/False/None
    s = re.sub(r"\bTrue\b", "true", s)
    s = re.sub(r"\bFalse\b", "false", s)
    s = re.sub(r"\bNone\b", "null", s)
    # Strip control chars that break the JSON parser
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)
    return s


class OllamaBackend(LLMBackend):
    """OpenAI-compatible backend for local models (Ollama, vLLM, LM Studio, llama.cpp)."""

    def __init__(self) -> None:
        self._base_url = config.OLLAMA_BASE_URL.rstrip("/")
        self._model = config.OLLAMA_MODEL
        self._messages: list[dict] = [{"role": "system", "content": _SYSTEM_PROMPT}]
        self._text_history: list[str] = []
        self._oai_tools: list[dict] = []

    def set_tools(self, tools: list[dict]) -> None:
        self._oai_tools = _anthropic_tools_to_openai(tools)

    async def _call(self, messages: list[dict], tools: list[dict] | None = None) -> dict:
        payload: dict = {
            "model": self._model,
            "messages": messages,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        async with httpx.AsyncClient() as client:
            resp = await client.post(
                f"{self._base_url}/v1/chat/completions",
                json=payload,
                timeout=_TIMEOUT,
                headers={"Content-Type": "application/json"},
            )
            resp.raise_for_status()
            return resp.json()

    async def send(self, content: str | list[dict]) -> LLMTurn:
        if isinstance(content, str):
            self._messages.append({"role": "user", "content": content})
        else:
            # Tool results — one `tool` role message per result
            for r in content:
                self._messages.append({
                    "role": "tool",
                    "tool_call_id": r["tool_use_id"],
                    "content": r["content"],
                })

        try:
            data = await self._call(self._messages, self._oai_tools or None)
        except httpx.RequestError as e:
            raise RuntimeError(
                f"Cannot reach local model at {self._base_url}. "
                f"Is Ollama/vLLM running? Error: {e}"
            ) from e

        choice = data["choices"][0]
        msg = choice["message"]
        finish_reason = choice.get("finish_reason", "stop")

        text: str = msg.get("content") or ""
        raw_tool_calls = msg.get("tool_calls") or []

        # Append assistant message (with tool_calls if any)
        assistant_msg: dict = {"role": "assistant", "content": text or None}
        if raw_tool_calls:
            assistant_msg["tool_calls"] = raw_tool_calls
        self._messages.append(assistant_msg)

        if text:
            self._text_history.append(text)

        tool_calls = [
            ToolCall(
                id=tc.get("id", str(uuid.uuid4())),
                name=tc["function"]["name"],
                input=json.loads(tc["function"].get("arguments", "{}")),
            )
            for tc in raw_tool_calls
        ]

        stop_reason = "tool_use" if tool_calls else "end_turn"
        return LLMTurn(text=text, tool_calls=tool_calls, stop_reason=stop_reason)

    def get_text_history(self) -> str:
        return "\n\n".join(self._text_history)

    async def generate_report_json(self, prompt: str, schema: dict) -> str:
        """Ask the local model to produce a JSON report. No structured-output API needed."""
        # Give small models a simplified schema — fewer required fields, no nested enums
        simplified_schema = {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "severity": {"type": "string"},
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
                    },
                },
                "root_cause_hypotheses": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "hypothesis": {"type": "string"},
                            "likelihood": {"type": "string"},
                            "supporting_evidence": {"type": "array", "items": {"type": "string"}},
                            "confidence_score": {"type": "number"},
                        },
                    },
                },
                "immediate_actions": {"type": "array", "items": {"type": "string"}},
                "long_term_recommendations": {"type": "array", "items": {"type": "string"}},
            },
        }
        schema_str = json.dumps(simplified_schema, indent=2)
        messages = [
            {
                "role": "system",
                "content": (
                    "You are a JSON API. Output ONLY a valid JSON object — "
                    "no explanation, no markdown, no trailing commas. "
                    "All string values must be properly quoted. "
                    "Use double quotes for all keys and string values."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"{prompt}\n\n"
                    f"Produce a JSON object with this exact shape:\n{schema_str}\n\n"
                    "Output the JSON object now:"
                ),
            },
        ]

        try:
            data = await self._call(messages)
        except httpx.RequestError as e:
            logger.error("Local model report generation failed: %s", e)
            return "{}"

        raw = (data["choices"][0]["message"].get("content") or "").strip()
        logger.debug("Raw report JSON from model (first 300 chars): %s", raw[:300])

        # Try progressively more lenient parsing
        for attempt, text in enumerate([raw, _repair_json(raw)]):
            try:
                json.loads(text)  # validate
                return text
            except json.JSONDecodeError as e:
                logger.debug("JSON parse attempt %d failed: %s", attempt + 1, e)

        logger.warning("Could not parse model JSON after repair — returning raw for fallback handling")
        return raw
