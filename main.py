"""FastAPI webhook server for the AI-Powered Incident Response Agent."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import uvicorn
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from agent.incident_agent import IncidentAgent
from config import config
from models.alert import Alert, AlertSeverity, AlertSource
from parsers.opsgenie import parse_opsgenie_alert
from parsers.pagerduty import parse_pagerduty_alert

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(name)-30s  %(levelname)-8s  %(message)s",
)
logger = logging.getLogger(__name__)

agent = IncidentAgent()


@asynccontextmanager
async def lifespan(app: FastAPI):
    from config import config as _cfg
    logger.info("AI Incident Response Agent starting — backend=%s  model=%s",
                _cfg.LLM_BACKEND,
                _cfg.OLLAMA_MODEL if _cfg.LLM_BACKEND != "anthropic" else "claude-opus-4-7")
    yield
    logger.info("AI Incident Response Agent shutting down")


app = FastAPI(
    title="AI-Powered Incident Response Agent",
    description=(
        "Autonomous incident investigation agent that receives PagerDuty/OpsGenie alerts, "
        "queries Prometheus/Datadog, runs diagnostics, and produces a root-cause report."
    ),
    version="1.0.0",
    lifespan=lifespan,
)


# ─── Health ───────────────────────────────────────────────────────────────────

@app.get("/health", tags=["Meta"])
async def health():
    return {"status": "healthy", "timestamp": datetime.now(timezone.utc).isoformat()}


# ─── PagerDuty Webhook ────────────────────────────────────────────────────────

@app.post("/webhook/pagerduty", tags=["Webhooks"])
async def pagerduty_webhook(request: Request, background_tasks: BackgroundTasks):
    """Receive PagerDuty v2 webhook events."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    try:
        alert = parse_pagerduty_alert(payload)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Cannot parse PagerDuty payload: {e}")

    if alert.severity not in (AlertSeverity.CRITICAL, AlertSeverity.HIGH):
        return {"status": "skipped", "reason": f"Severity {alert.severity.value} below threshold"}

    logger.info("PagerDuty alert accepted: %s — %s [%s]", alert.id, alert.title, alert.severity.value)
    background_tasks.add_task(_run_investigation, alert)
    return {"status": "accepted", "alert_id": alert.id, "severity": alert.severity.value}


# ─── OpsGenie Webhook ─────────────────────────────────────────────────────────

@app.post("/webhook/opsgenie", tags=["Webhooks"])
async def opsgenie_webhook(request: Request, background_tasks: BackgroundTasks):
    """Receive OpsGenie webhook events."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    try:
        alert = parse_opsgenie_alert(payload)
    except Exception as e:
        raise HTTPException(status_code=422, detail=f"Cannot parse OpsGenie payload: {e}")

    if alert.severity not in (AlertSeverity.CRITICAL, AlertSeverity.HIGH):
        return {"status": "skipped", "reason": f"Severity {alert.severity.value} below threshold"}

    logger.info("OpsGenie alert accepted: %s — %s [%s]", alert.id, alert.title, alert.severity.value)
    background_tasks.add_task(_run_investigation, alert)
    return {"status": "accepted", "alert_id": alert.id, "severity": alert.severity.value}


# ─── Manual Investigation ─────────────────────────────────────────────────────

@app.post("/investigate", tags=["Investigation"])
async def manual_investigation(request: Request):
    """
    Trigger a synchronous investigation with a custom alert payload and wait for the report.

    Example payload:
    ```json
    {
      "title": "High 5xx error rate on checkout service",
      "description": "Error rate jumped from 0.1% to 12% at 14:32 UTC",
      "severity": "high",
      "service": "checkout",
      "labels": {"env": "production", "region": "us-east-1"}
    }
    ```
    """
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON payload")

    alert = Alert(
        id=payload.get("id", f"manual-{int(datetime.now(timezone.utc).timestamp())}"),
        title=payload.get("title", "Manual Investigation"),
        description=payload.get("description", ""),
        severity=AlertSeverity(payload.get("severity", "high")),
        service=payload.get("service", "unknown"),
        source=AlertSource.MANUAL,
        triggered_at=payload.get("triggered_at", datetime.now(timezone.utc).isoformat()),
        labels=payload.get("labels", {}),
        details=payload.get("details", {}),
    )

    logger.info("Manual investigation triggered: %s — %s", alert.id, alert.title)
    report = await agent.investigate(alert)
    return report.model_dump()


# ─── Background task ──────────────────────────────────────────────────────────

async def _run_investigation(alert: Alert) -> None:
    """Background task: investigate an alert and log the report."""
    try:
        report = await agent.investigate(alert)
        logger.info(
            "Investigation complete for %s: title=%r  severity=%s  hypotheses=%d",
            alert.id, report.title, report.severity, len(report.root_cause_hypotheses),
        )
        # Log the full report as JSON
        logger.info("Report for %s:\n%s", alert.id, report.model_dump_json(indent=2))

        # TODO: post report back to PagerDuty/OpsGenie, Slack, or your incident management system
        # e.g. await post_to_slack(report) or await update_pagerduty_incident(alert.id, report)
    except Exception as e:
        logger.error("Investigation failed for %s: %s", alert.id, e, exc_info=True)


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run("main:app", host=config.HOST, port=config.PORT, reload=False)
