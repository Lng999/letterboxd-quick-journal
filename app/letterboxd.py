"""Letterboxd tarayıcı otomasyonu (Playwright async API).

- Oturum: kalıcı Chromium profili (auth/chromium-profile/). login.py ve işçi AYNI profili kullanır;
  Cloudflare cf_clearance çerezi UA+IP'ye bağlı olduğundan UA'ya dokunulmaz.
- Her çağrı tek sayfa + modal açar; döngü yoktur, siteye yük bindirilmez.
- Güvenlik: çerez / oturum değerleri ASLA loglanmaz veya hata mesajına konmaz.
- Tüm seçiciler app/selectors.py içindedir.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from . import selectors as S
from .config import get_settings
from .models import Entry

log = logging.getLogger("letterboxd")

SESSION_EXPIRED_MESSAGE = "Oturum süresi doldu, python scripts/login.py çalıştır."
# CDP modunda login.py (ayrı Chromium profili) işe yaramaz: giriş kullanıcının Brave penceresinde yapılır.
CDP_SESSION_EXPIRED_MESSAGE = (
    "Letterboxd oturumu kapalı. Brave penceresinde giriş yap (Brave kapalıysa: python scripts/start_browser.py)."
)
CDP_SESSION_UNVERIFIED_DETAIL = (
    "CDP modu: oturum Brave'de tutulur ve kayıt sırasında doğrulanır (canlı kontrol için /api/status?live=1)."
)
FILM_NOT_FOUND_MESSAGE = "Film Letterboxd'da bulunamadı. \"Letterboxd'da aç\" bağlantısını dene."
CLOUDFLARE_MESSAGE = "Cloudflare doğrulaması engelledi; HEADLESS=false ile dene."
PROFILE_LOCKED_MESSAGE = "Tarayıcı profili kullanımda; sunucuyu durdurup tekrar dene."
BROWSER_MISSING_MESSAGE = "Chromium kurulu değil. Şunu çalıştır: .venv/bin/playwright install chromium"
BROWSER_NOT_RUNNING_MESSAGE = "Tarayıcı açık değil, python scripts/start_browser.py çalıştır."
NO_SESSION_FILE_MESSAGE = "Oturum dosyası yok. python scripts/login.py çalıştır."
SAVE_UNVERIFIED_MESSAGE = (
    "Kayıt gönderildi ama sonuç doğrulanamadı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
)
SESSION_COOKIE_UNVERIFIED_DETAIL = (
    "Oturum dosyası var; çerez adı doğrulanmadı (canlı doğrulama için /api/status?live=1)."
)
SAVE_STEP = "kaydetme"

PROFILE_DIRNAME = "chromium-profile"
STORAGE_STATE_FILENAME = "storage_state.json"
SESSION_META_FILENAME = "session_meta.json"
DRY_RUN_SCREENSHOT = "last-dry-run.png"
DRY_RUN_MODAL_HTML = "last-modal.html"
ERROR_SCREENSHOT = "last-error.png"

VIEWPORT = {"width": 1280, "height": 900}
LOCALE = "en-US"
NAV_TIMEOUT_MS = 30_000
MODAL_TIMEOUT_MS = 15_000
SAVE_RESPONSE_TIMEOUT_MS = 30_000
SUCCESS_FALLBACK_TIMEOUT_MS = 10_000

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_LOCK_HINTS = ("processsingleton", "singletonlock", "profile is already in use", "user data directory is already in use")
# CDP'ye hiç erişilememe işaretleri (debug portu kapalı / Brave çalışmıyor) → BrowserNotRunning.
# Diğer Playwright hataları (bozuk URL, TLS, protokol vb.) genel LetterboxdError olarak geçer.
_CDP_UNREACHABLE_HINTS = (
    "econnrefused", "connection refused", "actively refused", "could not connect",
    "could not find", "connect econn", "connection closed", "websocket error",
    "etimedout", "enotfound", "ehostunreach", "connection error", "connect error",
)


# ---------------------------------------------------------------------------
# Hatalar
# ---------------------------------------------------------------------------


class LetterboxdError(Exception):
    """Kullanıcıya gösterilebilir (Türkçe) Letterboxd hatası."""


class SessionExpired(LetterboxdError):
    def __init__(self, message: str = SESSION_EXPIRED_MESSAGE) -> None:
        super().__init__(message)


class FilmNotFound(LetterboxdError):
    def __init__(self, message: str = FILM_NOT_FOUND_MESSAGE) -> None:
        super().__init__(message)


class CloudflareBlocked(LetterboxdError):
    def __init__(self, message: str = CLOUDFLARE_MESSAGE) -> None:
        super().__init__(message)


class ProfileLocked(LetterboxdError):
    def __init__(self, message: str = PROFILE_LOCKED_MESSAGE) -> None:
        super().__init__(message)


class BrowserNotRunning(LetterboxdError):
    """CDP modunda kullanıcının Brave tarayıcısına bağlanılamadı (debug portu kapalı)."""

    def __init__(self, message: str = BROWSER_NOT_RUNNING_MESSAGE) -> None:
        super().__init__(message)


class SaveUnverified(LetterboxdError):
    """Save'e TIKLANDIKTAN sonra sonuç doğrulanamadı: kayıt Letterboxd'a yazılmış olabilir.

    Otomatik yeniden deneme YAPILMAZ (mükerrer kayıt riski); kullanıcı günlüğü kontrol etmeli.
    """

    def __init__(self, message: str = SAVE_UNVERIFIED_MESSAGE) -> None:
        super().__init__(message)


# ---------------------------------------------------------------------------
# Oturum durumu ve dosyaları
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SessionStatus:
    ok: bool
    username: str | None = None
    detail: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def auth_paths(auth_dir: Path | None = None) -> dict[str, Path]:
    base = Path(auth_dir) if auth_dir is not None else get_settings().auth_dir
    return {
        "dir": base,
        "profile": base / PROFILE_DIRNAME,
        "storage_state": base / STORAGE_STATE_FILENAME,
        "session_meta": base / SESSION_META_FILENAME,
    }


def _is_letterboxd_cookie(cookie: dict[str, Any]) -> bool:
    domain = str(cookie.get("domain") or "").lstrip(".").lower()
    return domain == S.COOKIE_DOMAIN_SUFFIX or domain.endswith("." + S.COOKIE_DOMAIN_SUFFIX)


def _is_letterboxd_origin(origin: Any) -> bool:
    try:
        host = (urlsplit(str(origin or "")).hostname or "").lower()
    except ValueError:
        return False
    return host == S.COOKIE_DOMAIN_SUFFIX or host.endswith("." + S.COOKIE_DOMAIN_SUFFIX)


def _session_cookie_candidates(cookies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lb = [c for c in cookies if isinstance(c, dict) and _is_letterboxd_cookie(c)]
    if S.SESSION_COOKIE_NAMES:
        return [c for c in lb if c.get("name") in S.SESSION_COOKIE_NAMES]
    # Asıl oturum çerezinin adı bilinmiyor (selectors.py TODO) → bilinen oturum-dışı çerezleri ele.
    return [
        c
        for c in lb
        if c.get("name") not in S.NON_SESSION_COOKIE_NAMES
        and not str(c.get("name") or "").startswith(S.NON_SESSION_COOKIE_PREFIXES)
    ]


def _cookie_alive(cookie: dict[str, Any], now: float) -> bool:
    expires = cookie.get("expires")
    if expires is None:
        return True
    try:
        expires = float(expires)
    except (TypeError, ValueError):
        return True
    # -1 → tarayıcı oturumu çerezi (süresi yok).
    return expires <= 0 or expires > now


def check_session_file(auth_dir: Path | None = None, *, now: float | None = None) -> SessionStatus:
    """Dosya tabanlı hızlı kontrol: canlı istek YOK. Çerez değerleri okunmaz/döndürülmez."""
    paths = auth_paths(auth_dir)
    now = time.time() if now is None else now
    state_path, meta_path = paths["storage_state"], paths["session_meta"]
    if not state_path.is_file():
        return SessionStatus(False, None, NO_SESSION_FILE_MESSAGE)
    if not meta_path.is_file():
        return SessionStatus(
            False, None, "Oturum bilgisi (session_meta.json) eksik. python scripts/login.py çalıştır."
        )
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        cookies = state.get("cookies") or []
        if not isinstance(cookies, list) or not isinstance(meta, dict):
            raise ValueError
    except (OSError, ValueError, AttributeError):
        return SessionStatus(False, None, "Oturum dosyası okunamadı. python scripts/login.py çalıştır.")

    username = meta.get("username_hint") or None
    if not any(isinstance(c, dict) and _is_letterboxd_cookie(c) for c in cookies):
        return SessionStatus(
            False, username, "Oturum dosyasında Letterboxd çerezi yok. python scripts/login.py çalıştır."
        )
    candidates = _session_cookie_candidates(cookies)
    if not candidates:
        return SessionStatus(
            False, username, "Oturum dosyasında Letterboxd oturum çerezi yok. python scripts/login.py çalıştır."
        )
    if not any(_cookie_alive(c, now) for c in candidates):
        return SessionStatus(False, username, SESSION_EXPIRED_MESSAGE)
    if not S.SESSION_COOKIE_NAMES:
        # Asıl oturum çerezinin adı bilinmiyor → sezgisel sonuç; kesin "giriş yapılmış" denemez.
        return SessionStatus(True, username, SESSION_COOKIE_UNVERIFIED_DETAIL)
    return SessionStatus(True, username, None)


def _write_private(path: Path, text: str) -> None:
    """Dosyayı 0600 izniyle atomik yazar."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


async def save_session_files(context: Any, auth_dir: Path | None = None, username: str | None = None) -> dict:
    """storage_state.json + session_meta.json yazar (0600). Dönen meta yalnızca çerez ADLARINI içerir.

    Dosyaya yalnızca letterboxd.com çerezleri/kökenleri yazılır: CDP modunda context kullanıcının Brave
    profilidir ve storage_state() oradaki TÜM sitelerin çerezlerini + localStorage'ını döndürür. Dosyayı
    okuyan tek yer check_session_file'dır ve o da yalnızca Letterboxd çerezlerine bakar.
    """
    paths = auth_paths(auth_dir)
    raw = await context.storage_state()
    state = {
        "cookies": [c for c in raw.get("cookies") or [] if isinstance(c, dict) and _is_letterboxd_cookie(c)],
        "origins": [o for o in raw.get("origins") or [] if isinstance(o, dict) and _is_letterboxd_origin(o.get("origin"))],
    }
    _write_private(paths["storage_state"], json.dumps(state))

    if username is None and paths["session_meta"].is_file():
        try:  # önceki kullanıcı adı ipucunu koru
            username = json.loads(paths["session_meta"].read_text(encoding="utf-8")).get("username_hint")
        except (OSError, ValueError, AttributeError):
            username = None
    lb = [c for c in state.get("cookies", []) if _is_letterboxd_cookie(c)]
    expiries = [float(c["expires"]) for c in lb if isinstance(c.get("expires"), (int, float)) and c["expires"] > 0]
    meta = {
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "username_hint": username or None,
        "cookie_names": sorted({str(c.get("name")) for c in lb}),
        "cookie_max_expiry": int(max(expiries)) if expiries else None,
    }
    _write_private(paths["session_meta"], json.dumps(meta, ensure_ascii=False, indent=2))
    return meta


# ---------------------------------------------------------------------------
# Yardımcılar (saf, test edilebilir)
# ---------------------------------------------------------------------------


def date_label_matches(label: str, target: date, *, today: date | None = None) -> bool:
    """Görünen tarih etiketi ("8 Oct 2026") hedef tarihle uyuşuyor mu (gün + ay, varsa yıl)."""
    text = (label or "").strip().lower()
    today = today or date.today()
    for word, back in S.DATE_LABEL_RELATIVE.items():
        if text == word:
            return target == today - timedelta(days=back)
    m = re.search(r"(\d{1,2})\s+([a-z]{3})[a-z]*\.?(?:,?\s+(\d{4}))?", text)
    if not m:
        return False
    day, mon, year = int(m.group(1)), m.group(2), m.group(3)
    if mon not in _MONTHS:
        return False
    if day != target.day or _MONTHS.index(mon) + 1 != target.month:
        return False
    return year is None or int(year) == target.year


def parse_picker_header(text: str) -> tuple[int, int] | None:
    """Datepicker başlığını ("October, 2026") (yıl, ay) olarak çözer; çözülemezse None."""
    t = (text or "").strip().lower()
    m = re.search(r"([a-z]+)\D+(\d{4})", t)
    if not m:
        return None
    month_name, year = m.group(1), int(m.group(2))
    if month_name not in S.DATEPICKER_MONTH_NAMES:
        return None
    return year, S.DATEPICKER_MONTH_NAMES.index(month_name) + 1


def rating_to_n10(rating: float | None) -> int:
    return 0 if rating is None else int(round(rating * 2))


def rateit_click_offset(n10: int, star_width: int = S.RATEIT_STAR_WIDTH) -> float:
    """rateit alanının sol kenarına göre tıklanacak x (n10'uncu yarım yıldızın ortasına yakın)."""
    return n10 * star_width - 6


def _short(text: str, limit: int = 160) -> str:
    first = " ".join(str(text).split())
    return first if len(first) <= limit else first[: limit - 1] + "…"


def _translate_launch_error(exc: Exception) -> LetterboxdError | None:
    msg = str(exc).lower()
    if any(h in msg for h in _LOCK_HINTS):
        return ProfileLocked()
    if "executable doesn't exist" in msg or "playwright install" in msg:
        return LetterboxdError(BROWSER_MISSING_MESSAGE)
    return None


# ---------------------------------------------------------------------------
# İstemci
# ---------------------------------------------------------------------------


class LetterboxdClient:
    """Kalıcı profil ile tek seferlik tarayıcı işleri. Eşzamanlılık kilidi çağıran tarafta (LogWorker.lock)."""

    def __init__(
        self,
        *,
        auth_dir: Path | None = None,
        headless: bool | None = None,
        cdp_url: str | None = None,
    ) -> None:
        settings = get_settings()
        self.auth_dir = Path(auth_dir) if auth_dir is not None else settings.auth_dir
        self.headless = settings.headless if headless is None else headless
        # CDP modu: boş/None olmayan bir adres → kullanıcının gerçek Brave'ine connect_over_cdp ile bağlan.
        self.cdp_url = settings.cdp_url if cdp_url is None else cdp_url

    def __repr__(self) -> str:
        return f"LetterboxdClient(headless={self.headless}, cdp={bool(self.cdp_url)})"

    @property
    def cdp_enabled(self) -> bool:
        return bool(self.cdp_url)

    @property
    def paths(self) -> dict[str, Path]:
        return auth_paths(self.auth_dir)

    def _session_expired(self) -> SessionExpired:
        """Moda uygun çözüm önerisiyle SessionExpired (CDP: Brave'de giriş; fallback: login.py)."""
        return SessionExpired(CDP_SESSION_EXPIRED_MESSAGE if self.cdp_enabled else SESSION_EXPIRED_MESSAGE)

    # --- tarayıcı ----------------------------------------------------------

    async def launch_context(self, pw: Any, *, headless: bool | None = None) -> Any:
        from playwright.async_api import Error as PlaywrightError

        profile = self.paths["profile"]
        profile.mkdir(parents=True, exist_ok=True)
        try:
            return await pw.chromium.launch_persistent_context(
                str(profile),
                headless=self.headless if headless is None else headless,
                channel="chromium",  # yeni headless modu → UA görünür modla aynı (cf_clearance için)
                viewport=VIEWPORT,
                locale=LOCALE,
            )
        except PlaywrightError as exc:
            translated = _translate_launch_error(exc)
            if translated is not None:
                raise translated from None
            raise

    async def connect_cdp(self, pw: Any) -> Any:
        """Kullanıcının çalışan Brave'ine CDP ile bağlanır. Yeni tarayıcı/profil AÇMAZ.

        Tarayıcıya erişilemiyorsa (debug portu kapalı) BrowserNotRunning yükseltilir — gerçek
        tarayıcıyı kullanıcı `scripts/start_browser.py` ile açmalı; sessizce launch yoluna düşülmez.
        Erişim var ama başka bir Playwright hatası olursa yanıltıcı "tarayıcı açık değil" demeyiz.
        Not: hata metni loglanmaz/dışarı verilmez (URL token içerebilir).
        """
        from playwright.async_api import Error as PlaywrightError

        try:
            return await pw.chromium.connect_over_cdp(self.cdp_url)
        except PlaywrightError as exc:
            log.info("CDP bağlantısı kurulamadı (%s)", type(exc).__name__)
            if any(h in str(exc).lower() for h in _CDP_UNREACHABLE_HINTS):
                raise BrowserNotRunning() from None
            raise LetterboxdError(
                f"CDP bağlantı hatası ({type(exc).__name__}). {BROWSER_NOT_RUNNING_MESSAGE}"
            ) from None

    @asynccontextmanager
    async def _page_session(self, pw: Any):
        """İş için tek bir `page` sağlar ve işi bitince SADECE o page'i (ve CDP modunda bağlantıyı) kapatır.

        - CDP modu: kullanıcının Brave'ine bağlan, mevcut context'i (contexts[0]) YENİDEN KULLAN,
          yeni bir sekme (ctx.new_page) aç. Çıkışta yalnızca açtığımız sekmeyi kapatırız; `browser.close()`
          sadece CDP bağlantısını koparır — gerçek Brave ve kullanıcının pencereleri/sekmeleri açık kalır.
        - CDP kapalıysa (cdp_url boş): eski kalıcı profil (launch_persistent_context) yoluna düşülür.
        """
        if self.cdp_enabled:
            browser = await self.connect_cdp(pw)
            page = None
            try:
                contexts = browser.contexts
                context = contexts[0] if contexts else await browser.new_context()
                page = await self._open_background_page(browser, context)
                yield page
            finally:
                if page is not None:
                    try:
                        await page.close()  # yalnızca kendi açtığımız sekme
                    except Exception:
                        # Kapatılamazsa browser.close() yalnızca bağlantıyı kestiğinden sekme Brave'de
                        # kalabilir; sessiz yutma yerine uyar (sır değil).
                        log.warning("CDP otomasyon sekmesi kapatılamadı; Brave'de açık kalmış olabilir")
                try:
                    await browser.close()  # CDP bağlantısını koparır; Brave kapanmaz
                except Exception:
                    pass
        else:
            context = await self.launch_context(pw)
            try:
                page = context.pages[0] if context.pages else await context.new_page()
                yield page
            finally:
                try:
                    await context.close()
                except Exception:
                    pass

    @staticmethod
    async def _open_background_page(browser: Any, context: Any) -> Any:
        """Otomasyon sekmesini ARKA PLANDA aç: Brave öne gelmesin, kullanıcının önüne pencere fırlamasın.

        `ctx.new_page()` sekmeyi öne alıp Brave'i aktif ediyor. CDP `Target.createTarget` + `background`
        sekmeyi odak çalmadan açar. Desteklenmezse eski yola (new_page) düşülür.
        """
        try:
            cdp = await browser.new_browser_cdp_session()
            async with context.expect_page(timeout=10_000) as info:
                await cdp.send("Target.createTarget", {"url": "about:blank", "background": True})
            return await info.value
        except Exception:
            return await context.new_page()

    @staticmethod
    async def _is_cloudflare(page: Any) -> bool:
        try:
            if S.CLOUDFLARE_TITLE_SUBSTR in (await page.title()):
                return True
            return await page.locator(S.CLOUDFLARE_SELECTOR).count() > 0
        except Exception:  # sayfa geçişi sırasında bağlam yok olabilir
            return True

    async def _ensure_not_cloudflare(self, page: Any) -> None:
        if not await self._is_cloudflare(page):
            return
        log.info("Cloudflare doğrulama sayfası görüldü; %s sn kendiliğinden geçmesi bekleniyor", S.CLOUDFLARE_GRACE_SECONDS)
        for _ in range(S.CLOUDFLARE_GRACE_SECONDS):
            await page.wait_for_timeout(1000)  # yerel bekleme; yeni istek atılmaz
            if not await self._is_cloudflare(page):
                await page.wait_for_load_state("domcontentloaded")
                return
        raise CloudflareBlocked()

    async def _person(self, page: Any) -> dict | None:
        try:
            return await page.evaluate(S.JS_PERSON)
        except Exception:
            return None

    async def _screenshot(self, page: Any, name: str) -> str | None:
        path = self.paths["dir"] / name
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(path), full_page=False)
            os.chmod(path, 0o600)
            return str(path)
        except Exception:
            return None

    async def _dump_debug(self, page: Any, dry_run: bool) -> None:
        """Hata anında ekran görüntüsü (auth/last-error.png); kuru çalıştırmada ayrıca modal + kenar
        çubuğu HTML'i (auth/last-modal.html, CSRF maskeli) — operatör seçicileri buradan doğrular."""
        if page is None:
            return
        await self._screenshot(page, ERROR_SCREENSHOT)
        if not dry_run:
            return
        try:
            parts = [await page.evaluate(S.JS_MODAL_HTML, sel) for sel in (S.USERPANEL, S.MODAL)]
            html = "\n\n".join(p for p in parts if p)
            if html:
                _write_private(self.paths["dir"] / DRY_RUN_MODAL_HTML, html)
        except Exception:
            pass

    # --- form yardımcıları --------------------------------------------------

    async def _set_checkbox(self, page: Any, selector: str, value: bool, *, name: str, label: str | None = None) -> None:
        from playwright.async_api import Error as PlaywrightError

        loc = page.locator(selector).first
        if await loc.count() == 0:
            raise LetterboxdError(f"Form alanı bulunamadı: {name}.")
        if await loc.is_checked() == value:
            return
        try:
            await loc.set_checked(value, timeout=3000)
        except PlaywrightError:
            if label is not None and await page.locator(label).count():
                try:
                    await page.locator(label).first.click(timeout=3000)
                except PlaywrightError:
                    pass
            if await loc.is_checked() != value:
                await page.evaluate(S.JS_SET_CHECKED, [selector, value])
        if await loc.is_checked() != value:
            raise LetterboxdError(f"Form alanı ayarlanamadı: {name}.")

    async def _set_date_via_picker(self, page: Any, target: date) -> bool:
        """Takvimi açıp hedef günü tıklar (etiket + gizli alan + widget birlikte güncellenir).

        Datepicker yoksa/açılmazsa False döner → çağıran gizli-alan yazma yedeğine düşer.
        Letterboxd datepicker'ının UTC "bugün"e göre bir gün geride açılması bu yolla aşılır.
        """
        from playwright.async_api import Error as PlaywrightError

        trigger = page.locator(S.DATEPICKER_TRIGGER).first
        try:
            if await trigger.count() == 0:
                return False
            await trigger.click(timeout=3000)
            await page.wait_for_selector(S.DATEPICKER_VISIBLE, state="visible", timeout=MODAL_TIMEOUT_MS)
        except PlaywrightError:
            return False

        # Hedef ay/yıla git (ileri/geri oklarla). Hedefe ULAŞILMADAN gün tıklanmaz:
        # aksi halde (ör. sınırı aşan uzak tarih) yanlış ayın aynı günü seçilebilirdi.
        reached = False
        for _ in range(S.DATEPICKER_MAX_NAV):
            header = ""
            if await page.locator(S.DATEPICKER_MONTH).count():
                header = (await page.locator(S.DATEPICKER_MONTH).first.inner_text()).strip()
            ym = parse_picker_header(header)
            if ym is None:
                break
            if ym == (target.year, target.month):
                reached = True
                break
            go_next = ym < (target.year, target.month)
            nav = page.locator(S.DATEPICKER_NEXT if go_next else S.DATEPICKER_PREV).first
            if await nav.count() == 0:
                break
            try:
                await nav.click(timeout=3000)
            except PlaywrightError:
                break
            await page.wait_for_timeout(120)

        if not reached:
            log.info("Datepicker hedef ay/yıla ulaşamadı (%04d-%02d); gizli-alan yedeğine düşülüyor",
                     target.year, target.month)
            return False

        clicked = False
        try:
            clicked = bool(await page.evaluate(S.JS_PICK_DAY, target.day))
        except Exception:
            clicked = False
        if clicked:
            await page.wait_for_timeout(150)
        return clicked

    async def _read_rating(self, page: Any) -> dict:
        return await page.evaluate(S.JS_RATING_READ, [S.RATEIT, S.RATING_BACKING])

    @staticmethod
    def _rating_ok(state: dict, n10: int) -> bool:
        backing = state.get("backing")
        widget = state.get("widget")
        try:
            return backing is not None and int(backing) == n10 and (widget is None or int(widget) == n10)
        except (TypeError, ValueError):  # NaN vb.
            return False

    async def _set_rating(self, page: Any, n10: int) -> dict:
        used_js = await page.evaluate(S.JS_RATEIT_SET, [S.RATEIT, n10])
        state = await self._read_rating(page)
        log.info("Puan (rateit JS=%s): hedef n10=%s, okunan=%s", used_js, n10, state)
        if self._rating_ok(state, n10):
            return state
        # Yedek: yıldıza tıkla (0 için reset düğmesi).
        if n10 == 0:
            if await page.locator(S.RATEIT_RESET).count():
                await page.locator(S.RATEIT_RESET).first.click(timeout=3000)
        else:
            target = page.locator(S.RATEIT_RANGE)
            if await target.count() == 0:
                target = page.locator(S.RATEIT)
            box = await target.first.bounding_box()
            if box:
                await page.mouse.click(box["x"] + rateit_click_offset(n10), box["y"] + box["height"] / 2)
        state = await self._read_rating(page)
        log.info("Puan (tıklama yedeği): hedef n10=%s, okunan=%s", n10, state)
        return state

    # --- ana akış ----------------------------------------------------------

    async def add_diary_entry(self, entry: Entry, *, dry_run: bool = False) -> dict:
        """Kaydı Letterboxd günlüğüne ekler. dry_run=True → formu doldurur, Save'e BASMAZ."""
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError
        from playwright.async_api import async_playwright

        step_ref = ["tarayıcı başlatma"]
        async with async_playwright() as pw:
            async with self._page_session(pw) as page:
                page.set_default_timeout(MODAL_TIMEOUT_MS)
                try:
                    step_ref[0] = "film sayfası"
                    return await self._fill_and_save(page, entry, dry_run=dry_run, step_ref=step_ref)
                except PlaywrightTimeoutError:
                    await self._dump_debug(page, dry_run)
                    if step_ref[0] == SAVE_STEP:
                        raise SaveUnverified() from None
                    raise LetterboxdError(
                        f"Letterboxd sayfası beklenen sürede yanıt vermedi (adım: {step_ref[0]}). "
                        f"HEADLESS=false ile dene; ekran görüntüsü: auth/{ERROR_SCREENSHOT}."
                    ) from None
                except LetterboxdError:
                    await self._dump_debug(page, dry_run)
                    raise
                except Exception as exc:
                    if step_ref[0] != SAVE_STEP:
                        raise
                    # Save'e basıldıktan sonraki her beklenmedik hata belirsizdir (kayıt yazılmış olabilir).
                    log.warning("Kaydetme adımında %s; sonuç belirsiz", type(exc).__name__)
                    await self._dump_debug(page, dry_run)
                    raise SaveUnverified() from None

    async def _fill_and_save(self, page: Any, entry: Entry, *, dry_run: bool, step_ref: list[str]) -> dict:
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        warnings: list[str] = []

        def problem(msg: str) -> None:
            # Kuru çalıştırmada formun son halini görebilmek için hata yerine uyarı toplanır.
            if dry_run:
                log.warning("Kuru çalıştırma uyarısı: %s", msg)
                warnings.append(msg)
            else:
                raise LetterboxdError(msg)

        # 2) Film sayfası
        log.info("Film sayfası açılıyor: tmdb_id=%s", entry.tmdb_id)
        await page.goto(S.TMDB_URL.format(tmdb_id=entry.tmdb_id), wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
        await self._ensure_not_cloudflare(page)
        url = page.url
        if S.TMDB_PATH_FRAGMENT in url:
            h1 = page.locator(S.FILM_NOT_FOUND_H1)
            if await h1.count() and S.FILM_NOT_FOUND_TEXT.lower() in (await h1.first.inner_text()).lower():
                raise FilmNotFound()
        m = S.FILM_URL_RE.match(url)
        if not m:
            raise LetterboxdError(f"Letterboxd beklenmeyen bir sayfaya yönlendirdi: {_short(url, 120)}")
        film_slug = m.group(1)
        body_tmdb = await page.get_attribute("body", S.BODY_TMDB_ID_ATTR)
        if (body_tmdb or "").strip() != str(entry.tmdb_id):
            raise LetterboxdError(
                f"Letterboxd film sayfasının TMDB id'si eşleşmedi (beklenen {entry.tmdb_id}, bulunan {body_tmdb or 'yok'})."
            )
        film_lid = film_uid = None
        meta_content = None
        if await page.locator(S.PRODUCTION_IDENTIFIER_META).count():
            meta_content = await page.get_attribute(S.PRODUCTION_IDENTIFIER_META, "content")
        if meta_content:
            try:
                ident = json.loads(meta_content)
                film_lid, film_uid = ident.get("lid"), ident.get("uid")
            except (ValueError, AttributeError):
                pass
        log.info("Film sayfası doğrulandı: slug=%s lid=%s", film_slug, film_lid)

        # 3) Oturum
        step_ref[0] = "oturum kontrolü"
        person = await self._person(page)
        if person is not None and not person.get("loggedIn"):
            raise self._session_expired()

        # 4) Log düğmesi → modal
        step_ref[0] = "log düğmesi"
        try:
            await page.wait_for_selector(f"{S.LOG_TRIGGER}, {S.USERPANEL_SIGNIN}", state="visible", timeout=S.USERPANEL_TIMEOUT_MS)
        except PlaywrightTimeoutError:
            raise LetterboxdError(
                "Letterboxd'daki 'Review or log' düğmesi bulunamadı. inspect_form.py ile seçicileri kontrol et."
            ) from None
        if await page.locator(S.USERPANEL_SIGNIN).is_visible():
            raise self._session_expired()
        await page.locator(S.LOG_TRIGGER).first.click()
        await page.wait_for_selector(S.MODAL_SHOWN, state="visible", timeout=MODAL_TIMEOUT_MS)
        await page.wait_for_selector(S.COMPOSE_STEP, state="visible", timeout=MODAL_TIMEOUT_MS)
        await page.wait_for_selector(S.SAVE_BUTTON_ENABLED, state="visible", timeout=MODAL_TIMEOUT_MS)
        log.info("Günlük modalı açıldı ve form yüklendi")

        if film_uid and await page.locator(S.VIEWINGABLE_UID).count():
            form_uid = (await page.locator(S.VIEWINGABLE_UID).first.input_value()).strip()
            if form_uid and form_uid != film_uid:
                raise LetterboxdError(f"Form başka bir filme ait görünüyor ({form_uid} ≠ {film_uid}); kayıt yapılmadı.")

        # 5) Alanlar — her biri AÇIKÇA ayarlanır (form eski değerlerle kendiliğinden dolabilir).
        step_ref[0] = "form doldurma"
        await self._set_checkbox(page, S.SPECIFY_DATE, True, name="Günlüğe ekle (tarih)")
        iso = entry.watched_date.isoformat()
        # Önce takvimden tıkla (etiket + gizli alan + widget tutarlı olur). Datepicker yoksa gizli alana yaz.
        picked = await self._set_date_via_picker(page, entry.watched_date)
        if not picked:
            log.info("Datepicker kullanılamadı; gizli tarih alanına doğrudan yazılıyor")
            if not await page.evaluate(S.JS_SET_VALUE_WITH_EVENTS, [S.DATE_HIDDEN, iso]):
                raise LetterboxdError("Form alanı bulunamadı: izleme tarihi.")
        label_text = ""
        if await page.locator(S.DATE_LABEL).count():
            label_text = (await page.locator(S.DATE_LABEL).first.inner_text()).strip()
        hidden_value = await page.locator(S.DATE_HIDDEN).first.input_value()
        log.info("Tarih: hedef=%s gizli alan=%s görünen etiket=%r", iso, hidden_value, label_text)
        if hidden_value != iso:
            problem(f"Tarih alanı ayarlanamadı (hedef {iso}, okunan {hidden_value}).")
        elif not date_label_matches(label_text, entry.watched_date):
            problem(
                f"Görünen tarih etiketi ({label_text or 'boş'}) {iso} ile uyuşmuyor; kayıt yapılmadı. "
                "inspect_form.py ile kontrol et."
            )

        await self._set_checkbox(page, S.REWATCH, entry.rewatch, name="Yeniden izleme")
        await self._set_checkbox(page, S.LIKE, entry.liked, name="Beğeni", label=S.LIKE_LABEL)
        await page.locator(S.REVIEW).first.fill(entry.review or "")
        await self._set_checkbox(page, S.SPOILERS, False, name="Spoiler")

        n10 = rating_to_n10(entry.rating)
        rating_state = await self._set_rating(page, n10)
        if not self._rating_ok(rating_state, n10):
            problem(f"Puan ayarlanamadı (n10={n10}).")

        form_state = await page.evaluate(S.JS_FORM_STATE, S.MODAL)

        # 6) Kuru çalıştırma: Save'e BASILMAZ.
        if dry_run:
            screenshot = await self._screenshot(page, DRY_RUN_SCREENSHOT)
            modal_html_path = None
            html = await page.evaluate(S.JS_MODAL_HTML, S.MODAL)
            if html:
                modal_html_path = self.paths["dir"] / DRY_RUN_MODAL_HTML
                _write_private(modal_html_path, html)
            log.info("Kuru çalıştırma tamam; Save'e basılmadı")
            return {
                "dry_run": True,
                "film_slug": film_slug,
                "film_lid": film_lid,
                "film_uid": film_uid,
                "form_state": form_state,
                "rating_state": rating_state,
                "label_text": label_text,
                "warnings": warnings,
                "screenshot_path": screenshot,
                "modal_html_path": str(modal_html_path) if modal_html_path else None,
            }

        # 7) Kaydet
        step_ref[0] = SAVE_STEP
        return await self._save_and_verify(page, film_slug=film_slug, film_lid=film_lid)

    async def _save_and_verify(self, page: Any, *, film_slug: str, film_lid: Any) -> dict:
        """Save'e basar ve sonucu doğrular. Bu noktadan sonra sonuç belirsizse SaveUnverified."""
        from playwright.async_api import TimeoutError as PlaywrightTimeoutError

        log.info("Save'e basılıyor")
        save = page.locator(S.SAVE_BUTTON_ENABLED).first
        status_code: int | None = None
        short_msg = ""
        try:
            async with page.expect_response(
                lambda r: S.SAVE_RESPONSE_SUBSTR in r.url and r.request.method == "POST",
                timeout=SAVE_RESPONSE_TIMEOUT_MS,
            ) as resp_info:
                await save.click()
            resp = await resp_info.value
            status_code = resp.status
            body: Any = None
            try:
                body = await resp.json()
            except Exception:
                body = None
            log_entry_id = None
            if isinstance(body, dict):
                log_entry = body.get("logEntry")
                log_entry_id = (log_entry.get("id") if isinstance(log_entry, dict) else None) or body.get("id")
                short_msg = _short(str(body.get("message") or body.get("error") or ""), 120)
            log.info("Kayıt yanıtı: HTTP %s, logEntry.id=%s", status_code, log_entry_id)
            if status_code == 200 and log_entry_id:
                await self._refresh_session_files(page)
                return {"ok": True, "log_entry_id": str(log_entry_id), "film_slug": film_slug, "film_lid": film_lid}
            if status_code == 401:
                raise self._session_expired()
        except PlaywrightTimeoutError:
            log.info("Kayıt yanıtı %s sn içinde yakalanamadı; başarı mesajı aranıyor", SAVE_RESPONSE_TIMEOUT_MS // 1000)

        # Yedek doğrulama: modal kapandı ve başarı mesajı göründü mü?
        try:
            await page.wait_for_selector(S.MODAL_SHOWN, state="hidden", timeout=SUCCESS_FALLBACK_TIMEOUT_MS)
            await page.get_by_text(S.SUCCESS_TEXT).first.wait_for(state="visible", timeout=SUCCESS_FALLBACK_TIMEOUT_MS)
            log.info("Başarı mesajı görüldü (yanıt kimliği yok)")
            await self._refresh_session_files(page)
            return {"ok": True, "log_entry_id": None, "film_slug": film_slug, "film_lid": film_lid}
        except PlaywrightTimeoutError:
            pass
        if status_code is None or status_code == 200 or status_code >= 500:
            # Ne kullanılabilir API yanıtı ne başarı mesajı: kayıt yazılmış OLABİLİR.
            log.info("Kayıt sonucu belirsiz (HTTP %s)", status_code if status_code is not None else "yanıt yok")
            raise SaveUnverified()
        detail = f"HTTP {status_code}"
        if short_msg:
            detail += f": {short_msg}"
        raise LetterboxdError(f"Letterboxd kaydı reddetti ({detail}).")

    async def _refresh_session_files(self, page: Any) -> None:
        """Başarılı işten sonra oturum dosyalarını tazeler (dosya kontrolü güncel kalsın). Hata yutulur."""
        try:
            person = await self._person(page)
            await save_session_files(page.context, self.auth_dir, (person or {}).get("username"))
        except Exception:
            log.info("Oturum dosyaları tazelenemedi (önemsiz)")

    async def check_session_live(self) -> SessionStatus:
        """Profil ile letterboxd.com/ açar (tek sayfa) ve giriş durumunu okur."""
        from playwright.async_api import Error as PlaywrightError
        from playwright.async_api import async_playwright

        try:
            async with async_playwright() as pw:
                async with self._page_session(pw) as page:
                    await page.goto(S.HOME_URL, wait_until="domcontentloaded", timeout=NAV_TIMEOUT_MS)
                    await self._ensure_not_cloudflare(page)
                    person = await self._person(page)
        except LetterboxdError as exc:
            return SessionStatus(False, None, str(exc))
        except PlaywrightError:
            return SessionStatus(False, None, "Canlı oturum kontrolü başarısız (tarayıcı hatası).")
        if person is None:
            return SessionStatus(False, None, "Giriş durumu okunamadı (window.person yok).")
        if not person.get("loggedIn"):
            return SessionStatus(False, None, str(self._session_expired()))
        return SessionStatus(True, person.get("username") or None, None)


async def check_session_live(auth_dir: Path | None = None, *, headless: bool | None = None) -> SessionStatus:
    return await LetterboxdClient(auth_dir=auth_dir, headless=headless).check_session_live()
