"""Unit tests for v2.0.2 listing quality filters using real saved examples from Neon."""

from datetime import date, datetime, timezone

from app.models import Opportunity, Profile, RunLog
from app.schemas import ExtractedOpportunity
from app.services.daily_runner import (
    build_search_queries,
    execute_daily_run,
    is_excluded_source_url,
    is_single_opportunity_listing,
)


def test_excludes_social_video_forum_and_feed_urls():
    excluded = [
        "https://www.youtube.com/watch?v=T3J2E28_0zg",
        "https://youtu.be/T3J2E28_0zg",
        "https://www.instagram.com/reel/Dee94lAPEde",
        "https://www.facebook.com/skolar.edu/posts/-switzerland-is-calling",
        "https://www.linkedin.com/posts/findcollege-ai_international-internships",
        "https://www.careervillage.org/questions/1026504/fully-funded-scholarships",
        "https://fullyscholarships.com/exchange-programs/feed",
    ]
    for url in excluded:
        assert is_excluded_source_url(url) is True, f"Expected excluded: {url}"

    allowed = [
        "https://openlab.cern/applications-open-for-the-2027-cern-openlab-summer-student-programme",
        "https://jobs.standardchartered.com/job/Frankfurt-AI-Research-Internship-Programme",
        "https://jobs.smartrecruiters.com/CERN/744000012345",
    ]
    for url in allowed:
        assert is_excluded_source_url(url) is False, f"Expected allowed: {url}"


def test_is_single_opportunity_listing_rejects_real_roundups_and_keeps_specific():
    bad_examples = [
        (
            "https://fullyfundedscholarship.org/fully-funded-scholarships-computer-science-germany",
            "Fully Funded Scholarships for Computer Science in Germany",
        ),
        (
            "https://daadscholarship.com/switzerland-universities-scholarships-2027-for-international",
            "Switzerland Universities Scholarships 2027 For Bachelor",
        ),
        (
            "https://scholarshipclaude.com/blog/scholarships-in-switzerland",
            "Fully Funded Scholarships in Switzerland 2027 for International Students",
        ),
        (
            "https://www.iagora.com/work/en/internships/research/switzerland",
            "Research Internships in Switzerland",
        ),
        (
            "https://github.com/GreenyNg/research-opportunities",
            "AI & STEM Research Internship Deadlines & Master Tracker",
        ),
        (
            "https://www.youtube.com/watch?v=geCUbt4pHLw",
            "YouTube",
        ),
        (
            "https://www.instagram.com/reel/Dee94lAPEde",
            "Instagram Reel",
        ),
    ]
    for url, title in bad_examples:
        ok, reason = is_single_opportunity_listing(url, title)
        assert ok is False, f"Should reject roundup/social: {title} ({url}) got ok=True"
        assert reason is not None

    good_examples = [
        (
            "https://openlab.cern/applications-open-for-the-2027-cern-openlab-summer-student-programme",
            "Applications open for the 2027 CERN openlab Summer Student Programme – CERN openlab",
        ),
        (
            "https://jobs.standardchartered.com/job/Frankfurt-AI-Research-Internship-Programme",
            "AI Research Internship Programme Germany 2027",
        ),
    ]
    for url, title in good_examples:
        ok, _ = is_single_opportunity_listing(url, title)
        assert ok is True, f"Should keep specific opportunity: {title}"


def test_queries_target_2027_cycle(db_session):
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    profile = Profile(
        user_id=owner.id,
        degree="BS Computer Science",
        semester=5,
        nationality="Pakistan",
        skills=["Python"],
        interests=["AI"],
        target_countries=["Germany"],
        documents_ready=[],
    )
    queries = build_search_queries(profile)
    assert len(queries) == 8
    assert all("2027" in q for q in queries)


def test_execute_daily_run_skips_expired_and_roundups_and_keeps_missing_deadline_needs_review(db_session):
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    run = RunLog(
        user_id=owner.id,
        started_at=datetime.now(timezone.utc),
        status="running",
        found=0,
        added=0,
        errors=[],
    )
    db_session.add(run)
    db_session.commit()

    def fake_search(_query):
        return [
            {"url": "https://www.youtube.com/watch?v=abc123"},
            {"url": "https://example.org/expired-opp"},
            {"url": "https://example.org/roundup-opp"},
            {"url": "https://example.org/valid-no-deadline"},
        ]

    def fake_fetch(url):
        return f"<html><body><h1>Page {url}</h1></body></html>"

    def fake_extract(text, url):
        if "expired" in url:
            return ExtractedOpportunity(
                title="Max Planck Summer Internship 2026",
                type="internship",
                deadline=date(2025, 11, 1),
                eligibility={},
                required_docs=["CV"],
                skills_interests=["Python"],
                url=url,
            )
        if "roundup" in url:
            return ExtractedOpportunity(
                title="Fully Funded Scholarships in Switzerland 2027",
                type="scholarship",
                deadline=date(2027, 6, 1),
                eligibility={},
                required_docs=["CV"],
                skills_interests=["Python"],
                url=url,
            )
        return ExtractedOpportunity(
            title="ETH Summer Research Fellowship 2027",
            type="research",
            deadline=None,  # missing deadline → keep as needs_review, never guess
            eligibility={"country": "Switzerland"},
            required_docs=["CV"],
            skills_interests=["Python"],
            url=url,
        )

    finished = execute_daily_run(
        db_session,
        run.id,
        user_id=owner.id,
        search_fn=fake_search,
        fetch_fn=fake_fetch,
        extract_fn=fake_extract,
    )
    assert finished.status == "completed"
    opps = db_session.query(Opportunity).all()
    assert len(opps) == 1
    assert opps[0].url == "https://example.org/valid-no-deadline"
    assert opps[0].deadline is None
    assert opps[0].status == "needs_review"


def test_is_high_school_only_rejects_aimi_and_ucsc_and_keeps_university():
    from app.services.daily_runner import is_high_school_only

    hs_aimi, _ = is_high_school_only(
        "AIMI Summer Research Internship",
        {
            "degrees": ["High School"],
            "notes": "Students entering grades 9–12 in Fall 2027, must be older than 14.",
        },
    )
    assert hs_aimi is True

    hs_ucsc, _ = is_high_school_only(
        "UCSC AI Summer Academy",
        {
            "degrees": ["High School"],
            "notes": "Students entering grades 9–12 in Fall 2027; open to all nationalities.",
        },
    )
    assert hs_ucsc is True

    uni_eth, _ = is_high_school_only(
        "ETH Zurich Student Summer Research Fellowship 2027",
        {
            "degrees": ["Bachelor's", "Master's"],
            "notes": "Have completed two years of study by the start of the programme.",
        },
    )
    assert uni_eth is False


def test_feed_xml_excluded():
    assert (
        is_excluded_source_url(
            "https://zshah101.github.io/Automated-List-Of-Summer-2027-and-Fall-2026-Tech-Internships/feed.xml"
        )
        is True
    )


def test_deduplicate_eth_null_deadline_duplicates(db_session):
    from app.services.daily_runner import deduplicate_opportunities, normalize_programme_title
    from tests.helpers import make_owner

    owner = make_owner(db_session)
    t1 = "ETH Zurich Student Summer Research Fellowship 2027 — Paid Research in Switzerland"
    t2 = "ETH Student Summer Research Fellowship — Undergraduate in Computer Science"
    assert normalize_programme_title(t1) == normalize_programme_title(t2)

    o1 = Opportunity(
        user_id=owner.id,
        url="https://yatramap.codeyatranp.com/opportunities/eth-zurich-ssrf-2027-summer-research",
        title=t1,
        type="research",
        deadline=None,
        eligibility={"degrees": ["Undergraduate", "Graduate"]},
        required_docs=["CV"],
        status="needs_review",
    )
    o2 = Opportunity(
        user_id=owner.id,
        url="https://wigsat.org/programs/eth-student-summer-research-fellowship",
        title=t2,
        type="research",
        deadline=None,
        eligibility={"degrees": ["Bachelor's", "Master's"]},
        required_docs=["CV"],
        status="needs_review",
    )
    db_session.add_all([o1, o2])
    db_session.commit()

    merged = deduplicate_opportunities(db_session, user_id=owner.id)
    assert merged == 1
    assert db_session.query(Opportunity).count() == 1


def test_rejects_iagora_hub_and_search_result_pages():
    assert is_excluded_source_url("https://www.iagora.com/work/en/internships/research/switzerland") is True
    assert is_excluded_source_url("https://example.org/jobs") is True
    assert is_excluded_source_url("https://example.org/internships/") is True
    assert is_excluded_source_url("https://example.org/search") is True
    # Specific single job page must still be allowed
    assert is_excluded_source_url("https://www.qarera.com/job/3074295") is False


def test_work_rights_mismatch_marks_qarera_ineligible_and_unclear_stays_needs_review():
    from app.services.pipeline import check_eligibility, evaluate_opportunity

    profile = {
        "degree": "BS Computer Science",
        "semester": 5,
        "cgpa": 3.6,
        "nationality": "Pakistan",
        "skills": ["Python", "AI"],
        "interests": ["Research"],
        "target_countries": ["Germany"],
        "documents_ready": ["CV"],
    }

    # Real Qarera page rule: permanent legal right to work in Germany
    qarera = evaluate_opportunity(
        deadline=None,
        eligibility_rules={
            "degrees": ["Computer Science", "Artificial Intelligence", "Data Science", "Engineering"],
            "country": "Germany",
            "notes": "Penultimate year student, able to intern in June 2027, start full time July 2028, must have permanent legal right to work in Germany",
        },
        required_docs=["CV"],
        opportunity_terms=["Python", "AI"],
        profile=profile,
    )
    assert qarera["eligibility_result"].eligible is False
    assert qarera["status"] == "closed"  # hidden by default in Shortlist

    # Unclear wording without a specific country → keep needs_review
    unclear = check_eligibility(
        {"notes": "Must already be authorized to work locally; sponsorship unclear."},
        profile,
    )
    assert unclear.eligible is True
    assert unclear.needs_review is True


def test_rejects_scholarshipways_roundup_and_restricted_group_scholarships():
    from app.services.pipeline import check_eligibility

    assert is_excluded_source_url("https://scholarshipways.com/undergraduate-scholarships") is True
    assert (
        is_excluded_source_url(
            "https://www.scholarshipsads.com/search/scholarships-for-ghanaian-students-degree-undergraduate"
        )
        is True
    )

    profile = {
        "degree": "BS Computer Science",
        "semester": 5,
        "cgpa": 3.6,
        "nationality": "Pakistan",
        "skills": ["Python"],
        "interests": ["AI"],
        "target_countries": ["United States", "Germany"],
        "documents_ready": ["CV"],
    }
    res = check_eligibility(
        eligibility_rules={"degrees": ["Bachelor's"], "nationalities": [], "country": "United States"},
        profile=profile,
        title="Dr. Juan Andrade Jr. Scholarship for Young Hispanic Leaders",
    )
    assert res.eligible is False
    assert any("hispanic" in r.lower() for r in res.reasons)


