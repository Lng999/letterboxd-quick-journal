"""Faz 2: kuyruk işçisi + /api/log uçtan uca (sahte Letterboxd istemcisiyle) + retry."""

from __future__ import annotations

import asyncio
import logging
from datetime import date

import pytest

from app import db
from app.letterboxd import (
    FILM_NOT_FOUND_MESSAGE,
    SAVE_UNVERIFIED_MESSAGE,
    SESSION_EXPIRED_MESSAGE,
    FilmNotFound,
    LetterboxdError,
    SaveUnverified,
    SessionExpired,
    SessionStatus,
)
from app.models import LogRequest
from app.worker import INTERRUPTED_MESSAGE, NOT_SENT_MESSAGE, EntryAlreadyDone, LogWorker, redact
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


def test_unexpected_error_uses_fixed_text(worker_client, fake_lb):
    fake_lb.default = RuntimeError("/Users/x/proje/auth/storage_state.json açılamadı\ncookie=GIZLI")
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == "Beklenmedik hata (RuntimeError). Ayrıntı sunucu logunda."
    assert "GIZLI" not in got["error"] and "auth/" not in got["error"]


async def test_unexpected_error_log_is_redacted_and_truncated(db_path, caplog):
    db.init_db(db_path)
    e = db.insert_entry(LogRequest(**_payload()))
    fake = FakeLetterboxdClient()
    fake.default = ValueError("ilk satır görünür\nauth/storage_state.json\nSet-Cookie: sess=GIZLI\n" + "x" * 2000)
    logger = logging.getLogger("letterboxd.worker")
    logger.addHandler(caplog.handler)
    try:
        with caplog.at_level(logging.ERROR, logger="letterboxd.worker"):
            got = await LogWorker(client=fake, session_checker=ok_session).process(e.id)
    finally:
        logger.removeHandler(caplog.handler)
    assert got.error == "Beklenmedik hata (ValueError). Ayrıntı sunucu logunda."
    text = caplog.text
    assert "ilk satır görünür" in text
    assert "GIZLI" not in text and "storage_state" not in text
    assert "x" * 600 not in text  # 500 karaktere kırpıldı


def test_redact_helper():
    out = redact("normal\n/home/u/auth/x.json\nmy COOKIE here\nstorage_state yazıldı\nson")
    assert out.splitlines() == ["normal", "[redakte edildi]", "[redakte edildi]", "[redakte edildi]", "son"]
    # Windows yolu (ters eğik çizgi) da gizlenmeli: profil klasörü adı çerez içermese bile.
    win = redact("normal\nC:\\Users\\u\\proje\\auth\\brave-cdp\\Default\nson")
    assert win.splitlines() == ["normal", "[redakte edildi]", "son"]


def test_generic_letterboxd_error_and_unverified(worker_client, fake_lb):
    fake_lb.outcomes[1] = LetterboxdError("Puan ayarlanamadı (n10=9).")
    fake_lb.outcomes[2] = "unverified"
    a = worker_client.post("/api/log", json=_payload(tmdb_id=1, title="A")).json()["id"]
    b = worker_client.post("/api/log", json=_payload(tmdb_id=2, title="B")).json()["id"]
    drain(worker_client)
    assert worker_client.get(f"/api/log/{a}").json()["error"] == "Puan ayarlanamadı (n10=9)."
    got_b = worker_client.get(f"/api/log/{b}").json()
    assert got_b["status"] == "failed" and got_b["error"] == SAVE_UNVERIFIED_MESSAGE


def test_save_unverified_message_is_written(worker_client, fake_lb):
    fake_lb.default = SaveUnverified()
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    drain(worker_client)
    got = worker_client.get(f"/api/log/{entry_id}").json()
    assert got["status"] == "failed"
    assert got["error"] == (
        "Kayıt gönderildi ama sonuç doğrulanamadı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
    )
    assert len(fake_lb.calls) == 1  # otomatik yeniden deneme yok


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


@pytest.mark.parametrize("session_ok", [True, False])
async def test_startup_marks_pending_failed_and_does_not_requeue(db_path, session_ok):
    db.init_db(db_path)
    stuck = db.insert_entry(LogRequest(**_payload()))
    other = db.insert_entry(LogRequest(**_payload(tmdb_id=2, title="B")))
    db.update_entry_status(other.id, "failed", "eski hata")
    fake = FakeLetterboxdClient()
    checker = ok_session if session_ok else (lambda: SessionStatus(False, None, "Oturum dosyası yok."))
    worker = LogWorker(client=fake, session_checker=checker, delay_range=(0.0, 0.0))
    await worker.start()
    try:
        assert worker.queue.qsize() == 0 and not worker.is_tracked(stuck.id)
        await worker.drain(5)
    finally:
        await worker.stop()
    got = db.get_entry(stuck.id)
    assert got.status == "failed"
    assert got.error == (
        "Sunucu kapanırken işlem yarım kaldı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
    )
    assert got.error == INTERRUPTED_MESSAGE
    assert db.get_entry(other.id).error == "eski hata"  # failed kayıtlara dokunulmaz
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


# --- retry atomikliği -----------------------------------------------------------------


async def test_retry_tracked_entry_returns_current_without_requeue(db_path):
    db.init_db(db_path)
    e = db.insert_entry(LogRequest(**_payload()))
    db.update_entry_status(e.id, "failed", "hata")
    before = db.get_entry(e.id)
    worker = LogWorker(client=FakeLetterboxdClient(), session_checker=ok_session)  # başlatılmadı: işlemez
    worker.enqueue(e.id)  # işçi bu kaydı tutuyor (kuyrukta / işleniyor)
    got = await worker.retry(e.id)
    assert got == before  # DB'ye dokunulmadı
    assert worker.queue.qsize() == 1


async def test_concurrent_retries_enqueue_once(db_path):
    db.init_db(db_path)
    e = db.insert_entry(LogRequest(**_payload()))
    db.update_entry_status(e.id, "failed", "hata")
    worker = LogWorker(client=FakeLetterboxdClient(), session_checker=ok_session)
    results = await asyncio.gather(*(worker.retry(e.id) for _ in range(5)))
    assert all(r is not None and r.id == e.id for r in results)
    assert worker.queue.qsize() == 1
    got = db.get_entry(e.id)
    assert got.status == "pending" and got.error is None


async def test_retry_done_raises_and_missing_returns_none(db_path):
    db.init_db(db_path)
    e = db.insert_entry(LogRequest(**_payload()))
    db.update_entry_status(e.id, "done")
    worker = LogWorker(client=FakeLetterboxdClient(), session_checker=ok_session)
    with pytest.raises(EntryAlreadyDone):
        await worker.retry(e.id)
    assert await worker.retry(424242) is None
    assert worker.queue.qsize() == 0


def test_retry_while_processing_is_not_duplicated(worker_client, fake_lb):
    # İşlem sürerken gelen retry kaydı ikinci kez kuyruğa almamalı.
    gate = {}

    class SlowClient(FakeLetterboxdClient):
        async def add_diary_entry(self, entry, *, dry_run=False):
            gate["started"].set()
            await gate["release"].wait()
            return await super().add_diary_entry(entry, dry_run=dry_run)

    slow = SlowClient()
    worker = worker_client.app.state.worker
    worker.client = slow

    async def make_events():
        gate["started"], gate["release"] = asyncio.Event(), asyncio.Event()

    worker_client.portal.call(make_events)
    entry_id = worker_client.post("/api/log", json=_payload()).json()["id"]
    worker_client.portal.call(asyncio.wait_for, gate["started"].wait(), 5)
    resp = worker_client.post(f"/api/log/{entry_id}/retry")
    assert resp.status_code == 202 and resp.json()["status"] == "pending"
    assert worker.queue.qsize() == 0  # işlenen kayıt kuyruğa ikinci kez girmedi
    worker_client.portal.call(gate["release"].set)
    drain(worker_client)
    assert len(slow.calls) == 1
    assert worker_client.get(f"/api/log/{entry_id}").json()["status"] == "done"


# --- kapanış / iptal -------------------------------------------------------------------


class _BlockingClient(FakeLetterboxdClient):
    def __init__(self, delay: float | None = None) -> None:
        super().__init__()
        self.delay = delay
        self.started = asyncio.Event()

    async def add_diary_entry(self, entry, *, dry_run=False):
        self.started.set()
        if self.delay is None:
            await asyncio.Event().wait()  # sonsuza dek bekler
        await asyncio.sleep(self.delay)
        return await super().add_diary_entry(entry, dry_run=dry_run)


async def test_stop_cancels_after_grace_and_marks_failed(db_path):
    db.init_db(db_path)
    client = _BlockingClient(delay=None)
    worker = LogWorker(client=client, session_checker=ok_session, delay_range=(0.0, 0.0), stop_grace=0.05)
    await worker.start()
    e = db.insert_entry(LogRequest(**_payload()))  # start()'tan sonra: açılış kurtarmasına girmez
    worker.enqueue(e.id)
    await asyncio.wait_for(client.started.wait(), 5)
    await worker.stop()
    got = db.get_entry(e.id)
    assert got.status == "failed" and got.error == INTERRUPTED_MESSAGE


async def test_stop_waits_for_active_job_within_grace(db_path):
    db.init_db(db_path)
    client = _BlockingClient(delay=0.1)
    worker = LogWorker(client=client, session_checker=ok_session, delay_range=(0.0, 0.0), stop_grace=5)
    await worker.start()
    e = db.insert_entry(LogRequest(**_payload()))  # start()'tan sonra: açılış kurtarmasına girmez
    worker.enqueue(e.id)
    await asyncio.wait_for(client.started.wait(), 5)
    await worker.stop()
    assert db.get_entry(e.id).status == "done"


async def test_stop_when_idle_is_immediate(db_path):
    db.init_db(db_path)
    worker = LogWorker(client=FakeLetterboxdClient(), session_checker=ok_session, stop_grace=30)
    await worker.start()
    await asyncio.wait_for(worker.stop(), 1)


async def test_stop_marks_queued_unsent_entries_safe_to_retry(db_path):
    # Aktif iş belirsiz ("yarım kaldı"); kuyrukta bekleyenler hiç gönderilmedi → "gönderilmedi" (güvenli).
    db.init_db(db_path)
    client = _BlockingClient(delay=None)
    worker = LogWorker(client=client, session_checker=ok_session, delay_range=(0.0, 0.0), stop_grace=0.05)
    await worker.start()
    active = db.insert_entry(LogRequest(**_payload(tmdb_id=1, title="A")))
    queued = [db.insert_entry(LogRequest(**_payload(tmdb_id=n, title=f"F{n}"))) for n in (2, 3)]
    already_failed = db.insert_entry(LogRequest(**_payload(tmdb_id=4, title="D")))
    for e in (active, *queued, already_failed):
        worker.enqueue(e.id)
    db.update_entry_status(already_failed.id, "failed", "eski hata")  # kuyrukta ama artık pending değil
    await asyncio.wait_for(client.started.wait(), 5)
    await worker.stop()
    assert db.get_entry(active.id).error == INTERRUPTED_MESSAGE
    for e in queued:
        got = db.get_entry(e.id)
        assert got.status == "failed" and got.error == NOT_SENT_MESSAGE
        assert not worker.is_tracked(e.id)
    assert db.get_entry(already_failed.id).error == "eski hata"
    assert worker.queue.qsize() == 0
    assert [c.tmdb_id for c in client.calls] == []  # _BlockingClient super() çağrısına hiç ulaşmadı


async def test_stop_during_pace_marks_entry_not_sent(db_path):
    db.init_db(db_path)
    fake = FakeLetterboxdClient()
    worker = LogWorker(client=fake, session_checker=ok_session, delay_range=(30.0, 30.0), stop_grace=0.05)
    await worker.start()
    first = db.insert_entry(LogRequest(**_payload(tmdb_id=1, title="A")))
    worker.enqueue(first.id)
    await worker.drain(5)  # ilk iş beklemesiz biter; ikinci iş 30 sn bekleme (pace) içinde kalır
    second = db.insert_entry(LogRequest(**_payload(tmdb_id=2, title="B")))
    worker.enqueue(second.id)
    for _ in range(50):
        if worker.is_busy():
            break
        await asyncio.sleep(0.01)
    await worker.stop()
    assert db.get_entry(first.id).status == "done"
    got = db.get_entry(second.id)
    assert got.status == "failed" and got.error == NOT_SENT_MESSAGE
    assert [c.tmdb_id for c in fake.calls] == [1]
