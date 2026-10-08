"""Toplu ekleme: POST /api/log/batch, GET /api/queue, sıralı worker işleme ve db.insert_entries."""

from __future__ import annotations

import sqlite3
from datetime import date
from types import SimpleNamespace

import pytest

from app import db
from app.config import Settings, get_settings
from app.models import BATCH_MAX_ENTRIES, LogRequest
from tests.conftest import drain

TODAY = date.today().isoformat()


def _entry(**overrides):
    body = {
        "tmdb_id": 278,
        "title": "Esaretin Bedeli",
        "year": 1994,
        "poster_path": "/shawshank.jpg",
        "watched_date": TODAY,
        "rating": 4.5,
        "liked": True,
        "rewatch": False,
        "review": "",
    }
    body.update(overrides)
    return body


def _batch(count=3, **shared):
    return {"entries": [_entry(tmdb_id=i, title=f"Film {i}", **shared) for i in range(1, count + 1)]}


# --- oluşturma / doğrulama -------------------------------------------------------


def test_batch_creates_multiple_pending_in_order(client):
    resp = client.post("/api/log/batch", json=_batch(3))
    assert resp.status_code == 201
    data = resp.json()
    assert data["count"] == 3
    entries = data["entries"]
    assert len(entries) == 3
    assert all(e["status"] == "pending" and e["error"] is None for e in entries)
    # id'ler artan ve benzersiz; eklenme sırası (tmdb_id 1,2,3) korunur
    ids = [e["id"] for e in entries]
    assert ids == sorted(set(ids))
    assert [e["tmdb_id"] for e in entries] == [1, 2, 3]
    # her kayıt tekil uçtan da okunabilir
    for e in entries:
        got = client.get(f"/api/log/{e['id']}")
        assert got.status_code == 200 and got.json()["status"] == "pending"


def test_batch_shared_date_applied_to_all(client):
    resp = client.post("/api/log/batch", json=_batch(2, watched_date="2024-01-02"))
    entries = resp.json()["entries"]
    assert [e["watched_date"] for e in entries] == ["2024-01-02", "2024-01-02"]


def test_batch_empty_is_422(client):
    resp = client.post("/api/log/batch", json={"entries": []})
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)


def test_batch_too_large_is_422(client):
    resp = client.post("/api/log/batch", json=_batch(BATCH_MAX_ENTRIES + 1))
    assert resp.status_code == 422


def test_batch_max_size_ok(client):
    resp = client.post("/api/log/batch", json=_batch(BATCH_MAX_ENTRIES))
    assert resp.status_code == 201
    assert resp.json()["count"] == BATCH_MAX_ENTRIES


def test_batch_invalid_entry_is_422_and_nothing_inserted(client):
    body = _batch(2)
    body["entries"][1]["rating"] = 4.3  # yarım adım değil
    resp = client.post("/api/log/batch", json=body)
    assert resp.status_code == 422
    assert "Puan" in resp.json()["detail"]
    # atomik: hiçbir kayıt yazılmamış olmalı
    assert client.get("/api/history").json() == []


def test_batch_missing_entries_key_is_422(client):
    assert client.post("/api/log/batch", json={}).status_code == 422


# --- worker SIRALI işleme --------------------------------------------------------


def test_batch_processes_sequentially_all_done(worker_client, fake_lb):
    resp = worker_client.post("/api/log/batch", json=_batch(4))
    ids = [e["id"] for e in resp.json()["entries"]]
    drain(worker_client)
    # worker tam da kuyruğa alınan sırada çağırmış olmalı
    assert [e.id for e in fake_lb.calls] == ids
    assert all(worker_client.get(f"/api/log/{i}").json()["status"] == "done" for i in ids)


def test_batch_partial_failure_keeps_others_done(worker_client, fake_lb):
    from app.letterboxd import FilmNotFound

    fake_lb.outcomes[2] = FilmNotFound()
    resp = worker_client.post("/api/log/batch", json=_batch(3))
    by_tmdb = {e["tmdb_id"]: e["id"] for e in resp.json()["entries"]}
    drain(worker_client)
    assert worker_client.get(f"/api/log/{by_tmdb[1]}").json()["status"] == "done"
    assert worker_client.get(f"/api/log/{by_tmdb[3]}").json()["status"] == "done"
    failed = worker_client.get(f"/api/log/{by_tmdb[2]}").json()
    assert failed["status"] == "failed" and failed["error"]


# --- /api/queue -----------------------------------------------------------------


def test_queue_summary_counts_pending(client):
    # idle worker: kayıtlar pending kalır
    client.post("/api/log/batch", json=_batch(3))
    q = client.get("/api/queue").json()
    assert q["pending"] == 3 and q["done"] == 0 and q["failed"] == 0
    assert q["working"] == 0 and q["total"] == 3


def test_queue_summary_after_processing(worker_client):
    worker_client.post("/api/log/batch", json=_batch(2))
    drain(worker_client)
    q = worker_client.get("/api/queue").json()
    assert q["done"] == 2 and q["pending"] == 0 and q["total"] == 2 and q["working"] == 0


# --- db.insert_entries doğrudan --------------------------------------------------


def test_insert_entries_atomic_and_ordered(db_path):
    db.init_db(db_path)
    reqs = [LogRequest(**_entry(tmdb_id=i, title=f"F{i}")) for i in (5, 6, 7)]
    created = db.insert_entries(reqs)
    assert [e.tmdb_id for e in created] == [5, 6, 7]
    assert [e.id for e in created] == sorted(e.id for e in created)
    assert all(e.status == "pending" for e in created)
    assert db.insert_entries([]) == []


def test_insert_entries_rolls_back_on_mid_batch_failure(db_path):
    """Toplu ekleme atomik: ikinci kayıt DB'de patlarsa İLK kayıt da geri alınır (hiç satır kalmaz)."""
    db.init_db(db_path)
    good = LogRequest(**_entry(tmdb_id=5, title="İyi"))
    # tmdb_id NULL → NOT NULL ihlali; ilk INSERT'ten sonra ikincide patlar.
    bad = SimpleNamespace(
        tmdb_id=None, title="Kötü", year=None, poster_path=None,
        watched_date=date.today(), rating=None, liked=False, rewatch=False, review="",
    )
    with pytest.raises(sqlite3.IntegrityError):
        db.insert_entries([good, bad])
    assert db.list_entries(10) == []  # rollback: tek satır bile yazılmadı


# --- config: BATCH_DELAY_SECONDS -------------------------------------------------


def test_batch_delay_config_default_and_range():
    s = Settings()
    assert s.batch_delay_seconds == 3.0
    assert s.batch_delay_range == (3.0, 4.0)


def test_batch_delay_env_parsed(monkeypatch):
    monkeypatch.setenv("BATCH_DELAY_SECONDS", "1.5")
    assert get_settings().batch_delay_range == (1.5, 2.5)
    monkeypatch.setenv("BATCH_DELAY_SECONDS", "-5")  # negatif → 0'a sabitlenir
    assert get_settings().batch_delay_seconds == 0.0
    monkeypatch.setenv("BATCH_DELAY_SECONDS", "abc")  # geçersiz → varsayılan
    assert get_settings().batch_delay_seconds == 3.0


@pytest.mark.parametrize("bad", [{"entries": [{"tmdb_id": 0, "title": "x", "watched_date": TODAY}]}])
def test_batch_entry_field_validation_bubbles_up(client, bad):
    resp = client.post("/api/log/batch", json=bad)
    assert resp.status_code == 422
