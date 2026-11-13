"""Letterboxd Hızlı Günlük — FastAPI uygulaması (Faz 1-3).

Çalıştırma: uvicorn app.main:app --host 127.0.0.1 --port 8000
Sunucu her zaman yalnızca 127.0.0.1 adresini dinler.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import time
from contextlib import asynccontextmanager
from typing import AsyncIterator, Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import db
from .config import REPO_ROOT, Settings, get_settings
from .export import build_csv
from .letterboxd import (
    CDP_SESSION_UNVERIFIED_DETAIL,
    SessionStatus,
    check_session_file,
    check_session_live,
)
from .models import (
    BatchLogRequest,
    BatchLogResponse,
    Entry,
    LogRequest,
    MovieDetail,
    SQLITE_MAX_INT,
    QueueSummary,
    SearchResult,
    StatusResponse,
)
from .tmdb import TMDBAuthError, TMDBClient, TMDBError, TMDBNotConfigured, TMDBNotFound
from .worker import EntryAlreadyDone, LogWorker

STATIC_DIR = REPO_ROOT / "static"
INDEX_HTML = STATIC_DIR / "index.html"

LIVE_CHECK_TTL = 15.0
LIVE_LOCK_WAIT = 2.0
LOCAL_ONLY_MESSAGE = "Bu uygulama yalnızca yerel erişime açıktır."
CROSS_SITE_MESSAGE = "Başka bir siteden gelen istek reddedildi."
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_CLIENT_NAMES = {"testclient"}  # Starlette TestClient'ın sahte istemci adı
_ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost", "::1", "testserver"}

settings = get_settings()


def _setup_logging() -> None:
    """letterboxd.* loglarını konsola INFO düzeyinde yazar (uvicorn yalnızca kendi loglarını kurar)."""
    logger = logging.getLogger("letterboxd")
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False


def build_worker(current: Settings) -> LogWorker:
    """İşçiyi üretir. Testler bunu sahte Letterboxd istemcisiyle değiştirir."""
    from .letterboxd import LetterboxdClient

    client = LetterboxdClient(
        auth_dir=current.auth_dir, headless=current.headless, cdp_url=current.cdp_url
    )
    delay_range = current.batch_delay_range
    if current.cdp_enabled:
        # CDP modunda doğruluk kaynağı CANLI Brave'dir; eski dosya tabanlı çerez kontrolü (storage_state)
        # yanıltıcı olur (dosya eskimiş olsa bile gerçek tarayıcı girişli olabilir). Asıl oturum kontrolünü
        # add_diary_entry film sayfasında JS_PERSON.loggedIn ile yapar; tarayıcı kapalıysa BrowserNotRunning.
        username = current.letterboxd_username or None
        session_checker = lambda: SessionStatus(True, username, None)  # noqa: E731
    else:
        session_checker = lambda: check_session_file(current.auth_dir)  # noqa: E731
    return LogWorker(client=client, session_checker=session_checker, delay_range=delay_range)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    current = get_settings()
    _setup_logging()
    db.init_db(current.db_path)
    app.state.settings = current
    app.state.tmdb = TMDBClient(current.tmdb_api_key)
    app.state.live_cache = None
    app.state.worker = build_worker(current)
    await app.state.worker.start()
    try:
        yield
    finally:
        await app.state.worker.stop()
        await app.state.tmdb.aclose()


app = FastAPI(title="Letterboxd Hızlı Günlük", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")


def _is_local_client(host: str | None) -> bool:
    if not host:
        return False
    if host in _ALLOWED_CLIENT_NAMES:
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    return (mapped or addr).is_loopback


def _is_local_host_header(value: str | None) -> bool:
    """DNS rebinding'e karşı: Host başlığı yerel bir ad olmalı (yoksa izin verilir)."""
    if not value:
        return True
    host = value.strip().lower()
    if host.startswith("["):  # [::1]:8000
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.rsplit(":", 1)[0]
    return host in _ALLOWED_HOSTNAMES


def _is_local_origin(value: str | None) -> bool:
    """CSRF'ye karşı: Origin başlığı yoksa izin verilir; varsa yerel bir http(s) adresi olmalı.

    Tarayıcılar çapraz kaynaklı POST'larda Origin'i her zaman gönderir ("null" dahil); başka bir sitenin
    gövdesiz form POST'u (ör. /api/log/{id}/retry) loopback'ten geldiği için yalnızca bununla engellenir.
    """
    if value is None:
        return True
    try:
        parts = urlsplit(value.strip())
        host = parts.hostname
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and host is not None and host.lower() in _ALLOWED_HOSTNAMES


@app.middleware("http")
async def local_only(request: Request, call_next):
    """İstemci 127.0.0.1 / ::1 değilse 403 (yanlışlıkla 0.0.0.0'a bağlansa bile koruma).

    Durum değiştiren isteklerde (GET/HEAD/OPTIONS dışı) ayrıca başka bir siteden gelen
    (Origin yerel değil ya da Sec-Fetch-Site: cross-site) istekler 403 alır (CSRF).
    """
    client_host = request.client.host if request.client else None
    if not _is_local_client(client_host) or not _is_local_host_header(request.headers.get("host")):
        return JSONResponse({"detail": LOCAL_ONLY_MESSAGE}, status_code=status.HTTP_403_FORBIDDEN)
    if request.method not in _SAFE_METHODS and (
        not _is_local_origin(request.headers.get("origin"))
        or request.headers.get("sec-fetch-site", "").lower() == "cross-site"
    ):
        return JSONResponse({"detail": CROSS_SITE_MESSAGE}, status_code=status.HTTP_403_FORBIDDEN)
    return await call_next(request)


_FIELD_NAMES = {
    "tmdb_id": "TMDB id",
    "title": "Film adı",
    "year": "Yıl",
    "poster_path": "Poster",
    "watched_date": "İzleme tarihi",
    "rating": "Puan",
    "liked": "Beğeni",
    "rewatch": "Yeniden izleme",
    "review": "Yorum",
    "limit": "limit",
    "q": "Arama",
    "entries": "Film listesi",
}


def _turkish_error(err: dict) -> str:
    loc = [str(x) for x in err.get("loc", ()) if x not in ("body", "query", "path")]
    field = _FIELD_NAMES.get(loc[-1], loc[-1]) if loc else "İstek"
    etype = err.get("type", "")
    ctx = err.get("ctx") or {}
    if etype == "value_error":
        # Kendi validatörlerimizin mesajları zaten Türkçe.
        msg = str(err.get("msg", ""))
        return msg.removeprefix("Value error, ")
    if etype == "missing":
        return f"{field} alanı zorunlu."
    if etype == "too_short":
        return f"{field} en az {ctx.get('min_length', 1)} öğe içermeli."
    if etype == "too_long":
        return f"{field} en fazla {ctx.get('max_length')} öğe içerebilir."
    if etype == "string_too_long":
        return f"{field} en fazla {ctx.get('max_length')} karakter olabilir."
    if etype.startswith("date_"):
        return f"{field} geçerli bir tarih olmalı (YYYY-AA-GG)."
    if etype in ("greater_than", "greater_than_equal", "less_than", "less_than_equal"):
        return f"{field} izin verilen aralığın dışında."
    if etype.startswith(("int_", "float_")):
        return f"{field} sayı olmalı."
    if etype.startswith("bool_"):
        return f"{field} doğru/yanlış (true/false) olmalı."
    if etype == "json_invalid":
        return "İstek gövdesi geçerli JSON değil."
    return f"{field}: geçersiz değer."


@app.exception_handler(RequestValidationError)
async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 yanıtını sözleşmeye uygun hale getirir: {"detail": "<Türkçe mesaj>"}.

    Hata ayıklama için alan bazlı liste "errors" anahtarında ayrıca döner.
    """
    errors = [
        {"loc": [str(x) for x in e.get("loc", ())], "msg": _turkish_error(e)} for e in exc.errors()
    ]
    detail = " ".join(dict.fromkeys(e["msg"] for e in errors)) or "Geçersiz istek."
    return JSONResponse(
        {"detail": detail, "errors": errors},
        status_code=422,
    )


def _valid_entry_id(entry_id: int) -> bool:
    """SQLite'ın saklayabileceği aralıkta mı (dışı → sqlite3 OverflowError yerine 404)."""
    return 0 < entry_id <= SQLITE_MAX_INT


def _tmdb(request: Request) -> TMDBClient:
    return request.app.state.tmdb


def _worker(request: Request) -> LogWorker:
    return request.app.state.worker


def _tmdb_http_error(exc: TMDBError) -> HTTPException:
    if isinstance(exc, TMDBNotConfigured):
        return HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, exc.message)
    if isinstance(exc, TMDBNotFound):
        return HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
    if isinstance(exc, TMDBAuthError):
        return HTTPException(status.HTTP_502_BAD_GATEWAY, exc.message)
    return HTTPException(status.HTTP_502_BAD_GATEWAY, exc.message)


@app.get("/", include_in_schema=False)
async def index():
    if INDEX_HTML.is_file():
        return FileResponse(INDEX_HTML)
    return JSONResponse(
        {"detail": "static/index.html bulunamadı. Arayüz dosyaları henüz eklenmemiş."},
        status_code=status.HTTP_404_NOT_FOUND,
    )


@app.get("/api/search", response_model=list[SearchResult])
async def search(request: Request, q: str = Query("", max_length=200)) -> list[SearchResult]:
    if len(q.strip()) < 2:
        return []
    try:
        return await _tmdb(request).search_movies(q)
    except TMDBError as exc:
        raise _tmdb_http_error(exc) from None


@app.get("/api/movie/{tmdb_id}", response_model=MovieDetail)
async def movie_detail(request: Request, tmdb_id: int) -> MovieDetail:
    if tmdb_id <= 0:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Film bulunamadı.")
    try:
        return await _tmdb(request).get_movie(tmdb_id)
    except TMDBError as exc:
        raise _tmdb_http_error(exc) from None


# Kuyruğa ekleyen uçlar async (enqueue olay döngüsünde çalışmalı); DB çağrıları thread havuzunda.
@app.post("/api/log", response_model=Entry, status_code=status.HTTP_201_CREATED)
async def create_log(request: Request, req: LogRequest) -> Entry:
    # Faz 2: SQLite'a "pending" yazılır, işçi kuyruğuna eklenir, HEMEN döner.
    # submit_lock: ekleme+kuyruğa alma atomik → eşzamanlı isteklerde id sırası == kuyruk sırası.
    worker = _worker(request)
    async with worker.submit_lock:
        entry = await run_in_threadpool(db.insert_entry, req)
        worker.enqueue(entry.id)
    return entry


@app.post("/api/log/batch", response_model=BatchLogResponse, status_code=status.HTTP_201_CREATED)
async def create_log_batch(request: Request, req: BatchLogRequest) -> BatchLogResponse:
    """Toplu ekleme: tüm filmleri TEK transaction'da `pending` yazar, sırayla kuyruğa alır, HEMEN döner.

    Worker bunları mevcut SIRALI mantıkla tek tek işler (tek tarayıcı, işler arası nazik bekleme).
    İlerleme: istemci her id'yi /api/log/{id} ile veya /api/queue özetiyle yoklayabilir.
    """
    worker = _worker(request)
    # submit_lock: diğer eklemelerle araya girmeyi önler → id artan sırası == kuyruk sırası.
    async with worker.submit_lock:
        entries = await run_in_threadpool(db.insert_entries, req.entries)
        for entry in entries:  # eklenme (id artan) sırasında kuyruğa al → worker aynı sırada işler
            worker.enqueue(entry.id)
    return BatchLogResponse(count=len(entries), entries=entries)


@app.get("/api/queue", response_model=QueueSummary)
async def queue_summary(request: Request) -> QueueSummary:
    """Kuyruk özeti (hafif): bekleyen/işlenen/biten/başarısız sayıları. İlerleme çubuğu için."""
    counts = await run_in_threadpool(db.count_by_status)
    pending = counts.get("pending", 0)
    done = counts.get("done", 0)
    failed = counts.get("failed", 0)
    working = 1 if _worker(request).is_busy() else 0
    return QueueSummary(
        pending=pending,
        working=working,
        done=done,
        failed=failed,
        total=pending + done + failed,
    )


@app.post("/api/log/{entry_id}/retry", response_model=Entry, status_code=status.HTTP_202_ACCEPTED)
async def retry_log(request: Request, entry_id: int) -> Entry:
    if not _valid_entry_id(entry_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kayıt bulunamadı.")
    # Kontrol + DB güncelleme + kuyruğa alma işçinin _state_lock'u altında atomik (çift kayıt önlemi).
    try:
        entry = await _worker(request).retry(entry_id)
    except EntryAlreadyDone:
        raise HTTPException(status.HTTP_409_CONFLICT, "Bu kayıt zaten eklenmiş.") from None
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kayıt bulunamadı.")
    return entry


@app.get("/api/log/{entry_id}", response_model=Entry)
def get_log(entry_id: int) -> Entry:
    entry = db.get_entry(entry_id) if _valid_entry_id(entry_id) else None
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kayıt bulunamadı.")
    return entry


@app.get("/api/history", response_model=list[Entry])
def history(limit: int = Query(20, ge=1, le=100)) -> list[Entry]:
    return db.list_entries(limit)


@app.get("/api/export.csv")
def export_csv(
    status_filter: Literal["pending", "failed"] | None = Query(None, alias="status"),
) -> Response:
    """Bekleyen/başarısız kayıtlar, Letterboxd içe aktarma CSV'si (letterboxd.com/import/)."""
    body = build_csv(db.list_exportable(status_filter))
    return Response(
        content=body.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="letterboxd-import.csv"'},
    )


async def _live_session(request: Request) -> SessionStatus | None:
    """İşçi kilidi altında tek canlı kontrol (15 sn önbellek). Kilit meşgulse None."""
    cache = request.app.state.live_cache
    now = time.monotonic()
    if cache and cache[0] > now:
        return cache[1]
    worker = _worker(request)
    try:
        await asyncio.wait_for(worker.lock.acquire(), LIVE_LOCK_WAIT)
    except asyncio.TimeoutError:
        return None
    try:
        current: Settings = request.app.state.settings
        result = await check_session_live(current.auth_dir, headless=current.headless)
    finally:
        worker.lock.release()
    request.app.state.live_cache = (time.monotonic() + LIVE_CHECK_TTL, result)
    return result


@app.get("/api/status", response_model=StatusResponse)
async def api_status(request: Request, live: bool = Query(False)) -> StatusResponse:
    current: Settings = request.app.state.settings
    tmdb_ok, tmdb_detail = await _tmdb(request).ping()

    session = await run_in_threadpool(check_session_file, current.auth_dir)
    if not session.ok and current.cdp_enabled:
        # CDP modunda oturum dosyası doğruluk kaynağı değildir (işçi geçidi de dosyaya bakmaz, bkz.
        # build_worker); "login.py çalıştır" demek yanlış yönlendirir. İşçiyle aynı varsayım + açıklama.
        session = SessionStatus(True, session.username, CDP_SESSION_UNVERIFIED_DETAIL)
    lb_ok, lb_detail, lb_user = session.ok, session.detail, session.username
    if live:
        live_status = await _live_session(request)
        if live_status is None:
            lb_detail = (lb_detail + " " if lb_detail else "") + "İşçi meşgul; canlı kontrol yapılamadı."
        else:
            lb_ok, lb_detail = live_status.ok, live_status.detail
            lb_user = live_status.username or lb_user

    counts = await run_in_threadpool(db.count_by_status)
    return StatusResponse(
        tmdb_ok=tmdb_ok,
        tmdb_detail=tmdb_detail,
        letterboxd_ok=lb_ok,
        letterboxd_detail=lb_detail,
        letterboxd_username=current.letterboxd_username or lb_user or None,
        pending_count=counts.get("pending", 0),
        failed_count=counts.get("failed", 0),
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=settings.port)
