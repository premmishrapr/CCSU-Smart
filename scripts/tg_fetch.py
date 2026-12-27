#!/usr/bin/env python3
"""
CCSU Smart — Safe Telegram PDF Downloader (Telethon)

Pulls ONLY `.pdf` question papers from a CCSU Telegram channel/group directly
into `inbox_pdfs/` so you can run `python scripts/auto_magic.py` right afterward.

Usage examples:
    python scripts/tg_fetch.py --channel @ccsu_papers
    python scripts/tg_fetch.py --channel @ccsu_papers --limit 25 --filter BALLB
    python scripts/tg_fetch.py --channel -1001234567890 --filter "LLB,2024"
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_ROOT / "inbox_pdfs"
PROCESSED_DIR = PROJECT_ROOT / "processed_pdfs"
DEFAULT_LIMIT = 30
DEFAULT_DELAY_SECONDS = 1.5
MAX_AUTO_FLOOD_WAIT_SECONDS = 300
DEFAULT_SESSION_NAME = "ccsu_smart_tg"


def ensure_directories() -> None:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tg_fetch.py",
        description=(
            "Download ONLY .pdf question papers from a Telegram channel/group "
            "directly into inbox_pdfs/ with duplicate skipping and FloodWait handling."
        ),
    )
    parser.add_argument(
        "--channel",
        required=True,
        help="Telegram channel username (e.g., @ccsu_papers), invite link (t.me/+...), or numeric chat ID.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=DEFAULT_LIMIT,
        help=f"Maximum number of PDFs to download in one run (default: {DEFAULT_LIMIT}).",
    )
    parser.add_argument(
        "--filter",
        dest="keyword_filter",
        default=None,
        help="Optional case-insensitive keyword filter matching filename or caption (comma-separated allowed, e.g., 'BALLB' or 'LLB,2024').",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Delay in seconds between downloads (default: {DEFAULT_DELAY_SECONDS}).",
    )
    parser.add_argument(
        "--scan-limit",
        type=int,
        default=None,
        help="Optional max number of recent messages to scan (default: auto, up to 1000).",
    )
    parser.add_argument(
        "--session-name",
        default=DEFAULT_SESSION_NAME,
        help=f"Local Telegram session file stem (gitignored; default: {DEFAULT_SESSION_NAME}).",
    )
    return parser


def load_telegram_credentials() -> tuple[int, str]:
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None

    if load_dotenv is not None:
        load_dotenv(PROJECT_ROOT / ".env")
        load_dotenv(Path(__file__).resolve().parent / ".env")

    raw_id = os.environ.get("TG_API_ID", "").strip()
    api_hash = os.environ.get("TG_API_HASH", "").strip()

    if not raw_id or raw_id in {"your_telegram_api_id", "your_api_id"}:
        raise EnvironmentError(
            "TG_API_ID is missing in .env. Get your API ID & Hash from https://my.telegram.org."
        )
    if not api_hash or api_hash in {"your_telegram_api_hash", "your_api_hash"}:
        raise EnvironmentError(
            "TG_API_HASH is missing in .env. Get your API ID & Hash from https://my.telegram.org."
        )
    try:
        api_id = int(raw_id)
    except ValueError as exc:
        raise ValueError("TG_API_ID must be a numeric integer in .env.") from exc

    return api_id, api_hash


def sanitize_pdf_filename(raw_name: str, msg_id: int) -> str:
    """Sanitizes a Telegram filename safely for Windows/POSIX while enforcing .pdf extension."""
    base = Path(str(raw_name or "").replace("\\", "/")).name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base)
    base = base.strip(" .")
    if not base:
        base = f"tg_paper_{msg_id}.pdf"
    if not base.lower().endswith(".pdf"):
        base = f"{base}.pdf"
    # Guard against overly long filenames
    if len(base) > 160:
        stem = base[:-4][:148].rstrip(" _.")
        base = f"{stem}_{msg_id}.pdf"
    return base


def extract_pdf_filename(message: Any) -> str | None:
    """Returns sanitized PDF filename if message contains a PDF document, else None."""
    doc = getattr(message, "document", None)
    if doc is None:
        return None

    raw_name: str | None = None
    for attr in getattr(doc, "attributes", None) or []:
        fname = getattr(attr, "file_name", None)
        if fname:
            raw_name = str(fname)
            break

    mime_type = str(getattr(doc, "mime_type", "") or "").lower()
    if raw_name:
        if not raw_name.strip().lower().endswith(".pdf"):
            return None
        return sanitize_pdf_filename(raw_name, message.id)

    if mime_type == "application/pdf":
        return f"tg_paper_{message.id}.pdf"
    return None


def parse_keywords(raw_filter: str | None) -> list[str]:
    if not raw_filter:
        return []
    return [part.strip().lower() for part in str(raw_filter).split(",") if part.strip()]


def matches_filter(filename: str, caption: str, keywords: list[str]) -> bool:
    if not keywords:
        return True
    haystack = f"{filename}\n{caption or ''}".lower()
    return any(kw in haystack for kw in keywords)


def build_existing_index(*folders: Path) -> set[str]:
    existing: set[str] = set()
    for folder in folders:
        if not folder.exists():
            continue
        for item in folder.iterdir():
            if item.is_file():
                existing.add(item.name.lower())
    return existing


def parse_channel_input(raw_channel: str) -> tuple[str, Any]:
    """Classifies channel input as ('id', int), ('invite', hash), or ('username', str)."""
    value = str(raw_channel or "").strip()
    if re.fullmatch(r"-?\d+", value):
        return ("id", int(value))

    invite_match = re.search(r"t\.me/(?:\+|joinchat/)([A-Za-z0-9_-]+)", value, flags=re.IGNORECASE)
    if invite_match:
        return ("invite", invite_match.group(1))

    url_match = re.search(r"t\.me/([A-Za-z0-9_]+)", value, flags=re.IGNORECASE)
    if url_match:
        return ("username", url_match.group(1))

    return ("username", value.lstrip("@"))


async def resolve_entity(client: Any, raw_channel: str) -> Any:
    from telethon.tl.functions.messages import CheckChatInviteRequest
    from telethon.tl.types import ChatInviteAlready

    kind, target = parse_channel_input(raw_channel)
    if kind == "invite":
        result = await client(CheckChatInviteRequest(target))
        if isinstance(result, ChatInviteAlready):
            return result.chat
        raise RuntimeError(
            "You haven't joined that private invite link yet. Open it in Telegram once to join, "
            "then re-run `tg_fetch.py` with the same link or chat ID."
        )
    return await client.get_entity(target)


async def fetch_pdfs(args: argparse.Namespace) -> int:
    from telethon import TelegramClient
    from telethon.errors import FloodWaitError, RPCError

    if args.limit < 1:
        raise ValueError("--limit must be at least 1.")

    api_id, api_hash = load_telegram_credentials()
    ensure_directories()

    keywords = parse_keywords(args.keyword_filter)
    existing_names = build_existing_index(INBOX_DIR, PROCESSED_DIR)
    session_path = str(PROJECT_ROOT / args.session_name)
    scan_limit = args.scan_limit if args.scan_limit is not None else max(300, min(1000, args.limit * 20))
    delay = max(0.0, float(args.delay))

    stats = {
        "scanned": 0,
        "downloaded": 0,
        "skipped_existing": 0,
        "skipped_filter": 0,
        "skipped_non_pdf": 0,
        "errors": 0,
    }
    downloaded_files: list[str] = []

    print(f"[INFO] Starting Telegram client (session: {args.session_name}.session — gitignored)")
    async with TelegramClient(session_path, api_id, api_hash) as client:
        entity = await resolve_entity(client, args.channel)
        title = getattr(entity, "title", None) or getattr(entity, "username", None) or str(args.channel)
        print(f"[INFO] Connected to: {title}")
        print(
            f"[INFO] Fetching up to {args.limit} PDF(s) "
            f"(scanning up to {scan_limit} recent messages"
            f"{', filter=' + repr(args.keyword_filter) if keywords else ''})..."
        )

        async for message in client.iter_messages(entity, limit=scan_limit):
            if stats["downloaded"] >= args.limit:
                break

            stats["scanned"] += 1
            if not getattr(message, "document", None):
                continue

            filename = extract_pdf_filename(message)
            if not filename:
                stats["skipped_non_pdf"] += 1
                continue

            caption = getattr(message, "message", "") or ""
            if not matches_filter(filename, caption, keywords):
                stats["skipped_filter"] += 1
                continue

            if filename.lower() in existing_names:
                print(f"  [skip-exists] {filename}")
                stats["skipped_existing"] += 1
                continue

            dest_path = INBOX_DIR / filename
            part_path = INBOX_DIR / f".{filename}.part"

            attempt = 0
            while attempt < 2:
                attempt += 1
                try:
                    print(f"  [{stats['downloaded'] + 1}/{args.limit}] Downloading {filename} ...")
                    saved = await client.download_media(message, file=str(part_path))
                    if not saved or not Path(saved).exists():
                        raise RuntimeError("Download returned empty file.")
                    Path(saved).replace(dest_path)
                    existing_names.add(filename.lower())
                    stats["downloaded"] += 1
                    downloaded_files.append(filename)
                    size_kb = dest_path.stat().st_size / 1024
                    print(f"    [OK] Saved ({size_kb:.1f} KB) -> inbox_pdfs/{filename}")
                    if stats["downloaded"] < args.limit and delay > 0:
                        await asyncio.sleep(delay)
                    break
                except FloodWaitError as fw:
                    if part_path.exists():
                        part_path.unlink(missing_ok=True)
                    wait_s = int(getattr(fw, "seconds", 0)) + 1
                    if wait_s > MAX_AUTO_FLOOD_WAIT_SECONDS or attempt >= 2:
                        print(
                            f"    [FLOOD WAIT] Telegram asked to wait {wait_s}s. "
                            "Stopping cleanly — re-run later to resume!",
                            file=sys.stderr,
                        )
                        print_summary(stats, downloaded_files)
                        return 0
                    print(f"    [FLOOD WAIT] Sleeping {wait_s}s before retrying {filename}...")
                    await asyncio.sleep(wait_s)
                except (RPCError, OSError, RuntimeError) as exc:
                    if part_path.exists():
                        part_path.unlink(missing_ok=True)
                    print(f"    [ERROR] Failed {filename}: {exc}", file=sys.stderr)
                    stats["errors"] += 1
                    break

    print_summary(stats, downloaded_files)
    return 0 if stats["errors"] == 0 else 1


def print_summary(stats: dict[str, int], downloaded_files: list[str]) -> None:
    print("\n================ Telegram Fetch Summary ================")
    print(f"  Messages scanned      : {stats['scanned']}")
    print(f"  PDFs downloaded       : {stats['downloaded']}")
    print(f"  Skipped (already have): {stats['skipped_existing']}")
    print(f"  Skipped (filter miss) : {stats['skipped_filter']}")
    print(f"  Skipped (non-PDF doc) : {stats['skipped_non_pdf']}")
    print(f"  Errors                : {stats['errors']}")
    print(f"  Output folder         : {INBOX_DIR}")
    if downloaded_files:
        print("\n  Next step:")
        print("    python scripts/auto_magic.py --deploy")
    print("========================================================")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return asyncio.run(fetch_pdfs(args))
    except KeyboardInterrupt:
        print("\n[INTERRUPTED] Stopped by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
