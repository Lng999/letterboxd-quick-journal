/* Letterboxd Hızlı Günlük — arayüz (Faz 1–3, vanilla JS, build yok) */
'use strict';

(() => {
  // =========================================================
  // Sabitler
  // =========================================================

  const SEARCH_DEBOUNCE_MS = 300;
  const MIN_QUERY_LENGTH = 2;
  const TOAST_SUCCESS_MS = 4000;
  const TOAST_WARNING_MS = 8000;
  const TOAST_MAX_VISIBLE = 4;
  const TOAST_EXIT_MS = 220;
  const POLL_INTERVAL_MS = 1500;
  const POLL_TIMEOUT_MS = 120000;
  const REQUEST_TIMEOUT_MS = 10000; // tek yoklama / retry isteği için üst sınır
  const HISTORY_LIMIT = 20;
  const HISTORY_REFRESH_MS = 30000;
  const STATUS_REFRESH_MS = 60000;
  const RATING_STEP = 0.5;
  const RATING_MIN = 0.5;
  const RATING_MAX = 5;
  const STAR_COUNT = 5;
  const BATCH_STORAGE_KEY = 'lb-batch-v1';
  const BATCH_MAX_ITEMS = 50; // backend ile aynı üst sınır (BATCH_MAX_ENTRIES)
  const BATCH_POLL_INTERVAL_MS = 1500;
  const BATCH_POLL_TIMEOUT_MS = 30 * 60 * 1000; // uzun bir toplu işi için geniş üst sınır
  const NETWORK_ERROR_MESSAGE = 'Sunucuya ulaşılamadı';
  const REQUEST_TIMEOUT_MESSAGE = 'Sunucu zamanında yanıt vermedi';
  const STAR_PATH =
    'M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z';
  const SVG_NS = 'http://www.w3.org/2000/svg';

  // 422 hatalarında alan adlarını okunur hale getirmek için
  const FIELD_LABELS = {
    q: 'Arama',
    tmdb_id: 'Film',
    title: 'Ad',
    year: 'Yıl',
    poster_path: 'Poster',
    watched_date: 'İzleme tarihi',
    rating: 'Puan',
    liked: 'Beğendim',
    rewatch: 'Yeniden izleme',
    review: 'Yorum',
  };

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  // =========================================================
  // DOM
  // =========================================================

  const byId = (id) => document.getElementById(id);

  const els = {
    page: byId('page'),
    searchInput: byId('search-input'),
    searchStatus: byId('search-status'),
    results: byId('results'),
    modal: byId('modal'),
    dialog: byId('modal-dialog'),
    modalPoster: byId('modal-poster'),
    modalTitle: byId('modal-title'),
    modalYear: byId('modal-year'),
    modalOriginal: byId('modal-original'),
    modalDirector: byId('modal-director'),
    modalDetailError: byId('modal-detail-error'),
    modalLink: byId('modal-letterboxd'),
    form: byId('log-form'),
    dateInput: byId('watched-date'),
    rating: byId('rating'),
    ratingText: byId('rating-text'),
    ratingValue: byId('rating-value'),
    likeButton: byId('like-button'),
    rewatch: byId('rewatch'),
    review: byId('review'),
    formError: byId('form-error'),
    submitButton: byId('submit-button'),
    duplicateWarning: byId('duplicate-warning'),
    toasts: byId('toasts'),
    historyStatus: byId('history-status'),
    historyList: byId('history-list'),
    statusTmdb: byId('status-tmdb'),
    statusTmdbSr: byId('status-tmdb-sr'),
    statusLetterboxd: byId('status-letterboxd'),
    statusLetterboxdSr: byId('status-letterboxd-sr'),
    statusLetterboxdNote: byId('status-letterboxd-note'),
    statusCounts: byId('status-counts'),
    csvLink: byId('csv-link'),
    addToBatchButton: byId('add-to-batch-button'),
    batch: byId('batch'),
    batchCount: byId('batch-count'),
    batchProgress: byId('batch-progress'),
    batchProgressbar: byId('batch-progressbar'),
    batchProgressbarFill: byId('batch-progressbar-fill'),
    batchApplyDate: byId('batch-apply-date'),
    batchApplyDateBtn: byId('batch-apply-date-btn'),
    batchList: byId('batch-list'),
    batchClear: byId('batch-clear'),
    batchClearDone: byId('batch-clear-done'),
    batchStart: byId('batch-start'),
  };

  // =========================================================
  // Durum (state)
  // =========================================================

  const state = {
    results: [],
    activeIndex: -1,
    searchTimer: null,
    searchController: null,
    searchSeq: 0,
    rating: null,
    hoverRating: null,
    polls: new Map(), // entry id → yoklama
    entryToasts: new Map(), // entry id → o kayda ait görünür bildirim
    retrying: new Set(), // tekrar deneme isteği süren entry id'leri
    history: {
      entries: [],
      loaded: false,
      signature: '',
      inFlight: false,
      queued: false,
      lastFetch: 0,
      timer: null,
    },
    status: {
      inFlight: false,
      queued: false,
      lastFetch: 0,
      timer: null,
    },
    modal: {
      open: false,
      movie: null,
      detail: null,
      controller: null,
      returnFocus: null,
      submitting: false,
    },
    batch: {
      items: [], // toplu listedeki filmler
      running: false, // "Başlat" ile işlem sürüyor mu
      pollTimer: null,
      pollStartedAt: 0,
      pollGen: 0, // yoklama nesli: eski (uçuştaki) yanıtları yok saymak için
    },
  };

  // =========================================================
  // Yardımcılar
  // =========================================================

  const clamp = (value, min, max) => Math.min(max, Math.max(min, value));

  const pad2 = (n) => String(n).padStart(2, '0');

  /** Yerel saate göre bugünün tarihi (YYYY-MM-DD) — UTC kayması yok. */
  function todayLocalIso() {
    const d = new Date();
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  }

  function formatRating(value) {
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  /** 'YYYY-MM-DD' → 'gg.aa.yyyy' (saat dilimi dönüşümü yok). */
  function formatDateTr(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso || '');
    return match ? `${match[3]}.${match[2]}.${match[1]}` : iso || '—';
  }

  function entryTitle(entry) {
    return (entry && entry.title) || 'Adsız film';
  }

  function letterboxdFallbackUrl(tmdbId) {
    return `https://letterboxd.com/tmdb/${encodeURIComponent(tmdbId)}/`;
  }

  function isAbortError(err) {
    return Boolean(err) && err.name === 'AbortError';
  }

  function isTimeoutError(err) {
    return Boolean(err) && err.name === 'TimeoutError';
  }

  /** En fazla `ms` sonra kendiliğinden iptal olan sinyal (eski tarayıcıda zaman aşımı yok). */
  function timeoutSignal(ms) {
    if (typeof AbortSignal === 'undefined' || typeof AbortSignal.timeout !== 'function') return undefined;
    return AbortSignal.timeout(Math.max(1, Math.floor(ms)));
  }

  // =========================================================
  // API
  // =========================================================

  class ApiError extends Error {
    constructor(message, status, extra = {}) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.timeout = Boolean(extra.timeout);
    }
  }

  /** FastAPI `detail` alanını (metin veya 422 dizisi) okunur metne çevirir. */
  function formatDetail(detail) {
    if (detail == null) return '';
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) {
      const parts = detail.map((item) => {
        if (typeof item === 'string') return item;
        if (item && typeof item === 'object') {
          const loc = Array.isArray(item.loc)
            ? item.loc.filter((p) => !['body', 'query', 'path'].includes(p))
            : [];
          const field = loc.map((p) => FIELD_LABELS[p] || String(p)).join(' › ');
          const msg = item.msg ? String(item.msg).replace(/^Value error,\s*/i, '') : 'Geçersiz değer';
          return field ? `${field}: ${msg}` : msg;
        }
        return String(item);
      });
      return parts.filter(Boolean).join(' • ') || 'Geçersiz istek.';
    }
    if (typeof detail === 'object' && detail.msg) return String(detail.msg);
    return String(detail);
  }

  async function requestJson(url, options = {}) {
    const init = {
      ...options,
      headers: { Accept: 'application/json', ...(options.headers || {}) },
    };
    let response;
    let text;
    try {
      response = await fetch(url, init);
      text = await response.text();
    } catch (err) {
      if (isAbortError(err)) throw err;
      if (isTimeoutError(err)) throw new ApiError(REQUEST_TIMEOUT_MESSAGE, 0, { timeout: true });
      throw new ApiError(NETWORK_ERROR_MESSAGE, 0);
    }

    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (_err) {
        data = null;
      }
    }

    if (!response.ok) {
      const message =
        (data && formatDetail(data.detail)) || `Beklenmeyen sunucu hatası (HTTP ${response.status}).`;
      throw new ApiError(message, response.status);
    }
    return data;
  }

  const api = {
    search: (query, signal) => requestJson(`/api/search?q=${encodeURIComponent(query)}`, { signal }),
    movie: (tmdbId, signal) => requestJson(`/api/movie/${encodeURIComponent(tmdbId)}`, { signal }),
    createLog: (payload) =>
      requestJson('/api/log', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }),
    getLog: (id, signal) => requestJson(`/api/log/${encodeURIComponent(id)}`, { signal }),
    retryLog: (id, signal) =>
      requestJson(`/api/log/${encodeURIComponent(id)}/retry`, { method: 'POST', signal }),
    history: (limit) => requestJson(`/api/history?limit=${encodeURIComponent(limit)}`),
    status: () => requestJson('/api/status'),
    queue: (signal) => requestJson('/api/queue', { signal }),
    batchLog: (entries) =>
      requestJson('/api/log/batch', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ entries }),
      }),
  };

  // =========================================================
  // Arama
  // =========================================================

  function cancelSearch() {
    clearTimeout(state.searchTimer);
    state.searchTimer = null;
    if (state.searchController) state.searchController.abort();
    state.searchController = null;
    state.searchSeq += 1;
    els.results.removeAttribute('aria-busy');
  }

  function onSearchInput() {
    const query = els.searchInput.value.trim();
    cancelSearch();
    if (query.length < MIN_QUERY_LENGTH) {
      renderResults([]);
      setSearchStatus('');
      return;
    }
    state.searchTimer = setTimeout(() => runSearch(query), SEARCH_DEBOUNCE_MS);
  }

  async function runSearch(query) {
    cancelSearch();
    const seq = state.searchSeq;
    const controller = new AbortController();
    state.searchController = controller;

    setSearchStatus('Aranıyor…', 'loading');
    els.results.setAttribute('aria-busy', 'true');

    try {
      const data = await api.search(query, controller.signal);
      if (seq !== state.searchSeq) return; // eski yanıt — yok say
      const results = Array.isArray(data) ? data : [];
      renderResults(results);
      if (results.length) {
        setSearchStatus(`${results.length} sonuç`);
      } else {
        setSearchStatus(`“${query}” için sonuç bulunamadı.`, 'empty');
      }
    } catch (err) {
      if (isAbortError(err) || seq !== state.searchSeq) return;
      renderResults([]);
      setSearchStatus(err.message || NETWORK_ERROR_MESSAGE, 'error');
    } finally {
      if (seq === state.searchSeq) {
        state.searchController = null;
        els.results.removeAttribute('aria-busy');
      }
    }
  }

  // =========================================================
  // Render: arama sonuçları
  // =========================================================

  function setSearchStatus(message, variant = '') {
    els.searchStatus.textContent = message;
    if (variant) {
      els.searchStatus.dataset.state = variant;
    } else {
      delete els.searchStatus.dataset.state;
    }
  }

  function placeholderInitial(title) {
    const first = Array.from((title || '').trim())[0];
    return first && /[\p{L}\p{N}]/u.test(first) ? first.toLocaleUpperCase('tr-TR') : '🎬';
  }

  function createPlaceholder(title) {
    const box = document.createElement('div');
    box.className = 'poster-placeholder';
    box.setAttribute('role', 'img');
    box.setAttribute('aria-label', `${title || 'Film'} — poster yok`);
    const initial = document.createElement('span');
    initial.setAttribute('aria-hidden', 'true');
    initial.textContent = placeholderInitial(title);
    box.appendChild(initial);
    return box;
  }

  function createPoster(url, title, { lazy = true } = {}) {
    if (!url) return createPlaceholder(title);
    const img = document.createElement('img');
    img.alt = `${title || 'Film'} posteri`;
    img.decoding = 'async';
    if (lazy) img.loading = 'lazy';
    img.width = 342;
    img.height = 513;
    img.addEventListener('error', () => img.replaceWith(createPlaceholder(title)), { once: true });
    img.src = url;
    return img;
  }

  function createCard(movie, index) {
    const card = document.createElement('li');
    card.className = 'card';
    card.id = `result-${index}`;
    card.dataset.index = String(index);
    card.setAttribute('role', 'option');
    card.setAttribute('aria-selected', 'false');
    card.tabIndex = index === 0 ? 0 : -1;

    const poster = document.createElement('div');
    poster.className = 'card-poster';
    poster.appendChild(createPoster(movie.poster_url, movie.title));

    const body = document.createElement('div');
    body.className = 'card-body';

    const title = document.createElement('p');
    title.className = 'card-title';
    title.textContent = movie.title || movie.original_title || 'Adsız film';
    body.appendChild(title);

    const year = document.createElement('p');
    year.className = 'card-year';
    year.textContent = movie.year != null ? String(movie.year) : '—';
    body.appendChild(year);

    if (movie.original_title && movie.original_title !== movie.title) {
      const original = document.createElement('p');
      original.className = 'card-original';
      original.textContent = movie.original_title;
      original.title = movie.original_title;
      body.appendChild(original);
    }

    card.append(poster, body);
    return card;
  }

  function renderResults(results) {
    state.results = results;
    state.activeIndex = -1;
    const fragment = document.createDocumentFragment();
    results.forEach((movie, index) => fragment.appendChild(createCard(movie, index)));
    els.results.replaceChildren(fragment);
    els.results.hidden = results.length === 0;
  }

  // =========================================================
  // Klavye: ızgara gezinme
  // =========================================================

  function getCards() {
    return Array.from(els.results.children);
  }

  /** Gerçek layout'tan satırdaki sütun sayısı (ilk satırdaki kartlar aynı offsetTop'a sahip). */
  function getColumnCount() {
    const cards = getCards();
    if (!cards.length) return 1;
    const firstTop = cards[0].offsetTop;
    let columns = 0;
    for (const card of cards) {
      if (Math.abs(card.offsetTop - firstTop) > 1) break;
      columns += 1;
    }
    return Math.max(1, columns);
  }

  function setActiveCard(index) {
    const cards = getCards();
    cards.forEach((card, i) => {
      const active = i === index;
      card.tabIndex = active ? 0 : -1;
      card.setAttribute('aria-selected', String(active));
    });
    state.activeIndex = index;
  }

  function focusCard(index) {
    const cards = getCards();
    if (!cards.length) return;
    const target = clamp(index, 0, cards.length - 1);
    setActiveCard(target);
    cards[target].focus({ preventScroll: true });
    cards[target].scrollIntoView({
      block: 'nearest',
      behavior: reducedMotion.matches ? 'auto' : 'smooth',
    });
  }

  function focusSearch({ selectAll = true } = {}) {
    const input = els.searchInput;
    input.focus();
    if (selectAll) {
      input.select();
    } else {
      const end = input.value.length;
      input.setSelectionRange(end, end);
    }
  }

  function onSearchKeydown(event) {
    if (event.key === 'ArrowDown' && state.results.length) {
      event.preventDefault();
      // İlk satırda kalınmış bir konum varsa oraya dön, yoksa ilk karta in
      const columns = getColumnCount();
      const resume = state.activeIndex >= 0 && state.activeIndex < columns ? state.activeIndex : 0;
      focusCard(resume);
    }
  }

  function onResultsKeydown(event) {
    const card = event.target.closest('.card');
    if (!card) return;
    const index = Number(card.dataset.index);
    const count = state.results.length;
    const columns = getColumnCount();

    switch (event.key) {
      case 'ArrowRight':
        focusCard(Math.min(index + 1, count - 1));
        break;
      case 'ArrowLeft':
        focusCard(Math.max(index - 1, 0));
        break;
      case 'ArrowDown': {
        const lastRow = Math.floor((count - 1) / columns);
        if (index + columns < count) {
          focusCard(index + columns);
        } else if (Math.floor(index / columns) < lastRow) {
          focusCard(count - 1); // eksik son satır
        }
        break;
      }
      case 'ArrowUp':
        if (index - columns >= 0) {
          focusCard(index - columns);
        } else {
          focusSearch();
        }
        break;
      case 'Home':
        focusCard(0);
        break;
      case 'End':
        focusCard(count - 1);
        break;
      case 'Enter':
      case ' ':
        openModal(state.results[index], card);
        break;
      default:
        // Izgaradayken yazmaya başlanırsa aramaya dön; karakter kutuya düşer
        if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
          focusSearch({ selectAll: false });
        }
        return;
    }
    event.preventDefault();
  }

  function onResultsClick(event) {
    const card = event.target.closest('.card');
    if (!card) return;
    const index = Number(card.dataset.index);
    setActiveCard(index);
    openModal(state.results[index], card);
  }

  function onResultsFocusIn(event) {
    const card = event.target.closest('.card');
    if (card) setActiveCard(Number(card.dataset.index));
  }

  function onDocumentKeydown(event) {
    if (state.modal.open) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeModal();
      } else if (event.key === 'Tab') {
        trapFocus(event);
      }
      return;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      focusSearch();
    }
  }

  // =========================================================
  // Puan bileşeni (yarım yıldız)
  // =========================================================

  function buildStars() {
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < STAR_COUNT; i += 1) {
      const star = document.createElement('span');
      star.className = 'star';
      star.setAttribute('aria-hidden', 'true');
      const fill = document.createElement('span');
      fill.className = 'star-fill';
      fill.appendChild(createStarSvg());
      star.append(createStarSvg(), fill);
      fragment.appendChild(star);
    }
    els.rating.replaceChildren(fragment);
  }

  function createStarSvg() {
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', '0 0 24 24');
    svg.setAttribute('focusable', 'false');
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', STAR_PATH);
    svg.appendChild(path);
    return svg;
  }

  function setRating(value) {
    state.rating = value == null ? null : clamp(Math.round(value * 2) / 2, RATING_MIN, RATING_MAX);
    renderRating();
  }

  function renderRating() {
    const preview = state.hoverRating;
    const shown = preview != null ? preview : state.rating || 0;
    const fills = els.rating.querySelectorAll('.star-fill');
    fills.forEach((fill, i) => {
      fill.style.width = `${clamp(shown - i, 0, 1) * 100}%`;
    });
    els.rating.classList.toggle('is-preview', preview != null);

    const hasRating = state.rating != null;
    els.ratingValue.value = hasRating ? String(state.rating) : '';
    els.rating.setAttribute('aria-valuenow', hasRating ? String(state.rating) : '0');
    els.rating.setAttribute(
      'aria-valuetext',
      hasRating ? `${formatRating(state.rating)} yıldız` : 'Puan yok',
    );

    const textValue = preview != null ? preview : state.rating;
    els.ratingText.textContent = textValue != null ? `${formatRating(textValue)} ★` : 'Puan yok';
    els.ratingText.classList.toggle('is-empty', textValue == null);
    els.ratingText.classList.toggle('is-preview', preview != null && preview !== state.rating);
  }

  /** İmlecin konumundan 10 yarım bölgeden birini seçer: 0.5 … 5. */
  function ratingFromPointer(clientX) {
    const rect = els.rating.getBoundingClientRect();
    if (!rect.width) return null;
    const ratio = (clientX - rect.left) / rect.width;
    const zone = clamp(Math.ceil(ratio * STAR_COUNT * 2), 1, STAR_COUNT * 2);
    return zone / 2;
  }

  function onRatingPointerMove(event) {
    if (event.pointerType === 'touch') return;
    const value = ratingFromPointer(event.clientX);
    if (value !== state.hoverRating) {
      state.hoverRating = value;
      renderRating();
    }
  }

  function onRatingPointerLeave() {
    if (state.hoverRating == null) return;
    state.hoverRating = null;
    renderRating();
  }

  function onRatingClick(event) {
    const value = ratingFromPointer(event.clientX);
    if (value == null) return;
    state.hoverRating = null;
    // Aynı değere tekrar tıklamak puanı temizler
    setRating(value === state.rating ? null : value);
    els.rating.focus();
  }

  function onRatingKeydown(event) {
    const current = state.rating;
    switch (event.key) {
      case 'ArrowRight':
      case 'ArrowUp':
        setRating(current == null ? RATING_MIN : Math.min(current + RATING_STEP, RATING_MAX));
        break;
      case 'ArrowLeft':
      case 'ArrowDown':
        if (current == null) return;
        setRating(current - RATING_STEP < RATING_MIN ? null : current - RATING_STEP);
        break;
      case 'Home':
        setRating(RATING_MIN);
        break;
      case 'End':
        setRating(RATING_MAX);
        break;
      case 'Backspace':
      case 'Delete':
      case '0':
        setRating(null);
        break;
      case '1':
      case '2':
      case '3':
      case '4':
      case '5':
        setRating(Number(event.key));
        break;
      case 'Enter':
        // Hızlı akış: yıldızları seç → Enter ile gönder
        submitForm();
        break;
      default:
        return;
    }
    state.hoverRating = null;
    renderRating();
    event.preventDefault();
  }

  // =========================================================
  // Modal
  // =========================================================

  function getFocusable() {
    const selector = [
      'a[href]',
      'button:not([disabled])',
      'input:not([disabled]):not([type="hidden"])',
      'textarea:not([disabled])',
      'select:not([disabled])',
      '[tabindex]:not([tabindex="-1"])',
    ].join(',');
    return Array.from(els.dialog.querySelectorAll(selector)).filter(
      (el) => el.getClientRects().length > 0,
    );
  }

  function trapFocus(event) {
    const focusable = getFocusable();
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = document.activeElement;
    if (event.shiftKey && (active === first || !els.dialog.contains(active))) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && (active === last || !els.dialog.contains(active))) {
      event.preventDefault();
      first.focus();
    }
  }

  function renderModalHeader(movie, { loading = false, error = '' } = {}) {
    els.modalTitle.textContent = movie.title || movie.original_title || 'Adsız film';
    els.modalYear.textContent = movie.year != null ? String(movie.year) : '';
    els.modalOriginal.textContent =
      movie.original_title && movie.original_title !== movie.title ? movie.original_title : '';

    renderModalPoster(movie.poster_url, movie.title, loading);

    els.modalDirector.replaceChildren();
    if (loading) {
      const bar = document.createElement('span');
      bar.className = 'skeleton skeleton-text';
      bar.setAttribute('aria-label', 'Yükleniyor');
      els.modalDirector.appendChild(bar);
    } else if (movie.director) {
      const label = document.createTextNode('Yönetmen: ');
      const name = document.createElement('strong');
      name.textContent = movie.director;
      els.modalDirector.append(label, name);
    } else if (!error) {
      els.modalDirector.textContent = 'Yönetmen bilgisi yok';
    }

    els.modalDetailError.textContent = error ? `Detaylar yüklenemedi: ${error}` : '';
    els.modalDetailError.hidden = !error;

    els.modalLink.href = movie.letterboxd_url || letterboxdFallbackUrl(movie.tmdb_id);
  }

  function renderModalPoster(url, title, loading) {
    const container = els.modalPoster;
    const currentImg = container.querySelector('img');

    if (url && currentImg && currentImg.dataset.src === url) return; // aynı poster

    if (!url) {
      if (loading) {
        container.replaceChildren();
        container.classList.add('is-loading');
      } else {
        container.classList.remove('is-loading');
        container.replaceChildren(createPlaceholder(title));
      }
      return;
    }

    container.classList.add('is-loading');
    const img = createPoster(url, title, { lazy: false });
    img.dataset.src = url;
    const done = () => container.classList.remove('is-loading');
    img.addEventListener('load', done, { once: true });
    img.addEventListener('error', done, { once: true });

    if (currentImg) {
      // Küçük poster ekranda kalsın; büyüğü yüklenince değiştir
      img.addEventListener('load', () => container.replaceChildren(img), { once: true });
      container.classList.remove('is-loading');
    } else {
      container.replaceChildren(img);
    }
  }

  function resetForm() {
    const today = todayLocalIso();
    els.dateInput.max = today;
    els.dateInput.value = today;
    state.hoverRating = null;
    setRating(null);
    setLiked(false);
    els.rewatch.checked = false;
    els.review.value = '';
    hideFormError();
    setSubmitting(false);
  }

  function openModal(movie, sourceElement) {
    if (!movie) return;
    if (state.modal.controller) state.modal.controller.abort();

    const controller = new AbortController();
    state.modal = {
      open: true,
      movie,
      detail: null,
      controller,
      returnFocus: sourceElement || document.activeElement,
      submitting: false,
    };

    els.modalPoster.replaceChildren();
    renderModalHeader(movie, { loading: true });
    resetForm();
    updateDuplicateWarning();

    els.modal.hidden = false;
    els.page.inert = true;
    document.body.classList.add('modal-open');
    els.dialog.scrollTop = 0;
    els.rating.focus();

    loadMovieDetail(movie, controller);
  }

  async function loadMovieDetail(movie, controller) {
    try {
      const detail = await api.movie(movie.tmdb_id, controller.signal);
      if (controller !== state.modal.controller || !state.modal.open) return;
      state.modal.detail = detail || null;
      renderModalHeader(currentMovie(), { loading: false });
    } catch (err) {
      if (isAbortError(err) || controller !== state.modal.controller) return;
      renderModalHeader(movie, { loading: false, error: err.message || NETWORK_ERROR_MESSAGE });
    }
  }

  /** Arama sonucu + (varsa) detay; detaydaki boş olmayan alanlar önceliklidir. */
  function currentMovie() {
    const merged = { ...state.modal.movie };
    const detail = state.modal.detail;
    if (detail && typeof detail === 'object') {
      Object.keys(detail).forEach((key) => {
        if (detail[key] != null) merged[key] = detail[key];
      });
    }
    return merged;
  }

  function closeModal() {
    if (!state.modal.open || state.modal.submitting) return;
    if (state.modal.controller) state.modal.controller.abort();

    state.modal.open = false;
    state.modal.controller = null;
    els.modal.hidden = true;
    els.page.inert = false;
    document.body.classList.remove('modal-open');

    const target = state.modal.returnFocus;
    if (target && target.isConnected && target !== document.body) {
      target.focus({ preventScroll: true });
    } else {
      focusSearch();
    }
  }

  function onModalClick(event) {
    if (event.target.closest('[data-close]')) closeModal();
  }

  // =========================================================
  // Form ve gönderim
  // =========================================================

  function setLiked(liked) {
    els.likeButton.setAttribute('aria-pressed', String(liked));
  }

  function isLiked() {
    return els.likeButton.getAttribute('aria-pressed') === 'true';
  }

  function showFormError(message) {
    els.formError.textContent = message;
    els.formError.hidden = false;
  }

  function hideFormError() {
    els.formError.textContent = '';
    els.formError.hidden = true;
  }

  function setSubmitting(submitting) {
    state.modal.submitting = submitting;
    els.submitButton.disabled = submitting;
    els.submitButton.textContent = submitting ? 'Ekleniyor…' : 'Günlüğe Ekle';
    els.form.setAttribute('aria-busy', String(submitting));
  }

  function submitForm() {
    if (typeof els.form.requestSubmit === 'function') {
      els.form.requestSubmit();
    } else {
      els.form.dispatchEvent(new Event('submit', { cancelable: true }));
    }
  }

  function buildPayload() {
    const movie = currentMovie();
    return {
      tmdb_id: movie.tmdb_id,
      title: movie.title || movie.original_title || '',
      year: movie.year != null ? movie.year : null,
      poster_path: movie.poster_path || null,
      watched_date: els.dateInput.value,
      rating: state.rating,
      liked: isLiked(),
      rewatch: els.rewatch.checked,
      review: els.review.value.trim(),
    };
  }

  function validatePayload(payload) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(payload.watched_date)) return 'Geçerli bir izleme tarihi seç.';
    if (payload.watched_date > todayLocalIso()) return 'İzleme tarihi gelecekte olamaz.';
    return '';
  }

  async function onFormSubmit(event) {
    event.preventDefault();
    if (!state.modal.open || state.modal.submitting) return;

    const payload = buildPayload();
    const problem = validatePayload(payload);
    if (problem) {
      showFormError(problem);
      els.dateInput.focus();
      return;
    }

    hideFormError();
    setSubmitting(true);
    try {
      const entry = await api.createLog(payload);
      setSubmitting(false);
      closeModal();
      if (entry && entry.id != null) {
        startPolling({ ...entry, title: entry.title || payload.title });
      } else {
        showToast('Kaydedildi.', { variant: 'success', duration: TOAST_SUCCESS_MS });
      }
      onEntriesChanged();
    } catch (err) {
      setSubmitting(false);
      showFormError(err.message || NETWORK_ERROR_MESSAGE);
    }
  }

  function onReviewKeydown(event) {
    // Cmd/Ctrl + Enter yorum alanından da gönderir
    if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
      event.preventDefault();
      submitForm();
    }
  }

  /** "Listeye ekle": tekil gönderim yerine, modaldaki detaylarla filmi toplu listeye alır. */
  function onAddToBatch() {
    if (!state.modal.open || state.modal.submitting) return;
    const payload = buildPayload();
    const problem = validatePayload(payload);
    if (problem) {
      showFormError(problem);
      els.dateInput.focus();
      return;
    }
    hideFormError();
    if (addToBatch(payload, currentMovie())) closeModal();
  }

  // =========================================================
  // Bildirimler (toast yığını)
  // =========================================================

  /**
   * Yığına yeni bildirim ekler ve tutamacını döner.
   * variant: 'pending' | 'success' | 'error' | 'warning'
   * duration: ms (0 → kalıcı). action: { label, onClick }
   */
  function showToast(message, options = {}) {
    const el = document.createElement('div');
    el.className = 'toast';

    const spinner = document.createElement('span');
    spinner.className = 'toast-spinner';
    spinner.setAttribute('aria-hidden', 'true');

    const body = document.createElement('div');
    body.className = 'toast-body';
    const messageEl = document.createElement('p');
    messageEl.className = 'toast-message';
    const detailEl = document.createElement('p');
    detailEl.className = 'toast-detail';
    body.append(messageEl, detailEl);

    const actionButton = document.createElement('button');
    actionButton.type = 'button';
    actionButton.className = 'toast-action';

    const closeButton = document.createElement('button');
    closeButton.type = 'button';
    closeButton.className = 'toast-close';
    closeButton.setAttribute('aria-label', 'Bildirimi kapat');
    closeButton.textContent = '×';

    el.append(spinner, body, actionButton, closeButton);

    const toast = {
      el,
      timer: null,
      dismissed: false,
      onDismiss: null,
      action: null,
      update(nextMessage, nextOptions = {}) {
        const variant = nextOptions.variant || 'success';
        el.dataset.variant = variant;
        spinner.hidden = variant !== 'pending';
        messageEl.textContent = nextMessage;
        detailEl.textContent = nextOptions.detail || '';
        detailEl.hidden = !nextOptions.detail;

        toast.action = nextOptions.action || null;
        actionButton.hidden = !toast.action;
        actionButton.disabled = false;
        actionButton.textContent = toast.action ? toast.action.label : '';

        // Otomatik kapananlarda × gerekmez; kalıcılar elle kapatılır
        const duration = nextOptions.duration || 0;
        closeButton.hidden = duration > 0 && !toast.action;

        clearTimeout(toast.timer);
        toast.timer = duration > 0 ? setTimeout(() => toast.dismiss(), duration) : null;
        return toast;
      },
      dismiss() {
        if (toast.dismissed) return;
        toast.dismissed = true;
        clearTimeout(toast.timer);
        el.classList.remove('is-visible');
        setTimeout(() => {
          el.remove();
          layoutToasts();
        }, TOAST_EXIT_MS);
        if (typeof toast.onDismiss === 'function') toast.onDismiss();
      },
    };

    actionButton.addEventListener('click', () => {
      if (!toast.action) return;
      actionButton.disabled = true;
      toast.action.onClick();
    });
    closeButton.addEventListener('click', () => toast.dismiss());

    toast.update(message, options);
    els.toasts.appendChild(el);
    layoutToasts();
    requestAnimationFrame(() => {
      if (!toast.dismissed) el.classList.add('is-visible');
    });
    return toast;
  }

  /** En yeni TOAST_MAX_VISIBLE bildirim görünür; eskiler, yer açılınca geri gelir. */
  function layoutToasts() {
    const active = Array.from(els.toasts.children).filter((el) => el.classList.contains('toast'));
    const firstVisible = Math.max(0, active.length - TOAST_MAX_VISIBLE);
    active.forEach((el, index) => {
      el.hidden = index < firstVisible;
    });
  }

  // =========================================================
  // Gönderim sonrası durum yoklaması
  // =========================================================

  /** Bir kayda ait bildirimi yerinde günceller; kapatılmışsa yenisini açar. */
  function entryToast(id, message, options) {
    const existing = state.entryToasts.get(id);
    if (existing && !existing.dismissed) return existing.update(message, options);
    const toast = showToast(message, options);
    toast.onDismiss = () => {
      if (state.entryToasts.get(id) === toast) state.entryToasts.delete(id);
    };
    state.entryToasts.set(id, toast);
    return toast;
  }

  function stopPolling(id) {
    const poll = state.polls.get(id);
    if (!poll) return;
    clearTimeout(poll.timer);
    poll.stopped = true;
    state.polls.delete(id);
  }

  /** POST /api/log (201) veya retry (202) yanıtındaki Entry ile yoklamayı (yeniden) başlatır. */
  function startPolling(entry) {
    const id = entry.id;
    stopPolling(id);

    const poll = {
      id,
      title: entryTitle(entry),
      startedAt: Date.now(),
      timer: null,
      stopped: false,
      lastStatus: null,
    };
    state.polls.set(id, poll);
    applyPollEntry(poll, entry);
  }

  function pollRemainingMs(poll) {
    return POLL_TIMEOUT_MS - (Date.now() - poll.startedAt);
  }

  /** Sonraki turu planlar; toplam süre dolduysa (fetch sonrası da) yoklamayı bitirir. */
  function schedulePoll(poll) {
    if (poll.stopped) return;
    if (pollRemainingMs(poll) <= 0) {
      finishPollTimeout(poll);
      return;
    }
    poll.timer = setTimeout(() => runPoll(poll), POLL_INTERVAL_MS);
  }

  async function runPoll(poll) {
    if (poll.stopped) return;
    const remaining = pollRemainingMs(poll);
    if (remaining <= 0) {
      finishPollTimeout(poll);
      return;
    }
    try {
      const entry = await api.getLog(poll.id, timeoutSignal(Math.min(REQUEST_TIMEOUT_MS, remaining)));
      if (poll.stopped) return;
      applyPollEntry(poll, entry || {});
    } catch (err) {
      if (poll.stopped) return;
      if (isAbortError(err) || (err && err.timeout)) {
        schedulePoll(poll); // istek zaman aşımı — toplam süre dolmadıysa sonraki tur
        return;
      }
      if (err.status === 404) {
        stopPolling(poll.id);
        entryToast(poll.id, err.message || 'Kayıt bulunamadı.', { variant: 'error', detail: poll.title });
        onEntriesChanged();
        return;
      }
      schedulePoll(poll); // geçici ağ/sunucu hatası — süre dolana kadar dene
    }
  }

  function applyPollEntry(poll, entry) {
    const status = entry.status || 'pending';
    if (entry.title) poll.title = entry.title;
    const changed = status !== poll.lastStatus;
    poll.lastStatus = status;

    if (status === 'done') {
      stopPolling(poll.id);
      entryToast(poll.id, `Günlüğe eklendi: ${poll.title}`, {
        variant: 'success',
        duration: TOAST_SUCCESS_MS,
      });
    } else if (status === 'failed') {
      stopPolling(poll.id);
      entryToast(poll.id, entry.error || "Letterboxd'a eklenemedi.", {
        variant: 'error',
        detail: poll.title,
        action: { label: 'Tekrar dene', onClick: () => retryEntry(poll.id, poll.title) },
      });
    } else {
      if (changed) {
        entryToast(poll.id, "Letterboxd'a ekleniyor…", { variant: 'pending', detail: poll.title });
      }
      schedulePoll(poll);
    }

    // pending'e geçiş POST/retry yanıtından gelir ve çağıran şeridi zaten yeniler
    if (changed && status !== 'pending') onEntriesChanged();
  }

  function finishPollTimeout(poll) {
    stopPolling(poll.id);
    entryToast(poll.id, 'Durum alınamadı, geçmiş şeridine bak', {
      variant: 'warning',
      detail: poll.title,
      duration: TOAST_WARNING_MS,
    });
    onEntriesChanged();
  }

  /** Başarısız kaydı yeniden kuyruğa sokar (toast veya şeritten). */
  async function retryEntry(id, title) {
    if (state.retrying.has(id)) return;
    state.retrying.add(id);
    if (state.history.loaded) renderHistory(state.history.entries, { force: true });
    try {
      const entry = await api.retryLog(id, timeoutSignal(REQUEST_TIMEOUT_MS));
      state.retrying.delete(id);
      const next = { ...(entry || {}), id, title: (entry && entry.title) || title };
      if (!next.status) next.status = 'pending';
      startPolling(next);
    } catch (err) {
      state.retrying.delete(id);
      // 409: kayıt zaten eklenmiş → bilgi; diğerleri → hata (+ yeniden dene, 404 hariç)
      const alreadyDone = err.status === 409;
      entryToast(id, err.message || NETWORK_ERROR_MESSAGE, {
        variant: alreadyDone ? 'success' : 'error',
        detail: title,
        duration: alreadyDone ? TOAST_SUCCESS_MS : 0,
        action:
          alreadyDone || err.status === 404
            ? null
            : { label: 'Tekrar dene', onClick: () => retryEntry(id, title) },
      });
    }
    onEntriesChanged();
  }

  /** Bir kaydın durumu değişti: şerit ve sayaçları tazele. */
  function onEntriesChanged() {
    refreshHistory();
    refreshStatus();
  }

  // =========================================================
  // Son eklenenler şeridi
  // =========================================================

  const ENTRY_STATUS = {
    pending: { icon: '⏳', label: 'Bekliyor' },
    done: { icon: '✓', label: 'Eklendi' },
    failed: { icon: '✕', label: 'Hata' },
  };

  function scheduleHistoryRefresh() {
    clearTimeout(state.history.timer);
    state.history.timer = setTimeout(() => {
      if (document.visibilityState === 'visible') refreshHistory();
      else state.history.timer = null; // görünür olunca visibilitychange yeniler
    }, HISTORY_REFRESH_MS);
  }

  /** GET /api/history; uçuşta bir istek varsa bitince bir kez daha çalışır. */
  async function refreshHistory() {
    const history = state.history;
    if (history.inFlight) {
      history.queued = true;
      return;
    }
    history.inFlight = true;
    history.queued = false;
    clearTimeout(history.timer);
    try {
      const data = await api.history(HISTORY_LIMIT);
      history.entries = Array.isArray(data) ? data : [];
      history.loaded = true;
      renderHistory(history.entries);
      updateDuplicateWarning();
    } catch (err) {
      if (!history.loaded) {
        setHistoryStatus(`Geçmiş yüklenemedi: ${err.message || NETWORK_ERROR_MESSAGE}`, 'error');
      }
    } finally {
      history.inFlight = false;
      history.lastFetch = Date.now();
      if (history.queued) {
        refreshHistory();
      } else {
        scheduleHistoryRefresh();
      }
    }
  }

  function setHistoryStatus(message, variant = '') {
    if (els.historyStatus.textContent !== message) els.historyStatus.textContent = message;
    els.historyStatus.hidden = !message;
    if (variant) {
      els.historyStatus.dataset.state = variant;
    } else {
      delete els.historyStatus.dataset.state;
    }
  }

  function historySignature(entries) {
    const retrying = Array.from(state.retrying).sort().join(',');
    return `${retrying}|${JSON.stringify(entries)}`;
  }

  function renderHistory(entries, { force = false } = {}) {
    const signature = historySignature(entries);
    if (!force && signature === state.history.signature) return; // değişiklik yok → DOM'a dokunma
    state.history.signature = signature;

    if (!entries.length) {
      els.historyList.replaceChildren();
      els.historyList.hidden = true;
      setHistoryStatus('Henüz kayıt yok', 'empty');
      return;
    }

    // Yeniden çizimde odağı aynı düğmeye/bağlantıya geri ver
    const active = document.activeElement;
    const focusKey =
      active && els.historyList.contains(active) && active.dataset.focusKey ? active.dataset.focusKey : '';

    const fragment = document.createDocumentFragment();
    entries.forEach((entry) => fragment.appendChild(createHistoryCard(entry)));
    els.historyList.replaceChildren(fragment);
    els.historyList.hidden = false;
    setHistoryStatus('');

    if (focusKey) {
      const target = Array.from(els.historyList.querySelectorAll('[data-focus-key]')).find(
        (el) => el.dataset.focusKey === focusKey,
      );
      if (target && !target.disabled) target.focus({ preventScroll: true });
    }
  }

  function createHistoryCard(entry) {
    const title = entryTitle(entry);
    const status = ENTRY_STATUS[entry.status] ? entry.status : 'pending';
    const meta = ENTRY_STATUS[status];

    const card = document.createElement('li');
    card.className = 'history-card';
    card.dataset.id = String(entry.id);
    card.dataset.status = status;

    const poster = document.createElement('div');
    poster.className = 'history-poster';
    poster.appendChild(createPoster(entry.poster_url, title));

    const badge = document.createElement('span');
    badge.className = 'history-badge';
    badge.dataset.status = status;
    badge.setAttribute('role', 'img');
    const tooltip = status === 'failed' && entry.error ? `${meta.label}: ${entry.error}` : meta.label;
    badge.title = tooltip;
    badge.setAttribute('aria-label', `Durum: ${tooltip}`);
    badge.textContent = meta.icon;
    poster.appendChild(badge);

    const body = document.createElement('div');
    body.className = 'history-body';

    const titleEl = document.createElement('p');
    titleEl.className = 'history-name';
    titleEl.textContent = title;
    titleEl.title = entry.year != null ? `${title} (${entry.year})` : title;

    const date = document.createElement('p');
    date.className = 'history-date';
    const time = document.createElement('time');
    time.dateTime = entry.watched_date || '';
    time.textContent = formatDateTr(entry.watched_date);
    date.appendChild(time);

    body.append(titleEl, date);

    const extras = document.createElement('p');
    extras.className = 'history-extras';
    if (typeof entry.rating === 'number') {
      const rating = document.createElement('span');
      rating.className = 'history-rating';
      rating.textContent = `★ ${formatRating(entry.rating)}`;
      rating.setAttribute('aria-label', `${formatRating(entry.rating)} yıldız`);
      extras.appendChild(rating);
    }
    if (entry.liked) {
      const like = document.createElement('span');
      like.className = 'history-like';
      like.setAttribute('role', 'img');
      like.setAttribute('aria-label', 'Beğenildi');
      like.title = 'Beğenildi';
      like.textContent = '♥';
      extras.appendChild(like);
    }
    if (entry.rewatch) {
      const rewatch = document.createElement('span');
      rewatch.className = 'history-rewatch';
      rewatch.setAttribute('role', 'img');
      rewatch.setAttribute('aria-label', 'Yeniden izleme');
      rewatch.title = 'Yeniden izleme';
      rewatch.textContent = '↻';
      extras.appendChild(rewatch);
    }
    if (extras.childNodes.length) body.appendChild(extras);

    if (status === 'failed') {
      const retrying = state.retrying.has(entry.id);
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'history-retry';
      retry.dataset.focusKey = `retry-${entry.id}`;
      retry.disabled = retrying;
      retry.textContent = retrying ? 'Deneniyor…' : 'Tekrar dene';
      retry.setAttribute('aria-label', `${title} için tekrar dene`);
      retry.addEventListener('click', () => retryEntry(entry.id, title));
      body.appendChild(retry);
    }

    const link = document.createElement('a');
    link.className = 'history-link';
    link.href = entry.letterboxd_url || letterboxdFallbackUrl(entry.tmdb_id);
    link.target = '_blank';
    link.rel = 'noopener';
    link.dataset.focusKey = `link-${entry.id}`;
    link.textContent = "Letterboxd'da aç ↗";
    link.setAttribute('aria-label', `${title} — Letterboxd'da aç`);
    body.appendChild(link);

    card.append(poster, body);
    return card;
  }

  // =========================================================
  // Mükerrer kayıt uyarısı (son alınan geçmiş verisinden, yeni istek yok)
  // =========================================================

  function updateDuplicateWarning() {
    if (!state.modal.open || !state.modal.movie) {
      els.duplicateWarning.hidden = true;
      return;
    }
    const tmdbId = Number(state.modal.movie.tmdb_id);
    const date = els.dateInput.value;
    const duplicate = state.history.entries.some(
      (entry) =>
        Number(entry.tmdb_id) === tmdbId &&
        entry.watched_date === date &&
        (entry.status === 'done' || entry.status === 'pending'),
    );
    els.duplicateWarning.hidden = !duplicate;
  }

  // =========================================================
  // Toplu liste (batch)
  // =========================================================

  const BATCH_STATUS_LABEL = {
    idle: '',
    queued: 'Sırada',
    working: 'İşleniyor…',
    done: 'Eklendi ✓',
    failed: 'Hata ✗',
  };

  /** localStorage'tan listeyi yükler (bozuk/erişilemez → boş). try/catch zorunlu. */
  function loadBatch() {
    let raw = null;
    try {
      raw = window.localStorage.getItem(BATCH_STORAGE_KEY);
    } catch (_err) {
      return;
    }
    if (!raw) return;
    try {
      const parsed = JSON.parse(raw);
      const items = Array.isArray(parsed) ? parsed : Array.isArray(parsed && parsed.items) ? parsed.items : [];
      state.batch.items = items
        .filter((it) => it && Number.isFinite(Number(it.tmdb_id)))
        .slice(0, BATCH_MAX_ITEMS)
        .map(normalizeBatchItem);
    } catch (_err) {
      state.batch.items = [];
    }
  }

  function normalizeBatchItem(it) {
    let status = ['queued', 'working', 'done', 'failed'].includes(it.status) ? it.status : 'idle';
    // entryId pozitif tam sayı olmalı. DİKKAT: Number(null)===0 ve Number('')===0 → bunları null say,
    // yoksa gönderilmemiş (entryId yok) satır 0 alıp kilitli takılır.
    const n = Number(it.entryId);
    const entryId = Number.isInteger(n) && n > 0 ? n : null;
    // Sayfa yenilenince "İşleniyor" belirsizdir → "Sırada"ya çek; done/failed korunur.
    if (status === 'working') status = 'queued';
    // entryId'siz "queued"/"working" = kuyruğa hiç gönderilmemiş (örn. POST yanıtı gelmeden reload):
    // kilitli-ama-takılı kalmasın diye tekrar düzenlenebilir "idle"a çek. (codex P2)
    if ((status === 'queued' || status === 'working') && entryId == null) status = 'idle';
    return {
      key: it.key || genBatchKey(),
      tmdb_id: Number(it.tmdb_id),
      title: it.title || 'Adsız film',
      year: it.year != null ? Number(it.year) : null,
      poster_url: it.poster_url || null,
      poster_path: it.poster_path || null,
      watched_date: /^\d{4}-\d{2}-\d{2}$/.test(it.watched_date) ? it.watched_date : todayLocalIso(),
      rating: typeof it.rating === 'number' ? it.rating : null,
      liked: Boolean(it.liked),
      rewatch: Boolean(it.rewatch),
      review: typeof it.review === 'string' ? it.review : '',
      status,
      entryId,
      error: it.error || null,
    };
  }

  function saveBatch() {
    try {
      window.localStorage.setItem(BATCH_STORAGE_KEY, JSON.stringify(state.batch.items));
    } catch (_err) {
      /* kota dolu / özel pencere — yok say, uygulama çalışmaya devam eder */
    }
  }

  function genBatchKey() {
    return `b${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
  }

  function findBatchItem(key) {
    return state.batch.items.find((it) => it.key === key) || null;
  }

  /** Modal detaylarıyla bir filmi listeye ekler. Aynı tmdb_id zaten varsa uyarır, eklemez. */
  function addToBatch(payload, movie) {
    const items = state.batch.items;
    if (items.some((it) => Number(it.tmdb_id) === Number(payload.tmdb_id))) {
      showToast('Bu film zaten listede.', { variant: 'warning', duration: TOAST_WARNING_MS });
      return false;
    }
    if (items.length >= BATCH_MAX_ITEMS) {
      showToast(`Toplu liste en fazla ${BATCH_MAX_ITEMS} film alır.`, {
        variant: 'warning',
        duration: TOAST_WARNING_MS,
      });
      return false;
    }
    items.push({
      key: genBatchKey(),
      tmdb_id: Number(payload.tmdb_id),
      title: payload.title || (movie && movie.title) || 'Adsız film',
      year: payload.year != null ? payload.year : null,
      poster_url: (movie && movie.poster_url) || null,
      poster_path: payload.poster_path || null,
      watched_date: payload.watched_date,
      rating: payload.rating,
      liked: payload.liked,
      rewatch: payload.rewatch,
      review: payload.review || '',
      status: 'idle',
      entryId: null,
      error: null,
    });
    saveBatch();
    renderBatch();
    showToast(`Listeye eklendi: ${payload.title}`, {
      variant: 'success',
      duration: TOAST_SUCCESS_MS,
      detail: `${items.length} film seçildi`,
    });
    return true;
  }

  function removeBatchItem(key) {
    const item = findBatchItem(key);
    if (!item) return;
    if (item.status === 'queued' || item.status === 'working') return; // işlenirken kaldırma
    state.batch.items = state.batch.items.filter((it) => it.key !== key);
    saveBatch();
    renderBatch();
  }

  /** Inline input'tan gelen alan güncellemesi (re-render YOK → odak/kaydırma korunur). */
  function patchBatchItem(key, patch) {
    const item = findBatchItem(key);
    if (!item) return;
    Object.assign(item, patch);
    saveBatch();
  }

  function applyDateToAll() {
    const date = els.batchApplyDate.value;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date)) {
      showToast('Önce geçerli bir tarih seç.', { variant: 'warning', duration: TOAST_WARNING_MS });
      return;
    }
    if (date > todayLocalIso()) {
      showToast('İzleme tarihi gelecekte olamaz.', { variant: 'warning', duration: TOAST_WARNING_MS });
      return;
    }
    let changed = 0;
    state.batch.items.forEach((it) => {
      if (it.status === 'idle' && it.watched_date !== date) {
        it.watched_date = date;
        changed += 1;
      }
    });
    if (changed) {
      saveBatch();
      renderBatch();
      showToast(`${changed} filme tarih uygulandı.`, { variant: 'success', duration: TOAST_SUCCESS_MS });
    }
  }

  function clearBatchAll() {
    if (state.batch.running) return;
    stopBatchPoll();
    state.batch.items = [];
    state.batch.running = false;
    saveBatch();
    renderBatch();
  }

  function clearBatchDone() {
    state.batch.items = state.batch.items.filter((it) => it.status !== 'done');
    saveBatch();
    renderBatch();
  }

  function batchRunStats() {
    let done = 0;
    let failed = 0;
    let active = 0;
    let total = 0;
    state.batch.items.forEach((it) => {
      if (it.status === 'idle') return;
      total += 1;
      if (it.status === 'done') done += 1;
      else if (it.status === 'failed') failed += 1;
      else active += 1; // queued | working
    });
    return { done, failed, active, total };
  }

  // --- render ---------------------------------------------------------------

  const RATING_OPTIONS = (() => {
    const opts = [{ value: '', label: 'Puan yok' }];
    for (let v = RATING_MIN; v <= RATING_MAX + 1e-9; v += RATING_STEP) {
      const value = Math.round(v * 2) / 2;
      opts.push({ value: String(value), label: `${formatRating(value)} ★` });
    }
    return opts;
  })();

  function renderBatch() {
    const items = state.batch.items;
    els.batch.hidden = items.length === 0;
    els.batchCount.textContent = `${items.length} film`;

    const stats = batchRunStats();
    const running = state.batch.running;
    const showProgress = running || stats.total > 0;
    els.batchProgress.hidden = !showProgress;
    els.batchProgressbar.hidden = !showProgress;
    if (showProgress) {
      const parts = [`${stats.done}/${stats.total} eklendi`];
      if (stats.failed) parts.push(`${stats.failed} hata`);
      if (running && stats.active) parts.push(`${stats.active} sırada`);
      els.batchProgress.textContent = parts.join(' · ');
      const pct = stats.total ? Math.round(((stats.done + stats.failed) / stats.total) * 100) : 0;
      els.batchProgressbarFill.style.width = `${pct}%`;
    }

    const idleCount = items.filter((it) => it.status === 'idle').length;
    els.batchStart.disabled = running || idleCount === 0;
    els.batchStart.textContent = running ? 'İşleniyor…' : 'Başlat';
    els.batchClear.disabled = running;
    els.batchClearDone.hidden = stats.done === 0;

    // Yeniden çizim odağı/caret'i bozmasın: düzenlenen alanı (data-focus-key) ve seçim konumunu koru.
    // (codex P2: işlem sürerken eklenen idle satırda not yazarken odak kaybı.)
    const active = document.activeElement;
    let restore = null;
    if (active && els.batchList.contains(active) && active.dataset && active.dataset.focusKey) {
      restore = { key: active.dataset.focusKey, start: null, end: null };
      try {
        restore.start = active.selectionStart;
        restore.end = active.selectionEnd;
      } catch (_err) {
        /* date/select gibi alanlarda selection yok — yok say */
      }
    }

    const fragment = document.createDocumentFragment();
    items.forEach((item) => fragment.appendChild(createBatchRow(item)));
    els.batchList.replaceChildren(fragment);

    if (restore) {
      const safeKey = typeof CSS !== 'undefined' && CSS.escape ? CSS.escape(restore.key) : restore.key;
      const target = els.batchList.querySelector(`[data-focus-key="${safeKey}"]`);
      if (target && !target.disabled) {
        target.focus({ preventScroll: true });
        if (restore.start != null) {
          try {
            target.setSelectionRange(restore.start, restore.end);
          } catch (_err) {
            /* seçim desteklemeyen alan — yok say */
          }
        }
      }
    }
  }

  function createBatchRow(item) {
    const locked = item.status !== 'idle';
    const li = document.createElement('li');
    li.className = 'batch-item';
    li.dataset.status = item.status;
    li.dataset.key = item.key;

    // poster
    const poster = document.createElement('div');
    poster.className = 'batch-item-poster';
    poster.appendChild(createPoster(item.poster_url, item.title));

    // body
    const body = document.createElement('div');
    body.className = 'batch-item-body';

    const title = document.createElement('p');
    title.className = 'batch-item-title';
    title.textContent = item.title;
    if (item.year != null) {
      const year = document.createElement('span');
      year.className = 'batch-item-year';
      year.textContent = ` (${item.year})`;
      title.appendChild(year);
    }
    body.appendChild(title);

    const controls = document.createElement('div');
    controls.className = 'batch-controls';

    const date = document.createElement('input');
    date.type = 'date';
    date.className = 'batch-control-date';
    date.value = item.watched_date;
    date.max = todayLocalIso();
    date.disabled = locked;
    date.dataset.focusKey = `date-${item.key}`;
    date.setAttribute('aria-label', `${item.title} izleme tarihi`);
    date.addEventListener('change', () => {
      if (date.value && date.value <= todayLocalIso()) patchBatchItem(item.key, { watched_date: date.value });
      else date.value = item.watched_date;
    });
    controls.appendChild(date);

    const rating = document.createElement('select');
    rating.className = 'batch-control-rating';
    rating.disabled = locked;
    rating.dataset.focusKey = `rating-${item.key}`;
    rating.setAttribute('aria-label', `${item.title} puanı`);
    RATING_OPTIONS.forEach((opt) => {
      const o = document.createElement('option');
      o.value = opt.value;
      o.textContent = opt.label;
      if ((opt.value === '' && item.rating == null) || Number(opt.value) === item.rating) o.selected = true;
      rating.appendChild(o);
    });
    rating.addEventListener('change', () => {
      patchBatchItem(item.key, { rating: rating.value === '' ? null : Number(rating.value) });
    });
    controls.appendChild(rating);

    controls.appendChild(
      createBatchToggle(item, 'liked', '♥ Beğeni', locked),
    );
    controls.appendChild(
      createBatchToggle(item, 'rewatch', '↻ Yeniden', locked),
    );
    body.appendChild(controls);

    const review = document.createElement('input');
    review.type = 'text';
    review.className = 'batch-control-review';
    review.value = item.review;
    review.maxLength = 10000;
    review.placeholder = 'Not (isteğe bağlı)';
    review.disabled = locked;
    review.dataset.focusKey = `review-${item.key}`;
    review.setAttribute('aria-label', `${item.title} notu`);
    review.addEventListener('input', () => patchBatchItem(item.key, { review: review.value }));
    body.appendChild(review);

    // aside: durum + kaldır / tekrar dene
    const aside = document.createElement('div');
    aside.className = 'batch-item-aside';

    if (item.status !== 'idle') {
      const status = document.createElement('span');
      status.className = 'batch-item-status';
      status.textContent = BATCH_STATUS_LABEL[item.status] || '';
      aside.appendChild(status);
    }

    if (item.status === 'failed') {
      const retry = document.createElement('button');
      retry.type = 'button';
      retry.className = 'batch-item-retry';
      retry.textContent = 'Tekrar dene';
      retry.setAttribute('aria-label', `${item.title} için tekrar dene`);
      retry.addEventListener('click', () => retryBatchItem(item.key));
      aside.appendChild(retry);
    }

    const remove = document.createElement('button');
    remove.type = 'button';
    remove.className = 'batch-item-remove';
    remove.textContent = '×';
    remove.setAttribute('aria-label', `${item.title} filmini listeden çıkar`);
    remove.disabled = item.status === 'queued' || item.status === 'working';
    remove.addEventListener('click', () => removeBatchItem(item.key));
    aside.appendChild(remove);

    li.append(poster, body, aside);

    if (item.status === 'failed' && item.error) {
      const err = document.createElement('p');
      err.className = 'batch-item-error';
      err.textContent = item.error;
      li.appendChild(err);
    }
    return li;
  }

  function createBatchToggle(item, field, label, locked) {
    const wrap = document.createElement('label');
    wrap.className = 'batch-toggle';
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.checked = Boolean(item[field]);
    input.disabled = locked;
    input.addEventListener('change', () => patchBatchItem(item.key, { [field]: input.checked }));
    const span = document.createElement('span');
    span.textContent = label;
    wrap.append(input, span);
    return wrap;
  }

  // --- çalıştırma + yoklama -------------------------------------------------

  /** Listedeki 'idle' filmleri kuyruğa gönderir; her birinin durumunu canlı yoklar. */
  async function startBatchRun() {
    if (state.batch.running) return;
    const participants = state.batch.items.filter((it) => it.status === 'idle');
    if (!participants.length) {
      showToast('Eklenecek yeni film yok.', { variant: 'warning', duration: TOAST_WARNING_MS });
      return;
    }
    // istemci tarafı doğrulama (sunucu zaten doğrular; burada erken, net hata)
    const today = todayLocalIso();
    for (const it of participants) {
      if (!/^\d{4}-\d{2}-\d{2}$/.test(it.watched_date) || it.watched_date > today) {
        showToast(`Geçersiz tarih: ${it.title}`, { variant: 'error', duration: TOAST_WARNING_MS });
        return;
      }
    }

    const entries = participants.map((it) => ({
      tmdb_id: it.tmdb_id,
      title: it.title,
      year: it.year,
      poster_path: it.poster_path,
      watched_date: it.watched_date,
      rating: it.rating,
      liked: it.liked,
      rewatch: it.rewatch,
      review: it.review || '',
    }));

    // Katılımcıları POST'tan ÖNCE kilitle (işlem sürerken alanları değiştirip gönderilmemiş değer
    // göstermesinler — codex P2). entryId henüz yok → yoklanmaz. localStorage'a YAZMA: yanıt gelmeden
    // reload olursa idle kalsınlar (normalizeBatchItem entryId'siz queued'ı idle'a geri alır).
    participants.forEach((it) => {
      it.status = 'queued';
      it.error = null;
    });
    state.batch.running = true;
    renderBatch();

    let result;
    try {
      result = await api.batchLog(entries);
    } catch (err) {
      participants.forEach((it) => {
        it.status = 'idle';
      });
      state.batch.running = false;
      renderBatch();
      showToast(err.message || NETWORK_ERROR_MESSAGE, { variant: 'error', duration: 0 });
      return;
    }

    const created = result && Array.isArray(result.entries) ? result.entries : [];
    // Yanıt, gönderim (id artan) sırasındadır → participant[i] ↔ created[i].
    participants.forEach((it, i) => {
      const entry = created[i];
      if (entry && entry.id != null) {
        it.entryId = entry.id;
        it.status = 'queued';
        it.error = null;
      } else {
        // beklenmedik eksik yanıt: kullanıcı kaybolmasın, hata + tekrar dene imkânı kalsın
        it.status = 'failed';
        it.error = 'Kuyruğa alınamadı; tekrar dene.';
      }
    });
    saveBatch();
    renderBatch();
    onEntriesChanged();
    startBatchPoll();
  }

  /** Yoklamayı durdurur ve nesli ilerletir → uçuştaki eski yanıtlar yok sayılır (codex P2 yarış). */
  function stopBatchPoll() {
    clearTimeout(state.batch.pollTimer);
    state.batch.pollTimer = null;
    state.batch.pollGen += 1;
  }

  function startBatchPoll() {
    stopBatchPoll();
    state.batch.pollStartedAt = Date.now();
    runBatchPoll(state.batch.pollGen);
  }

  function scheduleBatchPoll(gen) {
    clearTimeout(state.batch.pollTimer);
    state.batch.pollTimer = setTimeout(() => runBatchPoll(gen), BATCH_POLL_INTERVAL_MS);
  }

  function batchActiveItems() {
    return state.batch.items.filter(
      (it) => it.entryId != null && (it.status === 'queued' || it.status === 'working'),
    );
  }

  async function runBatchPoll(gen) {
    if (gen !== state.batch.pollGen) return; // iptal edilmiş nesil
    const active = batchActiveItems();
    if (!active.length) {
      finishBatchRun();
      return;
    }
    if (Date.now() - state.batch.pollStartedAt > BATCH_POLL_TIMEOUT_MS) {
      state.batch.running = false;
      stopBatchPoll();
      renderBatch();
      showToast('Toplu durum alınamadı; geçmiş şeridine bak.', {
        variant: 'warning',
        duration: TOAST_WARNING_MS,
      });
      return;
    }
    // Her aktif kaydı ID'siyle doğrudan yokla (history penceresi dışında kalmasın — codex P2).
    // /api/queue yalnızca "işçi meşgul mü" bilgisi için (hangi satırın "İşleniyor" olduğunu süsler).
    try {
      const [queue, ...entries] = await Promise.all([
        // süssel istek de zaman aşımlı olmalı: takılırsa tüm turu ve batch timeout'u kilitlemesin.
        api.queue(timeoutSignal(REQUEST_TIMEOUT_MS)).catch(() => null),
        ...active.map((it) =>
          api.getLog(it.entryId, timeoutSignal(REQUEST_TIMEOUT_MS)).catch(() => null),
        ),
      ]);
      if (gen !== state.batch.pollGen) return; // yanıt beklerken nesil değişti (retry/stop) → yok say
      const byId = new Map();
      entries.forEach((e) => {
        if (e && e.id != null) byId.set(e.id, e);
      });
      applyBatchStatuses(byId, Boolean(queue && queue.working));
    } catch (_err) {
      if (gen !== state.batch.pollGen) return;
    }
    renderBatch();

    if (batchActiveItems().length) scheduleBatchPoll(gen);
    else finishBatchRun();
  }

  /** Kayıt durumlarını uygular; işçi meşgulse en öndeki (en küçük entryId) bekleyeni "işleniyor" yapar. */
  function applyBatchStatuses(byId, workerBusy) {
    const active = batchActiveItems().sort((a, b) => a.entryId - b.entryId);
    let frontMarked = false;
    active.forEach((it) => {
      const entry = byId.get(it.entryId);
      if (!entry) return; // bu tur alınamadı → mevcut durumu koru
      if (entry.status === 'done') {
        it.status = 'done';
        it.error = null;
      } else if (entry.status === 'failed') {
        it.status = 'failed';
        it.error = entry.error || "Letterboxd'a eklenemedi.";
      } else if (workerBusy && !frontMarked) {
        it.status = 'working';
        frontMarked = true;
      } else {
        it.status = 'queued';
      }
    });
    saveBatch();
  }

  function finishBatchRun() {
    stopBatchPoll();
    state.batch.running = false;
    const stats = batchRunStats();
    renderBatch();
    onEntriesChanged();
    if (stats.total > 0) {
      const ok = stats.failed === 0;
      showToast(
        ok ? `Toplu ekleme tamamlandı: ${stats.done} film eklendi.` : `Toplu ekleme bitti: ${stats.done} eklendi, ${stats.failed} hata.`,
        {
          variant: ok ? 'success' : 'warning',
          duration: ok ? TOAST_SUCCESS_MS : TOAST_WARNING_MS,
        },
      );
    }
  }

  /** Başarısız bir satırı tek tek yeniden kuyruğa sokar (/api/log/{id}/retry). */
  async function retryBatchItem(key) {
    const item = findBatchItem(key);
    if (!item || item.entryId == null || item.status === 'queued' || item.status === 'working') return;
    // Uçuştaki eski yoklamayı iptal et: eski 'failed' yanıtı bu retry'nin 'queued'ını ezmesin (codex P2).
    stopBatchPoll();
    item.status = 'queued';
    item.error = null;
    state.batch.running = true;
    renderBatch();
    try {
      const entry = await api.retryLog(item.entryId, timeoutSignal(REQUEST_TIMEOUT_MS));
      if (entry && entry.id != null) item.entryId = entry.id;
      if (entry && entry.status) item.status = entry.status === 'pending' ? 'queued' : entry.status;
    } catch (err) {
      if (err.status === 409) {
        item.status = 'done';
        item.error = null;
      } else {
        item.status = 'failed';
        item.error = err.message || NETWORK_ERROR_MESSAGE;
      }
    }
    saveBatch();
    renderBatch();
    startBatchPoll();
  }

  /** Sayfa yüklenince yarım kalmış bir toplu iş varsa yoklamayı sürdür. */
  function resumeBatchIfNeeded() {
    const active = state.batch.items.some(
      (it) => it.entryId != null && (it.status === 'queued' || it.status === 'working'),
    );
    if (active) {
      state.batch.running = true;
      renderBatch();
      startBatchPoll();
    }
  }

  // =========================================================
  // Durum çubuğu
  // =========================================================

  function scheduleStatusRefresh() {
    clearTimeout(state.status.timer);
    state.status.timer = setTimeout(() => {
      if (document.visibilityState === 'visible') refreshStatus();
      else state.status.timer = null;
    }, STATUS_REFRESH_MS);
  }

  async function refreshStatus() {
    const status = state.status;
    if (status.inFlight) {
      status.queued = true;
      return;
    }
    status.inFlight = true;
    status.queued = false;
    clearTimeout(status.timer);
    try {
      renderStatus((await api.status()) || {});
    } catch (err) {
      renderStatusError(err.message || NETWORK_ERROR_MESSAGE);
    } finally {
      status.inFlight = false;
      status.lastFetch = Date.now();
      if (status.queued) {
        refreshStatus();
      } else {
        scheduleStatusRefresh();
      }
    }
  }

  function setBadge(badge, srEl, ok, tooltip) {
    badge.dataset.ok = ok == null ? 'unknown' : String(Boolean(ok));
    badge.title = tooltip;
    srEl.textContent = `: ${tooltip}`;
  }

  function renderStatus(data) {
    const tmdbOk = Boolean(data.tmdb_ok);
    setBadge(
      els.statusTmdb,
      els.statusTmdbSr,
      tmdbOk,
      data.tmdb_detail || (tmdbOk ? 'TMDB bağlantısı çalışıyor' : 'TMDB kullanılamıyor'),
    );

    const lbOk = Boolean(data.letterboxd_ok);
    const lbDefault = lbOk
      ? `Oturum açık${data.letterboxd_username ? ` (@${data.letterboxd_username})` : ''}`
      : 'Letterboxd oturumu yok';
    setBadge(els.statusLetterboxd, els.statusLetterboxdSr, lbOk, data.letterboxd_detail || lbDefault);
    els.statusLetterboxdNote.hidden = lbOk;

    const pending = Number(data.pending_count) || 0;
    const failed = Number(data.failed_count) || 0;
    const parts = [];
    if (pending) parts.push(`${pending} bekliyor`);
    if (failed) parts.push(`${failed} hata`);
    els.statusCounts.textContent = parts.join(' · ');
    els.statusCounts.hidden = parts.length === 0;

    const empty = pending + failed === 0;
    els.csvLink.setAttribute('aria-disabled', String(empty));
    els.csvLink.title = empty
      ? 'Bekleyen veya başarısız kayıt yok'
      : "Bekleyen ve başarısız kayıtları Letterboxd içe aktarma CSV'si olarak indir";
  }

  function renderStatusError(message) {
    const tooltip = `Durum alınamadı: ${message}`;
    setBadge(els.statusTmdb, els.statusTmdbSr, null, tooltip);
    setBadge(els.statusLetterboxd, els.statusLetterboxdSr, null, tooltip);
    els.statusLetterboxdNote.hidden = true;
  }

  function onVisibilityChange() {
    if (document.visibilityState !== 'visible') return;
    const now = Date.now();
    if (!state.history.timer && now - state.history.lastFetch >= HISTORY_REFRESH_MS) refreshHistory();
    if (!state.status.timer && now - state.status.lastFetch >= STATUS_REFRESH_MS) refreshStatus();
  }

  // =========================================================
  // Başlatma
  // =========================================================

  function init() {
    buildStars();
    renderRating();

    els.searchInput.addEventListener('input', onSearchInput);
    els.searchInput.addEventListener('keydown', onSearchKeydown);

    els.results.addEventListener('keydown', onResultsKeydown);
    els.results.addEventListener('click', onResultsClick);
    els.results.addEventListener('focusin', onResultsFocusIn);

    els.modal.addEventListener('click', onModalClick);
    els.form.addEventListener('submit', onFormSubmit);
    els.review.addEventListener('keydown', onReviewKeydown);
    els.likeButton.addEventListener('click', () => setLiked(!isLiked()));
    els.addToBatchButton.addEventListener('click', onAddToBatch);

    els.batchApplyDateBtn.addEventListener('click', applyDateToAll);
    els.batchStart.addEventListener('click', startBatchRun);
    els.batchClear.addEventListener('click', clearBatchAll);
    els.batchClearDone.addEventListener('click', clearBatchDone);

    els.rating.addEventListener('pointermove', onRatingPointerMove);
    els.rating.addEventListener('pointerleave', onRatingPointerLeave);
    els.rating.addEventListener('click', onRatingClick);
    els.rating.addEventListener('keydown', onRatingKeydown);

    els.dateInput.addEventListener('input', updateDuplicateWarning);
    els.dateInput.addEventListener('change', updateDuplicateWarning);

    document.addEventListener('keydown', onDocumentKeydown);
    document.addEventListener('visibilitychange', onVisibilityChange);

    els.batchApplyDate.value = todayLocalIso();
    els.batchApplyDate.max = todayLocalIso();
    loadBatch();
    renderBatch();
    resumeBatchIfNeeded();

    refreshHistory();
    refreshStatus();

    if (document.activeElement !== els.searchInput) els.searchInput.focus();
  }

  init();
})();
