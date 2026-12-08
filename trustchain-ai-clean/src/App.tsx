import { lazy, Suspense, useCallback, useEffect, useState } from "react";
import axios from "axios";
import type { FormEvent } from "react";
import {
  Activity,
  ArrowDownRight,
  ArrowRight,
  ArrowUpRight,
  BarChart3,
  Bell,
  BookOpenCheck,
  Archive,
  Check,
  ChevronRight,
  Download,
  ExternalLink,
  CircleHelp,
  FileCheck2,
  FileText,
  Fingerprint,
  FlaskConical,
  History,
  LayoutDashboard,
  Menu,
  Network,
  Plus,
  Link2,
  Search,
  ShieldAlert,
  Settings,
  ShieldCheck,
  ShieldEllipsis,
  SlidersHorizontal,
  Sparkles,
} from "lucide-react";
import { Link, NavLink, Route, Routes, useLocation, useNavigate, useParams } from "react-router-dom";
import {
  apiErrorMessage,
  archiveInvestigation,
  deleteClaim,
  getConfig,
  getInvestigation,
  passportPdfUrl,
  createClaim,
  createEvidence,
  createInvestigation,
  fetchWebsiteSource,
  evaluateInvestigation,
  extractClaims,
  getAudit,
  getAuditLedger,
  getClaims,
  getDashboardAnalytics,
  getEvidence,
  getEvidenceGraph,
  getHealthStatus,
  getInvestigations,
  getInvoiceReport,
  getPassports,
  uploadDocument,
} from "./api";
import { InvoiceAuditReport } from "./InvoiceAudit";
import type {
  AppConfig,
  AuditEvent,
  Claim,
  DashboardAnalytics,
  Evidence,
  EvidenceGraph,
  HealthStatus,
  Investigation,
  InvoiceReport,
  AuditLedger as AuditLedgerData,
  Passport,
} from "./api";

const navigation = [
  { label: "Overview", path: "/", icon: LayoutDashboard },
  { label: "New Investigation", path: "/investigations/new", icon: Plus },
  { label: "Investigation History", path: "/investigations", icon: History },
  { label: "Evidence Explorer", path: "/evidence", icon: Network },
  { label: "Trust Simulator", path: "/simulator", icon: FlaskConical },
  { label: "Decision DNA", path: "/decisions", icon: Fingerprint },
  { label: "Audit Ledger", path: "/audit", icon: ShieldCheck },
  { label: "Trust Passports", path: "/passports", icon: FileCheck2 },
  { label: "Outcome Analytics", path: "/analytics", icon: BarChart3 },
];

const ActivityChart = lazy(() => import("./DashboardCharts").then((module) => ({ default: module.ActivityChart })));
const DecisionChart = lazy(() => import("./DashboardCharts").then((module) => ({ default: module.DecisionChart })));
const EvidenceExplorerPage = lazy(() => import("./EvidenceExplorer"));
const TrustPassports = lazy(() => import("./Insights").then((module) => ({ default: module.TrustPassports })));
const DecisionDNA = lazy(() => import("./Insights").then((module) => ({ default: module.DecisionDNA })));
const TrustSimulator = lazy(() => import("./Insights").then((module) => ({ default: module.TrustSimulator })));
const OutcomeAnalytics = lazy(() => import("./Insights").then((module) => ({ default: module.OutcomeAnalyticsPage })));
const routeFallback = <div className="route-loading">Loading…</div>;

function requiredApiKey(provider: AppConfig["provider"] | undefined): string {
  if (provider === "nvidia") return "NVIDIA_API_KEY";
  if (provider === "gemini") return "GEMINI_API_KEY";
  if (provider === "deepseek") return "DEEPSEEK_API_KEY";
  return "ANTHROPIC_API_KEY";
}

const sections: Record<string, string> = {
  "/investigations/new": "New Investigation",
  "/investigations": "Investigation History",
  "/evidence": "Evidence Explorer",
  "/simulator": "Trust Simulator",
  "/decisions": "Decision DNA",
  "/audit": "Audit Ledger",
  "/passports": "Trust Passports",
  "/analytics": "Outcome Analytics",
  "/settings": "Settings",
};

function App() {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const location = useLocation();
  const pageTitle = sections[location.pathname] ?? (location.pathname.startsWith("/investigations/") ? "Investigation Results" : "Overview");
  useEffect(() => { getConfig().then(setConfig).catch(() => setConfig(null)); }, []);

  useEffect(() => {
    setSidebarOpen(false);
  }, [location.pathname]);

  return (
    <div className="app-shell">
      {sidebarOpen && (
        <button
          aria-label="Close navigation"
          className="sidebar-backdrop"
          onClick={() => setSidebarOpen(false)}
        />
      )}
      <aside className={`sidebar${sidebarOpen ? " sidebar-open" : ""}`}>
        <div className="sidebar-top">
          <Link className="brand" to="/" aria-label="TrustChain AI overview">
            <span className="brand-mark">
              <ShieldEllipsis size={19} strokeWidth={2.1} />
            </span>
            <span className="brand-copy">
              <strong>TrustChain AI</strong>
              <span>Evidence Intelligence</span>
            </span>
          </Link>

          <div className="nav-section-label">WORKSPACE</div>
          <nav className="side-nav" aria-label="Main navigation">
            {navigation.map(({ label, path, icon: Icon }) => (
              <NavLink
                key={path}
                end={path === "/"}
                to={path}
                className={({ isActive }) =>
                  `nav-link${isActive ? " nav-link-active" : ""}`
                }
              >
                <Icon size={17} strokeWidth={1.8} />
                <span>{label}</span>
                {label === "New Investigation" && (
                  <span className="nav-add-icon">
                    <ArrowRight size={13} />
                  </span>
                )}
              </NavLink>
            ))}
          </nav>

          <div className="nav-section-label nav-section-secondary">PREFERENCES</div>
          <NavLink
            to="/settings"
            className={({ isActive }) =>
              `nav-link${isActive ? " nav-link-active" : ""}`
            }
          >
            <Settings size={17} strokeWidth={1.8} />
            <span>Settings</span>
          </NavLink>
        </div>

        <div className="sidebar-bottom">
          <div className="system-card">
            <div className="system-card-heading">
              <span className={`status-dot${config?.aiConfigured ? "" : " status-dot-neutral"}`} />
              <span>{config === null ? "API unreachable" : config.aiConfigured ? "AI auditor online" : "AI auditor not configured"}</span>
              <CircleHelp size={14} />
            </div>
            <p>
              {config?.aiConfigured
                ? config.webSearchAvailable
                  ? "Claims are checked against live web sources and challenged by an adversarial auditor."
                  : "The model assesses supplied material only; it does not search the web, so claims without separate evidence remain unverified."
                : `Set ${requiredApiKey(config?.provider)} on the backend and restart it.`}
            </p>
            <span className="system-card-foot">{config?.aiConfigured ? `Model: ${config.model}` : "Without it, claims stay unverified."}</span>
          </div>
          <button className="profile-button" type="button">
            <span className="avatar">TC</span>
            <span className="profile-copy">
              <strong>TrustChain workspace</strong>
              <span>Local environment</span>
            </span>
            <SlidersHorizontal size={15} />
          </button>
        </div>
      </aside>

      <div className="main-column">
        <header className="topbar">
          <div className="topbar-left">
            <button
              aria-label="Open navigation"
              className="icon-button mobile-menu"
              onClick={() => setSidebarOpen(true)}
              type="button"
            >
              <Menu size={19} />
            </button>
            <div className="breadcrumbs">
              <span>TrustChain AI</span>
              <ChevronRight size={14} />
              <strong>{pageTitle}</strong>
            </div>
          </div>
          <div className="topbar-actions">
            <label className="search-box" title="Workspace search is not available yet">
              <Search size={16} />
              <input aria-label="Workspace search (not available yet)" placeholder="Search (coming soon)" disabled />
            </label>
            <span className="topbar-divider" />
            <button className="icon-button" aria-label="Notifications (not available yet)" disabled type="button">
              <Bell size={17} />
            </button>
            <span className="avatar avatar-small">TC</span>
          </div>
        </header>

        <main className="page-content">
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/investigations/new" element={<NewInvestigation />} />
            <Route path="/investigations" element={<InvestigationHistory />} />
            <Route path="/investigations/:id" element={<InvestigationWorkbench />} />
            <Route path="/evidence" element={<Suspense fallback={<div className="route-loading">Loading Evidence Explorer…</div>}><EvidenceExplorerPage /></Suspense>} />
            <Route path="/audit" element={<AuditLedger />} />
            <Route path="/passports" element={<Suspense fallback={routeFallback}><TrustPassports /></Suspense>} />
            <Route path="/decisions" element={<Suspense fallback={routeFallback}><DecisionDNA /></Suspense>} />
            <Route path="/simulator" element={<Suspense fallback={routeFallback}><TrustSimulator /></Suspense>} />
            <Route path="/analytics" element={<Suspense fallback={routeFallback}><OutcomeAnalytics /></Suspense>} />
            <Route path="/settings" element={<SettingsPage config={config} />} />
            <Route path="*" element={<ComingSoon title={pageTitle} />} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

function greeting(): string {
  const hour = new Date().getHours();
  return hour < 5 ? "Good evening" : hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";
}

function Overview() {
  const [analytics, setAnalytics] = useState<DashboardAnalytics | null>(null);
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [aiConfig, setAiConfig] = useState<AppConfig | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    Promise.all([getDashboardAnalytics(), getHealthStatus(), getConfig()])
      .then(([dashboardData, healthData, configData]) => {
        if (!active) return;
        setAnalytics(dashboardData);
        setHealth(healthData);
        setAiConfig(configData);
        setError(null);
      })
      .catch(() => {
        if (active) {
          setError(
            "The API could not be reached. Start the backend to load live workspace data.",
          );
        }
      });
    return () => {
      active = false;
    };
  }, []);

  const metrics = [
    {
      label: "Total investigations",
      value: analytics?.totalInvestigations,
      icon: BookOpenCheck,
      tone: "blue",
      detail: "Across this workspace",
    },
    {
      label: "Claims checked",
      value: analytics?.claimsEvaluated,
      icon: Activity,
      tone: "violet",
      detail: "Checked against retrieved sources",
    },
    {
      label: "Verified claims",
      value: analytics?.supportedClaims,
      icon: Check,
      tone: "green",
      detail: "Backed by retrieved sources",
    },
    {
      label: "Contradicted claims",
      value: analytics?.contradictions,
      icon: ShieldCheck,
      tone: "amber",
      detail: "Refuted by retrieved sources",
    },
  ];

  return (
    <>
      <section className="welcome-row">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" /> YOUR EVIDENCE WORKSPACE</div>
          <h1>{greeting()}. <span>Welcome to TrustChain AI</span></h1>
          <p className="welcome-subtitle">
            Make confident decisions with transparent, traceable evidence.
          </p>
        </div>
        <Link className="button button-primary" to="/investigations/new">
          <Plus size={17} />
          New investigation
          <ArrowRight size={15} />
        </Link>
      </section>

      {error && (
        <div className="api-alert" role="alert">
          <span className="api-alert-dot" />
          <span>{error}</span>
          <span className="api-alert-label">API OFFLINE</span>
        </div>
      )}

      <section className="metrics-grid" aria-label="Workspace metrics">
        {metrics.map(({ label, value, icon: Icon, tone, detail }, index) => (
          <article className="metric-card" key={label}>
            <div className="metric-top">
              <div className={`metric-icon ${tone}`}><Icon size={17} strokeWidth={1.8} /></div>
              <span className="metric-index">0{index + 1}</span>
            </div>
            <div className="metric-value">{value === undefined ? "—" : value.toLocaleString()}</div>
            <div className="metric-label">{label}</div>
            <div className="metric-detail">{detail}</div>
          </article>
        ))}
      </section>

      <section className="metrics-grid metrics-grid-secondary" aria-label="Review workload">
        <article className="metric-card metric-card-compact"><div className="metric-icon red"><ShieldEllipsis size={17} /></div><div className="metric-value">{analytics?.highRiskInvestigations ?? "—"}</div><div className="metric-label">High-risk investigations</div></article>
        <article className="metric-card metric-card-compact"><div className="metric-icon amber"><Activity size={17} /></div><div className="metric-value">{analytics?.pendingReviews ?? "—"}</div><div className="metric-label">Pending reviews</div></article>
      </section>

      <section className="overview-grid">
        <article className="panel activity-panel">
          <div className="panel-header">
            <div>
              <div className="panel-kicker">WORKSPACE OVERVIEW</div>
              <h2>Investigation activity</h2>
              <p>Activity and decisions will appear here as you investigate.</p>
            </div>
            <div className="period-pill"><span /> All time</div>
          </div>
          {analytics?.activity.some((point) => point.investigations > 0) ? (
            <Suspense fallback={<div className="chart-loading">Loading activity chart…</div>}><ActivityChart data={analytics.activity} /></Suspense>
          ) : <div className="chart-empty"><div className="chart-grid-lines"><span /><span /><span /><span /></div><div className="chart-empty-content"><div className="chart-empty-icon"><Activity size={20} /></div><strong>{analytics ? "No activity in this period" : "Loading workspace data"}</strong><span>Investigation counts will appear as you create records.</span></div></div>}
        </article>

        <article className="panel distribution-panel">
          <div className="panel-header">
            <div>
              <div className="panel-kicker">DECISION BREAKDOWN</div>
              <h2>Decision distribution</h2>
              <p>Only recorded investigation outcomes are shown.</p>
            </div>
          </div>
          {analytics?.decisions.length ? <Suspense fallback={<div className="chart-loading">Loading decision chart…</div>}><DecisionChart data={analytics.decisions} /></Suspense> : <div className="distribution-empty"><div className="empty-ring"><span>—</span></div><div><strong>No decisions recorded</strong><span>Only decisions saved by an investigation appear here.</span></div></div>}
          <div className="distribution-legend">
            <span><i className="legend-dot green-dot" /> Supported</span>
            <span><i className="legend-dot amber-dot" /> Needs review</span>
            <span><i className="legend-dot red-dot" /> Contradicted</span>
          </div>
        </article>
      </section>

      <section className="bottom-grid">
        <article className="panel recent-panel">
          <div className="panel-header recent-header">
            <div>
              <div className="panel-kicker">YOUR WORKSPACE</div>
              <h2>Recent investigations</h2>
              <p>Review the latest evidence-led decisions.</p>
            </div>
            <Link to="/investigations" className="text-link">View history <ArrowRight size={14} /></Link>
          </div>
          {analytics?.recentInvestigations.length ? (
            <div className="recent-list">
              {analytics.recentInvestigations.map((item) => (
                <Link className="recent-item" key={item.id} to={`/investigations/${item.id}`}>
                  <div className="recent-file-icon"><FileCheck2 size={17} /></div>
                  <div className="recent-item-main">
                    <strong>{item.title}</strong>
                    <span>{item.claimCount} claims · {new Date(item.createdAt).toLocaleDateString()}</span>
                  </div>
                  <span className="recent-status">{item.decision ?? item.status}</span>
                  <ArrowRight size={15} className="recent-arrow" />
                </Link>
              ))}
            </div>
          ) : (
            <div className="recent-empty">
              <div className="recent-empty-icon"><History size={19} /></div>
              <div>
                <strong>{analytics ? "Your investigation history starts here" : "Loading workspace data"}</strong>
                <span>{analytics ? "Create your first investigation to see its claims, evidence and decision in one place." : "Connecting to the TrustChain API…"}</span>
              </div>
              {analytics && (
                <Link to="/investigations/new" className="button button-secondary">
                  Start an investigation <ArrowRight size={14} />
                </Link>
              )}
            </div>
          )}
        </article>

        <article className="panel services-panel">
          <div className="services-heading">
            <div>
              <div className="panel-kicker">SYSTEM HEALTH</div>
              <h2>Platform status</h2>
            </div>
            <span className={`health-badge${health ? " health-online" : ""}`}>
              <i />{health ? "CONNECTED" : "CHECKING"}
            </span>
          </div>
          <div className="service-list">
            <ServiceRow label="TrustChain API" value={health ? "Online" : "Checking"} online={Boolean(health)} />
            <ServiceRow label="Database" value={health?.database === "connected" ? "Connected" : "Checking"} online={health?.database === "connected"} />
            <ServiceRow label="AI auditor" value={aiConfig ? (aiConfig.aiConfigured ? "Online" : "Not configured") : "Checking"} online={Boolean(aiConfig?.aiConfigured)} />
          </div>
          <div className="services-note">
            <span className="services-note-icon"><ShieldCheck size={15} /></span>
            <span>Evidence-led decisions. Clear uncertainty. Traceable outcomes.</span>
          </div>
        </article>
      </section>

      <footer className="page-footer">
        <span>TrustChain AI <b>·</b> Evidence intelligence workspace</span>
        <span><ShieldCheck size={13} /> Decisions are evidence-based, not guarantees of truth.</span>
      </footer>
    </>
  );
}

function ServiceRow({
  label,
  value,
  online,
}: {
  label: string;
  value: string;
  online: boolean;
}) {
  return (
    <div className="service-row">
      <div className="service-name">
        <span className={`service-indicator${online ? " service-indicator-on" : ""}`} />
        <span>{label}</span>
      </div>
      <span className={`service-value${online ? " service-value-on" : ""}`}>{value}</span>
    </div>
  );
}

function NewInvestigation() {
  const navigate = useNavigate();
  const [title, setTitle] = useState("");
  const [summary, setSummary] = useState("");
  const [sourceText, setSourceText] = useState("");
  const [files, setFiles] = useState<File[]>([]);
  const [sourceUrl, setSourceUrl] = useState("");
  const [dragOver, setDragOver] = useState(false);
  const [runAudit, setRunAudit] = useState(true);
  const [createdId, setCreatedId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!title.trim() || submitting) return;

    setSubmitting(true);
    setError(null);
    setCreatedId(null);
    try {
      let normalizedUrl: string | undefined;
      if (sourceUrl.trim()) {
        const parsed = new URL(sourceUrl.trim());
        if (!["http:", "https:"].includes(parsed.protocol)) throw new Error("Use a valid HTTP or HTTPS URL.");
        normalizedUrl = parsed.href;
      }
      const investigation = await createInvestigation(title.trim(), summary.trim() || undefined);
      setCreatedId(investigation.id);
      for (const file of files) await uploadDocument(investigation.id, file);
      if (sourceText.trim()) {
        await createEvidence(investigation.id, { title: "User-submitted text", sourceType: "USER_INPUT", content: sourceText.trim(), reliability: "UNASSESSED" });
      }
      if (normalizedUrl) {
        await fetchWebsiteSource(investigation.id, normalizedUrl);
      }
      if (runAudit) {
        try { await evaluateInvestigation(investigation.id); } catch { /* the workbench shows the state and a retry button */ }
      }
      navigate(`/investigations/${investigation.id}`);
    } catch (cause) {
      setError(cause instanceof TypeError || (cause instanceof Error && !axios.isAxiosError(cause)) ? cause.message : apiErrorMessage(cause, "The investigation could not be created. Check the API and try again."));
      setSubmitting(false);
    }
  }

  return (
    <section className="workspace-page">
      <div className="workspace-heading">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" /> NEW INVESTIGATION</div>
          <h1>Start a new investigation</h1>
          <p>Upload information and let TrustChain AI investigate the evidence behind it.</p>
        </div>
      </div>

      <form className="investigation-form investigation-layout" onSubmit={handleSubmit}>
        <div className="investigation-materials">
          <div className="investigation-upload-panel">
            <label className="field-label" htmlFor="investigation-files">Documents <span className="optional-label">optional</span></label>
            <label className={`upload-dropzone${dragOver ? " upload-dropzone-active" : ""}`} htmlFor="investigation-files" onDragOver={(event) => { event.preventDefault(); setDragOver(true); }} onDragLeave={() => setDragOver(false)} onDrop={(event) => { event.preventDefault(); setDragOver(false); setFiles(Array.from(event.dataTransfer.files)); }}><span className="upload-icon"><FileText size={21} /></span><strong>Drop files here or browse</strong><span>PDF, DOCX, TXT, PNG, JPG · up to 12 MB each</span><input id="investigation-files" type="file" accept=".pdf,.docx,.txt,.png,.jpg,.jpeg" multiple disabled={submitting} onChange={(event) => setFiles(Array.from(event.target.files ?? []))} /></label>
            {files.length > 0 && <div className="selected-files">{files.map((file) => <div key={`${file.name}-${file.size}`}><FileText size={15} /><span>{file.name}</span><small>{(file.size / 1024).toFixed(0)} KB</small></div>)}</div>}
          </div>
          <div className="investigation-source-panel">
            <label className="field-label" htmlFor="investigation-text">Text or claim <span className="optional-label">optional</span></label>
            <textarea id="investigation-text" className="text-area" value={sourceText} onChange={(event) => setSourceText(event.target.value)} placeholder="Paste text or a factual claim to investigate." maxLength={10000} disabled={submitting} />
            <label className="field-label" htmlFor="investigation-url">Website URL <span className="optional-label">optional</span></label>
            <div className="url-input-wrap"><Link2 size={16} /><input id="investigation-url" className="text-field" value={sourceUrl} onChange={(event) => setSourceUrl(event.target.value)} placeholder="https://example.com/source" disabled={submitting} /></div>
            <p className="field-hint">The server fetches up to 1 MB of public HTML or text. Redirects and private network addresses are blocked; collected content stays unverified until the audit checks it.</p>
          </div>
        </div>

        <aside className="investigation-parameters">
          <div className="parameters-heading"><strong>Investigation parameters</strong><span>Define scope and verification methodology</span></div>
          <label className="field-label" htmlFor="investigation-title">Investigation name</label>
          <input id="investigation-title" className="text-field" value={title} onChange={(event) => setTitle(event.target.value)} placeholder="e.g. Verify supplier certification" maxLength={240} disabled={submitting} autoFocus />
          <label className="field-label objective-label" htmlFor="investigation-summary">Investigation objective</label>
          <textarea id="investigation-summary" className="text-area" value={summary} onChange={(event) => setSummary(event.target.value)} placeholder="What claims or details should be reviewed? Add any constraints or known context." maxLength={2000} disabled={submitting} />
          <label className="check-row audit-option"><input type="checkbox" checked={runAudit} onChange={(event) => setRunAudit(event.target.checked)} disabled={submitting} /><span><strong>Adversarial AI audit</strong><small>An independent auditor challenges evidence and flags gaps before a verdict is recorded.</small></span></label>
          {error && <div className="form-error" role="alert">{error}{createdId && <> <Link to={`/investigations/${createdId}`}>Open the saved investigation</Link></>}</div>}
          <div className="form-actions">
            <Link className="button button-secondary" to="/investigations">Cancel</Link>
            <button className="button button-primary" type="submit" disabled={submitting || !title.trim()}>
              {submitting ? "Working…" : runAudit ? "Create and audit" : "Create investigation"}
              {!submitting && <ArrowRight size={15} />}
            </button>
          </div>
        </aside>
      </form>
    </section>
  );
}

function InvestigationHistory() {
  const [investigations, setInvestigations] = useState<Investigation[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getInvestigations()
      .then((rows) => {
        if (!active) return;
        setInvestigations(rows);
        setError(null);
      })
      .catch(() => {
        if (active) setError("The API could not be reached. Start the backend and try again.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <section className="workspace-page">
      <div className="workspace-heading">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" /> RECORDS</div>
          <h1>Investigation history</h1>
          <p>Review the investigations recorded in this workspace.</p>
        </div>
        <Link className="button button-primary" to="/investigations/new">
          <Plus size={17} /> New investigation <ArrowRight size={15} />
        </Link>
      </div>

      {error && <div className="api-alert" role="alert"><span className="api-alert-dot" /><span>{error}</span><span className="api-alert-label">API OFFLINE</span></div>}

      <div className="history-panel">
        {loading ? (
          <div className="history-empty">Loading investigations…</div>
        ) : investigations.length === 0 ? (
          <div className="history-empty">
            <div className="recent-empty-icon"><History size={19} /></div>
            <strong>No investigations recorded</strong>
            <span>Create the first investigation to begin building an evidence trail.</span>
            <Link className="button button-secondary" to="/investigations/new">Start an investigation <ArrowRight size={14} /></Link>
          </div>
        ) : (
          <div className="history-list">
            {investigations.map((item) => (
              <Link className="history-row" key={item.id} to={`/investigations/${item.id}`}>
                <div className="recent-file-icon"><FileCheck2 size={17} /></div>
                <div className="history-main">
                  <strong>{item.title}</strong>
                  <span>{item.claimCount} claims · Created {new Date(item.createdAt).toLocaleString()}</span>
                </div>
                <span className="history-status">{item.decision ?? item.status.replace("_", " ")}</span>
                <ChevronRight size={14} />
              </Link>
            ))}
          </div>
        )}
      </div>
    </section>
  );
}

const SEVERITY_ORDER = { high: 0, medium: 1, low: 2, info: 3 } as const;

function ClaimCard({ claim, onDelete, busy }: { claim: Claim; onDelete: (id: string) => void; busy: boolean }) {
  const [open, setOpen] = useState(false);
  const checked = Boolean(claim.checkedAt);
  const verdict = claim.result === "NOT_CHECKABLE" ? "Not checkable" : claim.status === "VERIFIED" ? "Supported" : claim.status === "CONTRADICTED" ? "Contradicted" : claim.status === "MIXED" ? "Contested" : checked || claim.result ? "Unverifiable" : "Not yet checked";
  return (
    <article className="claim-card">
      <div className="claim-card-top">
        <span className={`claim-pill claim-${claim.status.toLowerCase()}`}>{verdict}</span>
        {checked && claim.result !== "NOT_CHECKABLE" && <span className="claim-confidence" title="Derived from source count, quality and auditor agreement">{claim.confidence}% confidence</span>}
        <button className="text-button" type="button" onClick={() => onDelete(claim.id)} disabled={busy} aria-label="Remove claim">Remove</button>
      </div>
      <strong className="claim-text">{claim.text}</strong>
      {claim.rationale && <p className="claim-rationale">{claim.rationale}</p>}
      {(claim.sources.length > 0 || claim.issues.length > 0) && (
        <button className="text-button" type="button" onClick={() => setOpen(!open)}>{open ? "Hide" : "Show"} {claim.sources.length} source{claim.sources.length === 1 ? "" : "s"}{claim.issues.length ? ` · ${claim.issues.length} auditor note${claim.issues.length === 1 ? "" : "s"}` : ""}</button>
      )}
      {open && <div className="claim-sources">
        {claim.sources.map((source) => <div className="claim-source" key={`${source.url}-${source.stance}`}>
          <span className={`stance stance-${source.stance}`}>{source.stance}</span>
          <div>{source.url.startsWith("provided:") ? <strong>{source.title} (your material)</strong> : <a href={source.url} target="_blank" rel="noopener noreferrer"><strong>{source.title}</strong> <ExternalLink size={11} /></a>}<small>{source.domain}</small>{source.summary && <p>{source.summary}</p>}</div>
        </div>)}
        {claim.issues.map((issue) => <div className="auditor-note" key={issue}><ShieldAlert size={13} /> {issue}</div>)}
      </div>}
    </article>
  );
}

function InvestigationWorkbench() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [claims, setClaims] = useState<Claim[]>([]);
  const [evidence, setEvidence] = useState<Evidence[]>([]);
  const [audit, setAudit] = useState<AuditEvent[]>([]);
  const [passports, setPassports] = useState<Passport[]>([]);
  const [graph, setGraph] = useState<EvidenceGraph | null>(null);
  const [invoiceReport, setInvoiceReport] = useState<InvoiceReport | null>(null);
  const [claimText, setClaimText] = useState("");
  const [evidenceTitle, setEvidenceTitle] = useState("");
  const [evidenceText, setEvidenceText] = useState("");
  const [sourceType, setSourceType] = useState("DOCUMENT");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!id) return;
    try {
      const [inv, claimRows, evidenceRows, auditRows, passportRows] = await Promise.all([
        getInvestigation(id), getClaims(id), getEvidence(id), getAudit(id), getPassports(id),
      ]);
      setInvestigation(inv); setClaims(claimRows); setEvidence(evidenceRows); setAudit(auditRows); setPassports(passportRows);
      setInvoiceReport(evidenceRows.length && inv.status !== "auditing" ? await getInvoiceReport(id) : null);
      setError(null);
    } catch (cause) {
      setError(apiErrorMessage(cause, "The investigation could not be loaded."));
    }
  }, [id]);

  useEffect(() => { void refresh(); getConfig().then(setConfig).catch(() => setConfig(null)); }, [refresh]);
  const auditing = investigation?.status === "auditing";
  useEffect(() => {
    if (!auditing) return;
    const timer = setInterval(() => void refresh(), 2500);
    return () => clearInterval(timer);
  }, [auditing, refresh]);
  useEffect(() => { if (id && !auditing) getEvidenceGraph(id).then(setGraph).catch(() => setGraph(null)); }, [id, auditing, claims.length]);

  async function run(action: () => Promise<unknown>, failure: string) {
    if (busy) return;
    setBusy(true); setNotice(null);
    try { await action(); await refresh(); }
    catch (cause) { setError(apiErrorMessage(cause, failure)); }
    finally { setBusy(false); }
  }

  const addClaim = (event: FormEvent) => { event.preventDefault(); if (id && claimText.trim()) void run(async () => { await createClaim(id, claimText.trim()); setClaimText(""); }, "The claim could not be saved."); };
  const addEvidence = (event: FormEvent) => { event.preventDefault(); if (id && evidenceTitle.trim() && evidenceText.trim()) void run(async () => { await createEvidence(id, { title: evidenceTitle.trim(), sourceType, content: evidenceText.trim(), reliability: "UNASSESSED" }); setEvidenceTitle(""); setEvidenceText(""); }, "The evidence could not be saved."); };
  const runExtraction = () => id && void run(async () => { const result = await extractClaims(id); setNotice(result.extracted ? `Extracted ${result.extracted} claims.` : "No new claims were found in the available text."); }, "Claim extraction failed.");
  const runEvaluation = () => id && void run(async () => { const result = await evaluateInvestigation(id); if (result.message) setNotice(result.message); }, "The audit could not be started.");
  const removeClaim = (claimId: string) => id && void run(() => deleteClaim(id, claimId), "The claim could not be removed.");
  const archive = async () => {
    if (!id || !window.confirm("Archive this investigation? It will be hidden from lists, but its audit trail is kept.")) return;
    try { await archiveInvestigation(id); navigate("/investigations"); } catch (cause) { setError(apiErrorMessage(cause, "Could not archive.")); }
  };

  const findings = [...(investigation?.findings ?? [])].sort((a, b) => SEVERITY_ORDER[a.severity] - SEVERITY_ORDER[b.severity]);
  const latest = passports[0];
  const checkedCount = claims.filter((claim) => claim.checkedAt).length;

  return (
    <section className="workspace-page">
      <div className="workspace-heading">
        <div>
          <div className="eyebrow"><span className="eyebrow-line" /> INVESTIGATION RESULTS</div>
          <h1>{investigation?.title ?? "Investigation"}</h1>
          <p>{investigation?.summary || "Add a claim, paste text, or upload a file. No supporting document is required."}</p>
        </div>
        <div className="heading-actions">
          <button className="button button-secondary" type="button" onClick={runExtraction} disabled={busy || auditing}><Activity size={15} /> Extract claims</button>
          <button className="button button-primary" type="button" onClick={runEvaluation} disabled={busy || auditing}><Sparkles size={15} /> {auditing ? "Auditing…" : latest ? "Re-run audit" : "Run AI audit"}</button>
        </div>
      </div>
      {error && <div className="api-alert" role="alert"><span className="api-alert-dot" /><span>{error}</span></div>}
      {notice && <div className="notice" role="status">{notice}</div>}
      {config && !config.aiConfigured && <div className="api-alert" role="status"><span className="api-alert-dot" /><span>The AI auditor is not configured. Set {requiredApiKey(config.provider)} on the backend and restart it. Invoice arithmetic, GST and document checks still run locally; open-ended claims stay unverified instead of guessed.</span></div>}
      {auditing && <div className="audit-progress" role="status"><span className="spinner" /><div><strong>Audit in progress</strong><p>{checkedCount} of {claims.length || "…"} claims checked. {config?.webSearchAvailable ? "Each claim is researched on the web, then challenged by the adversarial auditor." : "Claims are assessed against supplied materials only; independent web verification is unavailable."} This can take a minute or two.</p></div></div>}

      {latest && !auditing && (
        <div className="verdict-banner">
          <div><span>Latest audit · {investigation?.auditMode === "ai" ? config?.webSearchAvailable ? "AI + live sources" : "AI · supplied material only" : "offline (no AI)"}</span><strong>{latest.verdict.replaceAll("_", " ")} · trust score {latest.score}/100</strong><small>Recorded {new Date(latest.createdAt).toLocaleString()}</small></div>
          <div className="heading-actions">
            <Link className="button button-secondary" to={`/decisions?inv=${id}`}>Decision DNA</Link>
            <a className="button button-secondary" href={passportPdfUrl(latest.investigationId)} download><Download size={14} /> Trust Passport</a>
          </div>
        </div>
      )}
      {invoiceReport && id && !auditing && <InvoiceAuditReport investigationId={id} report={invoiceReport} />}
      <div className="results-overview"><div><span>Status</span><strong>{investigation?.status?.replaceAll("_", " ") ?? "Loading"}</strong></div><div><span>Claims</span><strong>{claims.length}</strong></div><div><span>Evidence records</span><strong>{evidence.length}</strong></div><div><span>Audit events</span><strong>{audit.length}</strong></div></div>

      {findings.length > 0 && <article className="panel findings-panel"><div className="panel-header"><div><div className="panel-kicker">FILE &amp; CONSISTENCY FINDINGS</div><h2>What the file itself shows</h2><p>Signals read from the document and checks for internal contradictions. They are leads to follow up, not proof of tampering.</p></div></div>
        {findings.map((finding) => <div className={`finding finding-${finding.severity}`} key={`${finding.kind}-${finding.detail}`}><span>{finding.severity}</span><p>{finding.detail}</p></div>)}</article>}

      <div className="workbench-grid">
        <div className="workbench-column">
          <article className="panel workbench-panel">
            <div className="panel-header"><div><div className="panel-kicker">CLAIM ANALYSIS</div><h2>Claims</h2></div><span className="count-pill">{claims.length}</span></div>
            <form className="compact-form compact-inline" onSubmit={addClaim}>
              <input className="text-field" value={claimText} onChange={(event) => setClaimText(event.target.value)} placeholder="Enter a claim to check" maxLength={1000} />
              <button className="button button-secondary" type="submit" disabled={!claimText.trim() || busy}><Plus size={14} /> Add</button>
            </form>
            <div className="claim-list">
              {claims.map((claim) => <ClaimCard key={claim.id} claim={claim} onDelete={removeClaim} busy={busy || auditing} />)}
              {!claims.length && <div className="record-empty">No claims yet. Add one, or run the AI audit and claims are extracted for you.</div>}
            </div>
          </article>
        </div>
        <div className="workbench-column">
          <article className="panel workbench-panel">
            <div className="panel-header"><div><div className="panel-kicker">SUPPORTING MATERIAL</div><h2>Evidence sources</h2></div><span className="count-pill">{evidence.length}</span></div>
            <form className="compact-form" onSubmit={addEvidence}>
              <input className="text-field" value={evidenceTitle} onChange={(event) => setEvidenceTitle(event.target.value)} placeholder="Evidence title" maxLength={240} />
              <select className="text-field" value={sourceType} onChange={(event) => setSourceType(event.target.value)}>
                <option>DOCUMENT</option><option>WEB_SOURCE</option><option>PUBLIC_RECORD</option><option>INTERVIEW</option>
              </select>
              <textarea className="text-area" value={evidenceText} onChange={(event) => setEvidenceText(event.target.value)} placeholder="Paste or enter document text…" />
              <button className="button button-primary" type="submit" disabled={!evidenceTitle.trim() || !evidenceText.trim() || busy}><Plus size={14} /> Add evidence</button>
            </form>
            <div className="record-list">
              {evidence.map((item) => (
                <article className="record-item" key={item.id}>
                  <div className="record-icon"><FileCheck2 size={16} /></div>
                  <div><strong>{item.title}</strong><p>{item.content.slice(0, 180)}{item.content.length > 180 ? "…" : ""}</p><span>{item.sourceType} · {item.reliability === "UNASSESSED" ? "your material, not independent" : item.reliability}</span></div>
                </article>
              ))}
              {!evidence.length && <div className="record-empty">Optional. The auditor searches for its own sources.</div>}
            </div>
          </article>
          <article className="panel workbench-panel audit-mini">
            <div className="panel-header"><div><div className="panel-kicker">AUDIT TRAIL</div><h2>Recent activity</h2></div></div>
            <div className="audit-list">
              {audit.slice(0, 8).map((event) => <div className="audit-row" key={event.id}><span /><div><strong>{event.action.replaceAll("_", " ")}</strong><p>{event.details}</p></div></div>)}
              {!audit.length && <div className="record-empty">Activity will appear here.</div>}
            </div>
          </article>
        </div>
      </div>
      <article className="panel results-graph-panel"><div className="panel-header"><div><div className="panel-kicker">TRACEABILITY</div><h2>Evidence map</h2><p>Claims link to the retrieved sources that supported or contradicted them.</p></div><Link className="text-link" to="/evidence">Open Evidence Explorer <ArrowRight size={14} /></Link></div><div className="result-map-lanes"><div><span className="graph-key graph-key-claim" />Claims<strong>{graph?.nodes.filter((node) => node.kind === "claim").length ?? claims.length}</strong></div><div><span className="graph-key graph-key-evidence" />Sources &amp; evidence<strong>{graph?.nodes.filter((node) => node.kind === "evidence").length ?? evidence.length}</strong></div><div><span className="graph-key graph-key-decision" />Decision<strong>{investigation?.decision?.replaceAll("_", " ") ?? "Not assessed"}</strong></div></div></article>
      <div className="danger-zone"><button className="text-button" type="button" onClick={() => void archive()}><Archive size={13} /> Archive investigation</button></div>
    </section>
  );
}

function AuditLedger() {
  const [ledger, setLedger] = useState<AuditLedgerData | null>(null);
  const [timeline, setTimeline] = useState(false);
  const [filter, setFilter] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getAuditLedger().then(setLedger).catch(() => setError("Could not load audit records. Check that the API is available.")); }, []);
  const events = (ledger?.events ?? []).filter((event) => `${event.action} ${event.details} ${event.investigationId ?? ""}`.toLowerCase().includes(filter.toLowerCase()));
  return <section className="workspace-page">
    <div className="workspace-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> INTEGRITY RECORD</div><h1>Audit Ledger</h1><p>Review recorded workspace events and verify SHA-256 hashes for entries added to the chained ledger.</p></div><button className="button button-secondary" type="button" onClick={() => getAuditLedger().then(setLedger).catch(() => setError("Ledger refresh failed."))}><ShieldCheck size={15} /> Verify again</button></div>
    {error && <div className="api-alert" role="alert">{error}</div>}
    <div className={`ledger-integrity ${ledger?.events.some((event) => event.integrity === "BROKEN") ? "ledger-broken" : ""}`}><span className="ledger-integrity-icon"><ShieldCheck size={21} /></span><div><strong>{ledger?.events.some((event) => event.integrity === "BROKEN") ? "Integrity check failed" : ledger?.events.some((event) => event.integrity === "VALID") && ledger.verified ? "Hash chain verified" : "No chained records yet"}</strong><p>{ledger?.events.some((event) => event.integrity === "VALID") ? `${ledger.total - ledger.legacyCount} chained records checked · ${ledger.legacyCount} older records have no stored hash` : "New audit activity will be SHA-256 chained as it is recorded."}</p></div><span className={`integrity-badge${ledger?.events.some((event) => event.integrity === "BROKEN") ? " integrity-broken" : ""}`}>{ledger?.events.some((event) => event.integrity === "BROKEN") ? "BROKEN" : ledger?.events.some((event) => event.integrity === "VALID") && ledger.verified ? "VALID" : "EMPTY"}</span></div>
    <article className="panel ledger-panel"><div className="ledger-toolbar"><label className="ledger-search"><Search size={15} /><input value={filter} onChange={(event) => setFilter(event.target.value)} placeholder="Filter audit records" /></label><div className="ledger-view-toggle"><button className={!timeline ? "selected" : ""} onClick={() => setTimeline(false)} type="button">Table view</button><button className={timeline ? "selected" : ""} onClick={() => setTimeline(true)} type="button">Timeline</button></div></div>
      {!events.length ? <div className="history-empty">{ledger ? "No audit events match this view." : "Loading audit records…"}</div> : timeline ? <div className="ledger-timeline">{events.map((event) => <article className="ledger-timeline-item" key={event.id}><i /><div><div><strong>{event.action.replaceAll("_", " ")}</strong><span className={`integrity-tag integrity-${event.integrity.toLowerCase()}`}>{event.integrity.replaceAll("_", " ")}</span></div><p>{event.details}</p><small>{new Date(event.createdAt).toLocaleString()} {event.sequence ? `· Block ${event.sequence}` : "· Legacy event"}</small><code>{event.recordHash ?? "No stored hash"}</code></div></article>)}</div> : <div className="ledger-table-wrap"><table className="ledger-table"><thead><tr><th>Seq / Event</th><th>Investigation</th><th>Event type</th><th>Timestamp</th><th>Previous hash</th><th>Record hash</th><th>Integrity</th></tr></thead><tbody>{events.map((event) => <tr key={event.id}><td>{event.sequence ?? event.id.slice(0, 8)}</td><td>{event.investigationId?.slice(0, 8) ?? "Workspace"}</td><td>{event.action.replaceAll("_", " ")}</td><td>{new Date(event.createdAt).toLocaleString()}</td><td><code>{event.previousHash?.slice(0, 14) ?? "—"}</code></td><td><code>{event.recordHash?.slice(0, 14) ?? "—"}</code></td><td><span className={`integrity-tag integrity-${event.integrity.toLowerCase()}`}>{event.integrity.replaceAll("_", " ")}</span></td></tr>)}</tbody></table></div>}
    </article>
  </section>;
}

function SettingsPage({ config }: { config: AppConfig | null }) {
  return (
    <section className="workspace-page">
      <div className="workspace-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> WORKSPACE</div><h1>Settings</h1><p>Configuration is read from backend environment variables.</p></div></div>
      <article className="panel workbench-panel"><div className="panel-header"><div><div className="panel-kicker">AI AUDITOR</div><h2>{config === null ? "Backend unreachable" : config.aiConfigured ? "Online" : "Not configured"}</h2></div></div>
        <div className="settings-list">
          <div><span>Provider</span><strong>{config?.provider ?? "—"}</strong></div>
          <div><span>Status</span><strong>{config === null ? "Cannot reach the API" : config.aiConfigured ? config.webSearchAvailable ? "Claims are researched on the web and challenged by an adversarial auditor" : "Model assesses supplied material only; no live web search" : "Audits abstain: every claim stays unverified"}</strong></div>
          <div><span>Model</span><strong>{config?.model ?? "Set the model for the selected provider"}</strong></div>
          <div><span>Claims per audit</span><strong>{config?.maxClaimsPerAudit ?? "—"} (MAX_CLAIMS_PER_AUDIT)</strong></div>
          <div><span>Enable</span><strong>Set LLM_PROVIDER={config?.provider ?? "nvidia"} and {requiredApiKey(config?.provider)}, then restart the backend</strong></div>
          <div><span>Database</span><strong>SQLite by default, or DATABASE_URL</strong></div>
        </div></article>
    </section>
  );
}

function ComingSoon({ title }: { title: string }) {
  return (
    <section className="coming-soon">
      <div className="coming-icon"><ArrowDownRight size={21} /></div>
      <div className="eyebrow"><span className="eyebrow-line" /> TRUSTCHAIN AI WORKSPACE</div>
      <h1>{title}</h1>
      <p>This workspace area is part of the next implementation milestone.</p>
      <Link to="/" className="button button-secondary"><ArrowUpRight size={15} /> Return to overview</Link>
    </section>
  );
}

export default App;
