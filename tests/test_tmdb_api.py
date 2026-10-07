"""TMDB proxy uçları: /api/search ve /api/movie/{id}."""

from __future__ import annotations

import httpx
import pytest

from app.tmdb import TMDBAuthError, TMDBClient, TMDBNotFound
from tests.conftest import TEST_KEY

SEARCH_PAYLOAD = {
    "page": 1,
    "results": [
        {
            "id": 1,
            "title": "Az Popüler",
            "original_title": "Less Popular",
            "release_date": "2001-05-01",
            "poster_path": "/a.jpg",
            "popularity": 1.5,
        },
        {
            "id": 278,
            "title": "Esaretin Bedeli",
            "original_title": "The Shawshank Redemption",
            "release_date": "1994-09-23",
            "poster_path": "/shawshank.jpg",
            "popularity": 123.4,
        },
        {
            "id": 3,
            "title": "Postersiz",
            "original_title": "No Poster",
            "release_date": "",
            "poster_path": None,
            "popularity": 50.0,
        },
    ],
}


def test_search_short_query_returns_empty(client, tmdb_mock):
    route = tmdb_mock.get("/search/movie")
    for q in ["", "a", " b "]:
        resp = client.get("/api/search", params={"q": q})
        assert resp.status_code == 200
        assert resp.json() == []
    assert not route.called


def test_search_sorted_by_popularity_and_keeps_posterless(client, tmdb_mock):
    route = tmdb_mock.get("/search/movie").mock(return_value=httpx.Response(200, json=SEARCH_PAYLOAD))

    resp = client.get("/api/search", params={"q": "esaretin"})
    assert resp.status_code == 200
    data = resp.json()

    assert [r["tmdb_id"] for r in data] == [278, 3, 1]
    top = data[0]
    assert top == {
        "tmdb_id": 278,
        "title": "Esaretin Bedeli",
        "original_title": "The Shawshank Redemption",
        "year": 1994,
        "poster_url": "https://image.tmdb.org/t/p/w342/shawshank.jpg",
        "poster_path": "/shawshank.jpg",
        "popularity": 123.4,
    }
    posterless = data[1]
    assert posterless["poster_url"] is None
    assert posterless["poster_path"] is None
    assert posterless["year"] is None

    params = route.calls.last.request.url.params
    assert params["query"] == "esaretin"
    assert params["language"] == "tr-TR"
    assert params["include_adult"] == "false"
    assert params["api_key"] == TEST_KEY


def test_search_limits_to_20(client, tmdb_mock):
    results = [
        {"id": i, "title": f"F{i}", "original_title": f"F{i}", "release_date": "2000-01-01",
         "poster_path": None, "popularity": float(i)}
        for i in range(1, 31)
    ]
    tmdb_mock.get("/search/movie").mock(return_value=httpx.Response(200, json={"results": results}))
    data = client.get("/api/search", params={"q": "film"}).json()
    assert len(data) == 20
    assert data[0]["tmdb_id"] == 30


def test_search_without_api_key_returns_503(client_no_key, tmdb_mock):
    route = tmdb_mock.get("/search/movie")
    resp = client_no_key.get("/api/search", params={"q": "esaretin"})
    assert resp.status_code == 503
    assert resp.json() == {"detail": "TMDB_API_KEY ayarlı değil. .env dosyasını doldur."}
    assert not route.called


def test_search_tmdb_server_error_returns_502(client, tmdb_mock):
    tmdb_mock.get("/search/movie").mock(return_value=httpx.Response(500))
    resp = client.get("/api/search", params={"q": "esaretin"})
    assert resp.status_code == 502
    assert isinstance(resp.json()["detail"], str)
    assert "api_key" not in resp.text


MOVIE_PAYLOAD = {
    "id": 278,
    "title": "Esaretin Bedeli",
    "original_title": "The Shawshank Redemption",
    "release_date": "1994-09-23",
    "poster_path": "/shawshank.jpg",
    "overview": "Bir banka çalışanı...",
    "runtime": 142,
    "credits": {
        "crew": [
            {"name": "Roger Deakins", "job": "Director of Photography"},
            {"name": "Frank Darabont", "job": "Director"},
            {"name": "Frank Darabont", "job": "Screenplay"},
            {"name": "İkinci Yönetmen", "job": "Director"},
        ]
    },
}


def test_movie_detail_joins_directors(client, tmdb_mock):
    route = tmdb_mock.get("/movie/278").mock(return_value=httpx.Response(200, json=MOVIE_PAYLOAD))
    resp = client.get("/api/movie/278")
    assert resp.status_code == 200
    assert resp.json() == {
        "tmdb_id": 278,
        "title": "Esaretin Bedeli",
        "original_title": "The Shawshank Redemption",
        "year": 1994,
        "poster_url": "https://image.tmdb.org/t/p/w500/shawshank.jpg",
        "poster_path": "/shawshank.jpg",
        "director": "Frank Darabont, İkinci Yönetmen",
        "overview": "Bir banka çalışanı...",
        "runtime": 142,
        "letterboxd_url": "https://letterboxd.com/tmdb/278/",
    }
    params = route.calls.last.request.url.params
    assert params["language"] == "tr-TR"
    assert params["append_to_response"] == "credits"


def test_movie_detail_without_director_is_null(client, tmdb_mock):
    payload = {**MOVIE_PAYLOAD, "credits": {"crew": []}, "poster_path": None}
    tmdb_mock.get("/movie/278").mock(return_value=httpx.Response(200, json=payload))
    data = client.get("/api/movie/278").json()
    assert data["director"] is None
    assert data["poster_url"] is None


def test_movie_detail_not_found(client, tmdb_mock):
    tmdb_mock.get("/movie/999999").mock(return_value=httpx.Response(404, json={"status_code": 34}))
    resp = client.get("/api/movie/999999")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "Film bulunamadı."}


# --- TMDBClient doğrudan (async) ---------------------------------------------


async def test_client_auth_error_does_not_leak_key(tmdb_mock):
    secret = "super-secret-key-123"
    tmdb_mock.get("/search/movie").mock(return_value=httpx.Response(401))
    client = TMDBClient(secret)
    try:
        with pytest.raises(TMDBAuthError) as exc_info:
            await client.search_movies("esaretin")
        assert secret not in str(exc_info.value)
        assert secret not in repr(client)
    finally:
        await client.aclose()


async def test_client_network_error_does_not_leak_key(tmdb_mock):
    secret = "super-secret-key-123"
    tmdb_mock.get("/movie/1").mock(side_effect=httpx.ConnectError("boom https://x?api_key=" + secret))
    client = TMDBClient(secret)
    try:
        with pytest.raises(Exception) as exc_info:
            await client.get_movie(1)
        assert secret not in str(exc_info.value)
        assert exc_info.value.__cause__ is None
    finally:
        await client.aclose()


async def test_client_search_cache(tmdb_mock):
    route = tmdb_mock.get("/search/movie").mock(return_value=httpx.Response(200, json=SEARCH_PAYLOAD))
    client = TMDBClient("k")
    try:
        first = await client.search_movies("Esaretin")
        second = await client.search_movies("esaretin ")
        assert first == second
        assert route.call_count == 1
    finally:
        await client.aclose()


async def test_client_not_found(tmdb_mock):
    tmdb_mock.get("/movie/5").mock(return_value=httpx.Response(404))
    client = TMDBClient("k")
    try:
        with pytest.raises(TMDBNotFound):
            await client.get_movie(5)
    finally:
        await client.aclose()
