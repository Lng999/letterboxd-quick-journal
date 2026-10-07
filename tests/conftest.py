"""Ortak test düzeneği: geçici DB, sahte TMDB anahtarı ve respx ile TMDB mock'u."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import respx
from fastapi.testclient import TestClient

from app.tmdb import TMDB_BASE_URL

TEST_KEY = "test"


@pytest.fixture
def db_path(tmp_path, monkeypatch):
    path = tmp_path / "test_journal.db"
    monkeypatch.setenv("DB_PATH", str(path))
    return path


@pytest.fixture
def tmdb_mock() -> Iterator[respx.MockRouter]:
    """TMDB'ye giden tüm istekleri yakalar; gerçek ağ çağrısı yapılmaz."""
    with respx.mock(base_url=TMDB_BASE_URL, assert_all_called=False) as router:
        yield router


def _make_client(monkeypatch, db_path, api_key: str) -> Iterator[TestClient]:
    monkeypatch.setenv("TMDB_API_KEY", api_key)
    from app.main import app

    with TestClient(app) as client:  # lifespan çalışır: init_db + TMDBClient
        yield client


@pytest.fixture
def client(monkeypatch, db_path, tmdb_mock) -> Iterator[TestClient]:
    yield from _make_client(monkeypatch, db_path, TEST_KEY)


@pytest.fixture
def client_no_key(monkeypatch, db_path, tmdb_mock) -> Iterator[TestClient]:
    yield from _make_client(monkeypatch, db_path, "")
