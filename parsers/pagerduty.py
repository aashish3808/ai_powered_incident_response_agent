"""Parse incoming PagerDuty webhook payloads into Alert objects."""
from __future__ import annotations

from models.alert import Alert, AlertSource, AlertSeverity

_URGENCY_MAP = {
    "high": AlertSeverity.HIGH,
    "low": AlertSeverity.LOW,
}

_SEVERITY_MAP = {
    "critical": AlertSeverity.CRITICAL,
    "error": AlertSeverity.HIGH,
    "warning": AlertSeverity.MEDIUM,
    "info": AlertSeverity.INFO,
}


def parse_pagerduty_alert(payload: dict) -> Alert:
    """Parse a PagerDuty v2 webhook payload."""
    # PagerDuty sends events as a list under "messages"
    messages = payload.get("messages", [payload])
    event = messages[0] if messages else payload

    incident = event.get("incident", event)

    incident_id = incident.get("id") or incident.get("incident_number", "unknown")
    title = incident.get("title") or incident.get("description", "PagerDuty Incident")
    status = incident.get("status", "triggered")
    urgency = incident.get("urgency", "high")

    # Extract service name
    service = "unknown"
    svc = incident.get("service", {})
    if isinstance(svc, dict):
        service = svc.get("summary") or svc.get("name", "unknown")

    # Determine severity
    severity = _URGENCY_MAP.get(urgency, AlertSeverity.HIGH)
    if "severity" in incident:
        severity = _SEVERITY_MAP.get(incident["severity"].lower(), severity)

    # Extract labels from assignments and teams
    labels: dict[str, str] = {"status": status, "urgency": urgency}
    if "teams" in incident:
        teams = [t.get("summary", "") for t in incident.get("teams", [])]
        if teams:
            labels["teams"] = ",".join(filter(None, teams))
    if "assignments" in incident:
        assignees = [a.get("assignee", {}).get("summary", "") for a in incident.get("assignments", [])]
        if assignees:
            labels["assignees"] = ",".join(filter(None, assignees))

    # Build details from the full payload
    details = {
        "html_url": incident.get("html_url", ""),
        "escalation_policy": (incident.get("escalation_policy") or {}).get("summary", ""),
        "alert_counts": incident.get("alert_counts", {}),
        "first_trigger_log_entry": (incident.get("first_trigger_log_entry") or {}).get("summary", ""),
    }

    return Alert(
        id=f"pd-{incident_id}",
        title=title,
        description=incident.get("description", ""),
        severity=severity,
        service=service,
        source=AlertSource.PAGERDUTY,
        triggered_at=incident.get("created_at", ""),
        labels=labels,
        details={k: v for k, v in details.items() if v},
    )
