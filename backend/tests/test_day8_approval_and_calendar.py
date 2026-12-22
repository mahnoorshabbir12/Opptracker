"""Tests for Day 8: LangGraph interrupt() approval pause and idempotent Google Calendar events."""

from datetime import date

from langgraph.checkpoint.memory import InMemorySaver

from app.models import Action, Opportunity
from app.services.approval_graph import resume_approval_thread, start_approval_thread
from app.services.calendar_service import build_proposed_events, create_all_day_events


class _FakeEventsResource:
    def __init__(self):
        self.inserted: list[dict] = []

    def insert(self, calendarId, body):
        idx = len(self.inserted) + 1
        record = {"id": f"evt-{idx}", "calendarId": calendarId, "body": body}
        self.inserted.append(record)

        class _Exec:
            def execute(self_inner):
                return {"id": record["id"]}

        return _Exec()


class _FakeCalendarClient:
    def __init__(self):
        self.events_resource = _FakeEventsResource()

    def events(self):
        return self.events_resource


def _login(client) -> None:
    assert client.post("/api/login", json={"password": "test-secret-pass"}).status_code == 200


def test_build_proposed_events_creates_four_all_day_offsets():
    events = build_proposed_events(
        title="DAAD Fellowship",
        deadline=date(2027, 2, 10),
        url="https://example.org/daad",
    )
    assert len(events) == 4
    assert [e["date"] for e in events] == [
        "2027-02-03",
        "2027-02-07",
        "2027-02-09",
        "2027-02-10",
    ]


def test_calendar_creation_is_idempotent_and_uses_default_reminders():
    fake = _FakeCalendarClient()
    events = build_proposed_events("CERN", date(2027, 3, 1), "https://example.org/cern")

    ids_first = create_all_day_events(events, existing_event_ids=[], calendar_client=fake)
    assert len(ids_first) == 4
    assert len(fake.events_resource.inserted) == 4
    # Must rely on calendar defaults, never per-event overrides
    assert fake.events_resource.inserted[0]["body"]["reminders"] == {"useDefault": True}

    # Retry with stored IDs must NOT insert duplicates
    ids_second = create_all_day_events(events, existing_event_ids=ids_first, calendar_client=fake)
    assert ids_second == ids_first
    assert len(fake.events_resource.inserted) == 4


def test_langgraph_approval_interrupt_and_resume():
    saver = InMemorySaver()
    events = build_proposed_events("MITACS", date(2027, 4, 15), "https://example.org/mitacs")

    paused = start_approval_thread(
        thread_id="thread-test-1",
        action_id="act-1",
        opportunity_id="opp-1",
        title="MITACS",
        url="https://example.org/mitacs",
        deadline="2027-04-15",
        proposed_events=events,
        note="Get transcript",
        checkpointer=saver,
    )
    assert "__interrupt__" in paused

    resumed = resume_approval_thread(
        thread_id="thread-test-1",
        decision="approve",
        note="Get transcript + SOP",
        checkpointer=saver,
    )
    assert resumed["approved"] is True
    assert resumed["decision"] == "approve"
    assert resumed["note"] == "Get transcript + SOP"


def test_action_approve_creates_4_events_once_and_reject_creates_none(client, db_session, monkeypatch):
    _login(client)
    fake_cal = _FakeCalendarClient()

    import app.routes.actions as action_routes

    def _mock_create(proposed_events, existing_event_ids=None, calendar_client=None):
        return create_all_day_events(
            proposed_events,
            existing_event_ids=existing_event_ids,
            calendar_client=fake_cal,
        )

    monkeypatch.setattr(action_routes, "create_all_day_events", _mock_create)

    opp_approve = Opportunity(
        url="https://example.org/approve-me",
        title="Approve Me Fellowship",
        type="scholarship",
        deadline=date(2027, 5, 1),
        eligibility={},
        required_docs=["CV"],
        status="new",
    )
    opp_reject = Opportunity(
        url="https://example.org/reject-me",
        title="Reject Me Internship",
        type="internship",
        deadline=date(2027, 5, 10),
        eligibility={},
        required_docs=["CV"],
        status="new",
    )
    db_session.add_all([opp_approve, opp_reject])
    db_session.commit()

    # Accepting creates pending action proposals
    assert client.patch(f"/api/opportunities/{opp_approve.id}", json={"status": "accepted"}).status_code == 200
    assert client.patch(f"/api/opportunities/{opp_reject.id}", json={"status": "accepted"}).status_code == 200

    items = client.get("/api/actions").json()["data"]["items"]
    assert len(items) == 2
    by_opp = {a["opportunity_id"]: a for a in items}

    # Approve creates 4 events once
    res1 = client.post(f"/api/actions/{by_opp[opp_approve.id]['id']}/decision", json={"decision": "approve"})
    assert res1.status_code == 200
    assert res1.json()["data"]["state"] == "approved"
    assert len(res1.json()["data"]["calendar_event_ids"]) == 4
    assert len(fake_cal.events_resource.inserted) == 4

    # Re-approving does not duplicate
    res2 = client.post(f"/api/actions/{by_opp[opp_approve.id]['id']}/decision", json={"decision": "approve"})
    assert res2.status_code == 200
    assert len(fake_cal.events_resource.inserted) == 4

    # Reject creates 0 events and saves rejection
    rej = client.post(f"/api/actions/{by_opp[opp_reject.id]['id']}/decision", json={"decision": "reject"})
    assert rej.status_code == 200
    assert rej.json()["data"]["state"] == "rejected"
    assert rej.json()["data"]["calendar_event_ids"] == []
    assert len(fake_cal.events_resource.inserted) == 4
