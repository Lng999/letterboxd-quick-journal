/* Letterboxd Hızlı Günlük — Faz 1 arayüzü (vanilla JS, build yok) */
'use strict';

(() => {
  // =========================================================
  // Sabitler
  // =========================================================

  const SEARCH_DEBOUNCE_MS = 300;
  const MIN_QUERY_LENGTH = 2;
  const TOAST_DURATION_MS = 3000;
  const RATING_STEP = 0.5;
  const RATING_MIN = 0.5;
  const RATING_MAX = 5;
  const STAR_COUNT = 5;
  const NETWORK_ERROR_MESSAGE = 'Sunucuya ulaşılamadı';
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
    toast: byId('toast'),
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
    toastTimer: null,
    modal: {
      open: false,
      movie: null,
      detail: null,
      controller: null,
      returnFocus: null,
      submitting: false,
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

  function letterboxdFallbackUrl(tmdbId) {
    return `https://letterboxd.com/tmdb/${encodeURIComponent(tmdbId)}/`;
  }

  function isAbortError(err) {
    return Boolean(err) && err.name === 'AbortError';
  }

  // =========================================================
  // API
  // =========================================================

  class ApiError extends Error {
    constructor(message, status) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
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
      const status = entry && entry.status ? entry.status : 'pending';
      showToast(`Kaydedildi (durum: ${status})`);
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

  // =========================================================
  // Bildirim (toast)
  // =========================================================

  function showToast(message, variant = 'success') {
    clearTimeout(state.toastTimer);
    els.toast.textContent = message;
    els.toast.dataset.variant = variant;
    els.toast.classList.add('is-visible');
    state.toastTimer = setTimeout(hideToast, TOAST_DURATION_MS);
  }

  function hideToast() {
    els.toast.classList.remove('is-visible');
    state.toastTimer = null;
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

    els.rating.addEventListener('pointermove', onRatingPointerMove);
    els.rating.addEventListener('pointerleave', onRatingPointerLeave);
    els.rating.addEventListener('click', onRatingClick);
    els.rating.addEventListener('keydown', onRatingKeydown);

    document.addEventListener('keydown', onDocumentKeydown);

    if (document.activeElement !== els.searchInput) els.searchInput.focus();
  }

  init();
})();
