"""Letterboxd'a ELLE giriş yap; oturum kalıcı tarayıcı profiline ve auth/ dosyalarına kaydedilir.

Kullanım:  .venv/bin/python scripts/login.py [--timeout 600]

- Görünür (headed) Chromium açılır; kullanıcı giriş işlemini KENDİSİ yapar.
- Bu betik hiçbir giriş bilgisi istemez, saklamaz veya forma yazmaz (şifre istenmez).
- Giriş, sayfadaki window.person.loggedIn ile 2 sn aralıkla YEREL olarak algılanır (siteye ek istek atılmaz).
- Algılanınca: auth/storage_state.json + auth/session_meta.json (0600) yazılır. Çerez DEĞERLERİ ekrana basılmaz.
- Sunucu (uvicorn) aynı profili kullanır: bu betiği çalıştırmadan önce sunucuyu durdur.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

POLL_SECONDS = 2.0


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Görünür tarayıcıda Letterboxd'a elle giriş yap; oturum auth/ altına kaydedilir.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="Girişin algılanması için en fazla bekleme (saniye, varsayılan 600 = 10 dk).",
    )
    return parser.parse_args(argv)


async def _logged_in_username(context) -> tuple[bool, str | None]:
    from app import selectors as S

    for page in reversed(context.pages):
        try:
            person = await page.evaluate(S.JS_PERSON)
        except Exception:
            continue  # sayfa geçişi sırasında bağlam yok olabilir
        if person and person.get("loggedIn"):
            return True, person.get("username") or None
    return False, None


async def run(timeout: int) -> int:
    from playwright.async_api import Error as PlaywrightError
    from playwright.async_api import async_playwright

    from app import selectors as S
    from app.letterboxd import LetterboxdClient, LetterboxdError, save_session_files

    client = LetterboxdClient(headless=False)
    print("Tarayıcıda Letterboxd'a kendin giriş yap. Giriş algılanınca otomatik kaydedilecek; "
          f"en fazla {max(1, timeout // 60)} dk.")
    async with async_playwright() as pw:
        try:
            context = await client.launch_context(pw, headless=False)
        except LetterboxdError as exc:
            print(f"HATA: {exc}", file=sys.stderr)
            return 2
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            try:
                await page.goto(S.SIGN_IN_URL, wait_until="domcontentloaded", timeout=60_000)
            except PlaywrightError:
                print("Giriş sayfası yüklenemedi; tarayıcıda adresi elle açabilirsin.", file=sys.stderr)

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                if not context.pages:
                    print("Tarayıcı kapatıldı; oturum kaydedilmedi.", file=sys.stderr)
                    return 1
                ok, username = await _logged_in_username(context)
                if ok:
                    await asyncio.sleep(POLL_SECONDS)  # çerezlerin yerleşmesi için kısa bekleme
                    await save_session_files(context, client.auth_dir, username)
                    print(f"Oturum kaydedildi: kullanıcı adı {username or '(okunamadı)'}")
                    return 0
                await asyncio.sleep(POLL_SECONDS)
            print("Süre doldu; giriş algılanmadı. Tekrar çalıştır (gerekirse --timeout ile süreyi artır).",
                  file=sys.stderr)
            return 1
        finally:
            try:
                await context.close()
            except Exception:
                pass


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        return asyncio.run(run(args.timeout))
    except KeyboardInterrupt:
        print("\nİptal edildi; oturum kaydedilmedi.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
