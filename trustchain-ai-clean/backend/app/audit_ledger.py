"""Append-only SHA-256 chain for newly recorded audit events."""

import hashlib
import json
import threading

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AuditEvent, AuditLedgerEntry

GENESIS = "0" * 64
_ledger_lock = threading.RLock()


def _digest(sequence: int, event: AuditEvent, previous_hash: str) -> str:
    payload = {
        "sequence": sequence,
        "eventId": event.id,
        "investigationId": event.investigation_id,
        "action": event.action,
        "details": event.details,
        "createdAt": event.created_at.isoformat() if event.created_at else None,
        "previousHash": previous_hash,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def append_event(db: Session, investigation_id: str | None, action: str, details: str) -> AuditEvent:
    """Add an event to the chain. The caller commits; use record_event to commit under the lock."""
    event = AuditEvent(investigation_id=investigation_id, action=action, details=details[:2000])
    db.add(event)
    db.flush()
    previous = db.scalar(select(AuditLedgerEntry).order_by(AuditLedgerEntry.sequence.desc()).limit(1))
    sequence = (previous.sequence if previous else 0) + 1
    previous_hash = previous.record_hash if previous else GENESIS
    db.refresh(event)  # make the DB timestamp available before hashing
    db.add(AuditLedgerEntry(
        sequence=sequence, event_id=event.id, previous_hash=previous_hash,
        record_hash=_digest(sequence, event, previous_hash),
    ))
    db.flush()
    return event


def record_event(db: Session, investigation_id: str | None, action: str, details: str) -> AuditEvent:
    """Append and commit atomically so concurrent audit workers cannot fork the chain."""
    with _ledger_lock:
        event = append_event(db, investigation_id, action, details)
        db.commit()
        return event


def verify_entries(entries: list[tuple[AuditLedgerEntry, AuditEvent]]) -> bool:
    expected_previous = GENESIS
    for ledger, event in entries:
        if ledger.previous_hash != expected_previous:
            return False
        if ledger.record_hash != _digest(ledger.sequence, event, expected_previous):
            return False
        expected_previous = ledger.record_hash
    return True
