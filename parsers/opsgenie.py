"""Parse incoming OpsGenie webhook payloads into Alert objects."""
from __future__ import annotations

from models.alert import Alert, AlertSource, AlertSeverity

_PRIORITY_MAP = {
    "P1": AlertSeverity.CRITICAL,
    "P2": AlertSeverity.HIGH,
    "P3": AlertSeverity.MEDIUM,
    "P4": AlertSeverity.LOW,
    "P5": AlertSeverity.INFO,
}


def parse_opsgenie_alert(payload: dict) -> Alert:
    """Parse an OpsGenie webhook payload."""
    alert_data = payload.get("alert", payload)

    alert_id = alert_data.get("alertId") or alert_data.get("id", "unknown")
    title = alert_data.get("message") or alert_data.get("summary", "OpsGenie Alert")
    priority = alert_data.get("priority", "P3")
    severity = _PRIORITY_MAP.get(priority, AlertSeverity.MEDIUM)

    # Extract service from tags or source
    service = "unknown"
    tags = alert_data.get("tags", [])
    for tag in tags:
        if tag.startswith("service:"):
            service = tag.split(":", 1)[1]
            break
    if service == "unknown":
        service = alert_data.get("source", "unknown")

    # Labels
    labels: dict[str, str] = {
        "priority": priority,
        "status": alert_data.get("status", "open"),
    }
    if tags:
        labels["tags"] = ",".join(tags)

    details = alert_data.get("details", {})
    if not isinstance(details, dict):
        details = {}

    return Alert(
        id=f"og-{alert_id}",
        title=title,
        description=alert_data.get("description", ""),
        severity=severity,
        service=service,
        source=AlertSource.OPSGENIE,
        triggered_at=alert_data.get("createdAt", ""),
        labels=labels,
        details=details,
    )
