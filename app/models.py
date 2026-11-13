"""Pydantic v2 modelleri — alan adları CONTRACT.md ile birebir aynıdır."""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, computed_field, field_validator

TMDB_IMAGE_BASE = "https://image.tmdb.org/t/p"
LETTERBOXD_TMDB_URL = "https://letterboxd.com/tmdb/{tmdb_id}/"

EntryStatus = Literal["pending", "done", "failed"]
ENTRY_STATUSES: tuple[str, ...] = ("pending", "done", "failed")

REVIEW_MAX_LENGTH = 10000

# SQLite INTEGER üst sınırı: daha büyük sayılar sqlite3'te OverflowError → 500 olurdu.
SQLITE_MAX_INT = 2**63 - 1

# Tek seferde kuyruğa alınabilecek en fazla film (siteye nazik davranmak + kazara dev istek koruması).
BATCH_MAX_ENTRIES = 50


def poster_url(poster_path: str | None, size: str) -> str | None:
    """TMDB poster yolundan tam URL üretir; yol yoksa None."""
    if not poster_path:
        return None
    if not poster_path.startswith("/"):
        poster_path = "/" + poster_path
    return f"{TMDB_IMAGE_BASE}/{size}{poster_path}"


def letterboxd_url(tmdb_id: int) -> str:
    return LETTERBOXD_TMDB_URL.format(tmdb_id=tmdb_id)


class SearchResult(BaseModel):
    tmdb_id: int
    title: str
    original_title: str
    year: int | None = None
    poster_url: str | None = None
    poster_path: str | None = None
    popularity: float = 0.0


class MovieDetail(BaseModel):
    tmdb_id: int
    title: str
    original_title: str
    year: int | None = None
    poster_url: str | None = None
    poster_path: str | None = None
    director: str | None = None
    overview: str | None = None
    runtime: int | None = None
    letterboxd_url: str


class LogRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tmdb_id: int = Field(gt=0, le=SQLITE_MAX_INT)
    title: str
    year: int | None = Field(default=None, ge=1, le=9999)
    poster_path: str | None = None
    watched_date: date
    rating: float | None = None
    liked: bool = False
    rewatch: bool = False
    review: str = Field(default="", max_length=REVIEW_MAX_LENGTH)

    @field_validator("title")
    @classmethod
    def _title_not_blank(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Film adı boş olamaz.")
        return v

    @field_validator("poster_path")
    @classmethod
    def _blank_poster_is_none(cls, v: str | None) -> str | None:
        if v is None:
            return None
        v = v.strip()
        return v or None

    @field_validator("review", mode="before")
    @classmethod
    def _review_none_to_empty(cls, v: object) -> object:
        return "" if v is None else v

    @field_validator("rating")
    @classmethod
    def _rating_half_steps(cls, v: float | None) -> float | None:
        if v is None:
            return None
        doubled = v * 2
        if not (0.5 <= v <= 5.0) or abs(doubled - round(doubled)) > 1e-9:
            raise ValueError("Puan 0.5 ile 5.0 arasında ve 0.5'in katı olmalı.")
        return round(doubled) / 2

    @field_validator("watched_date")
    @classmethod
    def _not_in_future(cls, v: date) -> date:
        if v > date.today():
            raise ValueError("İzleme tarihi gelecekte olamaz.")
        return v


class Entry(BaseModel):
    id: int
    tmdb_id: int
    title: str
    year: int | None = None
    poster_path: str | None = None
    watched_date: date
    rating: float | None = None
    liked: bool = False
    rewatch: bool = False
    review: str = ""
    status: EntryStatus = "pending"
    error: str | None = None
    created_at: str
    updated_at: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def poster_url(self) -> str | None:
        return poster_url(self.poster_path, "w185")

    @computed_field  # type: ignore[prop-decorator]
    @property
    def letterboxd_url(self) -> str:
        return letterboxd_url(self.tmdb_id)


class BatchLogRequest(BaseModel):
    """POST /api/log/batch gövdesi: tek seferde birden çok film.

    Her öğe tekil kayıtla aynı doğrulamadan (LogRequest) geçer; liste 1..BATCH_MAX_ENTRIES boyutunda olmalı.
    """

    model_config = ConfigDict(extra="ignore")

    entries: list[LogRequest] = Field(min_length=1, max_length=BATCH_MAX_ENTRIES)


class BatchLogResponse(BaseModel):
    """POST /api/log/batch yanıtı: oluşturulan kayıtlar (hepsi `pending`), eklenme sırasında."""

    count: int
    entries: list[Entry]


class QueueSummary(BaseModel):
    """GET /api/queue yanıtı: kuyruk özeti (ilerleme yoklaması için hafif uç)."""

    pending: int = 0
    working: int = 0
    done: int = 0
    failed: int = 0
    total: int = 0


class StatusResponse(BaseModel):
    """GET /api/status yanıtı (CONTRACT.md Faz 2 + Faz 3)."""

    tmdb_ok: bool
    tmdb_detail: str | None = None
    letterboxd_ok: bool
    letterboxd_detail: str | None = None
    letterboxd_username: str | None = None
    pending_count: int = 0
    failed_count: int = 0
