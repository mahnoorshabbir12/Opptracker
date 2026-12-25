"""Tests for Neon SSL drop resilience: keepalives, pool recycling, and checkpointer URI."""

from urllib.parse import parse_qs, urlparse

from app.services.approval_graph import build_pg_checkpointer_uri


def test_build_pg_checkpointer_uri_adds_keepalives_and_strips_psycopg():
    raw = "postgresql+psycopg://user:pass@ep-example.neon.tech/neondb?sslmode=require"
    uri = build_pg_checkpointer_uri(raw)
    parsed = urlparse(uri)
    params = parse_qs(parsed.query)

    assert parsed.scheme == "postgresql"
    assert parsed.hostname == "ep-example.neon.tech"
    assert params["sslmode"] == ["require"]
    assert params["keepalives"] == ["1"]
    assert params["keepalives_idle"] == ["30"]
    assert params["keepalives_interval"] == ["10"]
    assert params["keepalives_count"] == ["5"]


def test_postgres_engine_kwargs_enable_pre_ping_recycle_and_keepalives(monkeypatch):
    import importlib
    import app.config as config_mod
    import app.db as db_mod

    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:pass@ep-example.neon.tech/neondb?sslmode=require",
    )
    config_mod.get_settings.cache_clear()

    captured = {}
    real_create_engine = db_mod.create_engine

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return real_create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})

    monkeypatch.setattr("sqlalchemy.create_engine", fake_create_engine)
    importlib.reload(db_mod)

    kw = captured["kwargs"]
    assert kw["pool_pre_ping"] is True
    assert kw["pool_recycle"] == 240
    assert kw["pool_use_lifo"] is True
    assert kw["connect_args"]["keepalives"] == 1
    assert kw["connect_args"]["keepalives_idle"] == 30

    # Restore SQLite in-memory test state
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    config_mod.get_settings.cache_clear()
    importlib.reload(db_mod)
