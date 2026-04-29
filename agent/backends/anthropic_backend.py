"""Anthropic (claude-opus-4-7) backend with streaming + prompt caching."""
from __future__ import annotations

import json
import logging

import anthropic

from agent.backends.base import LLMBackend, LLMTurn, ToolCall
from config import config

logger = logging.getLogger(__name__)

MODEL = "claude-opus-4-7"

# System prompt is the same for every investigation; cache it.
_SYSTEM_PROMPT_BLOCK = {
    "type": "text",
    "text": (
        "You are an expert SRE (Site Reliability Engineer) AI agent specializing in autonomous "
        "incident response and root cause analysis. Investigate production incidents systematically "
        "using monitoring, diagnostic, and infrastructure tools.\n\n"
        "## Investigation Phases\n"
        "1. **Triage** – confirm the alert is real, identify the affected service.\n"
        "2. **Metrics** – error rates, latency percentiles, saturation; compare to prior hour.\n"
        "3. **Logs** – search for ERROR/FATAL messages, stack traces, timeout patterns.\n"
        "4. **Infrastructure** – pod health, restarts, OOMKills, recent deployments.\n"
        "5. **Synthesis** – form 2–4 ranked hypotheses, each with explicit evidence and a "
        "confidence score (0.0–1.0).\n\n"
        "Principles: start broad → drill narrow; every hypothesis must cite specific numbers "
        "or log excerpts; never re-query the same thing twice."
    ),
    "cache_control": {"type": "ephemeral"},  # cache across all investigations
}


class AnthropicBackend(LLMBackend):
    def __init__(self) -> None:
        self._client = anthropic.AsyncAnthropic(api_key=config.ANTHROPIC_API_KEY)
        self._messages: list[dict] = []
        self._text_history: list[str] = []
        self._tools: list[dict] = []

    def set_tools(self, tools: list[dict]) -> None:
        self._tools = tools

    async def send(self, content: str | list[dict]) -> LLMTurn:
        if isinstance(content, str):
            self._messages.append({"role": "user", "content": content})
        else:
            # Tool results — wrap as user message
            tool_result_blocks = [
                {
                    "type": "tool_result",
                    "tool_use_id": r["tool_use_id"],
                    "content": r["content"],
                }
                for r in content
            ]
            self._messages.append({"role": "user", "content": tool_result_blocks})

        assistant_blocks: list[dict] = []

        async with self._client.messages.stream(
            model=MODEL,
            max_tokens=config.MAX_TOKENS,
            thinking={"type": "adaptive"},
            system=[_SYSTEM_PROMPT_BLOCK],
            tools=self._tools,
            messages=self._messages,
        ) as stream:
            async for event in stream:
                if event.type == "content_block_start":
                    b = event.content_block
                    if b.type == "text":
                        assistant_blocks.append({"type": "text", "text": ""})
                    elif b.type == "thinking":
                        assistant_blocks.append({"type": "thinking", "thinking": "", "signature": ""})
                    elif b.type == "tool_use":
                        assistant_blocks.append({
                            "type": "tool_use",
                            "id": b.id,
                            "name": b.name,
                            "input": {},
                            "_input_json": "",
                        })

                elif event.type == "content_block_delta" and assistant_blocks:
                    last = assistant_blocks[-1]
                    d = event.delta
                    if d.type == "text_delta":
                        last["text"] = last.get("text", "") + d.text
                    elif d.type == "thinking_delta":
                        last["thinking"] = last.get("thinking", "") + d.thinking
                    elif d.type == "signature_delta":
                        last["signature"] = last.get("signature", "") + d.signature
                    elif d.type == "input_json_delta":
                        last["_input_json"] = last.get("_input_json", "") + d.partial_json

            final = await stream.get_final_message()

        # Resolve accumulated input JSON
        for b in assistant_blocks:
            if b.get("type") == "tool_use":
                raw = b.pop("_input_json", "{}")
                try:
                    b["input"] = json.loads(raw) if raw else {}
                except json.JSONDecodeError:
                    b["input"] = {}

        self._messages.append({"role": "assistant", "content": assistant_blocks})

        # Extract text and thinking for the history
        text = " ".join(b["text"] for b in assistant_blocks if b.get("type") == "text").strip()
        thinking = " ".join(b["thinking"] for b in assistant_blocks if b.get("type") == "thinking").strip()
        if text:
            self._text_history.append(text)

        tool_calls = [
            ToolCall(id=b["id"], name=b["name"], input=b["input"])
            for b in assistant_blocks
            if b.get("type") == "tool_use"
        ]

        stop_reason = "tool_use" if tool_calls and final.stop_reason == "tool_use" else "end_turn"
        return LLMTurn(text=text, tool_calls=tool_calls, stop_reason=stop_reason, thinking=thinking)

    def get_text_history(self) -> str:
        return "\n\n".join(self._text_history)

    async def generate_report_json(self, prompt: str, schema: dict) -> str:
        response = await self._client.messages.create(
            model=MODEL,
            max_tokens=4096,
            system=(
                "You are a precise JSON formatter. Convert the provided incident investigation "
                "into the exact JSON structure requested. Be specific with numbers and log excerpts."
            ),
            messages=[{"role": "user", "content": prompt}],
            output_config={"format": {"type": "json_schema", "schema": schema}},
        )
        block = next((b for b in response.content if b.type == "text"), None)
        return block.text if block else "{}"
