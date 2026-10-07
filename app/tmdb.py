"""TMDB API v3 istemcisi (backend proxy'si).

Güvenlik: API anahtarı yalnızca giden isteğin query parametresinde bulunur;
loglanmaz, hata mesajlarına ve istisnalara konmaz.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from .models import MovieDetail, SearchResult, letterboxd_url, poster_url

TMDB_BASE_URL = "https://api.themoviedb.org/3"
LANGUAGE = "tr-TR"
MAX_RESULTS = 20
SEARCH_CACHE_TTL = 60.0
SEARCH_CACHE_MAX = 256
PING_CACHE_TTL = 10.0
TIMEOUT_SECONDS = 10.0

# httpx INFO seviyesinde istek URL'sini (api_key dahil) loglar; bunu kapat.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)


class TMDBError(Exception):
    """Genel TMDB hatası (ağ, 5xx, beklenmeyen yanıt)."""

    def __init__(self, message: str = "TMDB'ye ulaşılamadı. Biraz sonra tekrar dene.") -> None:
        super().__init__(message)
        self.message = message


class TMDBNotConfigured(TMDBError):
    def __init__(self) -> None:
        super().__init__("TMDB_API_KEY ayarlı değil. .env dosyasını doldur.")


class TMDBAuthError(TMDBError):
    def __init__(self) -> None:
        super().__init__("TMDB API anahtarı geçersiz. .env içindeki TMDB_API_KEY değerini kontrol et (v3 anahtarı olmalı).")


class TMDBNotFound(TMDBError):
    def __init__(self) -> None:
        super().__init__("Film bulunamadı.")


def _year(release_date: str | None) -> int | None:
    if not release_date or len(release_date) < 4:
        return None
    try:
        return int(release_date[:4])
    except ValueError:
        return None


class TMDBClient:
    def __init__(
        self,
        api_key: str,
        *,
        base_url: str = TMDB_BASE_URL,
        timeout: float = TIMEOUT_SECONDS,
        cache_ttl: float = SEARCH_CACHE_TTL,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._client = httpx.AsyncClient(base_url=base_url, timeout=timeout)
        self._cache_ttl = cache_ttl
        self._search_cache: dict[str, tuple[float, list[SearchResult]]] = {}
        self._ping_cache: tuple[float, tuple[bool, str | None]] | None = None

    def __repr__(self) -> str:  # anahtar repr'e girmesin
        return f"TMDBClient(configured={self.configured})"

    @property
    def configured(self) -> bool:
        return bool(self._api_key)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _get(self, path: str, params: dict[str, Any]) -> dict[str, Any]:
        if not self._api_key:
            raise TMDBNotConfigured()
        try:
            resp = await self._client.get(path, params={**params, "api_key": self._api_key})
        except httpx.TimeoutException:
            raise TMDBError("TMDB yanıt vermedi (zaman aşımı). Tekrar dene.") from None
        except httpx.HTTPError:
            # İstisna metni URL'yi (anahtarı) içerebilir; zinciri kopar.
            raise TMDBError() from None

        if resp.status_code == 401:
            raise TMDBAuthError()
        if resp.status_code == 404:
            raise TMDBNotFound()
        if resp.status_code >= 400:
            raise TMDBError(f"TMDB hata döndürdü (HTTP {resp.status_code}).")
        try:
            data = resp.json()
        except ValueError:
            raise TMDBError("TMDB'den geçersiz yanıt alındı.") from None
        if not isinstance(data, dict):
            raise TMDBError("TMDB'den beklenmeyen yanıt alındı.")
        return data

    async def ping(self) -> tuple[bool, str | None]:
        """Anahtar geçerli mi: /configuration çağrısı (10 sn önbellek). Dönüş: (ok, Türkçe açıklama|None)."""
        if not self._api_key:
            return False, TMDBNotConfigured().message
        now = time.monotonic()
        if self._ping_cache and self._ping_cache[0] > now:
            return self._ping_cache[1]
        try:
            await self._get("/configuration", {})
            result: tuple[bool, str | None] = (True, None)
        except TMDBError as exc:
            result = (False, exc.message)
        self._ping_cache = (now + PING_CACHE_TTL, result)
        return result

    async def search_movies(self, q: str) -> list[SearchResult]:
        query = (q or "").strip()
        if len(query) < 2:
            return []
        if not self._api_key:
            raise TMDBNotConfigured()

        key = query.casefold()
        now = time.monotonic()
        cached = self._search_cache.get(key)
        if cached and cached[0] > now:
            return list(cached[1])

        data = await self._get(
            "/search/movie",
            {"query": query, "language": LANGUAGE, "include_adult": "false"},
        )
        results: list[SearchResult] = []
        for item in data.get("results") or []:
            if not isinstance(item, dict) or item.get("id") is None:
                continue
            title = item.get("title") or item.get("original_title") or ""
            path = item.get("poster_path") or None
            results.append(
                SearchResult(
                    tmdb_id=int(item["id"]),
                    title=title,
                    original_title=item.get("original_title") or title,
                    year=_year(item.get("release_date")),
                    poster_url=poster_url(path, "w342"),
                    poster_path=path,
                    popularity=float(item.get("popularity") or 0.0),
                )
            )
        results.sort(key=lambda r: r.popularity, reverse=True)
        results = results[:MAX_RESULTS]

        if self._cache_ttl > 0:
            if len(self._search_cache) >= SEARCH_CACHE_MAX:
                self._search_cache = {k: v for k, v in self._search_cache.items() if v[0] > now}
                if len(self._search_cache) >= SEARCH_CACHE_MAX:
                    self._search_cache.clear()
            self._search_cache[key] = (now + self._cache_ttl, results)
        return list(results)

    async def get_movie(self, tmdb_id: int) -> MovieDetail:
        data = await self._get(
            f"/movie/{int(tmdb_id)}",
            {"language": LANGUAGE, "append_to_response": "credits"},
        )
        crew = (data.get("credits") or {}).get("crew") or []
        directors: list[str] = []
        for member in crew:
            if isinstance(member, dict) and member.get("job") == "Director":
                name = member.get("name")
                if name and name not in directors:
                    directors.append(name)
        title = data.get("title") or data.get("original_title") or ""
        path = data.get("poster_path") or None
        movie_id = int(data.get("id") or tmdb_id)
        runtime = data.get("runtime")
        return MovieDetail(
            tmdb_id=movie_id,
            title=title,
            original_title=data.get("original_title") or title,
            year=_year(data.get("release_date")),
            poster_url=poster_url(path, "w500"),
            poster_path=path,
            director=", ".join(directors) or None,
            overview=data.get("overview") or None,
            runtime=int(runtime) if runtime else None,
            letterboxd_url=letterboxd_url(movie_id),
        )
