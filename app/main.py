"""Letterboxd Hızlı Günlük — FastAPI uygulaması (Faz 1).

Çalıştırma: uvicorn app.main:app --host 127.0.0.1 --port 8000
Sunucu her zaman yalnızca 127.0.0.1 adresini dinler.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI, HTTPException, Query, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import db
from .config import REPO_ROOT, get_settings
from .models import Entry, LogRequest, MovieDetail, SearchResult
from .tmdb import TMDBAuthError, TMDBClient, TMDBError, TMDBNotConfigured, TMDBNotFound

STATIC_DIR = REPO_ROOT / "static"
INDEX_HTML = STATIC_DIR / "index.html"

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    current = get_settings()
    db.init_db(current.db_path)
    app.state.settings = current
    app.state.tmdb = TMDBClient(current.tmdb_api_key)
    try:
        yield
    finally:
        await app.state.tmdb.aclose()


app = FastAPI(title="Letterboxd Hızlı Günlük", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR, check_dir=False), name="static")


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


def _tmdb(request: Request) -> TMDBClient:
    return request.app.state.tmdb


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


# Veritabanı uçları senkron: FastAPI bunları thread havuzunda çalıştırır.
@app.post("/api/log", response_model=Entry, status_code=status.HTTP_201_CREATED)
def create_log(req: LogRequest) -> Entry:
    # Faz 1: yalnızca SQLite'a "pending" olarak yazılır, Letterboxd'a gönderilmez.
    return db.insert_entry(req)


@app.get("/api/log/{entry_id}", response_model=Entry)
def get_log(entry_id: int) -> Entry:
    entry = db.get_entry(entry_id)
    if entry is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Kayıt bulunamadı.")
    return entry


@app.get("/api/history", response_model=list[Entry])
def history(limit: int = Query(20, ge=1, le=100)) -> list[Entry]:
    return db.list_entries(limit)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=settings.port)
