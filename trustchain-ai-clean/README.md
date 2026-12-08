# TrustChain AI

Evidence-led investigation workspace. Give it a file, pasted text, a claim, or **nothing but a title and objective**, and it extracts checkable claims and issues a scored, exportable Trust Passport. Anthropic, Gemini, DeepSeek, and Azure (with Bing Search) providers can research claims on the live web and run an adversarial audit; the NVIDIA provider assesses supplied material only and does not provide live web search.

## How the audit works (and why you can trust the output)

1. **Extract**: atomic, checkable claims are pulled from whatever material exists (file text, pasted text, objective, title). Opinions and predictions are dropped. The same pass looks for *internal* contradictions (dates, numbers, names that cannot all be true); recognizable invoices also get a local net/tax/total arithmetic check. These consistency findings are leads, not proof of fraud.
2. **File signals**: uploads are inspected for PDF/DOCX/image metadata: edit-after-creation, incremental saves, tracked changes, editing-software tags, stripped EXIF. These are leads, not proof of tampering.
3. **Investigate**: Anthropic and Gemini can check claims against live web-search results; DeepSeek uses its server-side web-search and URL-reading tools. With NVIDIA model-only mode, the model can compare supplied evidence but cannot search the web; unsupported claims stay unverifiable.
4. **Audit**: Anthropic, Gemini, and DeepSeek run a separate adversarial pass against web sources. NVIDIA can challenge the reasoning over supplied evidence only; it cannot discover external contradictions.
5. **Decide in code, not in the model**: `backend/app/services/scoring.py`
   - A SUPPORTED/CONTRADICTED verdict is **only accepted if it cites retrieved web evidence or supplied evidence**. URLs the model invents are discarded, and model memory alone yields `UNVERIFIABLE`.
   - Independent evidence pointing the other way, or auditor disagreement, downgrades the claim to `MIXED`.
   - Confidence = f(distinct source domains, source tier, auditor agreement), capped at 88%. User-supplied material is weighted low because it is not independent.
   - Overall decision: `SUPPORTED`, `NEEDS_REVIEW`, `HIGH_RISK`, or `INSUFFICIENT_EVIDENCE`, with a stated reason.

### Invoice audit (uploaded GST invoices)

When the evidence contains invoices, a multi-agent pipeline (`backend/app/services/invoice_audit.py`) runs alongside the claim audit: page-aware extraction (each invoice separately, with page references and highlight boxes), Decimal arithmetic, GST rules (GSTIN checksum/state/PAN, IGST vs CGST+SGST, rate slabs), document-integrity signals, cross-document matching (related vs duplicate), contradiction and adversarial review, and four separately reported dimensions.

**External verification** (`backend/app/services/external_verification.py`):
- *GST registry lookup* (authoritative): set `GSTINCHECK_API_KEY` (gstincheck.co.in) or `GST_VERIFY_URL` (template with `{gstin}`). Checks status, legal/trade name vs seller, registered state and the invoice date against the registration period. A cancelled GSTIN or name mismatch makes the decision `HIGH_RISK`.
- *AI web verification* (corroborative): with a web-search provider (Anthropic, Gemini, DeepSeek, Azure with Bing Search) the model looks up each GSTIN, the seller identity and the notified HSN/SAC rate. Results count only if they cite pages the search tool actually returned; rate comparisons are done in code. These earn half the credit of a registry lookup.
- Payment settlement, signer certificate and issuer confirmation still need a bank/UPI record, an embedded signature and GSTR-2B/IRN respectively.

**Limits.** No system can be 100% accurate. Verdicts reflect sources retrievable at audit time, source tiers are a heuristic domain list, and the AI can still misread a source. That is why every verdict shows its sources and auditor notes, and why "unverifiable" is a normal, honest outcome. Anthropic uses its web-search tool; Gemini uses Google Search grounding; DeepSeek uses server-side web-search and URL-reading tools. NVIDIA model-only mode can reason over supplied material but cannot independently retrieve or authenticate sources; a claim supported only by one user-provided item remains unverified until separate supporting evidence is added. With no configured provider key, the app abstains rather than guesses.

## Screens

Overview · New Investigation (documents optional) · Investigation Results (claims, verdicts, sources, findings, live audit progress) · Evidence Explorer (support/contradict links come from retrieved or supplied evidence) · Audit Ledger (SHA-256 chain) · **Trust Passports** (list + PDF export) · **Decision DNA** (per-claim contribution) · **Trust Simulator** (what-if on claims/verdicts, nothing saved) · **Outcome Analytics** · Settings.

## Run locally (PowerShell)

```powershell
# Backend (NVIDIA is the default; set a provider explicitly to override it)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
$env:PYTHONPATH = "backend"

# NVIDIA model only; no live web search
# Set NVIDIA_API_KEY securely in this terminal.
# Optional: $env:NVIDIA_MODEL = "nvidia/nemotron-3.5-super-vl-120b-a12b"

# Optional alternative: Anthropic with built-in live web search
# $env:LLM_PROVIDER = "anthropic"
# Set ANTHROPIC_API_KEY securely in this terminal.

# Optional alternative: Gemini 3.6 Flash with Google Search grounding
# $env:LLM_PROVIDER = "gemini"
# Set GEMINI_API_KEY securely in this terminal.
# Optional: $env:GEMINI_MODEL = "gemini-3.6-flash"

# Optional alternative: DeepSeek V4.1 Flash with built-in web tools
# $env:LLM_PROVIDER = "deepseek"
# Set DEEPSEEK_API_KEY securely in this terminal.
# Optional: $env:DEEPSEEK_MODEL = "deepseek-flash"

# Optional alternative: Azure OpenAI with Bing Search for web search
# $env:LLM_PROVIDER = "azure"
# Set AZURE_OPENAI_API_KEY securely in this terminal.
# Set AZURE_OPENAI_ENDPOINT (e.g., https://your-resource.openai.azure.com)
# Set AZURE_OPENAI_DEPLOYMENT (e.g., gpt-4o)
# Set BING_SEARCH_API_KEY securely in this terminal for web search capability.

# Optional: GST registry lookup for invoice audits
# Set GSTINCHECK_API_KEY securely in this terminal (or GST_VERIFY_URL / GST_VERIFY_API_KEY for another provider).

.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8001

# frontend (second terminal)
npm install
npm run dev        # http://127.0.0.1:5173
```

Existing `trustchain.db` files are upgraded automatically on start (new columns added). Claims the old keyword-matching prototype marked `SUPPORTED` were never checked against a source, so they are relabelled `UNVERIFIED / LEGACY_UNCHECKED`; re-run an audit to verify them.

Tests: `cd backend && python -m pytest` (the pipeline is tested with a stub LLM, no key needed). Invoice tests use synthetic samples; locally retained unredacted inputs are ignored by Git.

## API

`GET /health`, `GET /api/config`, `GET /api/dashboard/analytics`, `GET /api/analytics/outcomes`, `GET /api/passports`, `GET /api/audit/ledger`, `GET /api/evidence/graph?investigationId=`

`GET, POST /api/investigations` · `GET, DELETE /api/investigations/{id}` (DELETE archives) · `POST …/documents` · `POST …/web-source` · `GET, POST …/claims` · `DELETE …/claims/{cid}` · `GET, POST …/evidence` · `DELETE …/evidence/{eid}` · `POST …/extract` · `POST …/evaluate` (202, runs in background; poll the investigation `status`) · `POST …/simulate` · `GET …/invoice-report[?refresh=true]` · `GET …/evidence/{eid}/pages/{n}.png` · `GET …/audit` · `GET …/passport` · `GET …/passport.pdf`

## Not built yet

User accounts/authentication, Alembic migrations (a lightweight idempotent upgrader runs at startup instead), outcome-feedback learning, and trust decay over time. Audits run in-process; for many concurrent users move them to a job queue.
