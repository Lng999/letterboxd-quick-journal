"""Kullanıcının GERÇEK Brave tarayıcısını uzak hata ayıklama (CDP) portuyla açar.

Kullanım:  .venv/bin/python scripts/start_browser.py

- Letterboxd Cloudflare "managed challenge" (Turnstile) kullanır; bu doğrulamayı yalnızca GERÇEK
  tarayıcı geçer. Bu yüzden otomasyon, Brave'e CDP ile bağlanıp onun üzerinden çalışır.
- Bu betik Brave'i şu bayraklarla açar:
    --remote-debugging-port=<port>  --user-data-dir=<auth>/brave-cdp
    --no-first-run  --no-default-browser-check
  ve Letterboxd giriş sayfasını yükler.
- Açılan pencerede: Cloudflare'i geç + Letterboxd'a giriş yap. Oturum bu profilde (auth/brave-cdp)
  kalıcıdır; her seferinde yeniden giriş GEREKMEZ.
- Bu betik hiçbir giriş bilgisi istemez/saklamaz. Pencere açık kaldığı sürece uygulama çalışır;
  işin bitince pencereyi kapatmak oturumu silmez (yalnızca CDP erişimini kapatır).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

BRAVE_CDP_PROFILE_DIRNAME = "brave-cdp"
DEFAULT_PORT = 9222


def _port_from_cdp_url(cdp_url: str, fallback: int = DEFAULT_PORT) -> int:
    try:
        port = urlsplit(cdp_url).port
    except ValueError:
        port = None
    return port or fallback


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    from app.config import get_settings

    settings = get_settings()
    default_port = _port_from_cdp_url(settings.cdp_url)
    parser = argparse.ArgumentParser(
        description="Brave'i uzak hata ayıklama portuyla aç (CDP); Cloudflare'i geç + Letterboxd'a giriş yap.",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=default_port,
        help=f"Uzak hata ayıklama portu (varsayılan {default_port}, LETTERBOXD_CDP_URL'den).",
    )
    parser.add_argument(
        "--brave",
        default=settings.brave_path,
        help="Brave çalıştırılabilir dosyasının yolu (varsayılan BRAVE_PATH ayarından).",
    )
    parser.add_argument(
        "--url",
        default=None,
        help="Açılışta yüklenecek adres (varsayılan Letterboxd giriş sayfası).",
    )
    return parser.parse_args(argv)


def build_command(args: argparse.Namespace, user_data_dir: Path, url: str) -> list[str]:
    return [
        args.brave,
        f"--remote-debugging-port={args.port}",
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        url,
    ]


def run(argv: list[str] | None = None) -> int:
    from app import selectors as S
    from app.config import get_settings

    args = parse_args(argv)
    settings = get_settings()
    url = args.url or S.SIGN_IN_URL
    user_data_dir = settings.auth_dir / BRAVE_CDP_PROFILE_DIRNAME
    user_data_dir.mkdir(parents=True, exist_ok=True)

    brave = Path(args.brave)
    if not brave.exists():
        print(
            f"HATA: Brave bulunamadı: {args.brave}\n"
            "Yolu --brave ile ver veya BRAVE_PATH ayarını düzelt.",
            file=sys.stderr,
        )
        return 2

    command = build_command(args, user_data_dir, url)
    try:
        subprocess.Popen(command)  # noqa: S603 — yol kullanıcı ayarı; arka planda çalışır
    except OSError as exc:
        print(f"HATA: Brave başlatılamadı: {exc}", file=sys.stderr)
        return 2

    print(
        "Brave açıldı (CDP portu "
        f"{args.port}).\n"
        "Pencerede: 1) Cloudflare doğrulamasını geç, 2) Letterboxd'a giriş yap.\n"
        "Sonra uygulamayı kullan. Pencereyi açık bırak; otomasyon bu tarayıcıya bağlanır.\n"
        f"Profil (oturum kalıcı): {user_data_dir}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    return run(argv)


if __name__ == "__main__":
    raise SystemExit(main())
