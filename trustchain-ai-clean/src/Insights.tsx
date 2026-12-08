import { useEffect, useMemo, useState } from "react";
import { ArrowRight, Download, FlaskConical } from "lucide-react";
import { Link, useSearchParams } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { apiErrorMessage, getAllPassports, getClaims, getInvestigations, getOutcomeAnalytics, passportPdfUrl, simulate } from "./api";
import type { Claim, Investigation, OutcomeAnalytics, Passport, Simulation } from "./api";

const tooltipStyle = { border: "1px solid rgba(137,161,197,.2)", borderRadius: 6, background: "#111b2d", color: "#e7edf7", fontSize: 12 };
const label = (value: string) => value.replaceAll("_", " ");
const decisionClass = (decision: string) => `decision-tag decision-${decision.toLowerCase().replaceAll("_", "-")}`;

function Heading({ kicker, title, children, action }: { kicker: string; title: string; children: string; action?: React.ReactNode }) {
  return <div className="workspace-heading"><div><div className="eyebrow"><span className="eyebrow-line" /> {kicker}</div><h1>{title}</h1><p>{children}</p></div>{action}</div>;
}

function Empty({ title, text }: { title: string; text: string }) {
  return <div className="history-panel"><div className="history-empty"><strong>{title}</strong><span>{text}</span><Link className="button button-secondary" to="/investigations/new">New investigation <ArrowRight size={14} /></Link></div></div>;
}

function useInvestigationPicker() {
  const [params, setParams] = useSearchParams();
  const [items, setItems] = useState<Investigation[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getInvestigations().then(setItems).catch((cause) => setError(apiErrorMessage(cause, "Could not load investigations."))); }, []);
  const audited = useMemo(() => (items ?? []).filter((item) => item.claimCount > 0), [items]);
  const selectedId = params.get("inv") ?? audited[0]?.id ?? null;
  const picker = audited.length ? (
    <select className="text-field picker" aria-label="Investigation" value={selectedId ?? ""} onChange={(event) => setParams({ inv: event.target.value })}>
      {audited.map((item) => <option key={item.id} value={item.id}>{item.title}</option>)}
    </select>
  ) : null;
  return { items, audited, selectedId, picker, error };
}

export function TrustPassports() {
  const [passports, setPassports] = useState<Passport[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getAllPassports().then(setPassports).catch((cause) => setError(apiErrorMessage(cause, "Could not load passports."))); }, []);
  return <section className="workspace-page">
    <Heading kicker="TRUST PASSPORTS" title="Trust Passports">Every completed audit issues a passport: the verdict, trust score, claim-by-claim findings and cited sources, exportable as PDF.</Heading>
    {error && <div className="api-alert" role="alert">{error}</div>}
    {passports && !passports.length ? <Empty title="No passports issued yet" text="Run an audit on an investigation to issue its first Trust Passport." /> : (
      <div className="history-panel history-list">{(passports ?? []).map((passport) => <div className="history-row passport-row" key={passport.id}>
        <div className="score-badge" data-band={passport.score >= 70 ? "high" : passport.score >= 40 ? "mid" : "low"}>{passport.score}</div>
        <div className="history-main"><strong>{passport.title ?? "Investigation"}</strong><span>Issued {new Date(passport.createdAt).toLocaleString()}</span></div>
        <span className={decisionClass(passport.verdict)}>{label(passport.verdict)}</span>
        <Link className="button button-secondary" to={`/investigations/${passport.investigationId}`}>Open</Link>
        <a className="button button-secondary" href={passportPdfUrl(passport.investigationId)} download><Download size={14} /> PDF</a>
      </div>)}</div>
    )}
  </section>;
}

export function DecisionDNA() {
  const { items, audited, selectedId, picker, error: listError } = useInvestigationPicker();
  const [sim, setSim] = useState<Simulation | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (selectedId) simulate(selectedId, { excludeClaimIds: [], overrides: {} }).then(setSim).catch((cause) => setError(apiErrorMessage(cause, "Could not load the decision breakdown."))); }, [selectedId]);
  return <section className="workspace-page">
    <Heading kicker="DECISION DNA" title="Decision DNA" action={picker}>See exactly which claims pushed a decision up or down. Every point comes from a claim's verdict and confidence.</Heading>
    {(error || listError) && <div className="api-alert" role="alert">{error ?? listError}</div>}
    {items && !audited.length ? <Empty title="Nothing to break down yet" text="Add or extract claims, then run an audit." /> : sim && (
      <div className="dna-layout">
        <article className="panel"><div className="panel-kicker">DECISION</div><span className={decisionClass(sim.decision)}>{label(sim.decision)}</span><div className="big-score">{sim.score}<small>/100 trust score</small></div><p className="dna-reason">{sim.reason}</p>
          <div className="dna-counts">{Object.entries(sim.counts).map(([key, value]) => <div key={key}><strong>{value}</strong><span>{key.toLowerCase()}</span></div>)}</div>
          {sim.skipped > 0 && <p className="dna-note">{sim.skipped} opinion or prediction claim(s) were excluded because they cannot be fact-checked.</p>}</article>
        <article className="panel"><div className="panel-kicker">CLAIM CONTRIBUTIONS</div>
          {sim.claims.map((claim) => <div className="dna-row" key={claim.id}><div><strong>{claim.text}</strong><span>{claim.status.toLowerCase()} · {claim.confidence}% confidence · {claim.sources} source{claim.sources === 1 ? "" : "s"}</span></div>
            <div className="dna-bar" title={`${claim.points} trust points`}><i style={{ width: `${claim.points}%` }} data-status={claim.status} /></div><b>{claim.points}</b></div>)}
          <p className="dna-note">Points: verified = confidence; contradicted = 100 − confidence; mixed = 50; unverified = 35 (unknown, not refuted).</p></article>
      </div>
    )}
  </section>;
}

const STATUSES = ["VERIFIED", "CONTRADICTED", "MIXED", "UNVERIFIED"];

export function TrustSimulator() {
  const { items, audited, selectedId, picker, error: listError } = useInvestigationPicker();
  const [claims, setClaims] = useState<Claim[]>([]);
  const [excluded, setExcluded] = useState<string[]>([]);
  const [overrides, setOverrides] = useState<Record<string, { status?: string; confidence?: number }>>({});
  const [sim, setSim] = useState<Simulation | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (selectedId) { setExcluded([]); setOverrides({}); getClaims(selectedId).then(setClaims).catch((cause) => setError(apiErrorMessage(cause, "Could not load claims."))); } }, [selectedId]);
  useEffect(() => {
    if (!selectedId) return;
    const timer = setTimeout(() => { simulate(selectedId, { excludeClaimIds: excluded, overrides }).then((value) => { setSim(value); setError(null); }).catch((cause) => setError(apiErrorMessage(cause, "Simulation failed."))); }, 200);
    return () => clearTimeout(timer);
  }, [selectedId, excluded, overrides]);
  const changed = excluded.length > 0 || Object.keys(overrides).length > 0;
  return <section className="workspace-page">
    <Heading kicker="COUNTERFACTUALS" title="Trust Simulator" action={picker}>Ask “what if?”: drop a claim or change a verdict and see how the decision would move. Nothing is saved.</Heading>
    {(error || listError) && <div className="api-alert" role="alert">{error ?? listError}</div>}
    {items && !audited.length ? <Empty title="No claims to simulate" text="Create an investigation and add or extract claims first." /> : (
      <div className="dna-layout sim-layout">
        <article className="panel"><div className="panel-kicker">SCENARIO</div>
          {claims.map((claim) => { const override = overrides[claim.id]; const off = excluded.includes(claim.id); return <div className={`sim-row${off ? " sim-off" : ""}`} key={claim.id}>
            <label className="sim-include"><input type="checkbox" checked={!off} onChange={() => setExcluded(off ? excluded.filter((id) => id !== claim.id) : [...excluded, claim.id])} /><span>{claim.text}</span></label>
            <select className="text-field" disabled={off} value={override?.status ?? claim.status} onChange={(event) => setOverrides({ ...overrides, [claim.id]: { ...override, status: event.target.value } })}>{STATUSES.map((status) => <option key={status}>{status}</option>)}</select>
            <input type="range" min={0} max={100} disabled={off} value={override?.confidence ?? claim.confidence} onChange={(event) => setOverrides({ ...overrides, [claim.id]: { ...override, confidence: Number(event.target.value) } })} aria-label="Confidence" />
            <b>{override?.confidence ?? claim.confidence}%</b></div>; })}
          {changed && <button className="button button-secondary" type="button" onClick={() => { setExcluded([]); setOverrides({}); }}>Reset scenario</button>}</article>
        <article className="panel sim-result"><div className="panel-kicker"><FlaskConical size={12} /> OUTCOME</div>
          {sim && <><div className="sim-compare"><div><span>Recorded</span><span className={decisionClass(sim.baseline.decision)}>{label(sim.baseline.decision)}</span><strong>{sim.baseline.score}</strong></div><ArrowRight size={18} /><div><span>Scenario</span><span className={decisionClass(sim.decision)}>{label(sim.decision)}</span><strong>{sim.score}</strong></div></div>
            <p className="dna-reason">{sim.reason}</p>
            {changed && sim.score !== sim.baseline.score && <p className="dna-note">Trust score {sim.score > sim.baseline.score ? "rises" : "falls"} by {Math.abs(sim.score - sim.baseline.score)} points in this scenario.</p>}</>}
        </article>
      </div>
    )}
  </section>;
}

export function OutcomeAnalyticsPage() {
  const [data, setData] = useState<OutcomeAnalytics | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { getOutcomeAnalytics().then(setData).catch((cause) => setError(apiErrorMessage(cause, "Could not load analytics."))); }, []);
  return <section className="workspace-page">
    <Heading kicker="OUTCOMES" title="Outcome Analytics">What the audits in this workspace have found so far.</Heading>
    {error && <div className="api-alert" role="alert">{error}</div>}
    {data && !data.auditsRun ? <Empty title="No audits yet" text="Analytics appear after the first completed audit." /> : data && <>
      <div className="metrics-grid"><article className="metric-card"><div className="metric-value">{data.auditsRun}</div><div className="metric-label">Audits run</div></article>
        <article className="metric-card"><div className="metric-value">{data.checkedClaims}</div><div className="metric-label">Claims checked against sources</div></article>
        <article className="metric-card"><div className="metric-value">{data.averageConfidence ?? "—"}{data.averageConfidence !== null && "%"}</div><div className="metric-label">Average confidence</div></article></div>
      <div className="overview-grid">
        <article className="panel"><div className="panel-kicker">CLAIMS BY STATUS</div><div className="live-chart"><ResponsiveContainer width="100%" height={230}><BarChart data={data.claimsByStatus}><CartesianGrid stroke="rgba(130,157,190,.1)" vertical={false} /><XAxis dataKey="status" tick={{ fill: "#8290a7", fontSize: 11 }} axisLine={false} tickLine={false} /><YAxis allowDecimals={false} tick={{ fill: "#8290a7", fontSize: 11 }} axisLine={false} tickLine={false} /><Tooltip contentStyle={tooltipStyle} /><Bar dataKey="count" fill="#4da7ef" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div></article>
        <article className="panel"><div className="panel-kicker">TRUST SCORE PER AUDIT</div><div className="live-chart"><ResponsiveContainer width="100%" height={230}><LineChart data={data.scoreHistory.map((point, index) => ({ ...point, audit: index + 1 }))}><CartesianGrid stroke="rgba(130,157,190,.1)" vertical={false} /><XAxis dataKey="audit" tick={{ fill: "#8290a7", fontSize: 11 }} axisLine={false} tickLine={false} /><YAxis domain={[0, 100]} tick={{ fill: "#8290a7", fontSize: 11 }} axisLine={false} tickLine={false} /><Tooltip contentStyle={tooltipStyle} /><Line type="monotone" dataKey="score" stroke="#55bd97" strokeWidth={2} dot /></LineChart></ResponsiveContainer></div></article>
      </div>
      {data.topSources.length > 0 && <article className="panel"><div className="panel-kicker">MOST-CITED SOURCES</div><table className="ledger-table"><thead><tr><th>Domain</th><th>Supporting</th><th>Contradicting</th></tr></thead><tbody>{data.topSources.map((source) => <tr key={source.domain}><td>{source.domain}</td><td>{source.supports}</td><td>{source.contradicts}</td></tr>)}</tbody></table></article>}
    </>}
  </section>;
}

