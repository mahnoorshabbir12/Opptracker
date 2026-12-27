from datetime import date, datetime, timezone

from app.models import Opportunity, Profile, RunLog
from app.schemas import ExtractedOpportunity
from app.services.daily_runner import execute_daily_run
from app.services.discovery_graph import DiscoveryContext, build_discovery_graph
from tests.helpers import make_owner


def test_discovery_graph_has_coordinator_and_seven_specialists(db_session):
    owner = make_owner(db_session)
    profile = Profile(
        user_id=owner.id,
        degree="Bachelor's",
        semester=5,
        nationality="Pakistani",
        skills=["Python"],
        interests=["AI"],
        target_countries=["Switzerland"],
        documents_ready=[],
    )
    run = RunLog(user_id=owner.id, started_at=datetime.now(timezone.utc), errors=[])
    db_session.add_all([profile, run])
    db_session.commit()

    context = DiscoveryContext(
        db=db_session,
        user_id=owner.id,
        run_id=run.id,
        search_fn=lambda _query: [],
        fetch_fn=lambda _url: "",
        extract_fn=lambda **_kwargs: None,
        max_searches=8,
        max_new_listings=20,
    )
    node_names = set(build_discovery_graph(context).get_graph().nodes)

    assert {
        "coordinator",
        "opportunity_scanner",
        "eligibility_filter",
        "priority_scoring",
        "document_readiness",
        "decision",
        "action",
        "follow_up_learning",
    } <= node_names


def test_discovery_graph_drops_clear_mismatch_and_stores_eligible_candidate(db_session):
    owner = make_owner(db_session)
    db_session.add(
        Profile(
            user_id=owner.id,
            degree="Bachelor's",
            semester=5,
            nationality="Pakistani",
            skills=["Python"],
            interests=["AI"],
            target_countries=["Switzerland"],
            documents_ready=[],
        )
    )
    run = RunLog(
        user_id=owner.id,
        trigger="manual",
        status="running",
        started_at=datetime.now(timezone.utc),
        errors=[],
    )
    db_session.add(run)
    db_session.commit()

    urls = [
        "https://example.org/us-only-fellowship",
        "https://example.org/open-research-fellowship",
    ]

    def fake_search(_query):
        return [{"url": url} for url in urls]

    def fake_extract(text, url):
        eligibility = {"nationalities": ["United States"]} if "us-only" in url else {}
        return ExtractedOpportunity(
            title="Open Research Fellowship 2027" if "open-" in url else "US Only Fellowship 2027",
            type="research",
            deadline=date(2027, 6, 1),
            eligibility=eligibility,
            required_docs=[],
            skills_interests=["Python", "AI"],
            url=url,
        )

    finished = execute_daily_run(
        db_session,
        run.id,
        user_id=owner.id,
        search_fn=fake_search,
        fetch_fn=lambda _url: "<html><body>Opportunity listing</body></html>",
        extract_fn=fake_extract,
    )

    opportunities = db_session.query(Opportunity).filter(Opportunity.user_id == owner.id).all()
    assert finished.status == "completed"
    assert finished.errors == []
    assert [opportunity.url for opportunity in opportunities] == [urls[1]]
    assert opportunities[0].status == "new"
