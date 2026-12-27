from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import RunLog, User
from app.services.daily_runner import (
    MAX_SEARCHES_PER_RUN,
    execute_daily_run,
    find_active_run,
    get_daily_searches_used,
    get_manual_cooldown_seconds,
    get_remaining_daily_searches,
    per_user_search_limit,
)

router = APIRouter(
    prefix="/api",
    tags=["search-now"],
    dependencies=[Depends(get_current_user)],
)


def _run_manual_in_background(run_id: str, user_id: str) -> None:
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
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    active = find_active_run(db)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A search run is already active (id={active.id}).",
        )

    cooldown = get_manual_cooldown_seconds(db, user_id=current_user.id)
    if cooldown > 0:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Search now is on cooldown. Try again in {cooldown} seconds.",
            headers={"Retry-After": str(cooldown)},
        )

    user_limit = per_user_search_limit(db, current_user.id)
    user_used = get_daily_searches_used(db, user_id=current_user.id)
    global_used = get_daily_searches_used(db)
    if user_used >= user_limit or global_used >= settings.global_daily_search_limit:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Daily search quota reached (user: {user_used}/{user_limit}, global: {global_used}/{settings.global_daily_search_limit}).",
        )

    run = RunLog(
        user_id=current_user.id,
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

    background_tasks.add_task(_run_manual_in_background, run.id, current_user.id)
    return {"data": {"run_id": run.id, "status": "running", "trigger": "manual"}}


@router.get("/search-now/status")
def get_search_now_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    active = find_active_run(db)
    latest = (
        db.query(RunLog)
        .filter(RunLog.user_id == current_user.id)
        .order_by(RunLog.started_at.desc())
        .first()
    )
    cooldown = get_manual_cooldown_seconds(db, user_id=current_user.id)
    user_used = get_daily_searches_used(db, user_id=current_user.id)
    global_used = get_daily_searches_used(db)
    user_limit = per_user_search_limit(db, current_user.id)

    if latest is None:
        return {
            "data": {
                "status": "idle",
                "cooldown_seconds": cooldown,
                "daily_searches_used": user_used,
                "daily_searches_limit": user_limit,
                "max_searches_per_run": MAX_SEARCHES_PER_RUN,
                "global_daily_searches_used": global_used,
                "global_daily_searches_limit": settings.global_daily_search_limit,
                "run": None,
            }
        }

    state = "running" if active and active.id == latest.id else latest.status
    return {
        "data": {
            "status": state,
            "cooldown_seconds": cooldown,
            "daily_searches_used": user_used,
            "daily_searches_limit": user_limit,
            "max_searches_per_run": MAX_SEARCHES_PER_RUN,
            "global_daily_searches_used": global_used,
            "global_daily_searches_limit": settings.global_daily_search_limit,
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
