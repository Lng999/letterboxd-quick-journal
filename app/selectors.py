"""Letterboxd sayfa yapısı — TÜM seçiciler, URL kalıpları ve JS ifadeleri TEK yerde.

Site değişirse yalnızca bu dosya güncellenir.

Kaynak: araştırma bulguları (2026-10-08, gerçek sayfa incelemesi). Her sabitin yanında etiket var:
  [doğrulandı] → gerçek sayfada / HTML'de görüldü.
  [varsayım]   → JS paketinden veya genel kütüphane davranışından çıkarıldı; giriş yapılmış
                 oturumla `python scripts/inspect_form.py --tmdb 278` çalıştırılıp DOĞRULANMALI
                 (ilk canlı yazmadan önce zorunlu adım).
TAHMİN EKLENMEZ: bulgularda olmayan bir şey gerekiyorsa açık TODO olarak işaretlenir.
"""

from __future__ import annotations

import re

# ---------------------------------------------------------------------------
# URL'ler
# ---------------------------------------------------------------------------

BASE_URL = "https://letterboxd.com"
# Ana sayfa: canlı oturum kontrolü için tek sayfa açılır. [doğrulandı]
HOME_URL = "https://letterboxd.com/"
# Giriş sayfası (kullanıcı ELLE giriş yapar; giriş formuna hiç dokunulmaz). [doğrulandı]
SIGN_IN_URL = "https://letterboxd.com/sign-in/"
# TMDB id → 302 → /film/{slug}/ yönlendirmesi. [doğrulandı]
TMDB_URL = "https://letterboxd.com/tmdb/{tmdb_id}/"
# Yönlendirme sonrası son adres bu kalıba uymalı; grup 1 = film slug'ı. [doğrulandı]
FILM_URL_RE = re.compile(r"^https://letterboxd\.com/film/([^/]+)/$")
# Geçersiz TMDB id'de adres /tmdb/ olarak kalır. [doğrulandı]
TMDB_PATH_FRAGMENT = "/tmdb/"

# ---------------------------------------------------------------------------
# Cloudflare
# ---------------------------------------------------------------------------

# Engel sayfasının başlığı "Just a moment..." (403). [doğrulandı — headless /settings/ ve diary'de görüldü]
CLOUDFLARE_TITLE_SUBSTR = "Just a moment"
# Challenge öğeleri. [varsayım — Cloudflare'in yaygın işaretleri; bulgularda DOM incelenmedi]
CLOUDFLARE_SELECTOR = "#challenge-running, #challenge-form, [id^='cf-chl'], [class*='cf-chl']"
# Challenge kendiliğinden geçebilir; en fazla bu kadar saniye yerel olarak beklenir (yeni istek atılmaz).
CLOUDFLARE_GRACE_SECONDS = 10

# ---------------------------------------------------------------------------
# Film sayfası
# ---------------------------------------------------------------------------

# Geçersiz id sayfası: <h1 class="title">Film not found</h1>. [doğrulandı]
FILM_NOT_FOUND_H1 = "h1.title"
FILM_NOT_FOUND_TEXT = "Film not found"
# <body class="film backdropped" data-tmdb-id="278">. [doğrulandı]
BODY_TMDB_ID_ATTR = "data-tmdb-id"
# <meta name="production:identifier" content='{"lid":"2aHi","uid":"film:51778",...}'>. [doğrulandı]
PRODUCTION_IDENTIFIER_META = 'meta[name="production:identifier"]'

# ---------------------------------------------------------------------------
# Oturum (giriş durumu)
# ---------------------------------------------------------------------------

# window.person = {username, loggedIn, role}. Girişsizken {username:"", loggedIn:false} [doğrulandı];
# girişliyken loggedIn:true + username dolu [varsayım].
JS_PERSON = (
    "() => (window.person ? {loggedIn: window.person.loggedIn === true, "
    "username: window.person.username || null} : null)"
)
# Kenar çubuğu (/csi/film/{slug}/sidebar-user-actions/ ile SONRADAN yüklenir). [doğrulandı]
USERPANEL = "#userpanel"
# Girişsiz kenar çubuğundaki "Sign in to log, rate or review" öğesi. [doğrulandı]
USERPANEL_SIGNIN = "#userpanel li.panel-signin"
# Kenar çubuğu yüklenmesi için en fazla bekleme (ms).
USERPANEL_TIMEOUT_MS = 15_000

# Oturum çerezleri: storage_state.json içindeki letterboxd.com çerezleri.
# TODO(bulunamadı): ASIL oturum çerezinin ADI araştırmada bulunamadı. login.py çerez ADLARINI
#   (değersiz) auth/session_meta.json'a yazar; ad öğrenilince buraya eklenir ve kontrol kesinleşir.
#   Boşken check_session_file ok=True döner ama detail'de "çerez adı doğrulanmadı" uyarısı verir.
SESSION_COOKIE_NAMES: tuple[str, ...] = ()
# Oturum çerezi OLMADIĞI bilinenler (ad boşken sezgisel kontrolde dışarıda bırakılır).
#   com.xk72.webparts.csrf, cf_clearance [doğrulandı]; __cf_bm, _cfuvid ve analitik önekleri [varsayım].
NON_SESSION_COOKIE_NAMES: frozenset[str] = frozenset(
    {"com.xk72.webparts.csrf", "cf_clearance", "__cf_bm", "_cfuvid"}
)
NON_SESSION_COOKIE_PREFIXES: tuple[str, ...] = ("_ga", "_gid", "_gat", "_fbp", "__gads", "__gpi", "__qca")
COOKIE_DOMAIN_SUFFIX = "letterboxd.com"

# ---------------------------------------------------------------------------
# Log düğmesi ve günlük modalı
# ---------------------------------------------------------------------------

# Girişli kenar çubuğundaki "Review or log…" / "Log again…" düğmesi:
#   type=button data-bs-toggle="modal" data-bs-target="#diary-entry-form-modal". [varsayım — JS paketinden]
LOG_TRIGGER = '#userpanel [data-bs-toggle="modal"][data-bs-target="#diary-entry-form-modal"]'

# Gizli modal her sayfada gömülü. [doğrulandı]
MODAL = "#diary-entry-form-modal"
# Bootstrap 5 açık modala .show sınıfı ekler. [varsayım — data-bs-* kullanımından çıkarım]
MODAL_SHOWN = "#diary-entry-form-modal.show"
# Form id'si UUID'li (form#diary-entry-form-<UUID>) → sınıfla seç. [doğrulandı]
FORM = "#diary-entry-form-modal form.js-diary-entry-form"
# Formun "compose" adımı (başta hidden). [doğrulandı]
COMPOSE_STEP = '#diary-entry-form-modal [data-js-wizard-step="compose"]'
# Formun hangi filme ait olduğu (değer "film:51778" biçiminde uid). [doğrulandı]
VIEWINGABLE_UID = "#frm-viewingable-uid"

# "Add to your diary?" kutusu, name=specifiedDate. [doğrulandı]
SPECIFY_DATE = "#frm-specify-date"
# Gizli tarih alanı, name=viewingDateStr, "YYYY-MM-DD". [doğrulandı]
DATE_HIDDEN = "#frm-viewing-date-string"
# Görünen tarih etiketi, ör. "8 Oct 2026". [doğrulandı]
DATE_LABEL = "#diary-entry-form-modal .js-specify-date-cta .label"
# Etiketin "Today"/"Yesterday" gösterip göstermediği bilinmiyor; ikisi de kabul edilir. [varsayım]
DATE_LABEL_RELATIVE = {"today": 0, "yesterday": 1}

# Datepicker (Kelvin Luck jQuery "datePicker"). Letterboxd datepicker'ı varsayılan seçimi UTC "bugün"e
# göre yapar; yerel saat UTC'den ileriyse (ör. Istanbul +03) gece yarısından sonra bir gün geride
# açılabilir. Bu yüzden gizli alana yazmak yerine takvimden hedef günü TIKLARIZ: etiket + gizli alan +
# widget birlikte güncellenir ve doğrulama tutarlı geçer. [doğrulandı — canlı modal]
DATEPICKER_TRIGGER = '#diary-entry-form-modal [data-js-trigger="datepicker"]'
DATEPICKER_VISIBLE = ".datepicker:visible"
DATEPICKER_MONTH = ".datepicker:visible .datepickerMonth span"
DATEPICKER_PREV = ".datepicker:visible .datepickerGoPrev a"
DATEPICKER_NEXT = ".datepicker:visible .datepickerGoNext a"
# Başlıktaki ay adları ("October, 2026"). [doğrulandı]
DATEPICKER_MONTH_NAMES = (
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
)
DATEPICKER_MAX_NAV = 120  # hedef ay/yıla gidene kadar en fazla ileri/geri tıklama (±10 yıl); ulaşılamazsa yedek

# Rewatch kutusu (tarih değişince JS kendisi değiştirebilir → tarihten SONRA ayarla). [doğrulandı]
REWATCH = "#frm-rewatch"
# Yorum alanı. [doğrulandı]
REVIEW = "#frm-review"
# Spoiler kutusu. [doğrulandı]
SPOILERS = "#frm-spoilers"
# Beğeni kutusu ve etiketi. [doğrulandı]
LIKE = '#diary-entry-form-modal input.like-checkbox[name="liked"]'
LIKE_LABEL = "#diary-entry-form-modal label.option-label.-like"

# Puan: #frm-rating range 0..10 step 1 (arka alan); kayıt JS'i rateit('value')/2 okur. [doğrulandı]
RATING_BACKING = "#frm-rating"
RATEIT = "#diary-entry-form-modal .js-rateit"
# Bir yarım yıldızın genişliği (data-rateit-starwidth=13). [doğrulandı]
RATEIT_STAR_WIDTH = 13
# jquery.rateit standart iç öğeleri. [varsayım — kütüphanenin standart işaretlemesi]
RATEIT_RANGE = "#diary-entry-form-modal .js-rateit .rateit-range"
RATEIT_RESET = "#diary-entry-form-modal .js-rateit .rateit-reset"

# Gizlilik seçimi — DOKUNULMAZ (hesap varsayılanı kalır). [doğrulandı]
PRIVACY = "#frm-privacy-policy"

# Save düğmesi (form DIŞINDA, footer'da; yükleme bitene kadar disabled). [doğrulandı]
SAVE_BUTTON = '#diary-entry-form-modal .js-modal-footer button[type="submit"][data-js-trigger="submit"]'
SAVE_BUTTON_ENABLED = SAVE_BUTTON + ":not([disabled])"

# Gerçek kayıt isteği: JSON POST {baseUri}/production-log-entries
#   (varsayılan baseUri https://api.letterboxd.com/api/v0). Yol [doğrulandı — JS paketi], host [varsayım].
SAVE_RESPONSE_SUBSTR = "/production-log-entries"
# Başarı mesajı: "‘{Ad}’ was <a href="/{username}/diary/">added to your films</a>." [varsayım — JS paketinden;
#   ekranda nerede/ne kadar göründüğü doğrulanmadı]
SUCCESS_TEXT = "added to your films"

# ---------------------------------------------------------------------------
# JS ifadeleri (page.evaluate)
# ---------------------------------------------------------------------------

# Gizli alana değer yaz + input/change olayları. Arg: [selector, value]
JS_SET_VALUE_WITH_EVENTS = """([sel, value]) => {
  const el = document.querySelector(sel);
  if (!el) return false;
  el.value = value;
  el.dispatchEvent(new Event('input', {bubbles: true}));
  el.dispatchEvent(new Event('change', {bubbles: true}));
  return true;
}"""

# Açık datepicker'da hedef günü (ay içindeki, devre dışı olmayan hücre) tıkla. Arg: day (int)
# Dönüş: true → tıklandı. Ay dışı (datepickerNotInMonth) ve devre dışı hücreler atlanır; böylece
# "8" günü komşu aydan gelen "8" ile karışmaz.
JS_PICK_DAY = """(day) => {
  const dp = Array.from(document.querySelectorAll('.datepicker')).find(e => e.offsetParent !== null);
  if (!dp) return false;
  const cells = Array.from(dp.querySelectorAll('tbody.datepickerDays td'));
  for (const td of cells) {
    const cls = td.className || '';
    if (cls.indexOf('NotInMonth') !== -1 || cls.indexOf('Disabled') !== -1) continue;
    const span = td.querySelector('a span');
    if (span && span.textContent.trim() === String(day)) {
      const a = td.querySelector('a');
      if (a) { a.click(); return true; }
    }
  }
  return false;
}"""

# Checkbox'ı JS ile ayarla (Playwright tıklaması başarısızsa yedek). Arg: [selector, checked]
JS_SET_CHECKED = """([sel, checked]) => {
  const el = document.querySelector(sel);
  if (!el) return false;
  if (el.checked !== checked) {
    el.checked = checked;
    el.dispatchEvent(new Event('input', {bubbles: true}));
    el.dispatchEvent(new Event('change', {bubbles: true}));
  }
  return true;
}"""

# rateit eklentisiyle puan ayarla (n10 = 0..10; 0 → reset). Arg: [rateitSelector, n10]
# [varsayım] jQuery ve rateit eklentisi window üzerinde erişilebilir.
JS_RATEIT_SET = """([sel, n10]) => {
  const el = document.querySelector(sel);
  if (!el || !window.jQuery || !window.jQuery.fn || !window.jQuery.fn.rateit) return false;
  const $el = window.jQuery(el);
  if (n10 === 0) { $el.rateit('reset'); } else { $el.rateit('value', n10); }
  return true;
}"""

# Puanı oku: arka alan (#frm-rating) + widget değeri. Arg: [rateitSelector, backingSelector]
JS_RATING_READ = """([sel, backing]) => {
  const el = document.querySelector(sel);
  const b = document.querySelector(backing);
  let widget = null;
  try {
    if (el && window.jQuery && window.jQuery.fn && window.jQuery.fn.rateit) {
      const v = window.jQuery(el).rateit('value');
      widget = (v === undefined || v === null || v === '') ? null : Number(v);
    }
  } catch (e) { widget = null; }
  return {backing: b ? Number(b.value || 0) : null, widget: widget};
}"""

# Modal içindeki tüm frm-* alanlarının durumu (CSRF gibi gizli belirteçler ALINMAZ). Arg: modalSelector
JS_FORM_STATE = """(modalSel) => {
  const m = document.querySelector(modalSel);
  if (!m) return null;
  const out = {};
  m.querySelectorAll('[id^="frm-"]').forEach((el) => {
    if (el.type === 'checkbox' || el.type === 'radio') { out[el.id] = el.checked; }
    else if ('value' in el) { out[el.id] = el.value; }
  });
  const like = m.querySelector('input.like-checkbox[name="liked"]');
  out['liked'] = like ? like.checked : null;
  const save = m.querySelector('.js-modal-footer button[type="submit"][data-js-trigger="submit"]');
  out['save_disabled'] = save ? save.disabled : null;
  out['modal_shown'] = m.classList.contains('show');
  return out;
}"""

# Bir öğenin (modal / #userpanel) dış HTML'i (inspect_form.py için). CSRF değeri maskelenir. Arg: selector
JS_MODAL_HTML = """(modalSel) => {
  const m = document.querySelector(modalSel);
  if (!m) return null;
  const clone = m.cloneNode(true);
  clone.querySelectorAll('input[name="__csrf"]').forEach((i) => i.setAttribute('value', '***'));
  return clone.outerHTML;
}"""

# ---------------------------------------------------------------------------
# Günlük sayfası (şimdilik kullanılmıyor; ileride kayıt doğrulaması için) [doğrulandı — görünür tarayıcı]
# ---------------------------------------------------------------------------

DIARY_URL = "https://letterboxd.com/{username}/diary/"
DIARY_DAY_URL = "https://letterboxd.com/{username}/diary/films/for/{yyyy}/{mm}/{dd}/"
DIARY_ROW = "table#diary-table tr.diary-entry-row"
# TODO(bulunamadı): satırlarda tmdb id yok; slug/uid ile eşleştirilmeli. hide-for-owner davranışı varsayım.
