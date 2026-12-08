from datetime import datetime

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    database: str


class RecentInvestigation(BaseModel):
    id: str
    title: str
    status: str
    decision: str | None
    createdAt: datetime
    claimCount: int


class DashboardAnalytics(BaseModel):
    totalInvestigations: int
    claimsEvaluated: int
    supportedClaims: int
    contradictions: int
    highRiskInvestigations: int
    pendingReviews: int
    recentInvestigations: list[RecentInvestigation]
    activity: list[dict]
    decisions: list[dict]


class InvestigationCreate(BaseModel):
    title: str = Field(max_length=240)
    summary: str | None = Field(default=None, max_length=2000)


class Finding(BaseModel):
    kind: str
    severity: str
    detail: str


class InvestigationResponse(BaseModel):
    id: str
    title: str
    status: str
    decision: str | None
    createdAt: datetime
    claimCount: int
    summary: str | None = None
    findings: list[Finding] = []
    auditMode: str | None = None
    hasInvoiceReport: bool = False


class ClaimCreate(BaseModel):
    text: str = Field(max_length=1000)


class ClaimSource(BaseModel):
    url: str
    title: str
    stance: str
    summary: str = ""
    domain: str = ""


class ClaimResponse(BaseModel):
    id: str
    text: str
    status: str
    result: str | None
    confidence: int
    rationale: str | None = None
    sources: list[ClaimSource] = []
    issues: list[str] = []
    checkedAt: datetime | None = None


class EvidenceCreate(BaseModel):
    title: str = Field(max_length=240)
    sourceType: str = Field(default="DOCUMENT", max_length=50)
    content: str = Field(max_length=60000)
    url: str | None = Field(default=None, max_length=1000)
    reliability: str = Field(default="UNASSESSED", max_length=30)


class WebsiteSourceCreate(BaseModel):
    url: str


class EvidenceResponse(BaseModel):
    id: str
    title: str
    sourceType: str
    content: str
    url: str | None
    reliability: str
    createdAt: datetime
    pageCount: int = 0
    renderable: bool = False


class AuditResponse(BaseModel):
    id: str
    action: str
    details: str
    createdAt: datetime


class PassportResponse(BaseModel):
    id: str
    investigationId: str
    score: int
    verdict: str
    createdAt: datetime
    title: str | None = None


class SimulationRequest(BaseModel):
    excludeClaimIds: list[str] = []
    overrides: dict[str, dict] = {}  # claimId -> {status, confidence}


class ConfigResponse(BaseModel):
    aiConfigured: bool
    provider: str
    webSearchAvailable: bool
    model: str | None
    maxClaimsPerAudit: int


class GraphNode(BaseModel):
    id: str
    label: str
    kind: str
    investigationId: str
    status: str | None = None


class GraphEdge(BaseModel):
    id: str
    source: str
    target: str
    relation: str


class AuditLedgerResponse(BaseModel):
    events: list[dict]
    total: int
    verified: bool
    legacyCount: int
