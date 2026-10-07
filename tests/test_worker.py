"""Faz 2: kuyruk işçisi + /api/log uçtan uca (sahte Letterboxd istemcisiyle) + retry."""

from __future__ import annotations

from datetime import date

from app import db
from app.letterboxd import (
    FILM_NOT_FOUND_MESSAGE,
    SESSION_EXPIRED_MESSAGE,
    FilmNotFound,
    LetterboxdError,
    SessionExpired,
    SessionStatus,
)
from app.models import LogRequest
from app.worker import LogWorker
from tests.conftest import FakeLetterboxdClient, drain, ok_session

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


# --- HTTP üzerinden uçtan uca ---------------------------------------------------


def test_post_log_returns_201_immediately_then_done(worker_client, fake_lb):
    resp = worker_client.post("/api/log", json=_payload())
    assert resp.status_code == 201
    assert resp.json()["status"] == "pending"
    entry_id = resp.json()["id"]

    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "done"
    assert got["error"] is None
    assert len(fake_lb.calls) == 1
    sent = fake_lb.calls[0]
    assert sent.id == entry_id and sent.tmdb_id == 278 and sent.rating == 4.5 and sent.liked is True


def test_session_expired_sets_exact_message(worker_client, fake_lb):
    fake_lb.default = SessionExpired()
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == "Oturum süresi doldu, python scripts/login.py çalıştır."


def test_film_not_found_message(worker_client, fake_lb):
    fake_lb.outcomes[999999] = FilmNotFound()
    entry_id = worker_client.post("/api/log", json=_payload(tmdb_id=999999)).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == "Film Letterboxd'da bulunamadı. \"Letterboxd'da aç\" bağlantısını dene."
    assert got["error"] == FILM_NOT_FOUND_MESSAGE


def test_unexpected_error_is_wrapped(worker_client, fake_lb):
    fake_lb.default = RuntimeError("bir şey patladı\nikinci satır")
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == "Beklenmedik hata: RuntimeError: bir şey patladı ikinci satır"


def test_generic_letterboxd_error_and_unverified(worker_client, fake_lb):
    fake_lb.outcomes[1] = LetterboxdError("Puan ayarlanamadı (n10=9).")
    fake_lb.outcomes[2] = "unverified"
    a = worker_client.post("/api/log", json=_payload(tmdb_id=1, title="A")).json()["id"]
    b = worker_client.post("/api/log", json=_payload(tmdb_id=2, title="B")).json()["id"]
    drain(worker_client)
    assert worker_client.get(f"/api/log/{a}").json()["error"] == "Puan ayarlanamadı (n10=9)."
    got_b = worker_client.get(f"/api/log/{b}").json()
    assert got_b["status"] == "failed" and got_b["error"] == "Letterboxd kaydı doğrulanamadı."


def test_missing_session_file_fails_without_calling_client(worker_client, fake_lb, session_state):
    session_state["status"] = SessionStatus(False, None, "Oturum dosyası yok. python scripts/login.py çalıştır.")
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == SESSION_EXPIRED_MESSAGE
    assert fake_lb.calls == []


def test_jobs_run_sequentially_in_order(worker_client, fake_lb):
    ids = [worker_client.post("/api/log", json=_payload(tmdb_id=i, title=f"F{i}")).json()["id"] for i in (10, 11, 12)]
    drain(worker_client)
    assert [e.id for e in fake_lb.calls] == ids
    assert all(worker_client.get(f"/api/log/{i}").json()["status"] == "done" for i in ids)


# --- retry ------------------------------------------------------------------------


def test_retry_failed_requeues_and_completes(worker_client, fake_lb):
    fake_lb.default = SessionExpired()
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    assert worker_client.get(f"/api/log/{entry_id}").json()["status"] == "failed"

    fake_lb.default = "ok"
    resp = worker_client.post(f"/api/log/{entry_id}/retry")
    assert resp.status_code == 202
    assert resp.json()["status"] == "pending"
    assert resp.json()["error"] is None

    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "done" and got["error"] is None
    assert len(fake_lb.calls) == 2


def test_retry_done_is_409_and_missing_is_404(worker_client):
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    resp = worker_client.post(f"/api/log/{entry_id}/retry")
    assert resp.status_code == 409
    assert resp.json() == {"detail": "Bu kayıt zaten eklenmiş."}

    resp = worker_client.post("/api/log/98765/retry")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Kayıt bulunamadı."}


def test_retry_stuck_pending_is_202_and_not_duplicated(client):
    # Boşta işçi: kayıt kuyrukta bekler → retry çift kuyruğa almamalı.
    entry_id = client.post("/api/log", json=_payload()).json()["id"]
    worker = client.app.state.worker
    assert worker.queue.qsize() == 1
    resp = client.post(f"/api/log/{entry_id}/retry")
    assert resp.status_code == 202
    assert resp.json()["status"] == "pending"
    assert worker.queue.qsize() == 1


# --- LogWorker doğrudan -------------------------------------------------------------


async def test_startup_requeues_pending_when_session_file_ok(db_path):
    db.init_db(db_path)
    stuck = db.insert_entry(LogRequest(**_payload()))
    fake = FakeLetterboxdClient()
    worker = LogWorker(client=fake, session_checker=ok_session, delay_range=(0.0, 0.0))
    await worker.start()
    try:
        await worker.drain(5)
    finally:
        await worker.stop()
    assert db.get_entry(stuck.id).status == "done"
    assert [e.id for e in fake.calls] == [stuck.id]


async def test_startup_marks_pending_failed_without_session(db_path):
    db.init_db(db_path)
    stuck = db.insert_entry(LogRequest(**_payload()))
    fake = FakeLetterboxdClient()
    worker = LogWorker(
        client=fake,
        session_checker=lambda: SessionStatus(False, None, "Oturum dosyası yok."),
        delay_range=(0.0, 0.0),
    )
    await worker.start()
    try:
        await worker.drain(5)
    finally:
        await worker.stop()
    got = db.get_entry(stuck.id)
    assert got.status == "failed"
    assert got.error == SESSION_EXPIRED_MESSAGE
    assert fake.calls == []


async def test_done_entry_is_not_reprocessed(db_path):
    db.init_db(db_path)
    e = db.insert_entry(LogRequest(**_payload()))
    db.update_entry_status(e.id, "done")
    fake = FakeLetterboxdClient()
    worker = LogWorker(client=fake, session_checker=ok_session, delay_range=(0.0, 0.0))
    await worker.process(e.id)
    assert fake.calls == []


async def test_worker_waits_between_jobs(db_path, monkeypatch):
    import app.worker as worker_mod

    db.init_db(db_path)
    a = db.insert_entry(LogRequest(**_payload(tmdb_id=1, title="A")))
    b = db.insert_entry(LogRequest(**_payload(tmdb_id=2, title="B")))
    sleeps: list[float] = []
    real_sleep = worker_mod.asyncio.sleep

    async def fake_sleep(sec):
        sleeps.append(sec)
        await real_sleep(0)

    monkeypatch.setattr(worker_mod.asyncio, "sleep", fake_sleep)
    worker = LogWorker(client=FakeLetterboxdClient(), session_checker=ok_session, delay_range=(2.0, 4.0))
    await worker.start()
    try:
        worker.enqueue(a.id)
        worker.enqueue(b.id)
        await worker.drain(5)
    finally:
        await worker.stop()
    # İlk işten önce bekleme yok; ikinci işten önce 2-4 sn arası bekleme.
    assert len(sleeps) == 1 and 1.9 < sleeps[0] <= 4.0
