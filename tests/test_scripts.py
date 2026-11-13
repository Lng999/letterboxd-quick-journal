"""scripts/*.py: --help tarayıcı açmadan çalışır; login.py giriş bilgisi istemez."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("script", ["login.py", "inspect_form.py", "start_browser.py"])
def test_help_runs_without_browser(script):
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), "--help"],
        capture_output=True, text=True, timeout=30, cwd=ROOT,
    )
    assert proc.returncode == 0, proc.stderr
    assert "usage" in proc.stdout


def test_login_script_never_handles_credentials():
    text = (ROOT / "scripts" / "login.py").read_text(encoding="utf-8").lower()
    assert "password" not in text
    assert "fill(" not in text and "type(" not in text
    # Tek izinli geçiş: açıklama yorumu.
    assert text.count("şifre") == 1 and "(şifre istenmez)" in text


def test_start_browser_builds_command_without_launching(monkeypatch):
    monkeypatch.setenv("LETTERBOXD_CDP_URL", "http://localhost:9222")
    monkeypatch.setenv("BRAVE_PATH", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser")
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import importlib

        import start_browser

        importlib.reload(start_browser)
    finally:
        sys.path.pop(0)
    args = start_browser.parse_args([])
    assert args.port == 9222
    profile = Path("/tmp/auth/brave-cdp")
    cmd = start_browser.build_command(args, profile, "https://letterboxd.com/sign-in/")
    assert cmd[0] == "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
    assert "--remote-debugging-port=9222" in cmd
    # str(Path): Windows'ta ayraç "\\" olur; karşılaştırma platformdan bağımsız kalsın.
    assert f"--user-data-dir={profile}" in cmd
    assert cmd[-1] == "https://letterboxd.com/sign-in/"
    assert start_browser._port_from_cdp_url("http://localhost:9333") == 9333
    assert start_browser._port_from_cdp_url("not-a-url") == 9222


def test_inspect_form_build_entry_validates():
    sys.path.insert(0, str(ROOT / "scripts"))
    try:
        import inspect_form
    finally:
        sys.path.pop(0)
    args = inspect_form.parse_args(["--tmdb", "278", "--date", "2026-01-02", "--rating", "4.5", "--liked"])
    entry = inspect_form.build_entry(args)
    assert entry.tmdb_id == 278 and entry.rating == 4.5 and entry.liked is True and entry.rewatch is False
    with pytest.raises(SystemExit):
        inspect_form.build_entry(inspect_form.parse_args(["--tmdb", "278", "--rating", "4.3"]))
