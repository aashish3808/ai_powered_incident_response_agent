from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class AlertSeverity(str, Enum):
    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    INFO = "info"


class AlertSource(str, Enum):
    PAGERDUTY = "pagerduty"
    OPSGENIE = "opsgenie"
    MANUAL = "manual"


class Alert(BaseModel):
    id: str
    title: str
    description: str = ""
    severity: AlertSeverity = AlertSeverity.MEDIUM
    service: str = "unknown"
    source: AlertSource = AlertSource.MANUAL
    triggered_at: str = ""
    labels: dict[str, str] = Field(default_factory=dict)
    details: dict[str, Any] = Field(default_factory=dict)

    def to_context(self) -> str:
        """Format alert as a human-readable investigation context."""
        lines = [
            f"## Incident Alert",
            f"**ID**: {self.id}",
            f"**Title**: {self.title}",
            f"**Severity**: {self.severity.value.upper()}",
            f"**Service**: {self.service}",
            f"**Source**: {self.source.value}",
            f"**Triggered At**: {self.triggered_at}",
        ]
        if self.description:
            lines += ["", f"**Description**: {self.description}"]
        if self.labels:
            label_str = ", ".join(f"{k}={v}" for k, v in self.labels.items())
            lines += ["", f"**Labels**: {label_str}"]
        if self.details:
            import json
            lines += ["", "**Additional Details**:", f"```json", json.dumps(self.details, indent=2), "```"]
        return "\n".join(lines)
