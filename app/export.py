"""Letterboxd içe aktarma CSV'si (https://letterboxd.com/about/importing-data/ — doğrulandı).

Kurallar: UTF-8, virgül ayracı (sonrasında boşluk yok), virgül/satır sonu içeren metin tırnak içinde,
tırnak içindeki tırnak ters eğik çizgiyle kaçışlanır (\\"), ters eğik çizginin kendisi \\\\ olur.
Rating 0.5–5 (10 üzerinden DEĞİL), Rewatch "true"/"false", boş puan/yorum boş hücre.

Not: Python csv modülü (QUOTE_MINIMAL, doublequote=False, escapechar='\\\\', lineterminator='\\n') ile
aynı çıktıyı üretir; tek fark tırnak veya ters eğik çizgi içeren alanların da HER ZAMAN tırnaklanmasıdır
(csv modülü virgülsüz `a "b" c` alanını tırnaksız `a \\"b\\" c` yazar; Letterboxd kuralı tırnak içi kaçışı tarif ettiği için
tırnaklamak daha güvenli).
"""

from __future__ import annotations

from collections.abc import Iterable

from .models import Entry

CSV_HEADERS = ("tmdbID", "Title", "Year", "WatchedDate", "Rating", "Rewatch", "Review")
_NEEDS_QUOTES = (",", '"', "\\", "\n", "\r")


def csv_field(value: object) -> str:
    text = "" if value is None else str(value)
    if not any(ch in text for ch in _NEEDS_QUOTES):
        return text
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def format_rating(rating: float | None) -> str:
    return "" if rating is None else f"{rating:g}"


def entry_row(entry: Entry) -> list[str]:
    return [
        str(entry.tmdb_id),
        entry.title,
        "" if entry.year is None else str(entry.year),
        entry.watched_date.isoformat(),
        format_rating(entry.rating),
        "true" if entry.rewatch else "false",
        entry.review or "",
    ]


def build_csv(entries: Iterable[Entry]) -> str:
    lines = [",".join(csv_field(h) for h in CSV_HEADERS)]
    lines.extend(",".join(csv_field(v) for v in entry_row(e)) for e in entries)
    return "\n".join(lines) + "\n"
