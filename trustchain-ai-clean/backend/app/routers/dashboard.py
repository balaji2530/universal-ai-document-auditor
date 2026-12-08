from fastapi import APIRouter, Depends
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Claim, Investigation
from app.schemas import DashboardAnalytics, RecentInvestigation

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


def count_rows(db: Session, statement) -> int:
    return int(db.scalar(statement) or 0)


@router.get("/analytics", response_model=DashboardAnalytics)
def dashboard_analytics(db: Session = Depends(get_db)) -> DashboardAnalytics:
    total_investigations = count_rows(
        db, select(func.count()).select_from(Investigation).where(Investigation.status != "archived")
    )
    claims_evaluated = count_rows(
        db, select(func.count()).select_from(Claim).where(Claim.checked_at.is_not(None))
    )
    supported_claims = count_rows(
        db,
        select(func.count())
        .select_from(Claim)
        .where(Claim.status == "VERIFIED"),
    )
    contradictions = count_rows(
        db,
        select(func.count())
        .select_from(Claim)
        .where(Claim.status == "CONTRADICTED"),
    )
    high_risk = count_rows(
        db,
        select(func.count())
        .select_from(Investigation)
        .where(Investigation.decision == "HIGH_RISK"),
    )
    pending_reviews = count_rows(
        db,
        select(func.count())
        .select_from(Investigation)
        .where(Investigation.status.in_(("pending", "needs_review"))),
    )

    recent_rows = db.execute(
        select(
            Investigation.id,
            Investigation.title,
            Investigation.status,
            Investigation.decision,
            Investigation.created_at,
            func.count(Claim.id).label("claim_count"),
        )
        .outerjoin(Claim, Claim.investigation_id == Investigation.id)
        .where(Investigation.status != "archived")
        .group_by(Investigation.id)
        .order_by(Investigation.created_at.desc())
        .limit(5)
    ).all()
    recent = [
        RecentInvestigation(
            id=row.id,
            title=row.title,
            status=row.status,
            decision=row.decision,
            createdAt=row.created_at,
            claimCount=row.claim_count,
        )
        for row in recent_rows
    ]

    # Build a compact, real-data trend for the dashboard. Missing days are zero,
    # and no sample values are introduced.
    today = datetime.now(timezone.utc).date()
    since = today - timedelta(days=6)
    created_rows = db.scalars(
        select(Investigation.created_at).where(
            Investigation.created_at >= datetime(since.year, since.month, since.day)
        )
    ).all()
    daily_counts: dict[str, int] = {}
    for created_at in created_rows:
        day = created_at.date().isoformat()
        daily_counts[day] = daily_counts.get(day, 0) + 1
    activity = [
        {"date": (since + timedelta(days=offset)).isoformat(), "investigations": daily_counts.get((since + timedelta(days=offset)).isoformat(), 0)}
        for offset in range(7)
    ]
    decision_rows = db.execute(
        select(Investigation.decision, func.count())
        .where(Investigation.decision.is_not(None), Investigation.status != "archived")
        .group_by(Investigation.decision)
    ).all()

    return DashboardAnalytics(
        totalInvestigations=total_investigations,
        claimsEvaluated=claims_evaluated,
        supportedClaims=supported_claims,
        contradictions=contradictions,
        highRiskInvestigations=high_risk,
        pendingReviews=pending_reviews,
        recentInvestigations=recent,
        activity=activity,
        decisions=[{"decision": decision, "count": count} for decision, count in decision_rows],
    )
