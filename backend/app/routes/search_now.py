from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from app.auth import get_session_payload, require_auth
from app.db import SessionLocal, get_db
from app.models import RunLog
from app.services.daily_runner import (
    MAX_SEARCHES_PER_DAY,
    execute_daily_run,
    find_active_run,
    get_daily_searches_used,
    get_manual_cooldown_seconds,
)

router = APIRouter(
    prefix="/api",
    tags=["search-now"],
    dependencies=[Depends(require_auth)],
)


def _session_user_id(request: Request) -> str | None:
    payload = get_session_payload(request) or {}
    uid = payload.get("user_id")
    return str(uid) if uid else None


def _run_manual_in_background(run_id: str, user_id: str | None = None) -> None:
    db = SessionLocal()
    try:
        execute_daily_run(db, run_id, user_id=user_id)
    finally:
        try:
            db.close()
        except Exception:
            pass


@router.post("/search-now", status_code=status.HTTP_202_ACCEPTED)
def trigger_search_now(
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    user_id = _session_user_id(request)
    active = find_active_run(db)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A search run is already active (id={active.id}).",
        )

    cooldown = get_manual_cooldown_seconds(db)
    if cooldown > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Search now is on cooldown. Try again in {cooldown} seconds.",
            headers={"Retry-After": str(cooldown)},
        )

    searches_used_today = get_daily_searches_used(db)
    if searches_used_today >= MAX_SEARCHES_PER_DAY:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily search quota reached ({searches_used_today}/{MAX_SEARCHES_PER_DAY}).",
        )

    run = RunLog(
        trigger="manual",
        status="running",
        searches_used=0,
        started_at=datetime.now(timezone.utc),
        finished_at=None,
        found=0,
        added=0,
        errors=[],
    )
    db.add(run)
    db.commit()
    db.refresh(run)

    background_tasks.add_task(_run_manual_in_background, run.id, user_id)
    return {"data": {"run_id": run.id, "status": "running", "trigger": "manual"}}


@router.get("/search-now/status")
def get_search_now_status(db: Session = Depends(get_db)) -> dict:
    active = find_active_run(db)
    latest = db.query(RunLog).order_by(RunLog.started_at.desc()).first()
    cooldown = get_manual_cooldown_seconds(db)
    searches_used_today = get_daily_searches_used(db)

    if latest is None:
        return {
            "data": {
                "status": "idle",
                "cooldown_seconds": cooldown,
                "daily_searches_used": searches_used_today,
                "daily_searches_limit": MAX_SEARCHES_PER_DAY,
                "run": None,
            }
        }

    state = "running" if active and active.id == latest.id else latest.status
    return {
        "data": {
            "status": state,
            "cooldown_seconds": cooldown,
            "daily_searches_used": searches_used_today,
            "daily_searches_limit": MAX_SEARCHES_PER_DAY,
            "run": {
                "id": latest.id,
                "trigger": latest.trigger,
                "status": state,
                "searches_used": latest.searches_used,
                "started_at": latest.started_at.isoformat(),
                "finished_at": latest.finished_at.isoformat() if latest.finished_at else None,
                "found": latest.found,
                "added": latest.added,
                "errors": list(latest.errors or []),
            },
        }
    }
