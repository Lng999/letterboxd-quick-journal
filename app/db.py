"""SQLite işlemleri (stdlib sqlite3).

Thread güvenliği: her çağrı kendi bağlantısını açıp kapatır; yazma işlemleri
ek olarak bir modül kilidiyle sıraya sokulur. Zaman damgaları UTC ISO 8601.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing, contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator

from .models import ENTRY_STATUSES, Entry, LogRequest

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tmdb_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    year INTEGER,
    poster_path TEXT,
    watched_date TEXT NOT NULL,
    rating REAL,
    liked INTEGER NOT NULL DEFAULT 0,
    rewatch INTEGER NOT NULL DEFAULT 0,
    review TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entries_created_at ON entries (created_at);
CREATE INDEX IF NOT EXISTS idx_entries_tmdb_date ON entries (tmdb_id, watched_date);
"""

_lock = threading.Lock()
_db_path: Path | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _require_path() -> Path:
    if _db_path is None:
        raise RuntimeError("Veritabanı başlatılmadı; önce init_db() çağrılmalı.")
    return _db_path


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(_require_path(), timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        with conn:  # commit / rollback
            yield conn
    finally:
        conn.close()


def _row_to_entry(row: sqlite3.Row) -> Entry:
    return Entry(
        id=row["id"],
        tmdb_id=row["tmdb_id"],
        title=row["title"],
        year=row["year"],
        poster_path=row["poster_path"],
        watched_date=row["watched_date"],
        rating=row["rating"],
        liked=bool(row["liked"]),
        rewatch=bool(row["rewatch"]),
        review=row["review"] or "",
        status=row["status"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def init_db(path: str | Path) -> None:
    """Veritabanı dosyasını ve tabloyu oluşturur, WAL modunu açar."""
    global _db_path
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        _db_path = p
        with closing(sqlite3.connect(p, timeout=10)) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()


def insert_entry(req: LogRequest) -> Entry:
    now = _now()
    with _lock, _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO entries (tmdb_id, title, year, poster_path, watched_date, rating,
                                 liked, rewatch, review, status, error, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?)
            """,
            (
                req.tmdb_id,
                req.title,
                req.year,
                req.poster_path,
                req.watched_date.isoformat(),
                req.rating,
                int(req.liked),
                int(req.rewatch),
                req.review,
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM entries WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _row_to_entry(row)


def insert_entries(reqs: list[LogRequest]) -> list[Entry]:
    """Birden çok kaydı TEK transaction içinde `pending` olarak ekler, eklenme sırasında döndürür.

    Toplu ekleme (POST /api/log/batch) için: ya hepsi yazılır ya hiçbiri (atomik); id'ler artan sırada.
    """
    if not reqs:
        return []
    now = _now()
    with _lock, _connect() as conn:
        ids: list[int] = []
        for req in reqs:
            cur = conn.execute(
                """
                INSERT INTO entries (tmdb_id, title, year, poster_path, watched_date, rating,
                                     liked, rewatch, review, status, error, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?)
                """,
                (
                    req.tmdb_id,
                    req.title,
                    req.year,
                    req.poster_path,
                    req.watched_date.isoformat(),
                    req.rating,
                    int(req.liked),
                    int(req.rewatch),
                    req.review,
                    now,
                    now,
                ),
            )
            ids.append(cur.lastrowid)
        placeholders = ", ".join("?" for _ in ids)
        rows = conn.execute(
            f"SELECT * FROM entries WHERE id IN ({placeholders}) ORDER BY id ASC", ids
        ).fetchall()
    return [_row_to_entry(r) for r in rows]


def get_entry(entry_id: int) -> Entry | None:
    with _connect() as conn:
        row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    return _row_to_entry(row) if row else None


def update_entry_status(entry_id: int, status: str, error: str | None = None) -> Entry | None:
    if status not in ENTRY_STATUSES:
        raise ValueError(f"Geçersiz durum: {status!r}")
    with _lock, _connect() as conn:
        cur = conn.execute(
            "UPDATE entries SET status = ?, error = ?, updated_at = ? WHERE id = ?",
            (status, error, _now(), entry_id),
        )
        if cur.rowcount == 0:
            return None
        row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
    return _row_to_entry(row)


def list_entries(limit: int = 20) -> list[Entry]:
    """Son kayıtlar, created_at azalan (eşitlikte id azalan)."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM entries ORDER BY created_at DESC, id DESC LIMIT ?", (limit,)
        ).fetchall()
    return [_row_to_entry(r) for r in rows]


def list_exportable(status: str | None = None) -> list[Entry]:
    """Bekleyen ve başarısız kayıtlar (Faz 3 CSV dışa aktarma için), eskiden yeniye.

    status verilirse ("pending" veya "failed") yalnızca o durumdakiler döner.
    """
    statuses = ("pending", "failed") if status is None else (status,)
    if any(s not in ("pending", "failed") for s in statuses):
        raise ValueError(f"Dışa aktarılamaz durum: {status!r}")
    placeholders = ", ".join("?" for _ in statuses)
    with _connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM entries WHERE status IN ({placeholders}) ORDER BY created_at ASC, id ASC",
            statuses,
        ).fetchall()
    return [_row_to_entry(r) for r in rows]


def list_by_status(status: str) -> list[Entry]:
    """Belirli durumdaki kayıtlar, eskiden yeniye (işçi başlangıcında takılı 'pending' için)."""
    if status not in ENTRY_STATUSES:
        raise ValueError(f"Geçersiz durum: {status!r}")
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM entries WHERE status = ? ORDER BY created_at ASC, id ASC", (status,)
        ).fetchall()
    return [_row_to_entry(r) for r in rows]


def count_by_status() -> dict[str, int]:
    """Her durum için kayıt sayısı; hiç olmayan durumlar 0."""
    counts = {s: 0 for s in ENTRY_STATUSES}
    with _connect() as conn:
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM entries GROUP BY status"):
            counts[row["status"]] = row["n"]
    return counts


def find_duplicate(tmdb_id: int, watched_date: date | str) -> Entry | None:
    """Aynı film + aynı izleme tarihine sahip en son kayıt (Faz 4 uyarısı için)."""
    wd = watched_date.isoformat() if isinstance(watched_date, date) else watched_date
    with _connect() as conn:
        row = conn.execute(
            "SELECT * FROM entries WHERE tmdb_id = ? AND watched_date = ? "
            "ORDER BY created_at DESC, id DESC LIMIT 1",
            (tmdb_id, wd),
        ).fetchone()
    return _row_to_entry(row) if row else None
