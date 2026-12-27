import hmac
from datetime import datetime, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.models import RunLog, User
from app.services.daily_runner import execute_daily_run, find_active_run

router = APIRouter(prefix="/internal", tags=["internal"])


def _verify_cron_secret(x_cron_secret: str | None = Header(default=None, alias="X-Cron-Secret")) -> None:
    expected = get_settings().cron_secret
    if not x_cron_secret or not hmac.compare_digest(x_cron_secret, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid cron secret",
        )


def _run_daily_in_background(run_id: str, user_id: str) -> None:
    db = SessionLocal()
    try:
        execute_daily_run(db, run_id, user_id=user_id)
    finally:
        db.close()


@router.post(
    "/daily",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(_verify_cron_secret)],
)
def trigger_daily_run(
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> dict:
    """Schedule one isolated discovery run per active real account (never demo)."""
    active = find_active_run(db)
    if active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"A daily run is already active (id={active.id}).",
        )

    users = (
        db.query(User)
        .filter(User.is_active.is_(True), User.role.in_(("owner", "user")))
        .order_by(User.created_at.asc())
        .all()
    )
    if not users:
        return {"data": {"status": "idle", "run_ids": [], "accounts": []}}

    runs: list[RunLog] = []
    for user in users:
        run = RunLog(
            user_id=user.id,
            trigger="scheduled",
            started_at=datetime.now(timezone.utc),
            finished_at=None,
            found=0,
            added=0,
            errors=[],
        )
        db.add(run)
        runs.append(run)
    db.commit()
    for run in runs:
        db.refresh(run)

    for run in runs:
        background_tasks.add_task(_run_daily_in_background, run.id, run.user_id)

    return {
        "data": {
            "status": "running",
            "run_ids": [run.id for run in runs],
            "accounts": [{"run_id": run.id, "user_id": run.user_id} for run in runs],
        }
    }


@router.get("/daily/status", dependencies=[Depends(_verify_cron_secret)])
def get_daily_status(db: Session = Depends(get_db)) -> dict:
    active = find_active_run(db)
    latest = db.query(RunLog).order_by(RunLog.started_at.desc()).first()
    if latest is None:
        return {"data": {"status": "idle", "run": None, "runs": []}}

    runs = db.query(RunLog).order_by(RunLog.started_at.desc()).limit(20).all()
    state = "running" if active is not None else (latest.status if latest.finished_at else "dead")
    return {
        "data": {
            "status": state,
            "run": {
                "id": latest.id,
                "user_id": latest.user_id,
                "started_at": latest.started_at.isoformat(),
                "finished_at": latest.finished_at.isoformat() if latest.finished_at else None,
                "found": latest.found,
                "added": latest.added,
                "errors": list(latest.errors or []),
            },
            "runs": [
                {
                    "id": r.id,
                    "user_id": r.user_id,
                    "status": "running" if active and active.id == r.id else r.status,
                    "searches_used": r.searches_used,
                    "started_at": r.started_at.isoformat(),
                    "finished_at": r.finished_at.isoformat() if r.finished_at else None,
                    "found": r.found,
                    "added": r.added,
                    "errors": list(r.errors or []),
                }
                for r in runs
            ],
        }
    }
