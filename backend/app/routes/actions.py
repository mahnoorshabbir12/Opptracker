from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import get_session_payload, require_auth
from app.db import get_db
from app.models import Action, Opportunity
from app.schemas import ActionDecisionRequest, ActionResponse
from app.services.approval_graph import resume_approval_thread
from app.services.calendar_service import create_all_day_events

router = APIRouter(
    prefix="/api",
    tags=["actions"],
    dependencies=[Depends(require_auth)],
)


def _session_user_id(request: Request) -> str | None:
    payload = get_session_payload(request) or {}
    uid = payload.get("user_id")
    return str(uid) if uid else None


def _to_response(action: Action) -> ActionResponse:
    opp = action.opportunity
    return ActionResponse(
        id=action.id,
        opportunity_id=action.opportunity_id,
        opportunity_title=opp.title if opp else None,
        opportunity_url=opp.url if opp else None,
        proposed_events=list(action.proposed_events or []),
        note=action.note or "",
        state=action.state,
        thread_id=action.thread_id,
        calendar_event_ids=list(action.calendar_event_ids or []),
        updated_at=action.updated_at,
    )


@router.get("/actions")
def list_actions(request: Request, db: Session = Depends(get_db)) -> dict:
    user_id = _session_user_id(request)
    query = db.query(Action).join(Opportunity, Action.opportunity_id == Opportunity.id)
    if user_id is None:
        query = query.filter(Opportunity.user_id.is_(None))
    else:
        query = query.filter(Opportunity.user_id == user_id)
    actions = query.order_by(Action.created_at.desc()).all()
    return {"data": {"items": [_to_response(a).model_dump(mode="json") for a in actions]}}


@router.post("/actions/{action_id}/decision")
def decide_action(
    action_id: str,
    payload: ActionDecisionRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    query = (
        db.query(Action)
        .join(Opportunity, Action.opportunity_id == Opportunity.id)
        .filter(Action.id == action_id)
    )
    if user_id is None:
        query = query.filter(Opportunity.user_id.is_(None))
    else:
        query = query.filter(Opportunity.user_id == user_id)
    action = query.first()
    if action is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Action not found")

    if action.state == "rejected" and payload.decision == "reject":
        return {"data": _to_response(action).model_dump(mode="json")}

    updated_note = payload.note if payload.note is not None else action.note
    updated_events = (
        [e.model_dump(mode="json") for e in payload.proposed_events]
        if payload.proposed_events is not None
        else list(action.proposed_events or [])
    )

    # Resume paused LangGraph approval thread when present
    if action.thread_id:
        try:
            resume_approval_thread(
                thread_id=action.thread_id,
                decision=payload.decision,
                note=updated_note,
                proposed_events=updated_events,
            )
        except Exception:
            # Keep DB state authoritative if thread was already resumed or in-memory reset
            pass

    action.note = updated_note
    action.proposed_events = updated_events

    if payload.decision == "reject":
        action.state = "rejected"
        db.commit()
        db.refresh(action)
        return {"data": _to_response(action).model_dump(mode="json")}

    # Approve or edit → create 4 all-day events idempotently (never duplicates!)
    try:
        event_ids = create_all_day_events(
            proposed_events=updated_events,
            existing_event_ids=list(action.calendar_event_ids or []),
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Calendar sync failed: {exc}",
        ) from exc

    action.calendar_event_ids = event_ids
    action.state = "edited" if payload.decision == "edit" else "approved"
    db.commit()
    db.refresh(action)
    return {"data": _to_response(action).model_dump(mode="json")}


def ensure_pending_action_for_opportunity(db: Session, opp: Opportunity) -> Action | None:
    """Create a pending approval Action with 4 proposed events if accepted & has deadline."""
    if opp.deadline is None:
        return None
    existing = db.query(Action).filter(Action.opportunity_id == opp.id).first()
    if existing is not None:
        return existing

    from app.services.approval_graph import start_approval_thread
    from app.services.calendar_service import build_proposed_events

    proposed = build_proposed_events(title=opp.title, deadline=opp.deadline, url=opp.url)
    note = f"Review required documents before {opp.deadline.isoformat()}."
    thread_id = f"opp-{opp.id}"

    action = Action(
        opportunity_id=opp.id,
        proposed_events=proposed,
        note=note,
        state="pending",
        thread_id=thread_id,
        calendar_event_ids=[],
    )
    db.add(action)
    db.flush()

    start_approval_thread(
        thread_id=thread_id,
        action_id=action.id,
        opportunity_id=opp.id,
        title=opp.title,
        url=opp.url,
        deadline=opp.deadline.isoformat(),
        proposed_events=proposed,
        note=note,
    )
    return action
