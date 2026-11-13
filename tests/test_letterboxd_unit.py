"""letterboxd.py yardımcıları ve selectors.py — Playwright başlatılmadan."""

from __future__ import annotations

import json
import os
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
    if os.name != "nt":  # Windows'ta POSIX izin bitleri yok (os.chmod yalnızca salt-okunur bayrağı).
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


def test_parse_picker_header():
    assert lb.parse_picker_header("October, 2026") == (2026, 10)
    assert lb.parse_picker_header("  january 2024 ") == (2024, 1)
    assert lb.parse_picker_header("December, 1999") == (1999, 12)
    assert lb.parse_picker_header("") is None
    assert lb.parse_picker_header("Ekim, 2026") is None  # ay adı İngilizce değil
    assert lb.parse_picker_header("Octember, 2026") is None


def test_datepicker_selectors_and_js_exist():
    for name in ("DATEPICKER_TRIGGER", "DATEPICKER_VISIBLE", "DATEPICKER_MONTH",
                 "DATEPICKER_PREV", "DATEPICKER_NEXT", "JS_PICK_DAY"):
        assert isinstance(getattr(S, name), str) and getattr(S, name)
    assert len(S.DATEPICKER_MONTH_NAMES) == 12
    assert S.DATEPICKER_MONTH_NAMES[9] == "october"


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


# --- CDP modu: gerçek Brave'e connect_over_cdp (Playwright başlatılmadan, sahte pw ile) ----------


class _CountZeroLocator:
    async def count(self):
        return 0


class _FakeLivePage:
    def __init__(self, person=None):
        self.closed = False
        self.default_timeout = None
        self._person = person if person is not None else {"loggedIn": True, "username": "Lng999"}
        self.goto_urls = []

    def set_default_timeout(self, ms):
        self.default_timeout = ms

    async def goto(self, url, **kwargs):
        self.goto_urls.append(url)

    async def title(self):
        return "Letterboxd • Social film discovery"

    def locator(self, selector):
        return _CountZeroLocator()

    async def evaluate(self, js, *args):
        return self._person

    async def wait_for_load_state(self, *args, **kwargs):
        return None

    async def close(self):
        self.closed = True


class _FakeCDPContext:
    def __init__(self, pages=None):
        self.pages = list(pages or [])
        self.new_pages = []
        self.closed = False

    async def new_page(self):
        page = _FakeLivePage()
        self.new_pages.append(page)
        self.pages.append(page)
        return page

    async def close(self):
        self.closed = True


class _FakeCDPBrowser:
    def __init__(self, contexts):
        self.contexts = list(contexts)
        self.new_contexts = 0
        self.closed = False

    async def new_context(self):
        self.new_contexts += 1
        ctx = _FakeCDPContext()
        self.contexts.append(ctx)
        return ctx

    async def close(self):
        self.closed = True


class _FakeChromium:
    def __init__(self, *, browser=None, error=None):
        self._browser = browser
        self._error = error
        self.connect_calls = []

    async def connect_over_cdp(self, url):
        self.connect_calls.append(url)
        if self._error is not None:
            raise self._error
        return self._browser


class _FakePW:
    def __init__(self, chromium):
        self.chromium = chromium


class _FakeAsyncPlaywrightCM:
    def __init__(self, pw):
        self._pw = pw

    async def __aenter__(self):
        return self._pw

    async def __aexit__(self, *exc):
        return False


def test_cdp_settings_defaults_and_override(monkeypatch):
    from app.config import DEFAULT_BRAVE_PATH, DEFAULT_CDP_URL, get_settings

    monkeypatch.delenv("LETTERBOXD_CDP_URL", raising=False)
    monkeypatch.delenv("BRAVE_PATH", raising=False)
    s = get_settings()
    assert s.cdp_url == DEFAULT_CDP_URL and s.cdp_enabled is True
    assert s.brave_path == DEFAULT_BRAVE_PATH
    # Boş string → CDP kapalı (eski launch yoluna düşülür).
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "")
    assert get_settings().cdp_enabled is False
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://127.0.0.1:9333")
    assert get_settings().cdp_url == "http://127.0.0.1:9333"


def test_client_picks_up_cdp_from_settings(isolated_auth, monkeypatch):
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://localhost:9222")
    c = lb.LetterboxdClient(auth_dir=isolated_auth)
    assert c.cdp_enabled is True and c.cdp_url == "http://localhost:9222"
    # Açık override boş string → CDP kapalı.
    c2 = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="")
    assert c2.cdp_enabled is False


async def test_page_session_cdp_reuses_context_and_closes_only_page(isolated_auth):
    ctx = _FakeCDPContext()
    browser = _FakeCDPBrowser([ctx])
    pw = _FakePW(_FakeChromium(browser=browser))
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    async with client._page_session(pw) as page:
        assert page is ctx.new_pages[0]
    assert pw.chromium.connect_calls == ["http://localhost:9222"]
    assert browser.new_contexts == 0  # mevcut context yeniden kullanıldı, yenisi açılmadı
    assert ctx.new_pages[0].closed is True  # yalnızca kendi açtığımız sekme kapandı
    assert ctx.closed is False  # kullanıcının context'i kapatılmadı
    assert browser.closed is True  # CDP bağlantısı koparıldı (Brave kapanmaz)


async def test_page_session_cdp_connect_failure_raises_browser_not_running(isolated_auth):
    import pytest
    from playwright.async_api import Error as PlaywrightError

    pw = _FakePW(_FakeChromium(error=PlaywrightError("connect ECONNREFUSED 127.0.0.1:9222")))
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    with pytest.raises(lb.BrowserNotRunning) as info:
        async with client._page_session(pw):
            pass
    assert str(info.value) == "Tarayıcı açık değil, python scripts/start_browser.py çalıştır."
    assert issubclass(lb.BrowserNotRunning, lb.LetterboxdError)


class _FakeDPLoc:
    def __init__(self, page, kind):
        self.page, self.kind = page, kind

    @property
    def first(self):
        return self

    async def count(self):
        return 1

    async def inner_text(self):
        return self.page.month_header()

    async def click(self, timeout=None):
        self.page.do_click(self.kind)


class _FakeDatepickerPage:
    """Datepicker'ı taklit eder: next/prev ayı ilerletir, evaluate(JS_PICK_DAY) günü kaydeder."""

    def __init__(self, start_ym, *, movable=True, day_clickable=True):
        self.cur = list(start_ym)  # [year, month]
        self.movable = movable
        self.day_clickable = day_clickable
        self.clicked_day = None
        self.trigger_clicked = False
        self.nav_clicks = 0

    def month_header(self):
        return f"{S.DATEPICKER_MONTH_NAMES[self.cur[1] - 1].capitalize()}, {self.cur[0]:04d}"

    def do_click(self, kind):
        if kind == "trigger":
            self.trigger_clicked = True
        elif kind in ("next", "prev") and self.movable:
            self.nav_clicks += 1
            step = 1 if kind == "next" else -1
            self.cur[1] += step
            if self.cur[1] == 13:
                self.cur[1], self.cur[0] = 1, self.cur[0] + 1
            elif self.cur[1] == 0:
                self.cur[1], self.cur[0] = 12, self.cur[0] - 1

    def locator(self, sel):
        kind = {
            S.DATEPICKER_TRIGGER: "trigger", S.DATEPICKER_MONTH: "month",
            S.DATEPICKER_NEXT: "next", S.DATEPICKER_PREV: "prev",
        }.get(sel, "other")
        return _FakeDPLoc(self, kind)

    async def wait_for_selector(self, *args, **kwargs):
        return None

    async def wait_for_timeout(self, ms):
        return None

    async def evaluate(self, js, day):
        if self.day_clickable:
            self.clicked_day = day
            return True
        return False


async def test_set_date_via_picker_same_month_clicks_day(isolated_auth):
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    page = _FakeDatepickerPage((2026, 10))
    ok = await client._set_date_via_picker(page, date(2026, 10, 8))
    assert ok is True
    assert page.trigger_clicked is True
    assert page.clicked_day == 8 and page.nav_clicks == 0


async def test_set_date_via_picker_navigates_forward(isolated_auth):
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    page = _FakeDatepickerPage((2026, 8))
    ok = await client._set_date_via_picker(page, date(2026, 11, 3))
    assert ok is True and page.clicked_day == 3 and page.nav_clicks == 3


async def test_set_date_via_picker_unreachable_returns_false_without_clicking(isolated_auth):
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    # movable=False → başlık hiç değişmez; hedefe ulaşılamaz → gün TIKLANMAMALI.
    page = _FakeDatepickerPage((2020, 1), movable=False)
    ok = await client._set_date_via_picker(page, date(2026, 10, 8))
    assert ok is False and page.clicked_day is None


async def test_connect_cdp_non_connection_error_is_generic_and_hides_detail(isolated_auth):
    import pytest
    from playwright.async_api import Error as PlaywrightError

    # Erişim var ama protokol/URL hatası: BrowserNotRunning DEĞİL, genel LetterboxdError.
    secret_url = "http://user:TOKEN123@remote:9222 bozuk protokol"
    pw = _FakePW(_FakeChromium(error=PlaywrightError(secret_url)))
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    with pytest.raises(lb.LetterboxdError) as info:
        await client.connect_cdp(pw)
    assert not isinstance(info.value, lb.BrowserNotRunning)
    # Hata metni (olası token) dışarı sızmaz; yalnızca istisna sınıf adı geçer.
    assert "TOKEN123" not in str(info.value) and "Error" in str(info.value)


def test_cdp_url_excluded_from_settings_repr(monkeypatch):
    from app.config import get_settings

    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://user:SECRETTOKEN@remote:9222")
    s = get_settings()
    assert "SECRETTOKEN" not in repr(s)
    assert s.cdp_url == "http://user:SECRETTOKEN@remote:9222"  # değerin kendisi erişilebilir


async def test_page_session_launch_fallback_when_cdp_disabled(isolated_auth):
    ctx = _FakeCDPContext(pages=[_FakeLivePage()])
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="")
    assert client.cdp_enabled is False

    async def fake_launch(pw, **kwargs):
        return ctx

    client.launch_context = fake_launch  # type: ignore[assignment]
    chromium = _FakeChromium()  # connect_over_cdp çağrılmamalı
    pw = _FakePW(chromium)
    async with client._page_session(pw) as page:
        assert page is ctx.pages[0]
    assert chromium.connect_calls == []  # CDP yolu kullanılmadı
    assert ctx.closed is True  # launch yolunda context kapatılır


async def test_check_session_live_cdp_reports_logged_in(isolated_auth, monkeypatch):
    ctx = _FakeCDPContext()
    browser = _FakeCDPBrowser([ctx])
    pw = _FakePW(_FakeChromium(browser=browser))
    monkeypatch.setattr(
        "playwright.async_api.async_playwright", lambda: _FakeAsyncPlaywrightCM(pw)
    )
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    st = await client.check_session_live()
    assert st.ok is True and st.username == "Lng999" and st.detail is None
    assert browser.closed is True and ctx.closed is False
    assert ctx.new_pages[0].goto_urls == [S.HOME_URL]


async def test_check_session_live_cdp_browser_not_running(isolated_auth, monkeypatch):
    from playwright.async_api import Error as PlaywrightError

    pw = _FakePW(_FakeChromium(error=PlaywrightError("connect ECONNREFUSED")))
    monkeypatch.setattr(
        "playwright.async_api.async_playwright", lambda: _FakeAsyncPlaywrightCM(pw)
    )
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    st = await client.check_session_live()
    assert st.ok is False
    assert st.detail == "Tarayıcı açık değil, python scripts/start_browser.py çalıştır."


async def test_save_session_files_keeps_only_letterboxd_data(isolated_auth):
    # CDP modunda context kullanıcının Brave profilidir: başka sitelerin çerez/localStorage'ı diske yazılmamalı.
    class FakeContext:
        async def storage_state(self):
            return {
                "cookies": [
                    {"name": "sess", "value": "LB", "domain": ".letterboxd.com", "expires": 2_000_000_000},
                    {"name": "bank", "value": "BANKA-GIZLI", "domain": ".bank.example", "expires": 2_000_000_000},
                    {"name": "x", "value": "SAHTE-GIZLI", "domain": "notletterboxd.com", "expires": -1},
                ],
                "origins": [
                    {"origin": "https://letterboxd.com", "localStorage": [{"name": "a", "value": "1"}]},
                    {"origin": "https://mail.example", "localStorage": [{"name": "tok", "value": "POSTA-GIZLI"}]},
                ],
            }

    await lb.save_session_files(FakeContext(), isolated_auth, "u")
    text = (isolated_auth / "storage_state.json").read_text(encoding="utf-8")
    for secret in ("BANKA-GIZLI", "SAHTE-GIZLI", "POSTA-GIZLI"):
        assert secret not in text
    state = json.loads(text)
    assert [c["name"] for c in state["cookies"]] == ["sess"]
    assert [o["origin"] for o in state["origins"]] == ["https://letterboxd.com"]


async def test_check_session_live_cdp_logged_out_points_to_brave(isolated_auth, monkeypatch):
    # CDP modunda login.py ayrı bir Chromium profili açar; Brave'deki oturumu düzeltmez → doğru yönlendirme.
    class LoggedOutContext(_FakeCDPContext):
        async def new_page(self):
            page = _FakeLivePage(person={"loggedIn": False})
            self.new_pages.append(page)
            return page

    pw = _FakePW(_FakeChromium(browser=_FakeCDPBrowser([LoggedOutContext()])))
    monkeypatch.setattr("playwright.async_api.async_playwright", lambda: _FakeAsyncPlaywrightCM(pw))
    client = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    st = await client.check_session_live()
    assert st.ok is False and st.detail == lb.CDP_SESSION_EXPIRED_MESSAGE
    assert "login.py" not in st.detail and "Brave" in st.detail


def test_session_expired_message_depends_on_mode(isolated_auth):
    cdp = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="http://localhost:9222")
    fallback = lb.LetterboxdClient(auth_dir=isolated_auth, cdp_url="")
    assert str(cdp._session_expired()) == lb.CDP_SESSION_EXPIRED_MESSAGE
    assert str(fallback._session_expired()) == "Oturum süresi doldu, python scripts/login.py çalıştır."
    assert isinstance(cdp._session_expired(), lb.SessionExpired)
