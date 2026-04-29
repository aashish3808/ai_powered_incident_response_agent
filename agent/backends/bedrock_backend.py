"""
AWS Bedrock backend using the Converse API.

Two authentication modes — first one configured wins:

  API Key (simpler, no AWS account required beyond Bedrock access):
    BEDROCK_API_KEY=<key from AWS console → Bedrock → API Keys>
    AWS_REGION=us-east-1
    ── uses httpx directly, no boto3 needed ──

  IAM credentials (traditional AWS auth):
    AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY  (or ~/.aws/credentials or IAM role)
    AWS_REGION=us-east-1
    ── uses boto3 ──

Supported model IDs:
  anthropic.claude-opus-4-5-20251101-v2:0
  anthropic.claude-3-5-sonnet-20241022-v2:0
  anthropic.claude-3-haiku-20240307-v1:0
  us.anthropic.claude-opus-4-5-20251101-v2:0   (cross-region inference profile)
"""
from __future__ import annotations

import asyncio
import json
import logging
import re

import httpx

from agent.backends.base import LLMBackend, LLMTurn, ToolCall
from config import config

logger = logging.getLogger(__name__)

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

_HTTP_TIMEOUT = 300


def _bedrock_endpoint(region: str, model_id: str) -> str:
    return f"https://bedrock-runtime.{region}.amazonaws.com/model/{model_id}/converse"


def _to_bedrock_toolconfig(tools: list[dict]) -> dict:
    """Convert Anthropic tool definitions → Bedrock toolConfig format."""
    return {
        "tools": [
            {
                "toolSpec": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "inputSchema": {
                        "json": t.get("input_schema", {"type": "object", "properties": {}})
                    },
                }
            }
            for t in tools
        ]
    }


def _parse_converse_response(data: dict) -> tuple[list[str], list[ToolCall], list[dict], str]:
    """Extract text parts, tool calls, assistant content blocks, and stop reason."""
    output_msg = data["output"]["message"]
    stop_reason = data.get("stopReason", "end_turn")

    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    assistant_content: list[dict] = []

    for block in output_msg.get("content", []):
        if "text" in block:
            text_parts.append(block["text"])
            assistant_content.append({"text": block["text"]})
        elif "toolUse" in block:
            tu = block["toolUse"]
            tool_calls.append(ToolCall(
                id=tu["toolUseId"],
                name=tu["name"],
                input=tu.get("input", {}),
            ))
            assistant_content.append({"toolUse": tu})

    return text_parts, tool_calls, assistant_content, stop_reason


def _strip_json_fences(raw: str) -> str:
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    return s.strip()


# ── API key path (httpx) ──────────────────────────────────────────────────────

class _ApiKeyTransport:
    """Calls the Bedrock Converse HTTP endpoint with x-api-key authentication."""

    def __init__(self, api_key: str, region: str) -> None:
        self._api_key = api_key
        self._region = region

    async def converse(self, model_id: str, body: dict) -> dict:
        url = _bedrock_endpoint(self._region, model_id)
        headers = {
            "x-api-key": self._api_key,
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient() as client:
            resp = await client.post(url, json=body, headers=headers, timeout=_HTTP_TIMEOUT)
            try:
                resp.raise_for_status()
            except httpx.HTTPStatusError as e:
                raise RuntimeError(
                    f"Bedrock API key request failed ({e.response.status_code}): "
                    f"{e.response.text[:400]}"
                ) from e
            return resp.json()


# ── IAM path (boto3) ──────────────────────────────────────────────────────────

class _IamTransport:
    """Calls the Bedrock Converse API using boto3 (IAM / credential chain)."""

    def __init__(self) -> None:
        try:
            import boto3
        except ImportError:
            raise RuntimeError(
                "boto3 is required for IAM-based Bedrock auth. "
                "Install it with:  pip install boto3"
            )
        kwargs: dict = {"region_name": config.AWS_REGION}
        if config.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = config.AWS_ACCESS_KEY_ID
        if config.AWS_SECRET_ACCESS_KEY:
            kwargs["aws_secret_access_key"] = config.AWS_SECRET_ACCESS_KEY
        if config.AWS_SESSION_TOKEN:
            kwargs["aws_session_token"] = config.AWS_SESSION_TOKEN
        self._client = boto3.client("bedrock-runtime", **kwargs)

    async def converse(self, model_id: str, body: dict) -> dict:
        kwargs = {
            "modelId": model_id,
            "system": body.get("system", []),
            "messages": body["messages"],
            "inferenceConfig": body.get("inferenceConfig", {}),
        }
        if "toolConfig" in body:
            kwargs["toolConfig"] = body["toolConfig"]
        try:
            return await asyncio.to_thread(self._client.converse, **kwargs)
        except Exception as e:
            raise RuntimeError(f"Bedrock IAM converse failed: {e}") from e


# ── Main backend ──────────────────────────────────────────────────────────────

class BedrockBackend(LLMBackend):
    """
    AWS Bedrock Converse API backend.
    Auth mode is selected automatically:
      - BEDROCK_API_KEY set  →  API key (httpx, no boto3)
      - otherwise            →  IAM credential chain (boto3)
    """

    def __init__(self) -> None:
        self._model_id = config.BEDROCK_MODEL_ID
        self._system = [{"text": _SYSTEM_PROMPT}]
        self._messages: list[dict] = []
        self._text_history: list[str] = []
        self._tool_config: dict | None = None

        if config.BEDROCK_API_KEY:
            self._transport: _ApiKeyTransport | _IamTransport = _ApiKeyTransport(
                config.BEDROCK_API_KEY, config.AWS_REGION
            )
            auth_mode = "api-key"
        else:
            self._transport = _IamTransport()
            auth_mode = "iam"

        logger.info(
            "Bedrock backend: auth=%s  region=%s  model=%s",
            auth_mode, config.AWS_REGION, self._model_id,
        )

    def set_tools(self, tools: list[dict]) -> None:
        self._tool_config = _to_bedrock_toolconfig(tools)

    async def _call(self, messages: list[dict], system: list[dict],
                    tool_config: dict | None, max_tokens: int) -> dict:
        body: dict = {
            "system": system,
            "messages": messages,
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if tool_config:
            body["toolConfig"] = tool_config
        return await self._transport.converse(self._model_id, body)

    async def send(self, content: str | list[dict]) -> LLMTurn:
        if isinstance(content, str):
            self._messages.append({"role": "user", "content": [{"text": content}]})
        else:
            self._messages.append({
                "role": "user",
                "content": [
                    {
                        "toolResult": {
                            "toolUseId": r["tool_use_id"],
                            "content": [{"text": r["content"]}],
                        }
                    }
                    for r in content
                ],
            })

        data = await self._call(
            self._messages, self._system, self._tool_config, config.MAX_TOKENS
        )

        text_parts, tool_calls, assistant_content, _ = _parse_converse_response(data)
        self._messages.append({"role": "assistant", "content": assistant_content})

        text = " ".join(text_parts).strip()
        if text:
            self._text_history.append(text)

        return LLMTurn(
            text=text,
            tool_calls=tool_calls,
            stop_reason="tool_use" if tool_calls else "end_turn",
        )

    def get_text_history(self) -> str:
        return "\n\n".join(self._text_history)

    async def generate_report_json(self, prompt: str, schema: dict) -> str:
        schema_str = json.dumps(schema, indent=2)
        messages = [
            {
                "role": "user",
                "content": [
                    {
                        "text": (
                            f"{prompt}\n\n"
                            f"Produce a JSON object matching this schema:\n{schema_str}\n\n"
                            "Output ONLY the JSON object. No explanation, no markdown fences."
                        )
                    }
                ],
            }
        ]
        system = [
            {
                "text": (
                    "You are a precise JSON formatter. "
                    "Respond with a single valid JSON object only — no prose, no markdown."
                )
            }
        ]

        try:
            data = await self._call(messages, system, None, 4096)
            raw = ""
            for block in data["output"]["message"].get("content", []):
                if "text" in block:
                    raw += block["text"]
            return _strip_json_fences(raw)
        except Exception as e:
            logger.error("Bedrock report generation failed: %s", e)
            return "{}"
