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


def _parse_float(value: str | None, default: float, *, minimum: float = 0.0) -> float:
    try:
        parsed = float(value) if value and value.strip() else default
    except ValueError:
        return default
    return parsed if parsed >= minimum else minimum


def _env_or_default(name: str, default: str) -> str:
    """Env değişkeni tanımlı değilse `default`; tanımlıysa (boş olsa bile) kırpılmış değeri döndürür."""
    value = os.getenv(name)
    return default if value is None else value.strip()


def _resolve_path(value: str | None, default: str) -> Path:
    path = Path((value or "").strip() or default).expanduser()
    if not path.is_absolute():
        path = REPO_ROOT / path
    return path


DEFAULT_CDP_URL = "http://localhost:9222"
DEFAULT_BRAVE_PATH = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"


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
    # Faz 4: kullanıcının GERÇEK Brave tarayıcısına CDP ile bağlan (Cloudflare managed challenge'ı
    # yalnızca gerçek tarayıcı geçiyor). Boş bırakılırsa eski launch_persistent_context yoluna düşülür.
    # repr=False: ileride tokenlı uzak CDP URL'si kullanılır ve Settings loglanırsa token sızmasın.
    cdp_url: str = field(default=DEFAULT_CDP_URL, repr=False)
    brave_path: str = DEFAULT_BRAVE_PATH
    # Kuyruktaki işler (özellikle toplu ekleme) arasında taban bekleme (sn). Siteye nazik davranmak için;
    # işçi bu değerle `value`..`value+1` sn arası rastgele bekler (jitter). Paralel istek YOK, tek tarayıcı.
    batch_delay_seconds: float = 3.0

    @property
    def batch_delay_range(self) -> tuple[float, float]:
        """İşler arası bekleme aralığı (taban, taban+1 sn jitter)."""
        base = max(0.0, self.batch_delay_seconds)
        return (base, base + 1.0)

    @property
    def tmdb_configured(self) -> bool:
        return bool(self.tmdb_api_key)

    @property
    def cdp_enabled(self) -> bool:
        return bool(self.cdp_url)


def get_settings() -> Settings:
    """Ortam değişkenlerinden güncel ayarları üretir (her çağrıda yeniden okur)."""
    return Settings(
        tmdb_api_key=os.getenv("TMDB_API_KEY", "").strip(),
        letterboxd_username=os.getenv("LETTERBOXD_USERNAME", "").strip(),
        headless=_parse_bool(os.getenv("HEADLESS"), True),
        db_path=_resolve_path(os.getenv("DB_PATH"), "journal.db"),
        port=_parse_int(os.getenv("PORT"), 8000),
        auth_dir=_resolve_path(os.getenv("AUTH_DIR"), "auth"),
        # Env değişkeni HİÇ tanımlı değilse varsayılan CDP adresi; boş string olarak tanımlıysa
        # (LETTERBOXD_CDP_URL=) CDP kapatılır ve eski launch yoluna düşülür.
        cdp_url=_env_or_default("LETTERBOXD_CDP_URL", DEFAULT_CDP_URL),
        brave_path=_env_or_default("BRAVE_PATH", DEFAULT_BRAVE_PATH),
        batch_delay_seconds=_parse_float(os.getenv("BATCH_DELAY_SECONDS"), 3.0, minimum=0.0),
    )
