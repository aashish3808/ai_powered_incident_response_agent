"""Abstract LLM backend interface used by the incident agent."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass
class LLMTurn:
    """Normalised response from any LLM backend."""
    text: str                          # assistant text (may be empty if only tool calls)
    tool_calls: list[ToolCall]         # tool invocations requested by the model
    stop_reason: str                   # "end_turn" | "tool_use"
    thinking: str = ""                 # reasoning trace (Anthropic only)


class LLMBackend(ABC):
    """
    Stateful backend for one investigation session.

    Call flow:
        turn = await backend.send(user_message_str)          # initial message
        while turn.stop_reason == "tool_use":
            results = execute_tools(turn.tool_calls)
            turn = await backend.send(results)               # feed tool results back
        summary = backend.get_text_history()                 # for report extraction
    """

    @abstractmethod
    async def send(self, content: str | list[dict]) -> LLMTurn:
        """
        Send a message to the model.

        content is either:
          - str  → initial user message
          - list[dict] → tool results: [{"tool_use_id": ..., "content": ...}, ...]
        """
        ...

    @abstractmethod
    def get_text_history(self) -> str:
        """Return all assistant text from the conversation, joined for report extraction."""
        ...

    @abstractmethod
    async def generate_report_json(self, prompt: str, schema: dict) -> str:
        """
        Make a focused call to produce a JSON report string conforming to schema.
        Returns raw JSON string (caller does json.loads).
        """
        ...
