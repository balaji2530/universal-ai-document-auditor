import { useEffect, useMemo, useState } from "react";
import { AlertTriangle, CheckCircle2, CircleDashed, FileSearch, ShieldQuestion, X, XCircle } from "lucide-react";
import { evidencePageUrl } from "./api";
import type { AuditFinding, EvidenceRef, InvoiceReport } from "./api";

const inr = (value: number | null | undefined) =>
  value === null || value === undefined ? "—" : `₹${value.toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;

const STAGES: { key: AuditFinding["stage"]; label: string }[] = [
  { key: "financial", label: "Financial" },
  { key: "gst", label: "GST" },
  { key: "authenticity", label: "Authenticity" },
  { key: "cross_document", label: "Cross-document" },
  { key: "contradictions", label: "Contradictions" },
  { key: "external", label: "External verification" },
  { key: "extraction", label: "Extraction" },
];

const DECISION_COPY: Record<string, string> = {
  INTERNALLY_CONSISTENT: "Internally consistent – external verification pending",
  NEEDS_REVIEW: "Needs review",
  HIGH_RISK: "High risk – discrepancies found",
};

function StatusIcon({ status }: { status: string }) {
  if (status === "PASS" || status.startsWith("PASSED")) return <CheckCircle2 size={14} className="tone-pass-text" />;
  if (status === "FAIL" || status === "CONCERN") return <XCircle size={14} className="tone-fail-text" />;
  if (status === "WARN") return <AlertTriangle size={14} className="tone-warn-text" />;
  if (status === "NOT_VERIFIED" || status === "OPEN") return <ShieldQuestion size={14} className="tone-partial-text" />;
  return <CircleDashed size={14} className="tone-neutral-text" />;
}

function EvidenceChips({ refs, onOpen }: { refs: (EvidenceRef | null | undefined)[]; onOpen: (ref: EvidenceRef) => void }) {
  const clean = refs.filter((ref): ref is EvidenceRef => Boolean(ref));
  if (!clean.length) return null;
  return (
    <div className="evidence-chips">
      {clean.map((ref, index) => (
        <button type="button" className="evidence-chip" key={`${ref.evidenceId}-${ref.page}-${ref.label}-${index}`} onClick={() => onOpen(ref)} title={ref.text}>
          <FileSearch size={11} /> p.{ref.page} · {ref.label}
        </button>
      ))}
    </div>
  );
}

function EvidenceViewer({ investigationId, focus, report, onClose }: { investigationId: string; focus: EvidenceRef; report: InvoiceReport; onClose: () => void }) {
  const doc = report.documents.find((item) => item.evidenceId === focus.evidenceId);
  const [page, setPage] = useState(focus.page);
  const [failed, setFailed] = useState(false);
  useEffect(() => { setPage(focus.page); setFailed(false); }, [focus]);
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const boxes = page === focus.page ? focus.boxes : [];
  return (
    <div className="evidence-viewer-backdrop" role="dialog" aria-modal="true" aria-label="Source evidence" onClick={onClose}>
      <div className="evidence-viewer" onClick={(event) => event.stopPropagation()}>
        <div className="evidence-viewer-head">
          <div>
            <span className="panel-kicker">SOURCE EVIDENCE</span>
            <h3>{focus.label}</h3>
            <p>{focus.document} · page {page}{focus.text ? <> · “<code>{focus.text}</code>”</> : null}</p>
          </div>
          <div className="evidence-viewer-actions">
            {doc && doc.pages > 1 && Array.from({ length: doc.pages }, (_, index) => index + 1).map((number) => (
              <button type="button" key={number} className={number === page ? "selected" : ""} onClick={() => { setPage(number); setFailed(false); }}>Page {number}</button>
            ))}
            <button type="button" className="icon-button" onClick={onClose} aria-label="Close"><X size={16} /></button>
          </div>
        </div>
        <div className="evidence-viewer-body">
          {doc?.renderable && !failed ? (
            <div className="evidence-page">
              <img src={evidencePageUrl(investigationId, focus.evidenceId, page)} alt={`${focus.document} page ${page}`} onError={() => setFailed(true)} />
              {boxes.map((box, index) => (
                <span key={index} className="evidence-highlight" style={{ left: `${box[0] * 100}%`, top: `${box[1] * 100}%`, width: `${(box[2] - box[0]) * 100}%`, height: `${(box[3] - box[1]) * 100}%` }} />
              ))}
              {page === focus.page && !boxes.length && <div className="evidence-page-note">The value could not be located precisely on the page; showing the whole page.</div>}
            </div>
          ) : (
            <div className="record-empty">The original file is not available for preview (pasted text or legacy upload). Extracted text: “{focus.text}”.</div>
          )}
        </div>
      </div>
    </div>
  );
}

export function InvoiceAuditReport({ investigationId, report }: { investigationId: string; report: InvoiceReport }) {
  const [focus, setFocus] = useState<EvidenceRef | null>(null);
  const [tab, setTab] = useState<"findings" | "adversarial" | "trace" | "data" | "pipeline">("findings");
  const [stage, setStage] = useState<AuditFinding["stage"]>("financial");
  const stageCounts = useMemo(() => Object.fromEntries(STAGES.map(({ key }) => {
    const items = report.findings.filter((finding) => finding.stage === key);
    return [key, { total: items.length, issues: items.filter((finding) => finding.status === "FAIL" || finding.status === "WARN").length }];
  })), [report]);
  const invoiceLabel = (id: string | null) => {
    const invoice = report.invoices.find((item) => item.id === id);
    return invoice ? String(invoice.fields.invoiceNumber?.value ?? id) : id;
  };
  const decisionTone = report.decision === "HIGH_RISK" ? "fail" : report.decision === "NEEDS_REVIEW" ? "warn" : "pass";

  return (
    <article className="panel invoice-audit">
      <div className="panel-header">
        <div>
          <div className="panel-kicker">INVOICE AUDIT REPORT</div>
          <h2>Evidence-based audit of {report.documentsIdentified} invoice{report.documentsIdentified === 1 ? "" : "s"}</h2>
          <p>Every number below was recomputed in code from the document; click any page reference to see the highlighted source.</p>
        </div>
        <span className={`tone-badge tone-${decisionTone}`}>{DECISION_COPY[report.decision] ?? report.decision.replaceAll("_", " ")}</span>
      </div>

      <div className="audit-headline">
        <div><span>Audit status</span><strong>{report.auditStatus}</strong></div>
        <div><span>Documents identified</span><strong>{report.documentsIdentified}</strong></div>
        <div><span>Combined invoice value</span><strong>{inr(report.combinedValue)}</strong></div>
        <div><span>Evidence trust index</span><strong>{report.trustIndex.score}/100</strong></div>
      </div>
      <p className="audit-reason">{report.decisionReason}</p>

      <div className="audit-two-col">
        <section>
          <h3 className="audit-subhead">Audit summary</h3>
          <table className="audit-table">
            <thead><tr><th>Category</th><th>Result</th><th>Detail</th></tr></thead>
            <tbody>
              {report.summary.map((row) => (
                <tr key={row.category}><td>{row.category}</td><td><span className={`tone-badge tone-${row.tone}`}>{row.result}</span></td><td>{row.detail}</td></tr>
              ))}
            </tbody>
          </table>
        </section>
        <section>
          <h3 className="audit-subhead">Trust dimensions</h3>
          <div className="score-grid">
            {report.scores.map((score) => (
              <div className="score-card" key={score.key}>
                <div className="score-card-top"><span>{score.label}</span><strong>{score.score}<small>/100</small></strong></div>
                <div className="score-bar"><span style={{ width: `${score.score}%` }} className={score.score >= 80 ? "bar-pass" : score.score >= 50 ? "bar-warn" : "bar-fail"} /></div>
                <p>{score.explanation}</p>
              </div>
            ))}
          </div>
          <p className="audit-footnote"><strong>Evidence trust index</strong> = {report.trustIndex.formula}. {report.trustIndex.note}</p>
          <h3 className="audit-subhead">Financial summary</h3>
          <table className="audit-table compact">
            <tbody>
              {report.financialSummary.map((row) => (
                <tr key={row.invoice}><td>{row.label}</td><td className="num">{inr(row.amount)}</td><td><EvidenceChips refs={[row.ref]} onOpen={setFocus} /></td></tr>
              ))}
              <tr className="total-row"><td>Combined value</td><td className="num">{inr(report.combinedValue)}</td><td /></tr>
            </tbody>
          </table>
        </section>
      </div>

      <h3 className="audit-subhead">Key findings</h3>
      <div className="key-findings">
        {report.keyFindings.map((finding, index) => (
          <div className={`key-finding tone-border-${finding.tone}`} key={`${finding.title}-${index}`}>
            <strong>{index + 1}. {finding.title}</strong>
            <p>{finding.detail}</p>
            <EvidenceChips refs={finding.evidence} onOpen={setFocus} />
          </div>
        ))}
      </div>

      {report.crossDocument.comparison && (
        <>
          <h3 className="audit-subhead">Cross-document comparison</h3>
          <div className="audit-table-wrap">
            <table className="audit-table">
              <thead><tr><th>Attribute</th>{report.invoices.map((invoice) => <th key={invoice.id}>{String(invoice.fields.invoiceNumber?.value ?? invoice.id)} (p.{invoice.page})</th>)}<th>Relationship</th></tr></thead>
              <tbody>
                {report.crossDocument.comparison.map((row) => (
                  <tr key={row.attribute}>
                    <td>{row.attribute}</td>
                    {row.cells.map((cell) => (
                      <td key={cell.invoice}>{cell.ref ? <button type="button" className="link-cell" onClick={() => setFocus(cell.ref!)}>{cell.value ?? "—"}</button> : cell.value ?? "—"}</td>
                    ))}
                    <td><span className={`tone-badge tone-${row.relation === "Same" ? "pass" : row.relation === "Missing" ? "neutral" : "partial"}`}>{row.relation}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}

      <div className="audit-tabs" role="tablist">
        {([["findings", "Detailed findings"], ["adversarial", "Adversarial review"], ["trace", "Evidence traceability"], ["data", "Extracted data"], ["pipeline", "Agent pipeline"]] as const).map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} className={tab === key ? "selected" : ""} onClick={() => setTab(key)}>{label}</button>
        ))}
      </div>

      {tab === "findings" && (
        <div>
          <div className="stage-tabs">
            {STAGES.filter(({ key }) => stageCounts[key]?.total).map(({ key, label }) => (
              <button key={key} type="button" className={stage === key ? "selected" : ""} onClick={() => setStage(key)}>
                {label} <small>{stageCounts[key].total}</small>{stageCounts[key].issues > 0 && <em>{stageCounts[key].issues}</em>}
              </button>
            ))}
          </div>
          <div className="finding-rows">
            {report.findings.filter((finding) => finding.stage === stage).map((finding) => (
              <div className={`finding-row status-${finding.status.toLowerCase()}`} key={finding.id}>
                <StatusIcon status={finding.status} />
                <div>
                  <div className="finding-row-head"><strong>{finding.title}</strong><span className={`tone-badge tone-${finding.status === "PASS" ? "pass" : finding.status === "FAIL" ? "fail" : finding.status === "WARN" ? "warn" : "partial"}`}>{finding.status.replace("_", " ")}</span>{finding.invoice && <span className="finding-invoice">{invoiceLabel(finding.invoice)}</span>}</div>
                  <p>{finding.detail}</p>
                  {finding.calculation && <code className="calculation">{finding.calculation}</code>}
                  <div className="finding-meta">{finding.id} · {finding.method} · confidence {finding.confidence}</div>
                  {finding.sources && finding.sources.length > 0 && (
                    <div className="source-links">
                      {finding.sources.map((source) => <a key={source.url} href={source.url} target="_blank" rel="noreferrer">{source.title || source.url}</a>)}
                    </div>
                  )}
                  <EvidenceChips refs={finding.evidence} onOpen={setFocus} />
                </div>
              </div>
            ))}
          </div>
        </div>
      )}

      {tab === "adversarial" && (
        <div className="finding-rows">
          {report.adversarial.map((item) => (
            <div className="finding-row" key={item.challenge}>
              <StatusIcon status={item.outcome} />
              <div>
                <div className="finding-row-head"><strong>{item.challenge}</strong><span className={`tone-badge tone-${item.outcome.startsWith("PASSED") ? "pass" : item.outcome === "CONCERN" ? "fail" : "partial"}`}>{item.outcome}</span></div>
                <p>{item.detail}</p>
                <div className="finding-meta">{item.method}</div>
                <EvidenceChips refs={item.evidence} onOpen={setFocus} />
              </div>
            </div>
          ))}
          {report.aiReview?.available && (
            <div className="ai-review">
              <strong>Independent model review · {report.aiReview.model}</strong>
              <p>{report.aiReview.narrative}</p>
              {report.aiReview.challenges?.map((challenge) => <p key={challenge.challenge}><b>[{challenge.severity}] {challenge.challenge}</b> – {challenge.concern}</p>)}
              <small>{report.aiReview.note}</small>
            </div>
          )}
          {report.aiReview && !report.aiReview.available && <div className="record-empty">Model review unavailable: {report.aiReview.error}</div>}
        </div>
      )}

      {tab === "trace" && (
        <table className="audit-table">
          <thead><tr><th>Finding</th><th>Source</th><th>Evidence</th></tr></thead>
          <tbody>
            {report.traceability.map((row, index) => (
              <tr key={`${row.finding}-${index}`}><td>{row.finding}</td><td>{row.source}</td><td><EvidenceChips refs={row.evidence} onOpen={setFocus} /></td></tr>
            ))}
          </tbody>
        </table>
      )}

      {tab === "data" && (
        <div className="invoice-cards">
          {report.invoices.map((invoice) => (
            <div className="invoice-card" key={invoice.id}>
              <div className="finding-row-head"><strong>{String(invoice.fields.invoiceNumber?.value ?? invoice.id)}</strong><span className="tone-badge tone-neutral">{invoice.classification}</span><span className="finding-invoice">page {invoice.page} · completeness {invoice.completeness}%</span></div>
              {invoice.missingFields.length > 0 && <p className="tone-warn-text">Missing: {invoice.missingFields.join(", ")}</p>}
              <table className="audit-table compact">
                <tbody>
                  {Object.entries(invoice.fields).map(([name, field]) => (
                    <tr key={name}><td>{name.replace(/([A-Z])/g, " $1").toLowerCase()}</td><td>{typeof field.value === "number" ? inr(field.value) : String(field.value)}</td>
                      <td><button type="button" className="evidence-chip" onClick={() => setFocus({ evidenceId: invoice.evidenceId, document: invoice.document, page: field.page, label: name, text: field.raw, boxes: [] })}>p.{field.page}</button></td></tr>
                  ))}
                </tbody>
              </table>
              <table className="audit-table compact">
                <thead><tr><th>Item</th><th>Qty</th><th className="num">Net</th><th>Tax</th><th className="num">Total</th></tr></thead>
                <tbody>
                  {invoice.items.map((item, index) => (
                    <tr key={index}><td>{item.description}{item.hsn ? ` (HSN ${item.hsn})` : ""}</td><td>{item.quantity ?? "—"}</td><td className="num">{inr(item.netAmount)}</td>
                      <td>{item.taxes.map((tax) => `${tax.type} ${tax.rate ?? "?"}% ${inr(tax.amount)}`).join(" + ")}</td><td className="num">{inr(item.total)}</td></tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
        </div>
      )}

      {tab === "pipeline" && (
        <ol className="pipeline">
          {report.pipeline.map((step) => (
            <li key={step.stage}><StatusIcon status={step.status} /><div><strong>{step.stage}</strong><span>{step.agent} · {step.method}</span><p>{step.summary}</p></div></li>
          ))}
        </ol>
      )}

      <div className="audit-limitations">
        <strong>External verification</strong>
        <table className="audit-table compact external-table">
          <tbody>
            {report.externalChecks.map((check) => (
              <tr key={check.check}>
                <td>{check.check}</td>
                <td><span className={`tone-badge tone-${check.level === "registry" ? "pass" : check.level === "ai-web" ? "partial" : "neutral"}`}>{check.level === "registry" ? "REGISTRY VERIFIED" : check.level === "ai-web" ? "AI WEB-CORROBORATED" : "NOT PERFORMED"}</span></td>
                <td>{check.detail}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {report.externalVerification && (
          <p className="audit-footnote">
            GST registry: {report.externalVerification.registry.configured ? report.externalVerification.registry.provider : "not configured"} ·
            AI web search: {report.externalVerification.aiWeb.available ? `${report.externalVerification.aiWeb.model} (${report.externalVerification.aiWeb.searches} searches, ${report.externalVerification.aiWeb.sources} cited sources)` : "not available"}
            {report.externalVerification.notes.length > 0 && <> · {report.externalVerification.notes.join(" ")}</>}
          </p>
        )}
        <strong>Limitations</strong>
        <ul>{report.limitations.map((item) => <li key={item}>{item}</li>)}</ul>
      </div>

      {focus && <EvidenceViewer investigationId={investigationId} focus={focus} report={report} onClose={() => setFocus(null)} />}
    </article>
  );
}
