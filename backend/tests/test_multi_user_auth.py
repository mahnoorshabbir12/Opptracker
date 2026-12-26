"""Tests for multi-user signup, login, scrypt hashing, and strict per-user data isolation."""

from io import BytesIO

from pypdf import PdfWriter

from app.auth import hash_password, verify_password_hash


def _make_blank_pdf() -> bytes:
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = BytesIO()
    writer.write(buf)
    return buf.getvalue()


def test_scrypt_password_hashing_and_verification():
    h1 = hash_password("strong-pass-123")
    h2 = hash_password("strong-pass-123")
    assert h1 != h2  # unique random salt per hash
    assert h1.startswith("scrypt$")
    assert verify_password_hash("strong-pass-123", h1) is True
    assert verify_password_hash("wrong-pass-123", h1) is False


def test_signup_login_logout_and_duplicate_email(client):
    # Weak password rejected
    weak = client.post(
        "/api/signup",
        json={"name": "Alice", "email": "alice@example.com", "password": "short"},
    )
    assert weak.status_code == 422

    # Signup succeeds and sets session cookie
    res = client.post(
        "/api/signup",
        json={"name": "Alice", "email": "ALICE@Example.com", "password": "alice-password-1"},
    )
    assert res.status_code == 201
    user = res.json()["data"]["user"]
    assert user["email"] == "alice@example.com"
    assert user["name"] == "Alice"

    status_res = client.get("/api/auth-status").json()["data"]
    assert status_res["authenticated"] is True
    assert status_res["user"]["email"] == "alice@example.com"

    # Duplicate email returns 409
    dup = client.post(
        "/api/signup",
        json={"name": "Alice 2", "email": "alice@example.com", "password": "another-password-1"},
    )
    assert dup.status_code == 409

    # Logout clears session
    assert client.post("/api/logout").status_code == 200
    assert client.get("/api/session").status_code == 401

    # Wrong password returns 401
    bad = client.post(
        "/api/login",
        json={"email": "alice@example.com", "password": "wrong-password"},
    )
    assert bad.status_code == 401

    # Correct email + password logs back in
    good = client.post(
        "/api/login",
        json={"email": "alice@example.com", "password": "alice-password-1"},
    )
    assert good.status_code == 200
    assert good.json()["data"]["user"]["id"] == user["id"]


def test_strict_per_user_isolation_for_profile_opportunities_and_documents(client, monkeypatch):
    import app.routes.opportunities as opp_routes
    from app.schemas import ExtractedOpportunity

    def fake_extract(text, url, llm_caller=None, limiter=None):
        return ExtractedOpportunity(
            title="Shared Fellowship 2027",
            type="scholarship",
            deadline="2027-06-01",
            eligibility={},
            required_docs=["CV"],
            skills_interests=["Python"],
            url=url,
        )

    monkeypatch.setattr(opp_routes, "extract_opportunity_from_text", fake_extract)

    # User A signs up and creates profile, opportunity, and document
    assert client.post(
        "/api/signup",
        json={"name": "User A", "email": "usera@example.com", "password": "password-user-a"},
    ).status_code == 201
    assert client.put("/api/profile", json={"degree": "BS AI", "semester": 6}).status_code == 200
    opp_a = client.post(
        "/api/opportunities",
        json={"url": "https://example.org/shared-fellowship", "text": "Shared listing"},
    )
    assert opp_a.status_code == 201
    opp_a_id = opp_a.json()["data"]["id"]

    doc_a = client.post(
        "/api/documents",
        files={"file": ("cv_a.pdf", _make_blank_pdf(), "application/pdf")},
        data={"doc_type": "cv"},
    )
    assert doc_a.status_code == 201
    doc_a_id = doc_a.json()["data"]["id"]

    # Switch to User B
    client.post("/api/logout")
    assert client.post(
        "/api/signup",
        json={"name": "User B", "email": "userb@example.com", "password": "password-user-b"},
    ).status_code == 201

    # User B has an isolated empty profile, zero opportunities, zero documents
    prof_b = client.get("/api/profile").json()["data"]
    assert prof_b["degree"] == ""
    assert client.get("/api/opportunities").json()["data"]["items"] == []
    assert client.get("/api/documents").json()["data"]["items"] == []

    # Cross-user probes return 404 (never leak existence)
    assert client.patch(f"/api/opportunities/{opp_a_id}", json={"status": "skipped"}).status_code == 404
    assert client.get(f"/api/documents/{doc_a_id}/download").status_code == 404
    assert client.delete(f"/api/documents/{doc_a_id}").status_code == 404

    # User B CAN save the exact same URL independently
    opp_b = client.post(
        "/api/opportunities",
        json={"url": "https://example.org/shared-fellowship", "text": "Shared listing"},
    )
    assert opp_b.status_code == 201
