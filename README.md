# Letterboxd Hızlı Günlük

Sadece kendi bilgisayarında (`127.0.0.1`) çalışan küçük bir web uygulaması: film adını yaz,
posterli sonuçlardan seç, tarih/puan/beğeni/yorum gir, kaydı günlüğe ekle.
Ayrıntılı tanım için `PROJECT.md`, API sözleşmesi için `CONTRACT.md`.

## Faz durumu

| Faz | İçerik | Durum |
|---|---|---|
| 1 | TMDB arama proxy'si, posterli ızgara, kayıt modalı → SQLite | ✅ Tamam (kayıtlar `pending` olarak SQLite'a yazılır) |
| 2 | Playwright ile Letterboxd'a otomatik ekleme, `scripts/login.py` | ⏳ Bekliyor |
| 3 | CSV dışa aktarma, son eklenenler şeridi, tekrar dene, `/api/status` | ⏳ Bekliyor |
| 4 | Cilalama (karanlık tema, mobil, mükerrer kayıt uyarısı) | ⏳ Bekliyor |

> Faz 1'de "Günlüğe Ekle" filmi **henüz Letterboxd'a göndermez**; sadece yerel veritabanına kaydeder.

## Kurulum

Gereken: Python 3.11+ (3.13 ile test edildi).

**uv ile (önerilen):**

```bash
cd letterboxd-quick-journal
uv venv .venv
uv pip install -r requirements.txt
```

**ya da standart venv ile:**

```bash
cd letterboxd-quick-journal
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Faz 2 için (şimdi gerekmez) Playwright tarayıcısı ayrıca indirilir:

```bash
.venv/bin/playwright install chromium
```

## `.env` dosyasını doldurma

```bash
cp .env.example .env
```

| Değişken | Açıklama |
|---|---|
| `TMDB_API_KEY` | **Zorunlu.** TMDB v3 API anahtarı. |
| `LETTERBOXD_USERNAME` | Letterboxd kullanıcı adın (Faz 2). Şifre hiçbir yerde istenmez. |
| `HEADLESS` | Faz 2 tarayıcısı görünmez mi çalışsın (`true`/`false`). |
| `DB_PATH` | SQLite dosyası; göreli yol proje köküne göre çözülür (varsayılan `journal.db`). |
| `PORT` | Sunucu portu (varsayılan `8000`). |

**TMDB anahtarı nasıl alınır:**
1. https://www.themoviedb.org adresinde ücretsiz hesap aç ve giriş yap.
2. *Ayarlar → API* sayfasına git: https://www.themoviedb.org/settings/api
3. "Developer" kullanımı için başvuruyu doldur (kişisel proje).
4. Sayfadaki **"API Key"** (v3 auth) değerini `.env` içindeki `TMDB_API_KEY=` satırına yapıştır.
   Uzun "API Read Access Token" (v4, `eyJ...` ile başlayan) **değil**.

## Çalıştırma

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

veya

```bash
.venv/bin/python -m app.main
```

Ardından tarayıcıda: http://127.0.0.1:8000

## Test

```bash
.venv/bin/pytest
```

Testler gerçek TMDB'ye istek atmaz (respx ile taklit edilir) ve geçici bir veritabanı kullanır.

## API (Faz 1)

| Metot | Yol | Açıklama |
|---|---|---|
| GET | `/` | Arayüz (`static/index.html`) |
| GET | `/api/search?q=` | TMDB arama (en az 2 karakter, popülerliğe göre, en fazla 20) |
| GET | `/api/movie/{tmdb_id}` | Film detayı (yönetmen dahil) |
| POST | `/api/log` | Günlük kaydı oluşturur → 201, `status: "pending"` |
| GET | `/api/log/{id}` | Tek kayıt |
| GET | `/api/history?limit=20` | Son kayıtlar (1–100) |

Ayrıntılar ve JSON örnekleri: `CONTRACT.md`. Etkileşimli belge: http://127.0.0.1:8000/docs

## Sık hatalar

| Belirti | Sebep / Çözüm |
|---|---|
| Arama `503` — "TMDB_API_KEY ayarlı değil" | `.env` yok veya `TMDB_API_KEY` boş. `cp .env.example .env` yapıp anahtarı yaz, sunucuyu yeniden başlat. |
| Arama `502` — "TMDB API anahtarı geçersiz" | Yanlış anahtar ya da v4 token yapıştırılmış. v3 "API Key" değerini kullan. |
| Arama `502` — "TMDB yanıt vermedi" | İnternet bağlantısı / TMDB erişimi yok. Bağlantıyı kontrol et. |
| `GET /` 404 — "static/index.html bulunamadı" | Arayüz dosyaları eksik; `static/` klasörünü kontrol et. |
| Kayıtta `422` | Puan 0.5'in katı ve 0.5–5.0 arası olmalı; tarih gelecekte olamaz; yorum en fazla 10000 karakter. |
| `Address already in use` | Port dolu. `.env` içinde `PORT` değiştir veya `--port 8001` ile başlat. |
| `ModuleNotFoundError: app` | Komutu proje kök klasöründen çalıştır. |

## Güvenlik notları

- Sunucu **sadece `127.0.0.1`** adresini dinler; `0.0.0.0` kullanılmaz, uygulama internete açılmaz.
- TMDB anahtarı yalnızca backend'de kalır; tarayıcı `/api/search` üzerinden backend'e sorar,
  anahtar tarayıcıya hiç gönderilmez, loglanmaz ve hata mesajlarına konmaz.
- `.env`, `auth/` ve `*.db` dosyaları `.gitignore` içindedir; git'e girmez.
- Uygulama Letterboxd şifreni hiçbir zaman istemez veya saklamaz (Faz 2'de giriş elle yapılır).
