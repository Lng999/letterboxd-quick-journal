# API Sözleşmesi (Faz 1) — backend ve frontend bu belgeye göre yazılır

Sunucu: `uvicorn app.main:app --host 127.0.0.1 --port 8000` (ASLA 0.0.0.0). Tüm JSON; hatalar `{"detail": "<Türkçe mesaj>"}`. 422 doğrulama hatalarında `detail` tek Türkçe metindir; ek olarak alan bazlı `errors: [{loc, msg}]` listesi döner (hata ayıklama için).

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


## Ortam değişkenleri (.env)
TMDB_API_KEY= (zorunlu, v3 anahtarı), LETTERBOXD_USERNAME= , HEADLESS=true, DB_PATH=journal.db, PORT=8000

## SQLite tablo `entries`
id INTEGER PK AUTOINCREMENT, tmdb_id INTEGER NOT NULL, title TEXT NOT NULL, year INTEGER, poster_path TEXT,
watched_date TEXT NOT NULL, rating REAL, liked INTEGER NOT NULL DEFAULT 0, rewatch INTEGER NOT NULL DEFAULT 0,
review TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', error TEXT,
created_at TEXT NOT NULL, updated_at TEXT NOT NULL

# Faz 2 + Faz 3 Sözleşmesi

## POST /api/log (Faz 2 davranışı)
SQLite'a `pending` yazar, kaydı `LogWorker` kuyruğuna ekler ve HEMEN 201 Entry döner. İşçi arka planda sırayla (aynı anda tek tarayıcı işi, işler arası 2-4 sn bekleme) Letterboxd'a yazar; bitince `status` → `done` veya `failed` + `error` (Türkçe, kullanıcıya gösterilebilir). Oturum yoksa/düşmüşse error metni tam olarak:
`Oturum süresi doldu, python scripts/login.py çalıştır.`
(CDP modunda — `LETTERBOXD_CDP_URL` dolu — `login.py` işe yaramadığından metin:
`Letterboxd oturumu kapalı. Brave penceresinde giriş yap (Brave kapalıysa: python scripts/start_browser.py).`)
TMDB id Letterboxd'da yoksa: `Film Letterboxd'da bulunamadı. "Letterboxd'da aç" bağlantısını dene.`
Frontend: 201 sonrası `GET /api/log/{id}` ile 1.5 sn aralıkla yoklar (en fazla 120 sn), `done` → yeşil toast, `failed` → kırmızı toast + error. Yoklama sürerken de yeni film aranabilir (modal kapanır, durum toast/geçmiş şeridinde izlenir).

## POST /api/log/{id}/retry
`failed` (veya takılı `pending`) kaydı `pending` + error=null yapar, kuyruğa ekler, 202 Entry döner. `done` kayıt için 409 `{"detail":"Bu kayıt zaten eklenmiş."}`. Yoksa 404.

## GET /api/export.csv
`pending` + `failed` kayıtları Letterboxd içe aktarma formatında CSV (`text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="letterboxd-import.csv"`). Sütunlar araştırma şeridinin https://letterboxd.com/about/importing-data/ adresinden doğruladığı resmi başlıklar (beklenen: `tmdbID,Title,Year,WatchedDate,Rating,Rewatch,Review` + `Tags` yok). Rating 0.5–5 (Letterboxd 10 üzerinden DEĞİL — doğrulanacak), Rewatch `true`/`false`, boş yorum boş hücre. Kayıt yoksa sadece başlık satırı. `?status=failed` ile sadece failed filtrelenebilir (isteğe bağlı).

## GET /api/status
```json
{"tmdb_ok":true,"tmdb_detail":null,
 "letterboxd_ok":false,"letterboxd_detail":"Oturum dosyası yok. python scripts/login.py çalıştır.",
 "letterboxd_username":"kullanici","pending_count":0,"failed_count":1}
```
- tmdb_ok: anahtar var VE `/configuration` çağrısı 200 (10 sn önbellek; başarısızsa tmdb_detail Türkçe açıklama).
- letterboxd_ok: `auth/storage_state.json` var VE içinde letterboxd.com oturum çerezi var VE çerez süresi dolmamış (dosya tabanlı hızlı kontrol; canlı sayfa isteği YAPILMAZ — siteye yük bindirmemek için). `?live=1` verilirse işçi kilidi altında tek bir hafif Playwright kontrolü yapılır (giriş yapılmış mı), 15 sn önbellek.
- CDP modunda dosya kontrolü başarısızsa `letterboxd_ok=true` + `letterboxd_detail="CDP modu: oturum Brave'de tutulur ve kayıt sırasında doğrulanır (canlı kontrol için /api/status?live=1)."` döner (işçinin oturum geçidiyle aynı varsayım; asıl kontrol film sayfasında yapılır).
- letterboxd_username: `.env`'den.

## GET /api/history?limit=20  (değişmedi) — frontend "Son eklenenler" şeridinde kullanır: küçük poster (`poster_url` w185), title, watched_date, status ikonu (pending ⏳ / done ✓ yeşil / failed ✕ kırmızı + error tooltip), failed için "Tekrar dene" butonu → POST retry. Şerit sayfa açılışında ve her kayıt/yoklama değişiminde yenilenir. Üst köşede durum göstergesi: `/api/status` → TMDB ve Letterboxd rozetleri (yeşil/kırmızı, detail tooltip) + "CSV indir" bağlantısı (`/api/export.csv`), failed/pending sayısı 0 ise bağlantı soluk.

## Güvenlik
- Uygulama, istemci adresi 127.0.0.1 / ::1 değilse 403 döner (middleware; yanlışlıkla 0.0.0.0'a bağlansa bile koruma).
- `scripts/login.py` ŞİFRE İSTEMEZ; görünür tarayıcı açar, kullanıcı kendi girer, giriş algılanınca `auth/storage_state.json` yazılır (0600). Oturum dosyası ve çerezler asla loglanmaz.
