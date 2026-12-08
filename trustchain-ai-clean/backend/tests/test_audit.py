import json

from app.services import auditor
from app.services.llm import LLMResult, extract_json
from app.services.runner import run_audit


class FakeLLM:
    """Plays investigator and auditor. Returns one hallucinated URL to prove it is discarded."""

    def __init__(self):
        self.calls = []

    def complete_json(self, *, system, user, search_uses=0, max_tokens=2500):
        self.calls.append(system[:20])
        if "prepare material" in system:
            return LLMResult({"claims": [
                {"text": "The Eiffel Tower is located in Paris, France.", "checkable": True},
                {"text": "The Eiffel Tower was completed in 1950.", "checkable": True},
                {"text": "Paris is the most beautiful city.", "checkable": False},
            ], "inconsistencies": [{"severity": "high", "detail": "Document dates the tower to both 1889 and 1950."}]})
        if "adversarial auditor" in system:
            return LLMResult({"agrees": True, "issues": [], "sources": []})
        if "Paris, France" in user:
            return LLMResult({"checkable": True, "verdict": "SUPPORTED", "rationale": "Official sources agree.", "sources": [
                {"url": "https://www.toureiffel.paris/en", "title": "Official", "stance": "supports", "summary": "Located in Paris"},
                {"url": "https://www.britannica.com/topic/Eiffel-Tower-Paris", "title": "Britannica", "stance": "supports", "summary": "Paris"},
                {"url": "https://invented.example/fake", "title": "Invented", "stance": "supports", "summary": "x"}]},
                retrieved={"https://www.toureiffel.paris/en": "Official", "https://www.britannica.com/topic/Eiffel-Tower-Paris": "Britannica"})
        return LLMResult({"checkable": True, "verdict": "CONTRADICTED", "rationale": "Completed 1889.", "sources": [
            {"url": "https://www.britannica.com/topic/Eiffel-Tower-Paris", "title": "Britannica", "stance": "contradicts", "summary": "1889"},
            {"url": "https://whc.unesco.org/en/list/1", "title": "UNESCO", "stance": "contradicts", "summary": "1889"}]},
            retrieved={"https://www.britannica.com/topic/Eiffel-Tower-Paris": "B", "https://whc.unesco.org/en/list/1": "U"})


def test_extract_json_handles_prose_and_fences():
    assert extract_json('Sure!\n```json\n{"a": {"b": 1}}\n```') == {"a": {"b": 1}}


def test_no_document_audit_end_to_end(client):
    inv = client.post("/api/investigations", json={"title": "Eiffel Tower facts", "summary": "Check the tower claims"}).json()
    llm = FakeLLM()
    outcome = run_audit(inv["id"], llm)
    claims = client.get(f"/api/investigations/{inv['id']}/claims").json()
    assert len(claims) == 2  # the opinion was dropped at extraction
    by_text = {c["text"]: c for c in claims}
    good = by_text["The Eiffel Tower is located in Paris, France."]
    assert good["status"] == "VERIFIED" and good["confidence"] > 0
    assert all("invented" not in s["url"] for s in good["sources"])  # hallucinated URL dropped
    assert by_text["The Eiffel Tower was completed in 1950."]["status"] == "CONTRADICTED"
    assert outcome["decision"] == "HIGH_RISK"
    detail = client.get(f"/api/investigations/{inv['id']}").json()
    assert detail["status"] == "needs_review" and detail["findings"][0]["severity"] == "high"
    ledger = client.get("/api/audit/ledger").json()
    assert ledger["verified"] is True
    pdf = client.get(f"/api/investigations/{inv['id']}/passport.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_unretrieved_verdict_is_downgraded():
    class Blind:
        def complete_json(self, **kw):
            return LLMResult({"checkable": True, "verdict": "SUPPORTED", "rationale": "I recall this.", "sources": [
                {"url": "https://made.up/page", "stance": "supports", "title": "x", "summary": ""}]})
    result = auditor.verify_claim(Blind(), "Some claim that is plausible.", [])
    assert result["result"] == "UNVERIFIABLE" and result["confidence"] == 0


def test_model_only_provider_cannot_verify_from_memory():
    class ModelOnly:
        supports_web_search = False

        def __init__(self):
            self.calls = []

        def complete_json(self, **kwargs):
            self.calls.append(kwargs)
            return LLMResult({"checkable": True, "verdict": "SUPPORTED", "rationale": "I recall this.", "sources": [
                {"url": "https://made.up/page", "stance": "supports", "title": "x", "summary": ""}]})

    llm = ModelOnly()
    result = auditor.verify_claim(llm, "Some claim that is plausible.", [])
    assert result["result"] == "UNVERIFIABLE" and result["confidence"] == 0
    assert len(llm.calls) == 1
    assert llm.calls[0]["search_uses"] == 0
    assert "do not have web search" in llm.calls[0]["system"]


def test_model_only_single_uploaded_source_cannot_verify_claim():
    class ModelOnly:
        supports_web_search = False

        def complete_json(self, **kwargs):
            return LLMResult({
                "checkable": True,
                "verdict": "SUPPORTED",
                "rationale": "The provided document states the claim.",
                "sources": [{
                    "url": "provided:invoice",
                    "title": "invoice.pdf",
                    "stance": "supports",
                    "summary": "The invoice repeats the claim.",
                }],
            })

    result = auditor.verify_claim(
        ModelOnly(),
        "Invoice TEST-PRODUCT-001 lists a total of ₹99.00.",
        [("invoice", "invoice.pdf", "Invoice Number: TEST-PRODUCT-001. Total: ₹99.00.")],
    )

    assert result["result"] == "UNVERIFIABLE"
    assert result["status"] == "UNVERIFIED" and result["confidence"] == 0
    assert "cannot independently verify" in result["rationale"]


def test_offline_mode_abstains(client):
    inv = client.post("/api/investigations", json={"title": "Revenue grew 40% in 2023 according to the CEO."}).json()
    resp = client.post(f"/api/investigations/{inv['id']}/evaluate")
    assert resp.status_code == 202 and resp.json()["mode"] == "offline"
    claims = client.get(f"/api/investigations/{inv['id']}/claims").json()
    assert claims and all(c["status"] == "UNVERIFIED" and c["confidence"] == 0 for c in claims)


def test_simulation_and_config(client):
    inv = client.post("/api/investigations", json={"title": "Sim"}).json()
    client.post(f"/api/investigations/{inv['id']}/claims", json={"text": "A claim"})
    sim = client.post(f"/api/investigations/{inv['id']}/simulate", json={}).json()
    assert sim["decision"] == "INSUFFICIENT_EVIDENCE"
    assert client.get("/api/config").json()["aiConfigured"] is False
    assert client.get("/api/analytics/outcomes").status_code == 200
    assert client.get("/api/passports").status_code == 200
    assert client.get("/api/dashboard/analytics").status_code == 200


def test_nvidia_config_reports_model_only_capabilities(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "nvidia")
    monkeypatch.setenv("NVIDIA_API_KEY", "test-key")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    config = client.get("/api/config").json()
    assert config["aiConfigured"] is True
    assert config["provider"] == "nvidia"
    assert config["webSearchAvailable"] is False
    assert config["model"] == "nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_gemini_config_reports_search_grounding(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    config = client.get("/api/config").json()

    assert config["aiConfigured"] is True
    assert config["provider"] == "gemini"
    assert config["webSearchAvailable"] is True
    assert config["model"] == "gemini-3.6-flash"


def test_deepseek_config_reports_server_web_search(client, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-key")
    monkeypatch.delenv("TRUSTCHAIN_MODEL", raising=False)
    monkeypatch.delenv("DEEPSEEK_MODEL", raising=False)
    config = client.get("/api/config").json()

    assert config["aiConfigured"] is True
    assert config["provider"] == "deepseek"
    assert config["webSearchAvailable"] is True
    assert config["model"] == "deepseek-flash"


def test_upload_signals_and_delete(client):
    import io
    from docx import Document
    d = Document(); d.add_paragraph("The company was founded in 1998 in Chennai by Ravi Kumar."); buf = io.BytesIO(); d.save(buf)
    inv = client.post("/api/investigations", json={"title": "Upload"}).json()
    r = client.post(f"/api/investigations/{inv['id']}/documents", files={"file": ("a.docx", buf.getvalue())})
    assert r.status_code == 201
    assert client.post(f"/api/investigations/{inv['id']}/extract").json()["extracted"] >= 1
    assert client.delete(f"/api/investigations/{inv['id']}").status_code == 204
    assert all(i["id"] != inv["id"] for i in client.get("/api/investigations").json())
    assert client.get("/api/audit/ledger").json()["verified"] is True


def test_legacy_db_migrates(tmp_path):
    import sqlalchemy as sa
    from app.database import ensure_schema
    engine = sa.create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as c:  # schema and records of the first keyword-matching prototype
        c.execute(sa.text("create table investigations (id varchar(36) primary key, title varchar(240) not null, status varchar(40) not null, "
                          "decision varchar(60), created_at datetime not null default current_timestamp, summary varchar(2000))"))
        c.execute(sa.text("create table claims (id varchar(36) primary key, investigation_id varchar(36) not null, status varchar(50) not null, "
                          "text varchar(1000) not null, confidence integer not null, result varchar(50))"))
        c.execute(sa.text("insert into investigations (id, title, status, decision) values ('i1', 'Old', 'completed', 'LOW_RISK')"))
        c.execute(sa.text("insert into claims (id, investigation_id, status, text, confidence) values ('c1', 'i1', 'SUPPORTED', 'x', 90)"))
    ensure_schema(engine)
    with engine.connect() as c:
        assert c.execute(sa.text("select count(*) from claims where status='SUPPORTED'")).scalar() == 0
        assert c.execute(sa.text("select count(*) from investigations where decision='LOW_RISK'")).scalar() == 0
