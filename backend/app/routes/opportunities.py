from datetime import date
import hashlib

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth import get_session_payload, require_auth
from app.db import get_db
from app.models import Opportunity, Profile, RunLog
from app.routes.profile import get_or_create_profile


def _session_user_id(request: Request) -> str | None:
    payload = get_session_payload(request) or {}
    uid = payload.get("user_id")
    return str(uid) if uid else None


def _scope_opps(query, user_id: str | None):
    if user_id is None:
        return query.filter(Opportunity.user_id.is_(None))
    return query.filter(Opportunity.user_id == user_id)
from app.schemas import OpportunityCreateRequest, OpportunityPatchRequest, OpportunityResponse
from app.services.extractor import (
    DailyBudgetExhaustedError,
    extract_opportunity_from_text,
    fetch_public_page,
    strip_html_to_main_text,
)
from app.services.pipeline import check_readiness, compute_days_left, evaluate_opportunity
from app.services.url_guard import UnsafeURLError

router = APIRouter(
    prefix="/api",
    tags=["opportunities"],
    dependencies=[Depends(require_auth)],
)


def _profile_to_dict(profile: Profile) -> dict:
    return {
        "degree": profile.degree,
        "semester": profile.semester,
        "cgpa": profile.cgpa,
        "nationality": profile.nationality,
        "skills": list(profile.skills or []),
        "interests": list(profile.interests or []),
        "target_countries": list(profile.target_countries or []),
        "documents_ready": list(profile.documents_ready or []),
    }


def _opp_to_response(opp: Opportunity, profile: Profile) -> OpportunityResponse:
    days_left = compute_days_left(opp.deadline)
    required_docs = list(opp.required_docs or [])
    missing_docs = check_readiness(required_docs, list(profile.documents_ready or []))
    if days_left is not None and days_left < 0:
        urgency = "closed"
    elif (days_left is not None and days_left <= 7) or missing_docs:
        urgency = "urgent"
    else:
        urgency = "watchlist"

    return OpportunityResponse(
        id=opp.id,
        url=opp.url,
        title=opp.title,
        type=opp.type,
        deadline=opp.deadline,
        days_left=days_left,
        eligibility=dict(opp.eligibility or {}),
        required_docs=required_docs,
        missing_docs=missing_docs,
        fit=opp.fit,
        score=opp.score,
        urgency=urgency,
        status=opp.status,
        updated_at=opp.updated_at,
    )


@router.get("/opportunities")
def list_opportunities(
    request: Request,
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    profile = get_or_create_profile(db, user_id=user_id)
    query = _scope_opps(db.query(Opportunity), user_id)
    if status_filter:
        query = query.filter(Opportunity.status == status_filter)
    opps = query.order_by(Opportunity.score.desc().nullslast(), Opportunity.deadline.asc().nullslast()).all()

    last_run = db.query(RunLog).order_by(RunLog.started_at.desc()).first()
    last_run_at = (
        (last_run.finished_at or last_run.started_at).isoformat() if last_run else None
    )

    return {
        "data": {
            "items": [_opp_to_response(opp, profile).model_dump(mode="json") for opp in opps],
            "last_run_at": last_run_at,
        }
    }


@router.post("/opportunities", status_code=status.HTTP_201_CREATED)
def create_opportunity(
    payload: OpportunityCreateRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    raw_url = (payload.url or "").strip()
    raw_text = (payload.text or "").strip()
    if not raw_url and not raw_text:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide either a listing URL or pasted listing text.",
        )

    # Fetch webpage text when URL is provided without pasted text
    if raw_url and not raw_text:
        try:
            html = fetch_public_page(raw_url)
        except UnsafeURLError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"Failed to fetch listing URL: {exc}",
            ) from exc
        raw_text = strip_html_to_main_text(html)

    canonical_url = raw_url or f"pasted://{hashlib.sha256(raw_text.encode('utf-8')).hexdigest()[:16]}"

    existing = _scope_opps(db.query(Opportunity).filter(Opportunity.url == canonical_url), user_id).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An opportunity with this URL already exists.",
        )

    try:
        extracted = extract_opportunity_from_text(text=raw_text, url=canonical_url)
    except DailyBudgetExhaustedError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Extraction failed: {exc}",
        ) from exc

    profile = get_or_create_profile(db, user_id=user_id)
    profile_dict = _profile_to_dict(profile)
    evaluated = evaluate_opportunity(
        deadline=extracted.deadline,
        eligibility_rules=extracted.eligibility.model_dump(mode="json"),
        required_docs=extracted.required_docs,
        opportunity_terms=extracted.skills_interests or [extracted.title, extracted.type],
        profile=profile_dict,
    )

    opp = Opportunity(
        user_id=user_id,
        url=canonical_url,
        title=extracted.title,
        type=extracted.type,
        deadline=extracted.deadline,
        eligibility=extracted.eligibility.model_dump(mode="json"),
        required_docs=extracted.required_docs,
        fit=evaluated["fit"],
        score=evaluated["score"],
        status=evaluated["status"],
    )
    db.add(opp)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An opportunity with this URL already exists.",
        )
    db.refresh(opp)

    return {"data": _opp_to_response(opp, profile).model_dump(mode="json")}


@router.patch("/opportunities/{opp_id}")
def patch_opportunity(
    opp_id: str,
    payload: OpportunityPatchRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    opp = _scope_opps(db.query(Opportunity).filter(Opportunity.id == opp_id), user_id).first()
    if opp is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Opportunity not found")

    if payload.clear_deadline:
        opp.deadline = None
    elif payload.deadline is not None:
        opp.deadline = payload.deadline

    if payload.status is not None:
        opp.status = payload.status

    profile = get_or_create_profile(db, user_id=user_id)
    evaluated = evaluate_opportunity(
        deadline=opp.deadline,
        eligibility_rules=dict(opp.eligibility or {}),
        required_docs=list(opp.required_docs or []),
        opportunity_terms=[opp.title, opp.type],
        profile=_profile_to_dict(profile),
        current_status=opp.status,
    )
    opp.fit = evaluated["fit"]
    opp.score = evaluated["score"]
    if payload.status is None:
        opp.status = evaluated["status"]

    db.commit()
    if payload.status == "accepted" and opp.deadline is not None:
        from app.routes.actions import ensure_pending_action_for_opportunity

        ensure_pending_action_for_opportunity(db, opp)
        db.commit()
    db.refresh(opp)
    return {"data": _opp_to_response(opp, profile).model_dump(mode="json")}
