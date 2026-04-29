from __future__ import annotations

from pydantic import BaseModel, Field


class RootCauseHypothesis(BaseModel):
    hypothesis: str = Field(description="Clear statement of the hypothesized root cause")
    likelihood: str = Field(description="Estimated likelihood: high, medium, or low")
    supporting_evidence: list[str] = Field(description="List of specific evidence items supporting this hypothesis")
    confidence_score: float = Field(description="Confidence score between 0.0 and 1.0")


class TimelineEntry(BaseModel):
    timestamp: str = Field(description="Approximate time of this finding (ISO 8601 or relative)")
    finding: str = Field(description="What was observed or discovered at this time")


class IncidentReport(BaseModel):
    title: str = Field(description="Concise incident title")
    severity: str = Field(description="Incident severity: critical, high, medium, or low")
    impact_summary: str = Field(description="One paragraph summarizing the business/user impact")
    affected_services: list[str] = Field(description="List of services or components affected")
    investigation_timeline: list[TimelineEntry] = Field(description="Chronological list of key findings during investigation")
    root_cause_hypotheses: list[RootCauseHypothesis] = Field(description="Ranked list of root cause hypotheses, most likely first")
    immediate_actions: list[str] = Field(description="Specific actions to take right now to mitigate or resolve")
    long_term_recommendations: list[str] = Field(description="Preventive measures and improvements for the future")
    tools_used: list[str] = Field(default_factory=list, description="Diagnostic tools and data sources consulted")
    investigation_duration_seconds: float = Field(default=0.0, description="How long the investigation took")
