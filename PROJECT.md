# Letterboxd Hızlı Günlük (Quick Journal) — Proje Tanımı

## 1. Amaç

Letterboxd'un günlüğe (diary/journal) film ekleme akışı yavaş: arama tam isim ister, sonuçlarda poster yok. Bu proje, **yalnızca benim bilgisayarımda (localhost) çalışan** küçük bir web uygulamasıdır:

1. Film adını yazarım → yazarken posterli sonuçlar gelir.
2. Bir filme tıklarım → izleme tarihi, puan, beğeni, yeniden izleme ve isteğe bağlı kısa yorum girdiğim küçük bir pencere açılır.
3. "Ekle"ye basarım → film **otomatik olarak kendi Letterboxd hesabımın günlüğüne** eklenir.

Tek kullanıcılıdır (ben). İnternete açılmayacak, kimseyle paylaşılmayacak.

## 2. Kapsam Dışı (YAPILMAYACAKLAR)

- Çok kullanıcı desteği, kullanıcı kayıt sistemi
- Uygulamayı internete yayınlama / deploy
- Letterboxd'dan toplu veri kazıma (scraping) — sadece benim kendi günlük kayıtlarımı ekleme işlemi yapılacak
- Letterboxd resmi API'si (kişisel projelere verilmiyor, kullanılmayacak)

## 3. Teknoloji Yığını

| Katman | Seçim | Not |
|---|---|---|
| Frontend | Saf HTML + CSS + vanilla JS | Build aracı yok, tek sayfa |
| Backend | Python 3.11+, FastAPI, Uvicorn | Frontend'i de statik olarak sunar |
| Film verisi | TMDB API v3 | Arama + poster + yıl + yönetmen |
| Letterboxd'a ekleme | Playwright (Chromium) | Kendi oturumumla tarayıcı otomasyonu |
| Yerel kayıt | SQLite | Eklenen filmlerin geçmişi ve kuyruk |
| Ayarlar | `.env` dosyası (`python-dotenv`) | API anahtarı burada |

## 4. Klasör Yapısı

```
letterboxd-quick-journal/
├── PROJECT.md
├── README.md              # Kurulum ve çalıştırma adımları
├── .env.example           # TMDB_API_KEY=... , LETTERBOXD_USERNAME=...
├── .gitignore             # .env, auth/, *.db, __pycache__ mutlaka içinde
├── requirements.txt
├── app/
│   ├── main.py            # FastAPI uygulaması, route'lar
│   ├── tmdb.py            # TMDB istemcisi
│   ├── letterboxd.py      # Playwright otomasyonu
│   ├── selectors.py       # Letterboxd CSS seçicileri (TEK yerde)
│   ├── db.py              # SQLite işlemleri
│   └── models.py          # Pydantic modelleri
├── auth/                  # Playwright oturum dosyası (storage_state.json) — git'e GİRMEZ
├── static/
│   ├── index.html
│   ├── style.css
│   └── app.js
└── scripts/
    └── login.py           # İlk kurulumda bir kez çalıştırılan giriş scripti
```

## 5. Özellikler ve Gereksinimler

### 5.1 Arama (Faz 1)
- Üstte büyük bir arama kutusu; sayfa açılınca otomatik odaklanır.
- Yazarken 300 ms debounce ile arama yapılır, en az 2 karakter.
- Türkçe ve orijinal adla arama çalışmalı (TMDB `language=tr-TR` + sonuçta orijinal ad da gösterilsin).
- Sonuçlar poster ızgarası şeklinde: poster, ad, yıl. Posteri olmayanlar gri bir yer tutucuyla gösterilir (gizlenmez).
- Sonuçlar popülerliğe göre sıralanır.
- Klavye desteği: ok tuşlarıyla gezinme, Enter ile seçme, Esc ile kapatma.
- **TMDB anahtarı tarayıcıya asla gönderilmez.** Frontend `/api/search?q=...` çağırır, backend TMDB'ye istek atar (proxy).

### 5.2 Kayıt Penceresi (Faz 1)
Filme tıklayınca modal açılır:
- Büyük poster, ad, yıl, yönetmen
- İzleme tarihi (varsayılan: bugün)
- Puan: 0.5–5 arası yarım yıldızlar (boş bırakılabilir)
- Beğendim (kalp) aç/kapa
- Yeniden izleme (rewatch) kutucuğu
- Yorum metin alanı (isteğe bağlı)
- "Günlüğe Ekle" butonu
- Ayrıca küçük bir "Letterboxd'da aç" bağlantısı: `https://letterboxd.com/tmdb/{tmdb_id}/`

### 5.3 Letterboxd'a Otomatik Ekleme (Faz 2)
- **Giriş:** `scripts/login.py` görünür (headed) bir tarayıcı açar, kullanıcı Letterboxd'a **kendisi elle** giriş yapar, ardından oturum `auth/storage_state.json` olarak kaydedilir.
  - Agent şifre istemez, şifre saklamaz, şifre yazmaz. Kod içinde şifre alanı olmayacak.
- **Ekleme akışı:** Backend `/api/log` isteği alınca:
  1. Kaydı SQLite'a `pending` durumunda yazar.
  2. Playwright ile kayıtlı oturumu yükler, `https://letterboxd.com/tmdb/{tmdb_id}/` adresine gider (Letterboxd doğru film sayfasına yönlendirir).
  3. Log/Review formunu açar; tarih, puan, beğeni, rewatch ve yorumu doldurur, kaydeder.
  4. Başarıyı doğrular (ör. günlük sayfasında kaydın görünmesi veya onay öğesi).
  5. SQLite'taki kaydı `done` ya da `failed` (hata mesajıyla) olarak günceller.
- **Seçiciler:** Letterboxd sayfasının yapısı tahmin edilmeyecek. Agent gerçek sayfayı inceleyip seçicileri bulacak ve hepsini `selectors.py` içinde toplayacak. Böylece site değişince tek dosya güncellenir.
- Varsayılan olarak headless çalışır; `.env` içinde `HEADLESS=false` ile görünür modda hata ayıklanabilir.
- İşlemler sırayla yapılır (aynı anda tek tarayıcı işlemi). İki ekleme arasına makul bir bekleme konur; siteye yük bindirilmez.
- Oturum düşmüşse açık bir hata döner: "Oturum süresi doldu, `python scripts/login.py` çalıştır."
- Frontend ekleme sırasında yükleniyor durumu, sonunda başarı/hata bildirimi gösterir.

### 5.4 Yedek Yöntem: CSV Dışa Aktarma (Faz 3)
Otomasyon bozulursa diye:
- Başarısız veya bekleyen kayıtlar Letterboxd'un içe aktarma formatında CSV olarak indirilebilir (`/api/export.csv`).
- Sütunlar Letterboxd'un resmi içe aktarma sayfasına göre belirlenecek (ör. `tmdbID, Title, Year, WatchedDate, Rating, Rewatch, Review`). Agent formatı https://letterboxd.com/about/importing-data/ adresinden doğrulamalı.

### 5.5 Geçmiş (Faz 3)
- Sayfanın altında "Son eklenenler" şeridi: son 20 kayıt, küçük poster + tarih + durum ikonu.
- `failed` kayıtlar için "Tekrar dene" butonu.

## 6. Backend API

| Metot | Yol | Açıklama |
|---|---|---|
| GET | `/` | `static/index.html` |
| GET | `/api/search?q=` | TMDB arama sonuçları (id, title, original_title, year, poster_url, popularity) |
| GET | `/api/movie/{tmdb_id}` | Detay (yönetmen dahil) |
| POST | `/api/log` | Gövde: `{tmdb_id, title, year, watched_date, rating, liked, rewatch, review}` → kayıt id + durum |
| GET | `/api/log/{id}` | Tek kaydın durumu |
| POST | `/api/log/{id}/retry` | Başarısız kaydı tekrar dene |
| GET | `/api/history` | Son kayıtlar |
| GET | `/api/export.csv` | Bekleyen/başarısız kayıtlar CSV |
| GET | `/api/status` | TMDB anahtarı ve Letterboxd oturumu geçerli mi |

## 7. Veritabanı (SQLite)

Tablo `entries`:
`id, tmdb_id, title, year, poster_path, watched_date, rating (REAL, null olabilir), liked (BOOL), rewatch (BOOL), review (TEXT), status ('pending'|'done'|'failed'), error (TEXT), created_at, updated_at`

## 8. Güvenlik ve Gizlilik

- Sunucu sadece `127.0.0.1` adresini dinler, `0.0.0.0` kullanılmaz.
- `.env`, `auth/`, `*.db` dosyaları `.gitignore` içinde olur.
- Şifreler hiçbir yerde saklanmaz veya loglanmaz. Oturum dosyası da loglara yazılmaz.
- TMDB anahtarı sadece backend'de kalır.

## 9. Geliştirme Fazları

Agent fazları **sırayla** tamamlamalı. Her fazın sonunda durmalı, neyin çalıştığını özetlemeli ve bir sonraki faza geçmeden onayımı almalı.

**Faz 1 — Arama arayüzü**
- [ ] Proje iskeleti, `requirements.txt`, `.env.example`, `README.md`
- [ ] TMDB proxy endpoint'leri
- [ ] Posterli arama ızgarası, klavye desteği
- [ ] Kayıt modalı (henüz Letterboxd'a göndermiyor, sadece SQLite'a yazıyor)
- **Kabul:** `uvicorn` ile açıp "esaretin" yazınca The Shawshank Redemption posterli görünür; modaldan kayıt SQLite'a düşer.

**Faz 2 — Letterboxd otomasyonu**
- [ ] `scripts/login.py` ile elle giriş + oturum kaydı
- [ ] `letterboxd.py` ekleme fonksiyonu, `selectors.py`
- [ ] `/api/log` uçtan uca bağlantısı, durum bildirimleri
- **Kabul:** Bir film tarih + puanla eklendiğinde Letterboxd günlüğümde doğru tarih ve puanla görünür. Önce görünür modda (`HEADLESS=false`) test edilir.

**Faz 3 — Yedek ve geçmiş**
- [ ] CSV dışa aktarma
- [ ] Son eklenenler şeridi, tekrar dene butonu
- [ ] `/api/status` ve arayüzde durum göstergesi

**Faz 4 (isteğe bağlı) — Cilalama**
- Karanlık tema (Letterboxd renklerine yakın), mobil uyum, aynı filmin aynı tarihte iki kez eklenmesine karşı uyarı.

## 10. Agent İçin Çalışma Kuralları

- Letterboxd'un sayfa yapısını varsayma; incele, sonra yaz.
- Gerçek Letterboxd hesabıma ilk test eklemesini yapmadan önce bana sor. Testler için sonradan silebileceğim tek bir film kullan.
- Letterboxd'a çok sayıda otomatik istek atan döngüler yazma.
- Herhangi bir kayıt veya şifre bilgisini koda gömme.
- Her fazın sonunda `README.md`'yi güncelle (kurulum, çalıştırma, sık hatalar).
- Kod yorumları ve arayüz metinleri Türkçe olabilir; değişken ve fonksiyon adları İngilizce.

## 11. Bilinen Riskler

- **Site değişikliği:** Letterboxd arayüzü değişirse otomasyon bozulur → çözüm `selectors.py` güncellemesi, o arada CSV yedeği.
- **Kullanım şartları:** Tarayıcı otomasyonu gri bir alanda kalıyor. Sadece kendi hesabımda, düşük hacimde ve insan hızına yakın kullanılacak.
- **Oturum süresi:** Oturum zamanla düşebilir → `login.py` tekrar çalıştırılır.
- **Eşleşme:** TMDB id'si Letterboxd'da bulunmazsa (çok nadir) hata verilir ve "Letterboxd'da aç" bağlantısı önerilir.
