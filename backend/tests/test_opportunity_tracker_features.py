from datetime import date, timedelta

from app.models import Opportunity
from tests.helpers import OWNER_EMAIL, OWNER_PASSWORD, login, make_owner


def test_favorites_application_stage_and_notes_persist_per_opportunity(client, db_session):
    owner = make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    opportunity = Opportunity(
        user_id=owner.id,
        url="https://example.org/tracker-feature-test",
        title="Research Fellowship",
        type="research",
        deadline=date.today() + timedelta(days=30),
        eligibility={},
        required_docs=[],
        status="accepted",
    )
    db_session.add(opportunity)
    db_session.commit()

    response = client.patch(
        f"/api/opportunities/{opportunity.id}",
        json={
            "is_favorite": True,
            "application_stage": "preparing",
            "notes": "Ask the department about recommendation letters.",
        },
    )

    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["is_favorite"] is True
    assert data["application_stage"] == "preparing"
    assert data["notes"] == "Ask the department about recommendation letters."

    refreshed = client.get("/api/opportunities").json()["data"]["items"][0]
    assert refreshed["is_favorite"] is True
    assert refreshed["application_stage"] == "preparing"
    assert refreshed["notes"] == data["notes"]


def test_application_notes_are_bounded_and_stage_is_validated(client, db_session):
    owner = make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)
    opportunity = Opportunity(
        user_id=owner.id,
        url="https://example.org/tracker-validation-test",
        title="Student Programme",
        type="internship",
        deadline=date.today() + timedelta(days=30),
        eligibility={},
        required_docs=[],
        status="new",
    )
    db_session.add(opportunity)
    db_session.commit()

    too_long = client.patch(
        f"/api/opportunities/{opportunity.id}",
        json={"notes": "x" * 2001},
    )
    invalid_stage = client.patch(
        f"/api/opportunities/{opportunity.id}",
        json={"application_stage": "unknown"},
    )

    assert too_long.status_code == 422
    assert invalid_stage.status_code == 422
