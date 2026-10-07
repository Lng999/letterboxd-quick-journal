"""Uygulama ayarları: .env dosyasından ve ortam değişkenlerinden okunur.

Güvenlik: anahtar değerleri ASLA loglanmaz veya yazdırılmaz.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = REPO_ROOT / ".env"

# Ortamda zaten tanımlı değişkenler .env'den üstündür (override=False).
load_dotenv(ENV_FILE, override=False)

_FALSE_VALUES = {"false", "0", "no", "off", "hayir", "hayır"}


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in _FALSE_VALUES


def _parse_int(value: str | None, default: int) -> int:
    try:
        return int(value) if value and value.strip() else default
    except ValueError:
        return default


def _resolve_path(value: str | None, default: str) -> Path:
    path = Path((value or "").strip() or default).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path


@dataclass(frozen=True)
class Settings:
    # repr=False: anahtar yanlışlıkla loglanırsa bile görünmesin.
    tmdb_api_key: str = field(default="", repr=False)
    letterboxd_username: str = ""
    headless: bool = True
    db_path: Path = REPO_ROOT / "journal.db"
    port: int = 8000
    # Faz 2: tarayıcı profili + oturum dosyaları (git'e GİRMEZ). Testler AUTH_DIR ile geçici klasöre yönlendirir.
    auth_dir: Path = REPO_ROOT / "auth"

    @property
    def tmdb_configured(self) -> bool:
        return bool(self.tmdb_api_key)


def get_settings() -> Settings:
    """Ortam değişkenlerinden güncel ayarları üretir (her çağrıda yeniden okur)."""
    return Settings(
        tmdb_api_key=os.getenv("TMDB_API_KEY", "").strip(),
        letterboxd_username=os.getenv("LETTERBOXD_USERNAME", "").strip(),
        headless=_parse_bool(os.getenv("HEADLESS"), True),
        db_path=_resolve_path(os.getenv("DB_PATH"), "journal.db"),
        port=_parse_int(os.getenv("PORT"), 8000),
        auth_dir=_resolve_path(os.getenv("AUTH_DIR"), "auth"),
    )
