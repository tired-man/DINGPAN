"""Shared pytest fixtures for DINGPAN backend tests."""

from __future__ import annotations

import os
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import reload_settings
from app.db.session import get_session_factory, init_db, reset_db_engine


@pytest.fixture
def isolated_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    db_file = tmp_path / "test_ashare.db"
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file}")
    monkeypatch.setenv("ENABLE_SCHEDULER", "false")
    monkeypatch.setenv("DATA_MODE", "mock")
    monkeypatch.setenv("APP_ACCESS_PASSWORD", "")
    monkeypatch.setenv("LLM_API_KEY", "")
    reload_settings()
    engine = reset_db_engine(f"sqlite:///{db_file}")
    init_db(engine)
    yield db_file
    engine.dispose()


@pytest.fixture
def db_session(isolated_db: Path):
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def client(isolated_db: Path) -> Generator[TestClient, None, None]:
    from app.main import create_app

    app = create_app()
    with TestClient(app) as tc:
        yield tc
