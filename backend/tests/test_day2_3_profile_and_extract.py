"""Tests for Days 2-3: Profile CRUD, SSRF URL guard, HTML stripping, token limiter, and extraction."""

import json
import socket

import pytest

from app.models import Opportunity
from app.services.extractor import (
    DailyBudgetExhaustedError,
    TokenBudgetLimiter,
    extract_opportunity_from_text,
    strip_html_to_main_text,
)
from app.services.url_guard import UnsafeURLError, validate_public_url


def _login(client, db_session) -> None:
    from tests.helpers import OWNER_EMAIL, OWNER_PASSWORD, login, make_owner

    make_owner(db_session)
    login(client, OWNER_EMAIL, OWNER_PASSWORD)


def test_profile_requires_auth(client):
    assert client.get("/api/profile").status_code == 401
    assert client.put("/api/profile", json={"degree": "BS CS"}).status_code == 401


def test_profile_get_and_put_roundtrip(client, db_session):
    _login(client, db_session)

    initial = client.get("/api/profile")
    assert initial.status_code == 200
    assert initial.json()["data"]["degree"] == ""

    payload = {
        "degree": "BS Computer Science",
        "semester": 5,
        "cgpa": 3.72,
        "nationality": "Pakistan",
        "skills": ["Python", "python", "React", "FastAPI"],
        "interests": ["AI Systems", "Distributed Systems"],
        "target_countries": ["Germany", "UK"],
        "documents_ready": ["CV", "Transcript"],
    }
    updated = client.put("/api/profile", json=payload)
    assert updated.status_code == 200
    data = updated.json()["data"]
    assert data["degree"] == "BS Computer Science"
    assert data["skills"] == ["Python", "React", "FastAPI"]  # deduped case-insensitively
    assert data["cgpa"] == 3.72

    bad_cgpa = client.put("/api/profile", json={**payload, "cgpa": 4.9})
    assert bad_cgpa.status_code == 422


def test_url_guard_blocks_private_local_and_non_http(monkeypatch):
    with pytest.raises(UnsafeURLError):
        validate_public_url("file:///etc/passwd")
    with pytest.raises(UnsafeURLError):
        validate_public_url("http://localhost:8000/secret")
    with pytest.raises(UnsafeURLError):
        validate_public_url("http://127.0.0.1/admin")
    with pytest.raises(UnsafeURLError):
        validate_public_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(UnsafeURLError):
        validate_public_url("http://192.168.1.5/")

    def fake_public_dns(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_public_dns)
    assert validate_public_url("https://example.org/scholarship") == "https://example.org/scholarship"

    def fake_private_dns(*_args, **_kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 443))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_private_dns)
    with pytest.raises(UnsafeURLError):
        validate_public_url("https://evil.example/rebind")


def test_strip_html_prioritizes_key_passages():
    filler = "Random marketing blurb about campus coffee shops and weather. " * 250
    html = f"""
    <html>
      <head><style>.x {{ color: red; }}</style><script>alert(1)</script></head>
      <body>
        <nav>Home | About | Contact</nav>
        <h1>Summer AI Fellowship</h1>
        <p>{filler}</p>
        <p>Application deadline: 2027-02-15. Minimum CGPA: 3.3. Required documents: CV, transcript, SOP.</p>
        <footer>Copyright 2026</footer>
      </body>
    </html>
    """
    cleaned = strip_html_to_main_text(html, max_chars=2000)
    assert "alert(1)" not in cleaned
    assert "Copyright 2026" not in cleaned
    assert "Summer AI Fellowship" in cleaned
    assert "2027-02-15" in cleaned
    assert "CGPA: 3.3" in cleaned
    assert len(cleaned) <= 2000


def test_token_budget_limiter_blocks_when_daily_budget_exhausted():
    limiter = TokenBudgetLimiter(tokens_per_minute=1000, requests_per_minute=10, tokens_per_day=500)
    limiter.reserve(300)
    with pytest.raises(DailyBudgetExhaustedError):
        limiter.reserve(300)


def test_extract_opportunity_from_text_validates_pydantic_schema():
    def fake_llm(prompt, url, schema):
        assert "<PAGE_DATA>" in prompt
        return json.dumps(
            {
                "title": "DAAD Research Internship",
                "type": "internship",
                "deadline": "2027-01-31",
                "eligibility": {
                    "degrees": ["BS Computer Science"],
                    "min_cgpa": 3.0,
                    "nationalities": ["Pakistan"],
                    "country": "Germany",
                    "notes": None,
                },
                "required_docs": ["CV", "Transcript"],
                "skills_interests": ["Python", "AI"],
                "url": url,
            }
        )

    limiter = TokenBudgetLimiter(tokens_per_minute=10_000, requests_per_minute=10, tokens_per_day=10_000)
    extracted = extract_opportunity_from_text(
        text="DAAD Research Internship deadline 2027-01-31",
        url="https://example.org/daad",
        llm_caller=fake_llm,
        limiter=limiter,
    )
    assert extracted.title == "DAAD Research Internship"
    assert str(extracted.deadline) == "2027-01-31"
    assert extracted.eligibility.min_cgpa == 3.0


def test_post_opportunity_pasted_text_and_duplicate_skip(client, db_session, monkeypatch):
    _login(client, db_session)

    def fake_extract(text, url, llm_caller=None, limiter=None):
        from app.schemas import ExtractedOpportunity

        return ExtractedOpportunity(
            title="CERN Openlab Summer Student",
            type="internship",
            deadline="2027-02-01",
            eligibility={"degrees": ["BS"], "min_cgpa": 3.0, "country": "Switzerland"},
            required_docs=["CV", "Transcript"],
            skills_interests=["Python"],
            url=url,
        )

    import app.routes.opportunities as opp_routes

    monkeypatch.setattr(opp_routes, "extract_opportunity_from_text", fake_extract)

    res = client.post(
        "/api/opportunities",
        json={
            "url": "https://example.org/cern-openlab",
            "text": "CERN Openlab Summer Student Programme. Apply by 2027-02-01.",
        },
    )
    assert res.status_code == 201
    data = res.json()["data"]
    assert data["title"] == "CERN Openlab Summer Student"
    assert data["url"] == "https://example.org/cern-openlab"

    dup = client.post(
        "/api/opportunities",
        json={
            "url": "https://example.org/cern-openlab",
            "text": "Duplicate paste",
        },
    )
    assert dup.status_code == 409
