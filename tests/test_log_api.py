"""Kayıt uçları: POST /api/log, GET /api/log/{id}, GET /api/history ve db yardımcıları."""

from __future__ import annotations

from datetime import date, datetime, timedelta

from app import db
from app.models import LogRequest

TODAY = date.today().isoformat()


def _payload(**overrides):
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


def test_create_log_returns_201_pending_and_get_matches(client):
    resp = client.post("/api/log", json=_payload())
    assert resp.status_code == 201
    entry = resp.json()

    assert set(entry) == {
        "id", "tmdb_id", "title", "year", "poster_path", "poster_url", "watched_date",
        "rating", "liked", "rewatch", "review", "status", "error", "created_at",
        "updated_at", "letterboxd_url",
    }
    assert entry["status"] == "pending"
    assert entry["error"] is None
    assert entry["tmdb_id"] == 278
    assert entry["watched_date"] == TODAY
    assert entry["rating"] == 4.5
    assert entry["liked"] is True
    assert entry["rewatch"] is False
    assert entry["poster_url"] == "https://image.tmdb.org/t/p/w185/shawshank.jpg"
    assert entry["letterboxd_url"] == "https://letterboxd.com/tmdb/278/"
    created = datetime.fromisoformat(entry["created_at"])
    assert created.utcoffset() is not None and created.utcoffset().total_seconds() == 0

    got = client.get(f"/api/log/{entry['id']}")
    assert got.status_code == 200
    assert got.json() == entry


def test_create_log_null_rating_and_title_strip(client):
    resp = client.post("/api/log", json=_payload(rating=None, title="  Esaretin Bedeli  ", poster_path=None))
    assert resp.status_code == 201
    data = resp.json()
    assert data["rating"] is None
    assert data["title"] == "Esaretin Bedeli"
    assert data["poster_url"] is None


def test_rating_not_half_step_is_422(client):
    resp = client.post("/api/log", json=_payload(rating=4.3))
    assert resp.status_code == 422
    assert isinstance(resp.json()["detail"], str)
    assert "Puan" in resp.json()["detail"]


def test_rating_out_of_range_is_422(client):
    for bad in (0, 0.0, 5.5, -1):
        assert client.post("/api/log", json=_payload(rating=bad)).status_code == 422


def test_future_date_is_422(client):
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    resp = client.post("/api/log", json=_payload(watched_date=tomorrow))
    assert resp.status_code == 422
    assert "gelecekte" in resp.json()["detail"]


def test_blank_title_and_long_review_are_422(client):
    assert client.post("/api/log", json=_payload(title="   ")).status_code == 422
    assert client.post("/api/log", json=_payload(review="x" * 10001)).status_code == 422
    assert client.post("/api/log", json=_payload(review="x" * 10000)).status_code == 201


def test_get_missing_log_is_404(client):
    resp = client.get("/api/log/12345")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Kayıt bulunamadı."}


def test_history_is_created_at_desc_and_limited(client):
    ids = [client.post("/api/log", json=_payload(tmdb_id=i, title=f"Film {i}")).json()["id"] for i in (1, 2, 3)]

    data = client.get("/api/history").json()
    assert [e["id"] for e in data] == list(reversed(ids))
    created = [e["created_at"] for e in data]
    assert created == sorted(created, reverse=True)

    assert [e["id"] for e in client.get("/api/history", params={"limit": 2}).json()] == [ids[2], ids[1]]
    assert client.get("/api/history", params={"limit": 0}).status_code == 422
    assert client.get("/api/history", params={"limit": 101}).status_code == 422


def test_db_helpers_status_exportable_duplicate(db_path):
    db.init_db(db_path)
    req = LogRequest(**_payload())
    a = db.insert_entry(req)
    b = db.insert_entry(LogRequest(**_payload(tmdb_id=2, title="Başka")))
    c = db.insert_entry(LogRequest(**_payload(tmdb_id=3, title="Üçüncü")))

    done = db.update_entry_status(a.id, "done")
    assert done is not None and done.status == "done" and done.updated_at >= a.updated_at
    failed = db.update_entry_status(b.id, "failed", error="Oturum süresi doldu")
    assert failed is not None and failed.error == "Oturum süresi doldu"
    assert db.update_entry_status(9999, "done") is None

    assert [e.id for e in db.list_exportable()] == [b.id, c.id]

    dup = db.find_duplicate(278, date.today())
    assert dup is not None and dup.id == a.id
    assert db.find_duplicate(278, "1990-01-01") is None


def test_out_of_range_integers_are_422_or_404_not_500(client):
    # SQLite INTEGER 64 bit: daha büyük sayılar önceden sqlite3 OverflowError → 500 veriyordu.
    huge = 10**20
    resp = client.post("/api/log", json=_payload(tmdb_id=huge))
    assert resp.status_code == 422 and "TMDB id" in resp.json()["detail"]
    resp = client.post("/api/log", json=_payload(year=huge))
    assert resp.status_code == 422 and "Yıl" in resp.json()["detail"]
    assert client.get(f"/api/log/{huge}").status_code == 404
    assert client.post(f"/api/log/{huge}/retry").status_code == 404
    assert client.get("/api/log/0").status_code == 404
