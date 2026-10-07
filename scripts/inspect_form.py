"""Kuru çalıştırma: günlük formunu doldurur, Save'e ASLA BASMAZ. İlk canlı yazmadan ÖNCE zorunlu kapı.

Kullanım:
  .venv/bin/python scripts/inspect_form.py --tmdb 278 [--date 2026-10-07] [--rating 4.5]
                                           [--liked] [--rewatch] [--review "..."] [--headed]

Çıktı: form alanlarının son durumu (tüm frm-* değerleri), görünen tarih etiketi, uyarılar,
ekran görüntüsü (auth/last-dry-run.png) ve modal HTML'i (auth/last-modal.html, CSRF maskeli).
Sunucu aynı tarayıcı profilini kullanır: önce sunucuyu durdur.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Letterboxd günlük formunu kuru çalıştırmayla doldurur (Save'e basmaz) ve durumunu yazdırır.",
    )
    parser.add_argument("--tmdb", type=int, required=True, help="TMDB film id'si (ör. 278).")
    parser.add_argument("--date", default=None, help="İzleme tarihi YYYY-MM-DD (varsayılan: bugün).")
    parser.add_argument("--rating", type=float, default=None, help="Puan 0.5–5 (0.5 adım). Boş: puansız.")
    parser.add_argument("--liked", action="store_true", help="Beğeni (kalp) işaretli.")
    parser.add_argument("--rewatch", action="store_true", help="Yeniden izleme işaretli.")
    parser.add_argument("--review", default="", help="Yorum metni.")
    parser.add_argument("--headed", action="store_true", help="Tarayıcıyı görünür modda aç (HEADLESS'i geçersiz kılar).")
    return parser.parse_args(argv)


def build_entry(args: argparse.Namespace):
    from pydantic import ValidationError

    from app.models import Entry, LogRequest

    try:
        req = LogRequest(
            tmdb_id=args.tmdb,
            title=f"TMDB {args.tmdb}",
            watched_date=args.date or date.today().isoformat(),
            rating=args.rating,
            liked=args.liked,
            rewatch=args.rewatch,
            review=args.review,
        )
    except ValidationError as exc:
        msgs = "; ".join(str(e.get("msg", "")).removeprefix("Value error, ") for e in exc.errors())
        raise SystemExit(f"Geçersiz argüman: {msgs}") from None
    now = datetime.now(timezone.utc).isoformat()
    return Entry(id=0, created_at=now, updated_at=now, **req.model_dump())


async def run(args: argparse.Namespace) -> int:
    from app.letterboxd import LetterboxdClient, LetterboxdError

    entry = build_entry(args)
    client = LetterboxdClient(headless=False if args.headed else None)
    print(f"Kuru çalıştırma (Save'e basılmayacak): tmdb={entry.tmdb_id} tarih={entry.watched_date} "
          f"puan={entry.rating} beğeni={entry.liked} rewatch={entry.rewatch} headless={client.headless}")
    try:
        result = await client.add_diary_entry(entry, dry_run=True)
    except LetterboxdError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("warnings"):
        print("\nUYARI: Yukarıdaki uyarılar giderilmeden canlı yazma yapma (selectors.py'yi güncelle).")
        return 3
    print("\nForm beklendiği gibi doldu. Ekran görüntüsünü ve modal HTML'ini kontrol et.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    import logging

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nİptal edildi.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
