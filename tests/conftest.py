"""Ortak test düzeneği: geçici DB, sahte TMDB anahtarı, respx ile TMDB mock'u ve sahte Letterboxd.

Testlerde Playwright ASLA başlatılmaz ve Letterboxd'a istek atılmaz:
- varsayılan olarak işçi "boşta" çalışır (kuyruğa alır ama işlemez) → Faz 1 testleri `pending` görür;
- `worker_client` fikstürü işçiyi FakeLetterboxdClient ile gerçekten çalıştırır.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
import respx
from fastapi.testclient import TestClient

from app.letterboxd import SessionStatus
from app.models import Entry
from app.tmdb import TMDB_BASE_URL
from app.worker import LogWorker

TEST_KEY = "test"


class FakeLetterboxdClient:
    """Senaryo tabanlı sahte istemci. outcomes[tmdb_id] ∈ {"ok", istisna örneği}; varsayılan "ok"."""

    def __init__(self) -> None:
        self.outcomes: dict[int, object] = {}
        self.default: object = "ok"
        self.calls: list[Entry] = []

    async def add_diary_entry(self, entry: Entry, *, dry_run: bool = False) -> dict:
        assert dry_run is False
        self.calls.append(entry)
        outcome = self.outcomes.get(entry.tmdb_id, self.default)
        if isinstance(outcome, BaseException):
            raise outcome
        if outcome == "unverified":
            return {"ok": False}
        return {"ok": True, "log_entry_id": f"le{entry.id}", "film_slug": "film", "film_lid": "abc"}


class IdleWorker(LogWorker):
    """Kuyruğa alır ama işlemez (Faz 1 testleri için; hiçbir tarayıcı işi yapılmaz)."""

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None


def ok_session() -> SessionStatus:
    return SessionStatus(True, "tester", None)


@pytest.fixture(autouse=True)
def isolated_auth(tmp_path, monkeypatch):
    """Gerçek auth/ klasörü asla okunmaz: AUTH_DIR geçici klasöre yönlenir."""
    auth = tmp_path / "auth"
    auth.mkdir()
    monkeypatch.setenv("AUTH_DIR", str(auth))
    monkeypatch.setenv("LETTERBOXD_USERNAME", "")
    monkeypatch.setenv("HEADLESS", "true")
    # Varsayılan: dosya tabanlı (fallback) oturum modu. CDP davranışını test edenler bunu açıkça ayarlar;
    # böylece geliştiricinin .env'indeki LETTERBOXD_CDP_URL de testlere sızmaz.
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "")
    return auth


@pytest.fixture(autouse=True)
def idle_worker(monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "build_worker", lambda current: IdleWorker(client=FakeLetterboxdClient(), session_checker=ok_session))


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


def _make_client(monkeypatch, db_path, api_key: str, **kwargs) -> Iterator[TestClient]:
    monkeypatch.setenv("TMDB_API_KEY", api_key)
    from app.main import app

    with TestClient(app, **kwargs) as client:  # lifespan çalışır: init_db + TMDBClient + işçi
        yield client


@pytest.fixture
def client(monkeypatch, db_path, tmdb_mock) -> Iterator[TestClient]:
    yield from _make_client(monkeypatch, db_path, TEST_KEY)


@pytest.fixture
def client_no_key(monkeypatch, db_path, tmdb_mock) -> Iterator[TestClient]:
    yield from _make_client(monkeypatch, db_path, "")


@pytest.fixture
def fake_lb() -> FakeLetterboxdClient:
    return FakeLetterboxdClient()


@pytest.fixture
def session_state() -> dict:
    """worker_client'in oturum kontrolünü testten değiştirmek için: session_state["status"]."""
    return {"status": ok_session()}


@pytest.fixture
def worker_client(monkeypatch, db_path, tmdb_mock, fake_lb, session_state) -> Iterator[TestClient]:
    """İşçisi FakeLetterboxdClient ile gerçekten çalışan uygulama (bekleme yok)."""
    import app.main as main

    monkeypatch.setattr(
        main,
        "build_worker",
        lambda current: LogWorker(
            client=fake_lb, session_checker=lambda: session_state["status"], delay_range=(0.0, 0.0)
        ),
    )
    yield from _make_client(monkeypatch, db_path, TEST_KEY)


def drain(client: TestClient, timeout: float = 5.0) -> None:
    """İşçi kuyruğu boşalana kadar (uygulamanın olay döngüsünde) senkron bekler."""
    worker = client.app.state.worker
    client.portal.call(worker.drain, timeout)
