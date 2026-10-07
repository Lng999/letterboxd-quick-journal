"""Arka plan kuyruk işçisi: kayıtları SIRAYLA Letterboxd'a yazar.

- Aynı anda tek tarayıcı işi (`lock`, /api/status?live=1 ile paylaşılır).
- İşler arasında 2-4 sn bekleme (siteye yük bindirmemek için).
- Başlangıçta takılı kalmış `pending` kayıtlar yeniden kuyruğa alınır (oturum dosyası varsa).
- Hata mesajları kullanıcıya gösterilebilir Türkçe metindir; oturum/çerez verisi içermez.

Not: `enqueue` olay döngüsü iş parçacığından çağrılmalıdır (async uçlardan).
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from typing import Any, Protocol

from . import db
from .letterboxd import SESSION_EXPIRED_MESSAGE, LetterboxdError, SessionStatus, check_session_file
from .models import Entry

log = logging.getLogger("letterboxd.worker")


class DiaryClient(Protocol):
    async def add_diary_entry(self, entry: Entry, *, dry_run: bool = False) -> dict: ...


def _short_error(exc: BaseException, limit: int = 200) -> str:
    text = " ".join(str(exc).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class LogWorker:
    def __init__(
        self,
        client: DiaryClient | None = None,
        *,
        session_checker: Callable[[], SessionStatus] | None = None,
        delay_range: tuple[float, float] = (2.0, 4.0),
    ) -> None:
        if client is None:
            from .letterboxd import LetterboxdClient

            client = LetterboxdClient()
        self.client = client
        self.session_checker = session_checker or check_session_file
        self.delay_range = delay_range
        self.queue: asyncio.Queue[int] = asyncio.Queue()
        self.lock = asyncio.Lock()
        self._task: asyncio.Task | None = None
        self._tracked: set[int] = set()  # kuyrukta bekleyen VEYA işlenmekte olan id'ler
        self._last_finished: float | None = None

    # --- yaşam döngüsü -------------------------------------------------------

    async def start(self) -> None:
        if self._task is not None:
            return
        await self._recover_pending()
        self._task = asyncio.create_task(self._run(), name="letterboxd-log-worker")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    async def drain(self, timeout: float | None = None) -> None:
        """Kuyruktaki tüm işler bitene kadar bekler (testler için)."""
        if timeout is None:
            await self.queue.join()
        else:
            await asyncio.wait_for(self.queue.join(), timeout)

    # --- kuyruk ---------------------------------------------------------------

    def is_tracked(self, entry_id: int) -> bool:
        return entry_id in self._tracked

    def enqueue(self, entry_id: int) -> bool:
        """Kaydı kuyruğa ekler. Zaten kuyrukta/işlenmekteyse tekrar eklemez (çift kayıt önlemi)."""
        if entry_id in self._tracked:
            return False
        self._tracked.add(entry_id)
        self.queue.put_nowait(entry_id)
        return True

    async def _recover_pending(self) -> None:
        pending = await asyncio.to_thread(db.list_by_status, "pending")
        if not pending:
            return
        status = self.session_checker()
        if status.ok:
            log.info("%d takılı 'pending' kayıt yeniden kuyruğa alındı", len(pending))
            for entry in pending:
                self.enqueue(entry.id)
        else:
            log.info("%d takılı 'pending' kayıt oturum olmadığı için 'failed' yapıldı", len(pending))
            for entry in pending:
                await asyncio.to_thread(db.update_entry_status, entry.id, "failed", SESSION_EXPIRED_MESSAGE)

    async def _run(self) -> None:
        while True:
            entry_id = await self.queue.get()
            try:
                await self._pace()
                await self.process(entry_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # process kendi hatalarını yakalar; bu son emniyet
                log.exception("İşçi beklenmedik biçimde hata verdi (id=%s)", entry_id)
            finally:
                self._last_finished = time.monotonic()
                self._tracked.discard(entry_id)
                self.queue.task_done()

    async def _pace(self) -> None:
        if self._last_finished is None:
            return
        low, high = self.delay_range
        wait = random.uniform(low, high) - (time.monotonic() - self._last_finished)
        if wait > 0:
            await asyncio.sleep(wait)

    # --- tek iş ----------------------------------------------------------------

    async def process(self, entry_id: int) -> Entry | None:
        entry = await asyncio.to_thread(db.get_entry, entry_id)
        if entry is None or entry.status != "pending":
            # Silinmiş ya da zaten sonuçlanmış: tekrar yazma (çift kayıt önlemi).
            return entry

        session = self.session_checker()
        if not session.ok:
            log.info("Kayıt %s: oturum dosyası geçersiz (%s)", entry_id, session.detail)
            return await asyncio.to_thread(db.update_entry_status, entry_id, "failed", SESSION_EXPIRED_MESSAGE)

        log.info("Kayıt %s işleniyor (tmdb_id=%s)", entry_id, entry.tmdb_id)
        status, error = "failed", None
        async with self.lock:
            try:
                result: Any = await self.client.add_diary_entry(entry)
                if isinstance(result, dict) and result.get("ok"):
                    status = "done"
                else:
                    error = "Letterboxd kaydı doğrulanamadı."
            except LetterboxdError as exc:
                error = str(exc)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                error = f"Beklenmedik hata: {type(exc).__name__}: {_short_error(exc)}"
        log.info("Kayıt %s sonucu: %s%s", entry_id, status, f" ({error})" if error else "")
        return await asyncio.to_thread(db.update_entry_status, entry_id, status, error)
