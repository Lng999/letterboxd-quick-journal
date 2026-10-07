# API Sözleşmesi (Faz 1) — backend ve frontend bu belgeye göre yazılır

Sunucu: `uvicorn app.main:app --host 127.0.0.1 --port 8000` (ASLA 0.0.0.0). Tüm JSON; hatalar `{"detail": "<Türkçe mesaj>"}`.

## GET /                      → static/index.html
## GET /static/...            → statik dosyalar (style.css, app.js)

## GET /api/search?q=<str>
- q < 2 karakter → `[]` (200). TMDB anahtarı yoksa → 503 `{"detail":"TMDB_API_KEY ayarlı değil. .env dosyasını doldur."}`
- TMDB: `/search/movie?query=q&language=tr-TR&include_adult=false`, sonuç `popularity` desc sıralı, en fazla 20.
- Dönüş: liste
```json
[{"tmdb_id":278,"title":"Esaretin Bedeli","original_title":"The Shawshank Redemption",
  "year":1994,"poster_url":"https://image.tmdb.org/t/p/w342/....jpg","poster_path":"/....jpg","popularity":123.4}]
```
- `year` null olabilir (release_date boş). `poster_url`/`poster_path` null olabilir → frontend gri yer tutucu gösterir.

## GET /api/movie/{tmdb_id}
- TMDB `/movie/{id}?language=tr-TR&append_to_response=credits`
```json
{"tmdb_id":278,"title":"Esaretin Bedeli","original_title":"The Shawshank Redemption","year":1994,
 "poster_url":"https://image.tmdb.org/t/p/w500/....jpg","poster_path":"/....jpg",
 "director":"Frank Darabont","overview":"...","runtime":142,
 "letterboxd_url":"https://letterboxd.com/tmdb/278/"}
```
- director: credits.crew içinde job=="Director" olanlar ", " ile birleştirilir; yoksa null. 404 → 404 `{"detail":"Film bulunamadı."}`

## POST /api/log
İstek:
```json
{"tmdb_id":278,"title":"Esaretin Bedeli","year":1994,"poster_path":"/....jpg",
 "watched_date":"2026-10-07","rating":4.5,"liked":true,"rewatch":false,"review":""}
```
- rating: null veya 0.5..5.0 arası 0.5 adımlı (aksi 422). watched_date ISO `YYYY-MM-DD`, gelecek tarih 422. review max 10000 kar.
- Faz 1 davranışı: SQLite'a `status="pending"` yazar ve kaydı döner (Letterboxd'a göndermez). Faz 2'de kuyruk işçisi devreye girecek.
Dönüş 201: Entry nesnesi (aşağıda).

## GET /api/log/{id}         → Entry (yoksa 404)
## GET /api/history?limit=20 → Entry listesi, created_at desc (limit 1..100)

## Entry nesnesi
```json
{"id":1,"tmdb_id":278,"title":"Esaretin Bedeli","year":1994,"poster_path":"/....jpg",
 "poster_url":"https://image.tmdb.org/t/p/w185/....jpg",
 "watched_date":"2026-10-07","rating":4.5,"liked":true,"rewatch":false,"review":"",
 "status":"pending","error":null,"created_at":"2026-10-07T20:00:00+00:00","updated_at":"2026-10-07T20:00:00+00:00",
 "letterboxd_url":"https://letterboxd.com/tmdb/278/"}
```
status ∈ {"pending","done","failed"}.

## Faz 3'te eklenecek (şimdi yazılmaz): POST /api/log/{id}/retry, GET /api/export.csv, GET /api/status

## Ortam değişkenleri (.env)
TMDB_API_KEY= (zorunlu, v3 anahtarı), LETTERBOXD_USERNAME= , HEADLESS=true, DB_PATH=journal.db, PORT=8000

## SQLite tablo `entries`
id INTEGER PK AUTOINCREMENT, tmdb_id INTEGER NOT NULL, title TEXT NOT NULL, year INTEGER, poster_path TEXT,
watched_date TEXT NOT NULL, rating REAL, liked INTEGER NOT NULL DEFAULT 0, rewatch INTEGER NOT NULL DEFAULT 0,
review TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', error TEXT,
created_at TEXT NOT NULL, updated_at TEXT NOT NULL
