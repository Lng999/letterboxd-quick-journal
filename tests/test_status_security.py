"""Faz 3: GET /api/status şeması, TMDB ping önbelleği, canlı kontrol ve yerel erişim koruması."""

from __future__ import annotations

import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.letterboxd import SessionStatus

STATUS_KEYS = {
    "tmdb_ok", "tmdb_detail", "letterboxd_ok", "letterboxd_detail",
    "letterboxd_username", "pending_count", "failed_count",
}


def write_fake_session(auth_dir, *, expires: float | None = None, username: str = "tester") -> None:
    expires = time.time() + 30 * 86400 if expires is None else expires
    state = {
        "cookies": [
            {"name": "cf_clearance", "value": "x", "domain": ".letterboxd.com", "path": "/", "expires": time.time() + 86400},
            {"name": "letterboxd.signed.in.as", "value": "y", "domain": "letterboxd.com", "path": "/", "expires": expires},
        ],
        "origins": [],
    }
    (auth_dir / "storage_state.json").write_text(json.dumps(state), encoding="utf-8")
    meta = {"saved_at": "2026-10-08T00:00:00+00:00", "username_hint": username,
            "cookie_names": ["cf_clearance", "letterboxd.signed.in.as"], "cookie_max_expiry": int(expires)}
    (auth_dir / "session_meta.json").write_text(json.dumps(meta), encoding="utf-8")


def test_status_without_session_file(client, tmdb_mock):
    route = tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={"images": {}}))
    resp = client.get("/api/status")
    assert resp.status_code == 200
    data = resp.json()
    assert set(data) == STATUS_KEYS
    assert data["tmdb_ok"] is True and data["tmdb_detail"] is None
    assert data["letterboxd_ok"] is False
    assert data["letterboxd_detail"] == "Oturum dosyası yok. python scripts/login.py çalıştır."
    assert data["pending_count"] == 0 and data["failed_count"] == 0
    assert route.calls.last.request.url.params["api_key"] == "test"


def test_status_with_fake_session_and_counts(client, tmdb_mock, isolated_auth):
    tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={}))
    write_fake_session(isolated_auth)
    body = {"tmdb_id": 1, "title": "A", "watched_date": "2026-10-01"}
    client.post("/api/log", json=body)
    second = client.post("/api/log", json=body).json()["id"]
    main.db.update_entry_status(second, "failed", "x")

    data = client.get("/api/status").json()
    assert data["letterboxd_ok"] is True
    # Oturum çerezi adı bilinmediği için sonuç kesin değil: uyarı detayı döner.
    assert data["letterboxd_detail"] == (
        "Oturum dosyası var; çerez adı doğrulanmadı (canlı doğrulama için /api/status?live=1)."
    )
    assert data["letterboxd_username"] == "tester"
    assert data["pending_count"] == 1 and data["failed_count"] == 1


def test_status_username_prefers_env(monkeypatch, db_path, tmdb_mock, isolated_auth):
    monkeypatch.setenv("LETTERBOXD_USERNAME", "envuser")
    monkeypatch.setenv("TMDB_API_KEY", "test")
    tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={}))
    write_fake_session(isolated_auth)
    with TestClient(main.app) as c:
        assert c.get("/api/status").json()["letterboxd_username"] == "envuser"


def test_status_tmdb_no_key_and_bad_key(client_no_key, tmdb_mock):
    route = tmdb_mock.get("/configuration")
    data = client_no_key.get("/api/status").json()
    assert data["tmdb_ok"] is False
    assert data["tmdb_detail"] == "TMDB_API_KEY ayarlı değil. .env dosyasını doldur."
    assert not route.called


def test_status_tmdb_invalid_key_and_ping_cache(client, tmdb_mock):
    route = tmdb_mock.get("/configuration").mock(return_value=httpx.Response(401))
    first = client.get("/api/status").json()
    second = client.get("/api/status").json()
    assert first["tmdb_ok"] is False and "geçersiz" in first["tmdb_detail"]
    assert second == first
    assert route.call_count == 1  # 10 sn önbellek


def test_status_live_uses_lock_and_cache(client, tmdb_mock, monkeypatch):
    tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={}))
    calls = []

    async def fake_live(auth_dir, *, headless=None):
        calls.append(client.app.state.worker.lock.locked())
        return SessionStatus(True, "canli", None)

    monkeypatch.setattr(main, "check_session_live", fake_live)
    data = client.get("/api/status", params={"live": 1}).json()
    assert data["letterboxd_ok"] is True and data["letterboxd_username"] == "canli"
    client.get("/api/status", params={"live": 1})
    assert calls == [True]  # kilit altında, ikinci çağrı önbellekten
    # live olmadan dosya kontrolüne döner
    assert client.get("/api/status").json()["letterboxd_ok"] is False


@pytest.mark.parametrize("path", ["/api/status", "/api/history", "/", "/api/export.csv"])
def test_non_local_client_gets_403(monkeypatch, db_path, tmdb_mock, path):
    monkeypatch.setenv("TMDB_API_KEY", "test")
    with TestClient(main.app, client=("10.0.0.5", 1234)) as c:
        resp = c.get(path)
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Bu uygulama yalnızca yerel erişime açıktır."}


@pytest.mark.parametrize("host", ["127.0.0.1", "::1"])
def test_loopback_clients_allowed(monkeypatch, db_path, tmdb_mock, host):
    monkeypatch.setenv("TMDB_API_KEY", "test")
    with TestClient(main.app, client=(host, 5555)) as c:
        assert c.get("/api/history").status_code == 200


def test_foreign_host_header_rejected(client):
    # DNS rebinding koruması: yerel olmayan Host başlığı reddedilir.
    assert client.get("/api/history", headers={"host": "evil.example:8000"}).status_code == 403
    assert client.get("/api/history", headers={"host": "127.0.0.1:8000"}).status_code == 200
    assert client.get("/api/history", headers={"host": "localhost:8000"}).status_code == 200
    assert client.get("/api/history", headers={"host": "[::1]:8000"}).status_code == 200


BODY = {"tmdb_id": 1, "title": "A", "watched_date": "2026-10-01"}


@pytest.mark.parametrize("origin", ["https://evil.example", "null", "http://127.0.0.1.evil.example:8000"])
def test_cross_site_post_rejected(client, origin):
    # CSRF: başka bir sitenin (gövdesiz) form POST'u loopback'ten gelir; Origin ile reddedilir.
    created = client.post("/api/log", json=BODY).json()["id"]
    main.db.update_entry_status(created, "failed", "x")
    resp = client.post(f"/api/log/{created}/retry", headers={"origin": origin})
    assert resp.status_code == 403
    assert resp.json() == {"detail": "Başka bir siteden gelen istek reddedildi."}
    assert main.db.get_entry(created).status == "failed"  # kuyruğa alınmadı
    assert client.post("/api/log", json=BODY, headers={"origin": origin}).status_code == 403


def test_cross_site_fetch_metadata_rejected(client):
    resp = client.post("/api/log", json=BODY, headers={"sec-fetch-site": "cross-site"})
    assert resp.status_code == 403


@pytest.mark.parametrize("origin", ["http://127.0.0.1:8000", "http://localhost:8000", "http://[::1]:8000"])
def test_same_origin_post_allowed(client, origin):
    headers = {"origin": origin, "sec-fetch-site": "same-origin"}
    assert client.post("/api/log", json=BODY, headers=headers).status_code == 201


def test_cross_site_get_still_allowed(client):
    # Okuma uçları durum değiştirmez; yanıtı başka site zaten CORS yüzünden okuyamaz.
    assert client.get("/api/history", headers={"origin": "https://evil.example"}).status_code == 200


def test_status_cdp_mode_without_session_file_does_not_point_to_login(monkeypatch, db_path, tmdb_mock):
    # CDP (önerilen) modunda oturum dosyası yoktur; "login.py çalıştır" yanlış yönlendirirdi.
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://localhost:9222")
    monkeypatch.setenv("TMDB_API_KEY", "test")
    tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={}))
    with TestClient(main.app) as c:
        data = c.get("/api/status").json()
    assert data["letterboxd_ok"] is True
    assert data["letterboxd_detail"] == main.CDP_SESSION_UNVERIFIED_DETAIL
    assert "login.py" not in data["letterboxd_detail"]


def test_status_cdp_mode_keeps_valid_session_file_result(monkeypatch, db_path, tmdb_mock, isolated_auth):
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://localhost:9222")
    monkeypatch.setenv("TMDB_API_KEY", "test")
    tmdb_mock.get("/configuration").mock(return_value=httpx.Response(200, json={}))
    write_fake_session(isolated_auth, username="dosyadan")
    with TestClient(main.app) as c:
        data = c.get("/api/status").json()
    assert data["letterboxd_ok"] is True and data["letterboxd_username"] == "dosyadan"
