"""Faz 3: GET /api/export.csv — Letterboxd içe aktarma biçimi."""

from __future__ import annotations

import csv
import io
from datetime import date

from app import db
from app.export import CSV_HEADERS, build_csv, csv_field

TODAY = date.today().isoformat()
HEADER = "tmdbID,Title,Year,WatchedDate,Rating,Rewatch,Review"


def _payload(**overrides):
    body = {
        "tmdb_id": 278, "title": "Esaretin Bedeli", "year": 1994, "poster_path": None,
        "watched_date": "2026-10-01", "rating": 4.5, "liked": True, "rewatch": False, "review": "",
    }
    body.update(overrides)
    return body


def test_export_empty_has_only_header(client):
    resp = client.get("/api/export.csv")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["content-disposition"] == 'attachment; filename="letterboxd-import.csv"'
    assert resp.text == HEADER + "\n"
    assert ",".join(CSV_HEADERS) == HEADER


def test_export_rows_escaping_and_empty_rating(client):
    client.post("/api/log", json=_payload(review='Güzel, "harika" film', rewatch=True))
    client.post("/api/log", json=_payload(tmdb_id=1, title="Puansız", year=None, rating=None, review=""))
    client.post("/api/log", json=_payload(tmdb_id=2, title="Çok satır", rating=3.0, review="ilk satır\nikinci satır"))

    text = client.get("/api/export.csv").content.decode("utf-8")
    assert text.split("\n")[0] == HEADER
    assert '278,Esaretin Bedeli,1994,2026-10-01,4.5,true,"Güzel, \\"harika\\" film"\n' in text
    assert "1,Puansız,,2026-10-01,,false,\n" in text
    assert '2,Çok satır,1994,2026-10-01,3,false,"ilk satır\nikinci satır"\n' in text

    # Ters eğik çizgi kaçışlı okuyucu ile geri okunabilmeli.
    rows = list(csv.reader(io.StringIO(text), doublequote=False, escapechar="\\"))
    assert rows[0] == list(CSV_HEADERS)
    assert rows[1][6] == 'Güzel, "harika" film'
    assert rows[3][6] == "ilk satır\nikinci satır"


def test_export_includes_only_pending_and_failed_with_filter(client):
    a = client.post("/api/log", json=_payload(tmdb_id=1, title="Bekleyen")).json()["id"]
    b = client.post("/api/log", json=_payload(tmdb_id=2, title="Başarısız")).json()["id"]
    c = client.post("/api/log", json=_payload(tmdb_id=3, title="Eklendi")).json()["id"]
    db.update_entry_status(b, "failed", "hata")
    db.update_entry_status(c, "done")
    assert a

    all_rows = client.get("/api/export.csv").text.strip().split("\n")[1:]
    assert [r.split(",")[1] for r in all_rows] == ["Bekleyen", "Başarısız"]

    failed = client.get("/api/export.csv", params={"status": "failed"}).text.strip().split("\n")[1:]
    assert [r.split(",")[1] for r in failed] == ["Başarısız"]
    pending = client.get("/api/export.csv", params={"status": "pending"}).text.strip().split("\n")[1:]
    assert [r.split(",")[1] for r in pending] == ["Bekleyen"]
    assert client.get("/api/export.csv", params={"status": "done"}).status_code == 422


def test_csv_field_matches_stdlib_for_comma_and_newline_cases():
    values = ["düz", "a, b", 'Güzel, "harika"', "x\ny", "c:\\yol, var", ""]
    buf = io.StringIO()
    csv.writer(buf, quoting=csv.QUOTE_MINIMAL, doublequote=False, escapechar="\\", lineterminator="\n").writerow(values)
    assert ",".join(csv_field(v) for v in values) + "\n" == buf.getvalue()
    # Fark: virgülsüz tırnaklı alan da tırnaklanır (Letterboxd kuralı: tırnak İÇİNDE kaçış).
    assert csv_field('a "b" c') == '"a \\"b\\" c"'
    assert build_csv([]) == HEADER + "\n"
