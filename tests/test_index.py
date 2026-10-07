"""GET / : index.html varsa dosya, yoksa çökmeden 404 JSON."""

from __future__ import annotations

import app.main as main


def test_index_missing_returns_404_json(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "INDEX_HTML", tmp_path / "yok.html")
    resp = client.get("/")
    assert resp.status_code == 404
    assert "index.html" in resp.json()["detail"]


def test_index_serves_file(client, monkeypatch, tmp_path):
    page = tmp_path / "index.html"
    page.write_text("<!doctype html><title>Test</title>", encoding="utf-8")
    monkeypatch.setattr(main, "INDEX_HTML", page)
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "<title>Test</title>" in resp.text
