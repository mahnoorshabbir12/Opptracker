"""Google Calendar service-account integration for all-day reminder events."""

from datetime import date, timedelta
import json
from typing import Any

from app.config import get_settings

EVENT_OFFSETS_DAYS = (7, 3, 1, 0)


def build_proposed_events(title: str, deadline: date, url: str) -> list[dict[str, Any]]:
    """Build the 4 all-day calendar events: 7, 3, 1 days before, and on the deadline."""
    events: list[dict[str, Any]] = []
    for offset in EVENT_OFFSETS_DAYS:
        event_date = deadline - timedelta(days=offset)
        label = "DEADLINE TODAY" if offset == 0 else f"In {offset} day{'s' if offset != 1 else ''}"
        events.append(
            {
                "summary": f"[OppTracker] {title} — {label}",
                "date": event_date.isoformat(),
                "offset_days": offset,
                "description": f"Opportunity deadline: {deadline.isoformat()}\nLink: {url}",
            }
        )
    return events


def create_all_day_events(
    proposed_events: list[dict[str, Any]],
    existing_event_ids: list[str] | None = None,
    calendar_client: Any | None = None,
    calendar_id: str | None = None,
) -> list[str]:
    """Create all-day events in the user's assigned calendar idempotently.

    - Never falls back to a global/env calendar ID; no ID means no events.
    - Never sets per-event reminder overrides (they belong to the service account).
    - Skips creation for events already stored in `existing_event_ids` so retries never duplicate.
    """
    existing = list(existing_event_ids or [])
    if len(existing) >= len(proposed_events):
        return existing

    target_calendar_id = (calendar_id or "").strip()
    if not target_calendar_id:
        raise RuntimeError("No calendar ID is assigned to this user; refusing to create events.")

    service = calendar_client
    if service is None:
        settings = get_settings()
        if not settings.google_service_account_json:
            raise RuntimeError("GOOGLE_SERVICE_ACCOUNT_JSON must be configured.")
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        info = json.loads(settings.google_service_account_json)
        credentials = service_account.Credentials.from_service_account_info(
            info,
            scopes=["https://www.googleapis.com/auth/calendar.events"],
        )
        service = build("calendar", "v3", credentials=credentials, cache_discovery=False)

    created_ids = list(existing)
    for event in proposed_events[len(existing) :]:
        start_date = date.fromisoformat(event["date"])
        end_date = start_date + timedelta(days=1)
        body = {
            "summary": event["summary"],
            "description": event.get("description", ""),
            "start": {"date": start_date.isoformat()},
            "end": {"date": end_date.isoformat()},
            # Rely on OppTracker calendar default notifications, never per-event overrides.
            "reminders": {"useDefault": True},
        }
        created = service.events().insert(calendarId=target_calendar_id, body=body).execute()
        created_ids.append(str(created["id"]))

    return created_ids
