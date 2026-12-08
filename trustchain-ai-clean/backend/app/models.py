from datetime import datetime
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


class Investigation(Base):
    __tablename__ = "investigations"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending")
    decision: Mapped[str | None] = mapped_column(String(60), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    summary: Mapped[str | None] = mapped_column(String(2000), nullable=True)
    # JSON list of {kind, severity, detail}: file-integrity signals and internal inconsistencies.
    findings: Mapped[str | None] = mapped_column(Text, nullable=True)
    audit_mode: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # JSON report from the multi-agent invoice audit (see services/invoice_audit.py).
    invoice_report: Mapped[str | None] = mapped_column(Text, nullable=True)
    claims: Mapped[list["Claim"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    evidence: Mapped[list["Evidence"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    audit_events: Mapped[list["AuditEvent"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )
    passports: Mapped[list["TrustPassport"]] = relationship(
        back_populates="investigation", cascade="all, delete-orphan"
    )


class Claim(Base):
    __tablename__ = "claims"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="UNVERIFIED")
    text: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    confidence: Mapped[int] = mapped_column(nullable=False, default=0)
    result: Mapped[str | None] = mapped_column(String(50), nullable=True)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    sources: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list
    issues: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON list from the adversarial auditor
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    investigation: Mapped[Investigation] = relationship(back_populates="claims")


class Evidence(Base):
    __tablename__ = "evidence"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    source_type: Mapped[str] = mapped_column(String(50), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    reliability: Mapped[str] = mapped_column(String(30), nullable=False, default="UNASSESSED")
    file_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    file_ext: Mapped[str | None] = mapped_column(String(10), nullable=True)
    pages_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # per-page text / OCR boxes
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    investigation: Mapped[Investigation] = relationship(back_populates="evidence")


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    investigation_id: Mapped[str | None] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), nullable=True, index=True
    )
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    details: Mapped[str] = mapped_column(String(2000), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    investigation: Mapped[Investigation | None] = relationship(back_populates="audit_events")


class AuditLedgerEntry(Base):
    __tablename__ = "audit_ledger_entries"

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_id: Mapped[str] = mapped_column(ForeignKey("audit_events.id", ondelete="CASCADE"), unique=True, nullable=False)
    previous_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    record_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class TrustPassport(Base):
    __tablename__ = "trust_passports"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid4())
    )
    investigation_id: Mapped[str] = mapped_column(
        ForeignKey("investigations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    score: Mapped[int] = mapped_column(nullable=False, default=0)
    verdict: Mapped[str] = mapped_column(String(60), nullable=False)
    breakdown: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON from investigation_outcome
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    investigation: Mapped[Investigation] = relationship(back_populates="passports")
