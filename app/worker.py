"""Arka plan kuyruk işçisi: kayıtları SIRAYLA Letterboxd'a yazar.

- Aynı anda tek tarayıcı işi (`lock`, /api/status?live=1 ile paylaşılır).
- İşler arasında 2-4 sn bekleme (siteye yük bindirmemek için).
- Başlangıçta DB'de kalmış `pending` kayıtlar yeniden kuyruğa ALINMAZ: önceki çalışmada Letterboxd'a
  yazılmış olabilirler (mükerrer kayıt riski) → hepsi `failed` + "yarım kaldı" mesajı.
- Durum yazımları iptal edilemez (asyncio.shield); `stop()` aktif işi en fazla `stop_grace` sn bekler.
  Kuyrukta bekleyip hiç gönderilmemiş kayıtlar `failed` + "gönderilmedi" olur (tekrar denemek güvenli);
  böylece açılış kurtarması yalnızca gerçekten yarım kalmış (belirsiz) kaydı "yarım kaldı" diye işaretler.
- `_tracked` ve kuyruğa alma kararları tek `_state_lock` altında (retry yarışı → çift kayıt önlemi).
- Hata mesajları kullanıcıya gösterilebilir Türkçe metindir; oturum/çerez verisi içermez.

Not: `enqueue` / `retry` olay döngüsü iş parçacığından çağrılmalıdır (async uçlardan).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import re
import time
import traceback
from collections.abc import Callable
from typing import Any, Protocol

from . import db
from .letterboxd import (
    SAVE_UNVERIFIED_MESSAGE,
    SESSION_EXPIRED_MESSAGE,
    LetterboxdError,
    SessionStatus,
    check_session_file,
)
from .models import Entry

log = logging.getLogger("letterboxd.worker")

INTERRUPTED_MESSAGE = (
    "Sunucu kapanırken işlem yarım kaldı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene."
)
# Kapanışta kuyrukta bekleyen (Letterboxd'a HİÇ gönderilmemiş) kayıtlar: tekrar denemek güvenli.
NOT_SENT_MESSAGE = "Sunucu kapandığı için Letterboxd'a gönderilmedi. Tekrar dene ile gönderebilirsin."
STOP_GRACE_SECONDS = 60.0
_LOG_DETAIL_LIMIT = 500
# auth[\\/]: Windows yolları ters eğik çizgi kullanır (C:\...\auth\storage_state.json).
_SENSITIVE_LINE = re.compile(r"auth[\\/]|cookie|storage_state", re.IGNORECASE)


class EntryAlreadyDone(ValueError):
    """retry: kayıt zaten `done` (main 409 döner)."""

    def __init__(self) -> None:
        super().__init__("already_done")


class DiaryClient(Protocol):
    async def add_diary_entry(self, entry: Entry, *, dry_run: bool = False) -> dict: ...


def unexpected_error_message(exc: BaseException) -> str:
    """Kullanıcıya gösterilen sabit metin: ham istisna metni (yol/çerez sızıntısı riski) YAZILMAZ."""
    return f"Beklenmedik hata ({type(exc).__name__}). Ayrıntı sunucu logunda."


def redact(text: str) -> str:
    """auth/ yolu, cookie veya storage_state içeren satırları tamamen gizler."""
    return "\n".join(
        "[redakte edildi]" if _SENSITIVE_LINE.search(line) else line for line in text.splitlines()
    )


def _log_unexpected(entry_id: int, exc: BaseException) -> None:
    message = redact(str(exc))[:_LOG_DETAIL_LIMIT]
    tb = redact("".join(traceback.format_tb(exc.__traceback__)))
    log.error("Kayıt %s: beklenmedik hata %s: %s\n%s", entry_id, type(exc).__name__, message, tb)


class LogWorker:
    def __init__(
        self,
        client: DiaryClient | None = None,
        *,
        session_checker: Callable[[], SessionStatus] | None = None,
        delay_range: tuple[float, float] = (2.0, 4.0),
        stop_grace: float = STOP_GRACE_SECONDS,
    ) -> None:
        if client is None:
            from .letterboxd import LetterboxdClient

            client = LetterboxdClient()
        self.client = client
        self.session_checker = session_checker or check_session_file
        self.delay_range = delay_range
        self.stop_grace = stop_grace
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.lock = asyncio.Lock()  # tarayıcı kilidi (tek iş)
        # DB ekleme + kuyruğa alma kritik bölgesi: eşzamanlı /api/log ve /api/log/batch istekleri
        # arasında "id artan sırası == kuyruk sırası" garantisini korur (araya girme yok).
        self.submit_lock = asyncio.Lock()
        self._state_lock = asyncio.Lock()  # _tracked + kuyruğa alma + retry kararları
        self._task: asyncio.Task | None = None
        self._tracked: set[int] = set()  # kuyrukta bekleyen VEYA işlenmekte olan id'ler
        self._last_finished: float | None = None
        self._idle = asyncio.Event()
        self._idle.set()
        self._stopping = False
        self._unsent: list[int] = []  # kuyruktan alınıp tarayıcıya hiç ulaşmadan bırakılan id'ler

    # --- yaşam döngüsü -------------------------------------------------------

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stopping = False
        await self._recover_pending()
        self._task = asyncio.create_task(self._run(), name="letterboxd-log-worker")

    async def stop(self) -> None:
        """Aktif işi en fazla `stop_grace` sn bekler, sonra iptal eder (iptal edilen iş `failed` olur)."""
        task, self._task = self._task, None
        if task is None:
            return
        self._stopping = True
        if not self._idle.is_set():
            try:
                await asyncio.wait_for(self._idle.wait(), self.stop_grace)
            except asyncio.TimeoutError:
                log.warning("Aktif iş %s sn içinde bitmedi; iptal ediliyor", self.stop_grace)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        await self._mark_unsent()

    async def _mark_unsent(self) -> None:
        """Kapanışta hiç gönderilmemiş kayıtları `failed` + NOT_SENT_MESSAGE yapar (yalnızca hâlâ `pending` ise)."""
        ids = list(self._unsent)
        self._unsent.clear()
        while True:
            try:
                ids.append(self.queue.get_nowait())
            except asyncio.QueueEmpty:
                break
            self.queue.task_done()
        marked = 0
        for entry_id in ids:
            self._tracked.discard(entry_id)
            entry = await asyncio.to_thread(db.get_entry, entry_id)
            if entry is not None and entry.status == "pending":
                await self._write_status(entry_id, "failed", NOT_SENT_MESSAGE)
                marked += 1
        if marked:
            log.warning("Kapanış: kuyrukta bekleyen %d kayıt gönderilmeden 'failed' yapıldı", marked)

    async def drain(self, timeout: float | None = None) -> None:
        """Kuyruktaki tüm işler bitene kadar bekler (testler için)."""
        if timeout is None:
            await self.queue.join()
        else:
            await asyncio.wait_for(self.queue.join(), timeout)

    # --- kuyruk ---------------------------------------------------------------

    def is_tracked(self, entry_id: int) -> bool:
        return entry_id in self._tracked

    def is_busy(self) -> bool:
        """Şu anda bir işi (tarayıcı yazımı) aktif işliyor mu? (/api/queue 'working' için.)"""
        return not self._idle.is_set()

    def enqueue(self, entry_id: int) -> bool:
        """Kaydı kuyruğa ekler. Zaten kuyrukta/işlenmekteyse tekrar eklemez (çift kayıt önlemi).

        Senkron ve beklemesizdir; olay döngüsünde `_state_lock` tutan bir retry ile araya giremez.
        """
        if entry_id in self._tracked:
            return False
        self._tracked.add(entry_id)
        self.queue.put_nowait(entry_id)
        return True

    async def retry(self, entry_id: int) -> Entry | None:
        """Atomik yeniden deneme. Yoksa None; `done` ise EntryAlreadyDone.

        Kuyrukta/işlenmekteyse mevcut kaydı döndürür (DB'ye dokunmaz, tekrar kuyruğa almaz);
        değilse `pending` + error=null yazar ve kuyruğa alır.
        """
        async with self._state_lock:
            entry = await asyncio.to_thread(db.get_entry, entry_id)
            if entry is None:
                return None
            if entry.status == "done":
                raise EntryAlreadyDone()
            if entry_id in self._tracked:
                return entry
            updated = await self._write_status(entry_id, "pending", None)
            if updated is None:
                return None
            self.enqueue(entry_id)
            return updated

    async def _recover_pending(self) -> None:
        pending = await asyncio.to_thread(db.list_by_status, "pending")
        if not pending:
            return
        # Önceki çalışmada Save'e basılmış olabilir → otomatik yeniden deneme YOK (mükerrer kayıt riski).
        log.warning("%d yarım kalmış 'pending' kayıt 'failed' yapıldı (yeniden kuyruğa alınmadı)", len(pending))
        for entry in pending:
            await self._write_status(entry.id, "failed", INTERRUPTED_MESSAGE)

    async def _run(self) -> None:
        while not self._stopping:
            entry_id = await self.queue.get()
            self._idle.clear()
            try:
                try:
                    await self._pace()
                except asyncio.CancelledError:
                    self._unsent.append(entry_id)  # bekleme sırasında iptal: tarayıcıya hiç ulaşmadı
                    raise
                if self._stopping:
                    self._unsent.append(entry_id)
                else:
                    await self.process(entry_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # process kendi hatalarını yakalar; bu son emniyet
                _log_unexpected(entry_id, exc)
            finally:
                self._last_finished = time.monotonic()
                async with self._state_lock:
                    self._tracked.discard(entry_id)
                self.queue.task_done()
                self._idle.set()

    async def _pace(self) -> None:
        if self._last_finished is None:
            return
        low, high = self.delay_range
        wait = random.uniform(low, high) - (time.monotonic() - self._last_finished)
        if wait > 0:
            await asyncio.sleep(wait)

    # --- DB yazımı (iptal edilemez) ---------------------------------------------

    async def _write_status(self, entry_id: int, status: str, error: str | None) -> Entry | None:
        """Durum yazımı iptal edilemez: iptal gelirse yazımın bitmesi beklenir, sonra iptal iletilir."""
        fut = asyncio.ensure_future(asyncio.to_thread(db.update_entry_status, entry_id, status, error))
        try:
            return await asyncio.shield(fut)
        except asyncio.CancelledError:
            with contextlib.suppress(BaseException):
                await asyncio.shield(fut)
            raise

    # --- tek iş ----------------------------------------------------------------

    async def process(self, entry_id: int) -> Entry | None:
        entry = await asyncio.to_thread(db.get_entry, entry_id)
        if entry is None or entry.status != "pending":
            # Silinmiş ya da zaten sonuçlanmış: tekrar yazma (çift kayıt önlemi).
            return entry

        session = self.session_checker()
        if not session.ok:
            log.info("Kayıt %s: oturum dosyası geçersiz (%s)", entry_id, session.detail)
            status, error = "failed", SESSION_EXPIRED_MESSAGE
        else:
            log.info("Kayıt %s işleniyor (tmdb_id=%s)", entry_id, entry.tmdb_id)
            try:
                status, error = await self._send(entry)
            except asyncio.CancelledError:
                log.warning("Kayıt %s işlenirken iptal edildi; 'failed' yazılıyor", entry_id)
                await self._write_status(entry_id, "failed", INTERRUPTED_MESSAGE)
                raise
        log.info("Kayıt %s sonucu: %s%s", entry_id, status, f" ({error})" if error else "")
        # Durum yazımı ve _tracked'dan çıkarma aynı kilit altında: retry ara durumu göremez.
        try:
            await self._state_lock.acquire()
        except asyncio.CancelledError:
            await self._write_status(entry_id, status, error)  # sonuç biliniyor: yine de yaz
            raise
        try:
            result = await self._write_status(entry_id, status, error)
            self._tracked.discard(entry_id)
        finally:
            self._state_lock.release()
        return result

    async def _send(self, entry: Entry) -> tuple[str, str | None]:
        async with self.lock:
            try:
                result: Any = await self.client.add_diary_entry(entry)
            except LetterboxdError as exc:
                return "failed", str(exc)
            except Exception as exc:
                _log_unexpected(entry.id, exc)
                return "failed", unexpected_error_message(exc)
        if isinstance(result, dict) and result.get("ok"):
            return "done", None
        # İstemci hata vermeden ama başarı kanıtı olmadan döndü: kayıt yazılmış olabilir.
        return "failed", SAVE_UNVERIFIED_MESSAGE
