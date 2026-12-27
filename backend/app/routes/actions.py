from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.bootstrap import get_or_create_profile
from app.db import get_db
from app.models import Action, Opportunity, User
from app.schemas import ActionDecisionRequest, ActionResponse
from app.services.approval_graph import resume_approval_thread
from app.services.calendar_service import create_all_day_events

router = APIRouter(
    prefix="/api",
    tags=["actions"],
    dependencies=[Depends(get_current_user)],
)


def _thread_id_for(user_id: str, opp_id: str) -> str:
    return f"user-{user_id}:opp-{opp_id}"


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
def list_actions(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    actions = (
        db.query(Action)
        .join(Opportunity, Action.opportunity_id == Opportunity.id)
        .filter(Action.user_id == current_user.id, Opportunity.user_id == current_user.id)
        .order_by(Action.created_at.desc())
        .all()
    )
    return {"data": {"items": [_to_response(a).model_dump(mode="json") for a in actions]}}


@router.post("/actions/{action_id}/decision")
def decide_action(
    action_id: str,
    payload: ActionDecisionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    action = (
        db.query(Action)
        .join(Opportunity, Action.opportunity_id == Opportunity.id)
        .filter(
            Action.id == action_id,
            Action.user_id == current_user.id,
            Opportunity.user_id == current_user.id,
        )
        .first()
    )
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

    profile = get_or_create_profile(db, current_user.id)
    calendar_id = (profile.calendar_id or "").strip()
    if payload.decision != "reject" and not calendar_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No calendar ID is set for your account. Ask the owner to assign one before approving.",
        )

    expected_thread = _thread_id_for(current_user.id, action.opportunity_id)
    if action.thread_id:
        if action.thread_id != expected_thread:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Thread ownership mismatch")
        try:
            resume_approval_thread(
                user_id=current_user.id,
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

    try:
        event_ids = create_all_day_events(
            proposed_events=updated_events,
            existing_event_ids=list(action.calendar_event_ids or []),
            calendar_id=calendar_id,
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


def ensure_pending_action_for_opportunity(db: Session, user: User, opp: Opportunity) -> Action | None:
    """Create a pending approval Action with 4 proposed events if accepted & has deadline."""
    if opp.deadline is None:
        return None
    existing = (
        db.query(Action)
        .filter(Action.user_id == user.id, Action.opportunity_id == opp.id)
        .first()
    )
    if existing is not None:
        return existing

    from app.services.approval_graph import start_approval_thread
    from app.services.calendar_service import build_proposed_events

    proposed = build_proposed_events(title=opp.title, deadline=opp.deadline, url=opp.url)
    note = f"Review required documents before {opp.deadline.isoformat()}."
    thread_id = _thread_id_for(user.id, opp.id)

    action = Action(
        user_id=user.id,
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
        user_id=user.id,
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
