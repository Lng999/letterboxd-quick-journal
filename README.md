# Letterboxd Hızlı Günlük

Sadece kendi bilgisayarında (`127.0.0.1`) çalışan küçük bir web uygulaması: film adını yaz,
posterli sonuçlardan seç, tarih/puan/beğeni/yorum gir, kaydı günlüğe ekle.
Ayrıntılı tanım için `PROJECT.md`, API sözleşmesi için `CONTRACT.md`.

## Faz durumu

| Faz | İçerik | Durum |
|---|---|---|
| 1 | TMDB arama proxy'si, posterli ızgara, kayıt modalı → SQLite | ✅ Tamam |
| 2 | Playwright ile Letterboxd'a otomatik ekleme, `scripts/login.py`, kuyruk işçisi | 🟡 Backend hazır — **canlı yazma, `inspect_form.py` doğrulamasından sonra** |
| 3 | CSV dışa aktarma, tekrar dene, `/api/status`, yerel erişim koruması | ✅ Backend tamam (arayüz şeridi ayrı) |
| 4 | Cilalama (karanlık tema, mobil, mükerrer kayıt uyarısı) | ⏳ Bekliyor |
| + | Toplu (batch) ekleme: liste + `POST /api/log/batch` + `/api/queue` + canlı ilerleme | ✅ Tamam |

> Seçicilerin bir kısmı giriş yapılmış sayfada henüz doğrulanmadı (`app/selectors.py` içinde
> `[varsayım]` etiketli). İlk gerçek kayıttan önce **mutlaka** "Kuru çalıştırma" adımını uygula.

## Kurulum

Gereken: Python 3.11+ (3.13 ile test edildi; Windows 10 + Python 3.14 ile de testler geçiyor).

> **Windows:** Aşağıdaki komutlardaki `.venv/bin/…` yolları Windows'ta `.venv\Scripts\…` olur
> (ör. `.venv\Scripts\python scripts\start_browser.py`, `.venv\Scripts\pytest`).
> `BRAVE_PATH` varsayılanı macOS yoludur; Windows'ta `.env` içinde genellikle
> `BRAVE_PATH=C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe` olarak ayarla.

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

Faz 2 için Playwright'ın Chromium'u ayrıca indirilir (bir kez):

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
| `LETTERBOXD_USERNAME` | Letterboxd kullanıcı adın (`/api/status` rozetinde). Şifre hiçbir yerde istenmez. |
| `LETTERBOXD_CDP_URL` | Gerçek Brave'e CDP bağlantı adresi (varsayılan `http://localhost:9222`). Boş → eski launch yolu (fallback). |
| `BRAVE_PATH` | Brave çalıştırılabilir yolu; `scripts/start_browser.py` bunu açar (varsayılan macOS yolu; Windows için yukarıdaki nota bak). |
| `HEADLESS` | Faz 2 **fallback** tarayıcısı görünmez mi çalışsın (`true`/`false`). CDP modunda etkisizdir. |
| `AUTH_DIR` | (İsteğe bağlı) tarayıcı profili + oturum dosyaları klasörü, varsayılan `auth` (CDP profili: `auth/brave-cdp`). |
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


## Faz 2 — Letterboxd'a otomatik ekleme

Nasıl çalışır: "Günlüğe Ekle" → kayıt SQLite'a `pending` yazılır ve hemen döner; arka plandaki
**işçi** kayıtları **sırayla** (aynı anda tek tarayıcı, işler arası 2–4 sn) Playwright ile
`https://letterboxd.com/tmdb/{id}/` sayfasını açıp günlük formunu doldurarak kaydeder.
Sonuç `done` ya da `failed` + Türkçe hata olur (arayüz `GET /api/log/{id}` ile izler).

Tarayıcı oturumu **kalıcı bir Chromium profilinde** tutulur: `auth/chromium-profile/`
(`login.py` ve sunucu aynı profili kullanır). Ayrıca `auth/storage_state.json` ve
`auth/session_meta.json` (yalnızca çerez **adları**, kayıt zamanı, kullanıcı adı) yazılır, izinler `0600`.

### 0) CDP modu (önerilen akış)

Letterboxd, Cloudflare **"managed challenge" (Turnstile)** kullanır. Playwright'in açtığı
Chromium bot olarak algılanıp engellenebilir (geçerli oturum olsa bile `Oturum süresi doldu`).
Bunu aşmak için otomasyon, **senin gerçek Brave tarayıcına** CDP (Chrome DevTools Protocol) ile
bağlanır: gerçek tarayıcı Cloudflare'i geçer, işçi onun açık oturumunu kullanır.

```bash
# 1) Brave'i uzak hata ayıklama portuyla aç (bir kez; pencereyi açık bırak)
.venv/bin/python scripts/start_browser.py
#    → Brave açılır. Pencerede: Cloudflare'i geç + Letterboxd'a giriş yap.
#    Oturum auth/brave-cdp profilinde kalıcıdır; her seferinde giriş gerekmez.

# 2) Sunucuyu başlat (ayrı terminal) — işçi Brave'e http://localhost:9222 üzerinden bağlanır
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Ayarlar `.env`:

| Değişken | Açıklama |
| --- | --- |
| `LETTERBOXD_CDP_URL` | CDP adresi (varsayılan `http://localhost:9222`). **Boş bırakılırsa** eski kalıcı-profil (launch) yoluna düşülür. |
| `BRAVE_PATH` | Brave çalıştırılabilir yolu (`start_browser.py` bunu açar). |

Nasıl davranır: işçi her iş için Brave'de **yeni bir sekme** açar, işi yapıp **yalnızca o sekmeyi**
kapatır; senin pencere/sekmelerine dokunmaz. CDP bağlantısı iş bitince koparılır ama **Brave kapanmaz**.
`GET /api/status?live=1` CDP'ye bağlanıp giriş durumunu canlı doğrular; Brave kapalıysa
"Tarayıcı açık değil, `python scripts/start_browser.py` çalıştır" mesajı döner.

> Aşağıdaki `login.py` + kalıcı Chromium profili akışı, CDP'nin kullanılamadığı durumlar için
> **fallback**'tir (`LETTERBOXD_CDP_URL=` boş). Cloudflare bu yolda engelleyebilir.

### 1) Giriş (fallback; CDP yoksa)

Sunucu çalışıyorsa **önce durdur** (profil aynı anda iki süreçte açılamaz).

```bash
.venv/bin/python scripts/login.py            # en fazla 10 dk bekler; --timeout 900 ile uzatılır
```

Görünür bir Chromium açılır ve giriş sayfasına gider. Giriş işlemini **kendin** yap;
betik hiçbir giriş bilgisi istemez, okumaz, yazmaz. Giriş algılanınca
`Oturum kaydedildi: kullanıcı adı X` yazar ve kapanır.

### 2) Kuru çalıştırma — ilk canlı yazmadan önce ZORUNLU

```bash
.venv/bin/python scripts/inspect_form.py --tmdb 278 --date 2026-10-01 --rating 4.5 --liked --review "deneme" --headed
```

Formu doldurur ama **Save'e asla basmaz**. Çıktıda tüm `frm-*` alanlarının son değerleri,
görünen tarih etiketi, puan durumu ve uyarılar yazılır; ayrıca:

- `auth/last-dry-run.png` — formun ekran görüntüsü
- `auth/last-modal.html` — modal (ve hata durumunda kenar çubuğu) HTML'i, CSRF maskeli

Kontrol listesi: tarih etiketi doğru gün/ay mı, `frm-rating` = puan×2 mi, `liked`/`frm-rewatch`
istenen gibi mi, `frm-viewingable-uid` doğru film mi, uyarı listesi boş mu (değilse çıkış kodu 3).
Bir seçici tutmazsa yalnızca `app/selectors.py` güncellenir. Bu adım temiz geçmeden
gerçek hesaba ilk test kaydını yapma; ilk kayıt sonradan silebileceğin tek bir filmle yapılır.

### 3) Çalıştır

```bash
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

İlk denemeleri görünür modda yap: `.env` içinde `HEADLESS=false`.

**Cloudflare notu:** Letterboxd "managed challenge" (Turnstile) kullanır ve Playwright'in açtığı
Chromium'u bot olarak engelleyebilir — geçerli oturumda bile `Oturum süresi doldu` alırsın.
**Önerilen çözüm CDP modudur** (yukarıda "0) CDP modu"): gerçek Brave Cloudflare'i geçer, işçi ona
bağlanır. CDP kapalıyken (fallback) `cf_clearance` çerezi UA + IP'ye bağlı olduğundan kod UA'yı
değiştirmez ve görünmez mod da aynı Chromium'u kullanır; engellenirse `HEADLESS=false` ile dene.
IP değişince (VPN, ağ değişimi) doğrulama yeniden istenebilir.

## Faz 3 — Yedek: CSV ve durum

- `GET /api/export.csv` → `pending` + `failed` kayıtlar, Letterboxd içe aktarma biçiminde
  (`tmdbID,Title,Year,WatchedDate,Rating,Rewatch,Review`; puan 0.5–5, tırnak `\"` ile kaçışlı).
  `?status=failed` veya `?status=pending` ile filtrelenir.
- İçe aktarma: https://letterboxd.com/import/ sayfasına dosyayı yükle, eşleşmeleri kontrol edip onayla.
  (Geri alma yok; aynı film + aynı tarih varsa Letterboxd günceller. Beğeni sütunu CSV'de desteklenmez.)
- `POST /api/log/{id}/retry` → başarısız kaydı tekrar kuyruğa alır (202); eklenmiş kayıt 409.
- `GET /api/status` → TMDB anahtarı (10 sn önbellekli `/configuration` kontrolü) ve Letterboxd
  oturum **dosyası** kontrolü (siteye istek atmaz). `?live=1` → işçi kilidi altında tek bir
  canlı sayfa kontrolü (15 sn önbellek).

## Toplu (batch) film ekleme

Birden çok filmi önce bir listeye toplayıp, her birinin detayını girip, tek **Başlat** ile hepsini
sırayla günlüğüne yazdırabilirsin. Akış (arayüz):

1. **Listeye ekle:** Bir film ara → sonucu aç. Modalda tarih/puan/beğeni/yeniden izleme/yorum gir,
   sonra **"Günlüğe Ekle"** yerine **"Listeye ekle"**ye bas. Film, girdiğin detaylarla toplu listeye
   düşer. Aynı film ikinci kez eklenmek istenirse uyarılırsın (eklenmez).
2. **Toplu liste paneli:** Arama kutusunun altında görünür. Her satırda küçük poster, ad/yıl ve
   **düzenlenebilir** alanlar (tarih, puan, beğeni, yeniden izleme, not) ile **kaldır (×)** vardır.
   Başlıkta sayaç (ör. "5 film"). Liste tarayıcının `localStorage`'ında tutulur → sayfa yenilenince
   kaybolmaz.
3. **Tümüne tarih uygula:** Üstteki tarih kutusuna bir tarih seçip **Uygula**'ya basınca listedeki
   (henüz gönderilmemiş) tüm filmlere aynı izleme tarihi yazılır.
4. **Başlat:** Listedeki filmleri `POST /api/log/batch` ile kuyruğa gönderir. Her satırın durumu
   **canlı** güncellenir: _Sırada → İşleniyor… → Eklendi ✓ / Hata ✗_. Üstte genel ilerleme
   (ör. "3/5 eklendi · 1 hata") ve ilerleme çubuğu görünür. Başarısız satırlar **"Tekrar dene"** ile
   kalır; işlem bitince özet bildirimi çıkar. **Eklenenleri temizle** ile biten satırları atabilirsin.

İşler **sıralı ve nazik** işlenir (tek tarayıcı, işler arası `BATCH_DELAY_SECONDS` beklemesi); siteye
paralel istek atılmaz. Durum her kayıt için `GET /api/log/{id}` ile tek tek yoklanır (geçmiş penceresi
dışında kalıp takılmasın diye); "İşleniyor" rozeti `GET /api/queue` meşgul bilgisiyle süslenir.

> **Bilinen sınır (idempotency):** "Başlat" isteği sunucuda tamamlanıp yanıtı ağda kaybolursa (ya da
> tam o anda sayfa yenilenirse) ilgili filmler listede yeniden `idle` görünür; tekrar "Başlat"
> denirse aynı film ikinci kez kuyruğa girebilir. Bu, tekil `POST /api/log` ile aynı davranıştır;
> Letterboxd aynı film + aynı tarihte **yeni kayıt açmaz, mevcudu günceller**, dolayısıyla pratikte
> mükerrer günlük oluşmaz. Emin olmak için "Son eklenenler" şeridini kontrol et.

## Test

```bash
.venv/bin/pytest
```

Testler gerçek TMDB'ye istek atmaz (respx ile taklit edilir), geçici veritabanı ve geçici `auth/`
kullanır. Letterboxd testlerinde sahte istemci kullanılır; Playwright hiç başlatılmaz.

## API

| Metot | Yol | Açıklama |
|---|---|---|
| GET | `/` | Arayüz (`static/index.html`) |
| GET | `/api/search?q=` | TMDB arama (en az 2 karakter, popülerliğe göre, en fazla 20) |
| GET | `/api/movie/{tmdb_id}` | Film detayı (yönetmen dahil) |
| POST | `/api/log` | Kaydı oluşturur → 201 `pending`, işçi kuyruğuna ekler |
| POST | `/api/log/batch` | Toplu ekleme: `{entries:[…]}` (1–50) → 201 `{count, entries}`, hepsi `pending` |
| GET | `/api/log/{id}` | Tek kayıt (`pending` / `done` / `failed` + `error`) |
| POST | `/api/log/{id}/retry` | Tekrar dene → 202; eklenmiş kayıt 409; yoksa 404 |
| GET | `/api/queue` | Kuyruk özeti: `{pending, working, done, failed, total}` |
| GET | `/api/history?limit=20` | Son kayıtlar (1–100) |
| GET | `/api/export.csv?status=` | Letterboxd içe aktarma CSV'si (bekleyen + başarısız) |
| GET | `/api/status?live=` | TMDB + Letterboxd oturum durumu, bekleyen/başarısız sayıları |

### `POST /api/log/batch` sözleşmesi

- Gövde: `{"entries": [ {tmdb_id, title, year, watched_date, rating, liked, rewatch, review}, … ]}`.
  Her öğe tekil `/api/log` ile **aynı** doğrulamadan geçer (puan 0.5 katı 0.5–5, tarih gelecekte olamaz…).
- Liste **1–50** öğe olmalı; boş ya da fazlaysa `422`. Ekleme **atomiktir**: bir öğe bile geçersizse
  hiçbiri yazılmaz. Başarıda tüm kayıtlar tek transaction'da `pending` yazılır, **eklenme (id artan)
  sırasında** kuyruğa alınır ve işçi tam o sırayla tek tek işler.
- Yanıt: `{"count": N, "entries": [Entry, …]}` (her Entry `pending`; id'ler artan). İlerleme için
  istemci her id'yi `/api/log/{id}` ile ya da `/api/queue` özetiyle yoklar.
- **Nazik + sıralı:** aynı anda tek tarayıcı işi; işler arasında `BATCH_DELAY_SECONDS` (varsayılan 3 →
  ~3–4 sn, jitter'lı) bekleme. Siteye yük bindiren paralel istek **yok**.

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
| "Oturum süresi doldu, python scripts/login.py çalıştır." | Oturum dosyası yok/süresi geçmiş ya da Letterboxd girişsiz gösterdi. Sunucuyu durdur, `login.py` çalıştır, sonra kaydı "Tekrar dene". |
| "Letterboxd oturumu kapalı. Brave penceresinde giriş yap …" | CDP modu: Brave'deki Letterboxd oturumu kapalı. CDP penceresinde giriş yap (Brave kapalıysa `scripts/start_browser.py`), sonra kaydı "Tekrar dene". `login.py` bu modda işe yaramaz (ayrı Chromium profili kullanır). |
| Durum rozetinde "CDP modu: oturum Brave'de tutulur …" | Bilgi amaçlı: CDP modunda oturum dosyası doğruluk kaynağı değildir; giriş her kayıtta film sayfasında doğrulanır. Canlı kontrol: `GET /api/status?live=1`. |
| "Tarayıcı profili kullanımda; sunucuyu durdurup tekrar dene." | `auth/chromium-profile/` başka süreçte açık (sunucu, `login.py` veya `inspect_form.py`). Diğerini kapat. Çökme sonrası kalırsa `auth/chromium-profile/Singleton*` dosyalarını sil. |
| "Cloudflare doğrulaması engelledi; HEADLESS=false ile dene." | `.env` → `HEADLESS=false`; gerekirse `login.py` ile doğrulamayı görünür tarayıcıda geç. |
| "Film Letterboxd'da bulunamadı…" | TMDB id Letterboxd'da yok. Kayıttaki "Letterboxd'da aç" bağlantısıyla elle ekle veya CSV ile içe aktar. |
| "Letterboxd sayfası beklenen sürede yanıt vermedi (adım: …)" | Seçici tutmamış olabilir: `auth/last-error.png`'ye bak, `inspect_form.py --headed` çalıştır. |
| "Görünen tarih etiketi … uyuşmuyor" / "Puan ayarlanamadı" | Form beklenen gibi dolmadı; kayıt yapılmadı. `inspect_form.py` ile incele, `app/selectors.py`'yi güncelle. |
| "Chromium kurulu değil" | `.venv/bin/playwright install chromium` |
| "Sunucu kapanırken işlem yarım kaldı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene." | Sunucu bir kayıt işlenirken durdu (veya açılışta yarım kalmış `pending` kayıt bulundu). Kayıt Letterboxd'a yazılmış OLABİLİR; otomatik yeniden denenmez. Önce Letterboxd günlüğüne bak: kayıt varsa "Tekrar dene"ye BASMA (mükerrer kayıt olur); yoksa "Tekrar dene". |
| "Sunucu kapandığı için Letterboxd'a gönderilmedi. Tekrar dene ile gönderebilirsin." | Sunucu durdurulduğunda kayıt kuyrukta bekliyordu; tarayıcıya hiç ulaşmadı. "Tekrar dene" güvenlidir (mükerrer kayıt riski yok). |
| "Kayıt gönderildi ama sonuç doğrulanamadı. Letterboxd günlüğünü kontrol et; kayıt yoksa Tekrar dene." | Save'e basıldı ama ne Letterboxd yanıtı ne başarı mesajı zamanında görüldü. Kayıt eklenmiş olabilir; günlüğü kontrol et, kayıt varsa "Tekrar dene"ye BASMA (mükerrer kayıt), yoksa "Tekrar dene". |
| İstek `403` "yalnızca yerel erişime açıktır" | Uygulamaya 127.0.0.1 / localhost dışından erişiliyor; tasarım gereği engellenir. |
| İstek `403` "Başka bir siteden gelen istek reddedildi." | POST başka bir kaynaktan (Origin) geldi. Arayüzü `http://127.0.0.1:8000` ya da `http://localhost:8000` adresinden kullan. |

## Güvenlik notları

- Sunucu **sadece `127.0.0.1`** adresini dinler; `0.0.0.0` kullanılmaz, uygulama internete açılmaz.
- TMDB anahtarı yalnızca backend'de kalır; tarayıcı `/api/search` üzerinden backend'e sorar,
  anahtar tarayıcıya hiç gönderilmez, loglanmaz ve hata mesajlarına konmaz.
- `.env`, `auth/` ve `*.db` dosyaları `.gitignore` içindedir; git'e girmez.
- Uygulama Letterboxd şifreni hiçbir zaman istemez veya saklamaz; giriş görünür tarayıcıda elle yapılır.
- İstemci adresi loopback (127.0.0.1 / ::1) değilse veya `Host` başlığı yerel değilse her istek 403 döner
  (yanlışlıkla 0.0.0.0'a bağlansa ve DNS rebinding denense bile).
- Durum değiştiren istekler (POST) başka bir siteden geliyorsa (`Origin` yerel değil ya da
  `Sec-Fetch-Site: cross-site`) 403 döner: tarayıcında açık başka bir sayfa, uygulamaya gizlice
  kayıt ekletemez veya "Tekrar dene" tetikleyemez (CSRF).
- Oturum dosyaları (`auth/storage_state.json`, `auth/session_meta.json`) `0600` izinle yazılır;
  çerez değerleri hiçbir loga, hata mesajına veya API yanıtına girmez. `session_meta.json` yalnızca çerez adlarını tutar.
  `storage_state.json` yalnızca letterboxd.com çerezlerini/kökenlerini içerir (CDP modunda Brave profilindeki
  diğer sitelerin çerezleri diske yazılmaz). Windows'ta `0600` izni uygulanmaz (NTFS POSIX izin bitlerini
  desteklemez); dosyalar bulundukları klasörün erişim haklarını devralır — projeyi paylaşılan bir klasöre koyma.
- `auth/` klasörü (profil, ekran görüntüleri, modal HTML'i) kişisel veri içerir; paylaşma.
- Otomasyon yalnızca kendi hesabında, tek tek ve insan hızına yakın çalışır (döngü/toplu istek yok).
