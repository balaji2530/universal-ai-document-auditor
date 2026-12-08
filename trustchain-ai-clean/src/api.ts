import axios from "axios";

const api = axios.create({
  baseURL: import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8001",
  timeout: 30000,
});

export interface DashboardAnalytics {
  totalInvestigations: number;
  claimsEvaluated: number;
  supportedClaims: number;
  contradictions: number;
  highRiskInvestigations: number;
  pendingReviews: number;
  recentInvestigations: Array<{
    id: string;
    title: string;
    status: string;
    decision: string | null;
    createdAt: string;
    claimCount: number;
  }>;
  activity: Array<{ date: string; investigations: number }>;
  decisions: Array<{ decision: string; count: number }>;
}

export interface EvidenceGraph {
  nodes: Array<{ id: string; label: string; kind: string; investigationId: string; status: string | null }>;
  edges: Array<{ id: string; source: string; target: string; relation: string }>;
}

export interface LedgerEvent extends AuditEvent {
  investigationId: string | null;
  sequence: number | null;
  previousHash: string | null;
  recordHash: string | null;
  integrity: "VALID" | "BROKEN" | "LEGACY_UNCHAINED";
}

export interface AuditLedger {
  events: LedgerEvent[];
  total: number;
  verified: boolean;
  legacyCount: number;
}

export interface HealthStatus {
  status: string;
  database: string;
}

export interface Finding {
  kind: string;
  severity: "info" | "low" | "medium" | "high";
  detail: string;
}

export interface Investigation {
  id: string;
  title: string;
  status: string;
  decision: string | null;
  createdAt: string;
  claimCount: number;
  summary: string | null;
  findings: Finding[];
  auditMode: string | null;
  hasInvoiceReport?: boolean;
}

export interface ClaimSource {
  url: string;
  title: string;
  stance: "supports" | "contradicts" | "context";
  summary: string;
  domain: string;
}

export interface Claim {
  id: string;
  text: string;
  status: string;
  result: string | null;
  confidence: number;
  rationale: string | null;
  sources: ClaimSource[];
  issues: string[];
  checkedAt: string | null;
}

export interface AppConfig {
  aiConfigured: boolean;
  provider: "anthropic" | "nvidia" | "gemini" | "deepseek";
  webSearchAvailable: boolean;
  model: string | null;
  maxClaimsPerAudit: number;
}

export interface Simulation {
  score: number;
  decision: string;
  reason: string;
  counts: Record<string, number>;
  checkable: number;
  skipped: number;
  claims: Array<{ id: string; text: string; status: string; confidence: number; points: number; sources: number }>;
  baseline: { score: number; decision: string };
}

export interface OutcomeAnalytics {
  claimsByStatus: Array<{ status: string; count: number }>;
  checkedClaims: number;
  averageConfidence: number | null;
  scoreHistory: Array<{ date: string; score: number; verdict: string }>;
  topSources: Array<{ domain: string; supports: number; contradicts: number }>;
  auditsRun: number;
}

export interface Evidence {
  id: string;
  title: string;
  sourceType: string;
  content: string;
  url: string | null;
  reliability: string;
  createdAt: string;
  pageCount?: number;
  renderable?: boolean;
}

export interface EvidenceRef {
  evidenceId: string;
  document: string;
  page: number;
  label: string;
  text: string;
  boxes: number[][];
}

export interface AuditFinding {
  id: string;
  stage: "extraction" | "financial" | "gst" | "authenticity" | "cross_document" | "contradictions" | "external" | "adversarial";
  title: string;
  status: "PASS" | "FAIL" | "WARN" | "INFO" | "NOT_VERIFIED";
  detail: string;
  severity: string;
  method: string;
  confidence: string;
  invoice: string | null;
  calculation: string | null;
  evidence: EvidenceRef[];
  sources?: { url: string; title: string }[];
}

export interface ParsedField { value: string | number; raw: string; page: number }

export interface InvoiceItem {
  page: number;
  description: string;
  quantity?: number;
  unitPrice?: number | null;
  netAmount?: number | null;
  total?: number | null;
  hsn?: string;
  taxes: { type: string; rate: number | null; amount: number | null; raw?: string }[];
}

export interface InvoiceReport {
  generatedAt: string;
  documents: { evidenceId: string; name: string; pages: number; renderable: boolean }[];
  auditStatus: string;
  documentsIdentified: number;
  combinedValue: number;
  currency: string;
  decision: string;
  decisionReason: string;
  trustIndex: { score: number; formula: string; note: string };
  scores: { key: string; label: string; score: number; explanation: string }[];
  summary: { category: string; result: string; tone: "pass" | "fail" | "warn" | "partial" | "neutral"; detail: string }[];
  financialSummary: { label: string; invoice: string; amount: number; ref: EvidenceRef | null }[];
  keyFindings: { title: string; detail: string; tone: string; findingId: string | null; evidence: (EvidenceRef | null)[] }[];
  traceability: { finding: string; source: string; invoice: string | null; evidence: (EvidenceRef | null)[] }[];
  pipeline: { stage: string; agent: string; method: string; status: string; summary: string }[];
  invoices: {
    id: string; evidenceId: string; document: string; classification: string; completeness: number; missingFields: string[];
    gst: { supply: string | null; sellerState: string | null; pos: string | null };
    page: number; method: string; fields: Record<string, ParsedField>; items: InvoiceItem[];
  }[];
  crossDocument: {
    related: boolean;
    duplicates: string[][];
    groups: { key: string; invoices: string[]; combinedValue: number; sharedTransaction?: boolean; transactionId?: string | null }[];
    comparison: { attribute: string; relation: string; cells: { invoice: string; value: string | number | null; ref: EvidenceRef | null }[] }[] | null;
  };
  findings: AuditFinding[];
  adversarial: { challenge: string; outcome: string; detail: string; method: string; evidence: EvidenceRef[] }[];
  aiReview: { available: boolean; model?: string; narrative?: string; challenges?: { challenge: string; concern: string; severity: string }[]; note?: string; error?: string } | null;
  limitations: string[];
  externalChecks: { key: string; check: string; performed: boolean; credit: number; level: "registry" | "ai-web" | "none"; detail: string }[];
  externalVerification: {
    registry: { configured: boolean; provider: string | null };
    aiWeb: { available: boolean; model: string | null; searches: number; sources: number };
    notes: string[];
  } | null;
  llm: { used: boolean; notes: string[] };
}

export interface AuditEvent {
  id: string;
  action: string;
  details: string;
  createdAt: string;
}

export interface Passport {
  id: string;
  investigationId: string;
  score: number;
  verdict: string;
  createdAt: string;
  title?: string | null;
}

export async function getDashboardAnalytics(): Promise<DashboardAnalytics> {
  const response = await api.get<DashboardAnalytics>("/api/dashboard/analytics");
  return response.data;
}

export async function getHealthStatus(): Promise<HealthStatus> {
  const response = await api.get<HealthStatus>("/health");
  return response.data;
}

export async function createInvestigation(title: string, summary?: string): Promise<Investigation> {
  const response = await api.post<Investigation>("/api/investigations", { title, summary });
  return response.data;
}

export async function getInvestigations(): Promise<Investigation[]> {
  const response = await api.get<Investigation[]>("/api/investigations");
  return response.data;
}

export async function getClaims(investigationId: string): Promise<Claim[]> {
  const response = await api.get<Claim[]>(`/api/investigations/${investigationId}/claims`);
  return response.data;
}

export async function createClaim(investigationId: string, text: string): Promise<Claim> {
  const response = await api.post<Claim>(`/api/investigations/${investigationId}/claims`, { text });
  return response.data;
}

export async function getEvidence(investigationId: string): Promise<Evidence[]> {
  const response = await api.get<Evidence[]>(`/api/investigations/${investigationId}/evidence`);
  return response.data;
}

export async function createEvidence(
  investigationId: string,
  payload: { title: string; sourceType: string; content: string; url?: string; reliability: string },
): Promise<Evidence> {
  const response = await api.post<Evidence>(`/api/investigations/${investigationId}/evidence`, payload);
  return response.data;
}

export async function uploadDocument(investigationId: string, file: File): Promise<Evidence> {
  const data = new FormData();
  data.append("file", file);
  const response = await api.post<Evidence>(`/api/investigations/${investigationId}/documents`, data);
  return response.data;
}

export async function fetchWebsiteSource(investigationId: string, url: string): Promise<Evidence> {
  const response = await api.post<Evidence>(`/api/investigations/${investigationId}/web-source`, { url });
  return response.data;
}

export async function extractClaims(investigationId: string): Promise<{ extracted: number }> {
  const response = await api.post<{ extracted: number }>(`/api/investigations/${investigationId}/extract`);
  return response.data;
}

export async function evaluateInvestigation(investigationId: string): Promise<{
  status: string;
  mode: "ai" | "offline";
  decision?: string;
  message?: string;
}> {
  const response = await api.post(`/api/investigations/${investigationId}/evaluate`);
  return response.data;
}

export async function getAudit(investigationId: string): Promise<AuditEvent[]> {
  const response = await api.get<AuditEvent[]>(`/api/investigations/${investigationId}/audit`);
  return response.data;
}

export async function getPassports(investigationId: string): Promise<Passport[]> {
  const response = await api.get<Passport[]>(`/api/investigations/${investigationId}/passport`);
  return response.data;
}

export async function getEvidenceGraph(investigationId?: string): Promise<EvidenceGraph> {
  const response = await api.get<EvidenceGraph>("/api/evidence/graph", { params: investigationId ? { investigationId } : undefined });
  return response.data;
}

export async function getInvestigation(id: string): Promise<Investigation> {
  const response = await api.get<Investigation>(`/api/investigations/${id}`);
  return response.data;
}

export async function archiveInvestigation(id: string): Promise<void> {
  await api.post(`/api/investigations/${id}/archive`);
}

export async function deleteClaim(investigationId: string, claimId: string): Promise<void> {
  await api.delete(`/api/investigations/${investigationId}/claims/${claimId}`);
}

export async function deleteEvidence(investigationId: string, evidenceId: string): Promise<void> {
  await api.delete(`/api/investigations/${investigationId}/evidence/${evidenceId}`);
}

export async function getConfig(): Promise<AppConfig> {
  const response = await api.get<AppConfig>("/api/config");
  return response.data;
}

export async function getAllPassports(): Promise<Passport[]> {
  const response = await api.get<Passport[]>("/api/passports");
  return response.data;
}

export async function simulate(
  investigationId: string,
  payload: { excludeClaimIds: string[]; overrides: Record<string, { status?: string; confidence?: number }> },
): Promise<Simulation> {
  const response = await api.post<Simulation>(`/api/investigations/${investigationId}/simulate`, payload);
  return response.data;
}

export async function getOutcomeAnalytics(): Promise<OutcomeAnalytics> {
  const response = await api.get<OutcomeAnalytics>("/api/analytics/outcomes");
  return response.data;
}

export async function getInvoiceReport(investigationId: string): Promise<InvoiceReport | null> {
  try {
    const response = await api.get<InvoiceReport>(`/api/investigations/${investigationId}/invoice-report`);
    return response.data;
  } catch (cause) {
    if (axios.isAxiosError(cause) && cause.response?.status === 404) return null;
    throw cause;
  }
}

export function evidencePageUrl(investigationId: string, evidenceId: string, page: number): string {
  return `${api.defaults.baseURL}/api/investigations/${investigationId}/evidence/${evidenceId}/pages/${page}.png`;
}

export function passportPdfUrl(investigationId: string): string {
  return `${api.defaults.baseURL}/api/investigations/${investigationId}/passport.pdf`;
}

export function apiErrorMessage(cause: unknown, fallback: string): string {
  if (axios.isAxiosError(cause)) {
    const detail = cause.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (!cause.response) return "The API could not be reached. Start the backend and try again.";
  }
  return fallback;
}

export async function getAuditLedger(): Promise<AuditLedger> {
  const response = await api.get<AuditLedger>("/api/audit/ledger");
  return response.data;
}
