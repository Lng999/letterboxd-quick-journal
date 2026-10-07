"""letterboxd.py yardımcıları ve selectors.py — Playwright başlatılmadan."""

from __future__ import annotations

import json
import re
import time
from datetime import date

from app import letterboxd as lb
from app import selectors as S
from tests.test_status_security import write_fake_session


def test_selectors_module_imports_and_core_constants():
    assert S.TMDB_URL.format(tmdb_id=278) == "https://letterboxd.com/tmdb/278/"
    assert isinstance(S.FILM_URL_RE, re.Pattern)
    m = S.FILM_URL_RE.match("https://letterboxd.com/film/the-shawshank-redemption/")
    assert m and m.group(1) == "the-shawshank-redemption"
    assert not S.FILM_URL_RE.match("https://letterboxd.com/tmdb/278/")
    for name in ("LOG_TRIGGER", "MODAL_SHOWN", "COMPOSE_STEP", "SAVE_BUTTON_ENABLED", "DATE_HIDDEN",
                 "DATE_LABEL", "REWATCH", "LIKE", "REVIEW", "SPOILERS", "RATING_BACKING", "RATEIT",
                 "SAVE_RESPONSE_SUBSTR", "JS_PERSON", "JS_FORM_STATE"):
        assert isinstance(getattr(S, name), str) and getattr(S, name)


def test_error_messages_exact():
    assert str(lb.SessionExpired()) == "Oturum süresi doldu, python scripts/login.py çalıştır."
    assert str(lb.FilmNotFound()) == "Film Letterboxd'da bulunamadı. \"Letterboxd'da aç\" bağlantısını dene."
    assert str(lb.CloudflareBlocked()) == "Cloudflare doğrulaması engelledi; HEADLESS=false ile dene."
    assert str(lb.ProfileLocked()) == "Tarayıcı profili kullanımda; sunucuyu durdurup tekrar dene."
    assert str(lb.SaveUnverified()) == (
        "Kayıt gönderildi ama sonuç doğrulanamadı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
    )
    for cls in (lb.SessionExpired, lb.FilmNotFound, lb.CloudflareBlocked, lb.ProfileLocked, lb.SaveUnverified):
        assert issubclass(cls, lb.LetterboxdError)


def test_check_session_file_missing(isolated_auth):
    st = lb.check_session_file(isolated_auth)
    assert st.ok is False and st.detail == "Oturum dosyası yok. python scripts/login.py çalıştır."


def test_check_session_file_ok(isolated_auth):
    write_fake_session(isolated_auth, username="mustafa")
    st = lb.check_session_file(isolated_auth)
    # SESSION_COOKIE_NAMES boş → ok ama "çerez adı doğrulanmadı" uyarısıyla.
    assert S.SESSION_COOKIE_NAMES == ()
    assert st.ok is True and st.username == "mustafa"
    assert st.detail == (
        "Oturum dosyası var; çerez adı doğrulanmadı (canlı doğrulama için /api/status?live=1)."
    )
    assert st.detail == lb.SESSION_COOKIE_UNVERIFIED_DETAIL
    # Varsayılan auth_dir ayarlardan (AUTH_DIR) gelir.
    assert lb.check_session_file().ok is True


def test_check_session_file_expired_cookie(isolated_auth):
    write_fake_session(isolated_auth, expires=time.time() - 60)
    st = lb.check_session_file(isolated_auth)
    assert st.ok is False
    assert st.detail == lb.SESSION_EXPIRED_MESSAGE


def test_check_session_file_only_non_session_cookies(isolated_auth):
    write_fake_session(isolated_auth)
    state = json.loads((isolated_auth / "storage_state.json").read_text())
    state["cookies"] = [c for c in state["cookies"] if c["name"] == "cf_clearance"]
    (isolated_auth / "storage_state.json").write_text(json.dumps(state))
    st = lb.check_session_file(isolated_auth)
    assert st.ok is False and "oturum çerezi yok" in st.detail


def test_check_session_file_no_letterboxd_cookie_and_garbage(isolated_auth):
    write_fake_session(isolated_auth)
    (isolated_auth / "storage_state.json").write_text(json.dumps({"cookies": [
        {"name": "x", "value": "v", "domain": "example.com", "expires": -1}]}))
    assert "Letterboxd çerezi yok" in lb.check_session_file(isolated_auth).detail
    (isolated_auth / "storage_state.json").write_text("{bozuk")
    assert "okunamadı" in lb.check_session_file(isolated_auth).detail
    (isolated_auth / "session_meta.json").unlink()
    assert "session_meta.json" in lb.check_session_file(isolated_auth).detail


def test_check_session_file_known_cookie_name_is_definitive(isolated_auth, monkeypatch):
    write_fake_session(isolated_auth)
    monkeypatch.setattr(S, "SESSION_COOKIE_NAMES", ("letterboxd.signed.in.as",))
    st = lb.check_session_file(isolated_auth)
    assert st.ok is True and st.detail is None
    # Ad listesi dolu ama eşleşen çerez yok → ok değil.
    monkeypatch.setattr(S, "SESSION_COOKIE_NAMES", ("baska.cerez",))
    st = lb.check_session_file(isolated_auth)
    assert st.ok is False and "oturum çerezi yok" in st.detail


def test_check_session_file_never_returns_cookie_values(isolated_auth, monkeypatch):
    write_fake_session(isolated_auth)
    monkeypatch.setattr(S, "SESSION_COOKIE_NAMES", ("letterboxd.signed.in.as",))
    st = lb.check_session_file(isolated_auth)
    assert "y" not in (st.detail or "") and st.as_dict() == {"ok": True, "username": "tester", "detail": None}


async def test_save_session_files_writes_0600_and_names_only(isolated_auth):
    class FakeContext:
        async def storage_state(self):
            return {"cookies": [
                {"name": "sess", "value": "GIZLI", "domain": ".letterboxd.com", "expires": 2_000_000_000},
                {"name": "other", "value": "z", "domain": "example.com", "expires": 1},
            ], "origins": []}

    meta = await lb.save_session_files(FakeContext(), isolated_auth, "mustafa")
    assert meta["cookie_names"] == ["sess"]
    assert meta["cookie_max_expiry"] == 2_000_000_000
    assert meta["username_hint"] == "mustafa"
    meta_text = (isolated_auth / "session_meta.json").read_text()
    assert "GIZLI" not in meta_text
    for name in ("storage_state.json", "session_meta.json"):
        assert ((isolated_auth / name).stat().st_mode & 0o777) == 0o600
    assert lb.check_session_file(isolated_auth).ok is True


def test_date_label_matches():
    d = date(2026, 10, 8)
    assert lb.date_label_matches("8 Oct 2026", d)
    assert lb.date_label_matches("08 October 2026", d)
    assert lb.date_label_matches("8 Oct", d)
    assert not lb.date_label_matches("9 Oct 2026", d)
    assert not lb.date_label_matches("8 Nov 2026", d)
    assert not lb.date_label_matches("8 Oct 2025", d)
    assert not lb.date_label_matches("", d)
    assert lb.date_label_matches("Today", d, today=d)
    assert lb.date_label_matches("Yesterday", date(2026, 10, 7), today=d)


def test_rating_helpers():
    assert lb.rating_to_n10(None) == 0
    assert lb.rating_to_n10(0.5) == 1
    assert lb.rating_to_n10(4.5) == 9
    assert lb.rating_to_n10(5.0) == 10
    assert lb.rateit_click_offset(9) == 9 * 13 - 6
    assert lb.LetterboxdClient._rating_ok({"backing": 9, "widget": 9}, 9)
    assert lb.LetterboxdClient._rating_ok({"backing": 9, "widget": None}, 9)
    assert not lb.LetterboxdClient._rating_ok({"backing": 0, "widget": 9}, 9)
    assert not lb.LetterboxdClient._rating_ok({"backing": None, "widget": None}, 0)


def test_launch_error_translation():
    assert isinstance(lb._translate_launch_error(Exception("Failed: ProcessSingleton lock")), lb.ProfileLocked)
    err = lb._translate_launch_error(Exception("Executable doesn't exist at /x"))
    assert isinstance(err, lb.LetterboxdError) and "playwright install chromium" in str(err)
    assert lb._translate_launch_error(Exception("başka")) is None


def test_client_construction_does_not_launch(isolated_auth):
    c = lb.LetterboxdClient(auth_dir=isolated_auth, headless=True)
    assert c.paths["profile"] == isolated_auth / "chromium-profile"
    assert not (isolated_auth / "chromium-profile").exists()


# --- Save sonrası belirsiz sonuç (Playwright başlatılmadan, sahte sayfa ile) ---------------


class _FakeLocator:
    def __init__(self, page):
        self.page = page

    @property
    def first(self):
        return self

    async def click(self):
        self.page.clicked = True

    async def wait_for(self, **kwargs):
        from playwright.async_api import TimeoutError as PWTimeout

        raise PWTimeout("başarı mesajı yok")


class _FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    async def json(self):
        return self._body


class _FakeRespInfo:
    def __init__(self, response):
        self._response = response

    @property
    def value(self):
        async def _value():
            if self._response is None:
                from playwright.async_api import TimeoutError as PWTimeout

                raise PWTimeout("yanıt yok")
            return self._response

        return _value()


class _FakeExpect:
    def __init__(self, response):
        self._response = response

    async def __aenter__(self):
        return _FakeRespInfo(self._response)

    async def __aexit__(self, *exc):
        return False


class _FakeSavePage:
    def __init__(self, response=None):
        self.clicked = False
        self._response = response

    def locator(self, selector):
        return _FakeLocator(self)

    def get_by_text(self, text):
        return _FakeLocator(self)

    def expect_response(self, predicate, timeout):
        return _FakeExpect(self._response)

    async def wait_for_selector(self, *args, **kwargs):
        from playwright.async_api import TimeoutError as PWTimeout

        raise PWTimeout("modal kapanmadı")


async def test_save_without_response_or_success_raises_save_unverified(isolated_auth):
    import pytest

    client = lb.LetterboxdClient(auth_dir=isolated_auth, headless=True)
    page = _FakeSavePage(response=None)
    with pytest.raises(lb.SaveUnverified) as info:
        await client._save_and_verify(page, film_slug="film", film_lid="abc")
    assert page.clicked is True
    assert str(info.value) == (
        "Kayıt gönderildi ama sonuç doğrulanamadı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
    )


async def test_save_rejected_with_4xx_is_plain_letterboxd_error(isolated_auth):
    import pytest

    client = lb.LetterboxdClient(auth_dir=isolated_auth, headless=True)
    page = _FakeSavePage(response=_FakeResponse(400, {"message": "Geçersiz form"}))
    with pytest.raises(lb.LetterboxdError) as info:
        await client._save_and_verify(page, film_slug="film", film_lid="abc")
    assert not isinstance(info.value, lb.SaveUnverified)
    assert "HTTP 400" in str(info.value)
