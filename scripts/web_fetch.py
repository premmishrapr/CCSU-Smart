#!/usr/bin/env python3
"""
CCSU Smart — Polite, Resumable Past-Year Question Paper PDF Scraper

Traverses a CCSU papers website (such as https://ccsustudy.com) politely:
  Course -> Semester/Listing -> Subject Paper Page -> Direct `.pdf` link

Downloads up to the latest N papers per subject directly into `inbox_pdfs/`
with clean filenames (`<COURSE>_<CODE>_<YEAR>.pdf`), skips duplicates already in
`inbox_pdfs/` or `processed_pdfs/`, and tracks completed subjects in
`scripts/fetch_state.json` (gitignored) so future runs resume automatically.

Usage examples:
    python scripts/web_fetch.py --url https://ccsustudy.com --course BALLB
    python scripts/web_fetch.py --url https://ccsustudy.com --course LLB --max-per-subject 5 --limit-subjects 10
    python scripts/web_fetch.py --url https://ccsustudy.com --course BCOM --dry-run
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_ROOT / "inbox_pdfs"
PROCESSED_DIR = PROJECT_ROOT / "processed_pdfs"
STATE_PATH = Path(__file__).resolve().parent / "fetch_state.json"

DEFAULT_MAX_PER_SUBJECT = 5
DEFAULT_LIMIT_SUBJECTS = 10
DEFAULT_DELAY_SECONDS = 2.5
MAX_RETRIES = 3

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

SKIP_LINK_SUBSTRINGS = (
    "/answer/",
    "/syllabus",
    "/contact",
    "/about",
    "/privacy",
    "/terms",
    "/disclaimer",
    "/login",
    "/register",
    "whatsapp",
    "telegram",
    "t.me/",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "mailto:",
    "javascript:",
    "tel:",
)

MONTH_MAP = {
    "jan": 1, "january": 1,
    "feb": 2, "february": 2,
    "mar": 3, "march": 3,
    "apr": 4, "april": 4,
    "may": 5,
    "jun": 6, "june": 6,
    "jul": 7, "july": 7,
    "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10,
    "nov": 11, "november": 11,
    "dec": 12, "december": 12,
}


def ensure_directories() -> None:
    INBOX_DIR.mkdir(parents=True, exist_ok=True)
    PROCESSED_DIR.mkdir(parents=True, exist_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="web_fetch.py",
        description=(
            "Polite, resumable scraper to download up to the latest past-year "
            "CCSU question paper PDFs per subject into inbox_pdfs/."
        ),
    )
    parser.add_argument(
        "--url",
        required=True,
        help="Base URL of the CCSU papers website (e.g., https://ccsustudy.com).",
    )
    parser.add_argument(
        "--course",
        default=None,
        help="Optional course filter name/slug (e.g., BALLB, LLB, BCOM, BA, BSC, BCA, BBA, BED).",
    )
    parser.add_argument(
        "--parity",
        choices=("odd", "even", "all"),
        default="all",
        help="Filter subjects by semester parity: odd (Sem 1,3,5,7,9), even (Sem 2,4,6,8,10), or all (default: all).",
    )
    parser.add_argument(
        "--max-per-subject",
        type=int,
        default=DEFAULT_MAX_PER_SUBJECT,
        help=f"Maximum latest PDFs to download per subject (default: {DEFAULT_MAX_PER_SUBJECT}).",
    )
    parser.add_argument(
        "--limit-subjects",
        type=int,
        default=DEFAULT_LIMIT_SUBJECTS,
        help=f"Maximum subjects to process in a single run (default: {DEFAULT_LIMIT_SUBJECTS}).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY_SECONDS,
        help=f"Polite delay in seconds between HTTP requests (default: {DEFAULT_DELAY_SECONDS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List discovered subjects & planned filenames without downloading PDFs or modifying state.",
    )
    parser.add_argument(
        "--reset-state",
        action="store_true",
        help="Clear completed subjects in scripts/fetch_state.json for this run.",
    )
    return parser


def normalize_course_token(raw: str | None) -> str:
    if not raw:
        return ""
    return re.sub(r"[^a-z0-9]+", "", str(raw).lower())


def sanitize_filename_part(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9-]+", "-", str(raw or "").strip().upper()).strip("-")
    return re.sub(r"-{2,}", "-", cleaned) or "UNKNOWN"


def extract_year_and_month(text: str) -> tuple[int, int]:
    """Extracts (year, month) from a URL slug or label; returns (0, 0) if absent."""
    lower = str(text or "").lower()
    years = re.findall(r"(?<!\d)(20[1-3]\d)(?!\d)", lower)
    year = int(years[-1]) if years else 0

    month = 0
    for token in re.findall(r"[a-z]+", lower):
        if token in MONTH_MAP:
            month = MONTH_MAP[token]
    return year, month


def detect_criminal_law_group(text: str) -> str | None:
    """Returns canonical grouping token for IPC/BNS, CrPC/BNSS, or IEA/BSA slugs."""
    lower = str(text or "").lower()
    if any(t in lower for t in ("bnss", "bharatiya-nagarik", "bhartiya-nagrik", "criminal-procedure", "crpc", "law-of-crime-ii", "law-of-crime-2")):
        return "BNSS-CRPC"
    if any(t in lower for t in ("bsa", "bharatiya-sakshya", "bhartiya-sakshya", "law-of-evidence", "evidence-act", "indian-evidence")):
        return "BSA-IEA"
    if any(t in lower for t in ("bns", "bharatiya-nyaya", "bhartiya-nyaya", "indian-penal-code", "penal-code", "law-of-crimes", "law-of-crime-i", "law-of-crime-1")):
        return "BNS-IPC"
    return None


def extract_semester_from_text(text: str) -> int | None:
    """Extracts semester integer (1..10) from a URL slug or link label."""
    s = str(text or "").lower()
    patterns = (
        r"(?:^|[^a-z0-9])(\d{1,2})(?:st|nd|rd|th)?[-_\s]?sem(?:ester)?(?=$|[^a-z0-9])",
        r"(?:^|[^a-z0-9])sem(?:ester)?[-_\s]?(\d{1,2})(?=$|[^a-z0-9])",
    )
    for pat in patterns:
        m = re.search(pat, s)
        if m:
            val = int(m.group(1))
            if 1 <= val <= 10:
                return val
    return None


def infer_subject_semester(
    url: str,
    code: str = "",
    label: str = "",
    course: str = "",
) -> int | None:
    """
    Infers CCSU semester (1..10) from URL slug, link label, canonical course-prefixed code
    (e.g., BL-10xx/30xx/50xx/70xx/90xx, K-10xx/30xx/50xx, 3-digit K-101/BL-301),
    or canonical BALLB criminal-law bucket. Never guesses from arbitrary NS-/NP- paper series codes.
    """
    stem = Path(urlparse(url).path).stem.lower()
    sem = extract_semester_from_text(stem) or extract_semester_from_text(label)
    if sem is not None:
        return sem

    course_norm = normalize_course_token(course or infer_course_from_url(url))
    crim = detect_criminal_law_group(stem)
    if course_norm == "ballb" and crim:
        return 9 if crim in ("BNSS-CRPC", "BSA-IEA") else 6

    code_up = str(code or "").strip().upper()
    # Explicit course-prefixed codes only (BL/BCL/K/BBA/BCA) — never guess from NS-/NP- or bare 4-digit series codes like 2093.
    m10 = re.fullmatch(r"(?:BL|BCL|K|BBA|BCA)-?(10)0\d{2}[A-D]?", code_up)
    if m10:
        return 10
    m4 = re.fullmatch(r"(?:BL|BCL|K|BBA|BCA)-?([1-9])0\d{2}[A-D]?", code_up)
    if m4:
        return int(m4.group(1))
    m3 = re.fullmatch(r"(?:BL|BCL|K|BBA|BCA)-?([1-9])0[1-9][A-D]?", code_up)
    if m3:
        return int(m3.group(1))
    # Bare 3-digit old-course code (e.g., 103 -> Sem 1, 301 -> Sem 3, 704A -> Sem 7)
    mb3 = re.fullmatch(r"([1-9])0[1-9][A-D]?", code_up)
    if mb3:
        return int(mb3.group(1))
    return None


def matches_parity(semester: int | None, parity: str) -> bool:
    if parity == "all":
        return True
    if semester is None:
        return False
    if parity == "odd":
        return semester % 2 == 1
    if parity == "even":
        return semester % 2 == 0
    return True


def extract_semester_and_core_title(stem: str) -> tuple[int | None, str]:
    """Extracts semester number and a normalized subject title slug for cross-code grouping."""
    s = stem.lower()
    sem = extract_semester_from_text(s)

    # Strip leading course/semester tokens
    cleaned = re.sub(
        r"^(?:(?:ccsu|ballb|bcomllb|llb|bcom|bsc|bca|bba|ba|bed|b-ed|mcom|msc|mba|mca|llm|med|law|ag|cs)[-_]+)+",
        "",
        s,
    )
    cleaned = re.sub(r"^(?:\d{1,2}[-_]?sem(?:ester)?[-_]+(?:law[-_]+)?)+", "", cleaned)
    # Strip trailing date, session, and paper code (including optional letter suffix like -ns-3439-a)
    cleaned = re.sub(
        r"(?:[-_]+(?:cv\d+|new|old|rev|set[-_][a-z0-9]|jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december|19\d{2}|20\d{2}))+$",
        "",
        cleaned,
    )
    cleaned = re.sub(r"[-_]+(?:[a-z]{1,4}[-_]?\d{3,6}(?:[-_]?[a-z])?|\d{3,6}(?:[-_]?[a-z])?|n|o)$", "", cleaned)
    cleaned = re.sub(r"\b(?:general|principles?|principal|and|of|the|in|to|for|with|on)\b", "", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    cleaned = re.sub(r"-{2,}", "-", cleaned)
    return sem, cleaned


def _significant_title_tokens(core_title: str) -> set[str]:
    stop = {"law", "paper", "part", "sem", "indian", "modern", "ancient", "basic", "intro", "minor", "major"}
    toks = {t for t in core_title.split("-") if len(t) >= 3 and not t.isdigit()}
    return (toks - stop) or toks


COURSE_DEFAULT_PREFIX = {
    "BALLB": "BL",
    "LLB": "K",
    "BCOM": "C",
    "B.COM": "C",
    "BSC": "B",
    "B.SC": "B",
    "BA": "A",
    "BCA": "BCA",
    "BBA": "BBA",
    "BED": "E",
    "B.ED": "E",
}


def canonicalize_subject_code(raw_code: str, course: str = "BALLB") -> str:
    """
    Normalizes CCSU Old Course 3-digit codes (e.g., `301`, `103`, `704A`, `BL-502`, `K-101`)
    to canonical New Course 4-digit codes (`BL-3001`, `BL-1003`, `BL-7004A`, `BL-5002`, `K-1001`).
    Only expands middle zero (`^[1-9]0[1-9]$`) so genuinely different codes like `310` vs `3001`
    are NEVER merged.
    """
    cleaned = re.sub(r"[^A-Za-z0-9-]+", "-", str(raw_code or "").strip().upper()).strip("-")
    if not cleaned:
        return "UNKNOWN"
    course_up = re.sub(r"[^A-Z0-9.]+", "", str(course or "BALLB").strip().upper())
    default_prefix = COURSE_DEFAULT_PREFIX.get(course_up, re.sub(r"[^A-Z0-9]+", "", course_up) or "CCSU")

    # Handle compound filenames/codes like 101-BCL-1001, 304-BCL3004, 305-BCL-3005
    compound_m = re.fullmatch(r"(\d{3,4}[A-D]?)-([A-Z]+)-?(\d{3,4}[A-D]?)", cleaned)
    if compound_m:
        part_prefix, part_digits = compound_m.group(2), compound_m.group(3)
        if course_up == "BALLB" and part_prefix == "BCL":
            part_prefix = "BL"
        cleaned = f"{part_prefix}-{part_digits}"

    # Match prefixed code e.g. BL-301, BL-3001, K-101, BL-704A, NS-3344
    m = re.fullmatch(r"([A-Z]{1,4})-?(\d{3,5})([A-D]?)", cleaned)
    if m:
        prefix, digits, suffix = m.group(1), m.group(2), m.group(3)
        if course_up == "BALLB" and prefix == "BCL":
            prefix = "BL"
        # Expand 3-digit <sem>0<num> (e.g. 301 -> 3001, 704A -> 7004A); NEVER alter 310, 3344, etc.
        if len(digits) == 3 and re.fullmatch(r"[1-9]0[1-9]", digits):
            digits = f"{digits[0]}00{digits[2]}"
        return f"{prefix}-{digits}{suffix}"

    # Match bare numeric code e.g. 301, 103, 704A, 3001
    nm = re.fullmatch(r"(\d{3,4})([A-D]?)", cleaned)
    if nm:
        digits, suffix = nm.group(1), nm.group(2)
        if len(digits) == 3 and re.fullmatch(r"[1-9]0[1-9]", digits):
            digits = f"{digits[0]}00{digits[2]}"
            return f"{default_prefix}-{digits}{suffix}"
        if len(digits) == 4 and re.fullmatch(r"[1-9]00[1-9]|[1-9]0[1-9]\d", digits):
            return f"{default_prefix}-{digits}{suffix}"
    return cleaned


def extract_subject_code_and_slug(url: str, course_hint: str) -> tuple[str, str]:
    """
    Parses a paper URL/slug into (file_code, grouping_subject_key):
      - Keeps optional paper letter suffixes intact (`NS-3439-A` -> `NS-3439A`, distinct from `NS-3439`).
      - Unifies old/new Indian criminal laws (`BNSS/CrPC`, `BSA/IEA`, `BNS/IPC`).
      - Includes semester in non-criminal keys so reused codes across semesters never collide.
    """
    path = urlparse(url).path
    stem = Path(path).stem.lower()
    exam_year, _ = extract_year_and_month(stem)
    sem, _ = extract_semester_and_core_title(stem)

    # Strip trailing date / exam session tokens without eating a 4-digit numeric paper code like 2093.
    core = stem
    if exam_year:
        core = re.sub(rf"[-_]{exam_year}$", "", core)
    core = re.sub(
        r"(?:[-_](?:cv\d+|n|o|new|old|rev|set[-_][a-z0-9]|jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august|september|october|november|december))+$",
        "",
        core,
    )
    if not core:
        core = stem

    # Pattern 1: explicit university alphanumeric code like ns-3439-a, ns-3347, np-3401, o-3403, bl-9002
    code_matches = re.findall(r"(?:^|[-_])([a-z]{1,4}[-_]?\d{3,5}(?:[-_][a-z])?|[a-z]{1,4}[-_]?\d{3,5}[a-z]?)(?=$|[-_])", core)
    filtered_codes = [
        m for m in code_matches
        if not re.match(r"^(?:sem|year|yr|set|act|code|law|bill|rule|part|cv|jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[-_]?\d+", m)
        and not (exam_year and re.search(rf"{exam_year}$", m))
        and not re.fullmatch(r"[a-z][-_]?(?:19|20)\d{2}", m)
    ]
    if filtered_codes:
        raw_code = filtered_codes[-1].replace("_", "-")
        # Strip trailing "-n" / "-o" old/new single-char flag only when NOT an elective "-a"/"-b"/"-c"
        raw_code = re.sub(r"[-_](?:n|o)$", "", raw_code)
        # Compact optional paper suffix like ns-3439-a -> NS-3439A
        opt_m = re.fullmatch(r"([a-z]+)[-_]?(\d{3,5})[-_]([a-d])", raw_code)
        if opt_m:
            raw_code = f"{opt_m.group(1)}-{opt_m.group(2)}{opt_m.group(3)}"
        elif re.fullmatch(r"[a-z]+\d+[a-z]?", raw_code):
            raw_code = re.sub(r"^([a-z]+)(\d+[a-z]?)$", r"\1-\2", raw_code)
        code = sanitize_filename_part(raw_code)
    else:
        # Pattern 2: standalone 4-6 digit numeric paper code from core
        nums = [n for n in re.findall(r"(?<!\d)(\d{4,6})(?!\d)", core) if int(n) != exam_year]
        if nums:
            code = sanitize_filename_part(nums[-1])
        else:
            code = sanitize_filename_part(core.strip("-_")[:40] or "PAPER")

    course_part = sanitize_filename_part(course_hint or infer_course_from_url(url) or "CCSU")

    # Canonical grouping for old/new Indian criminal laws (unites CrPC/BNSS, IEA/BSA, IPC/BNS)
    crim_key = detect_criminal_law_group(core)
    if crim_key:
        return code, f"{course_part}_{crim_key}"

    # Normalize Old Course 3-digit codes (301/BL-301 -> BL-3001, 103 -> BL-1003, K-101 -> K-1001)
    # without altering 4-digit printed university paper codes like NS-3344 / NP-3447 / 2093.
    canon_code = canonicalize_subject_code(code, course=course_part)
    sem_tag = f"S{sem}_" if sem is not None else ""
    return code, f"{course_part}_{sem_tag}{canon_code}"


def _numeric_code_part(code: str) -> str:
    m = re.search(r"(\d{3,6}[A-D]?)$", code.upper())
    return m.group(1) if m else ""


def consolidate_subject_groups(entries: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """
    Groups entries smartly across years without colliding reused codes:
      1. Canonical criminal law buckets (`BNSS-CRPC`, `BSA-IEA`, `BNS-IPC`) stay united.
      2. Merges groups sharing the same `(course, sem, normalized_core_title)` (e.g., `NS-3438` + `NP-3447`).
      3. Merges groups sharing `(course, sem, numeric_code_with_suffix)` ONLY when titles share at least
         one meaningful keyword (so `NS-3439` History + `NP-3439` History merge, while `NS-3447` Muslim Law
         and `NP-3447` Environmental Law stay cleanly separated).
    """
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in entries:
        grouped[item["subject_key"]].append(item)

    ordered_by_recency = sorted(
        grouped.keys(),
        key=lambda k: (
            max((p["year"] for p in grouped[k] if p["year"] > 0), default=0),
            sum(1 for p in grouped[k] if p["year"] >= 2020),
            len(grouped[k]),
        ),
        reverse=True,
    )

    merged: dict[str, list[dict[str, Any]]] = defaultdict(list)
    title_to_key: dict[tuple[str, int, str], str] = {}
    num_to_candidates: dict[tuple[str, int, str], list[tuple[str, set[str]]]] = defaultdict(list)

    for skey in ordered_by_recency:
        items = grouped[skey]
        if any(skey.endswith(f"_{ck}") for ck in ("BNSS-CRPC", "BSA-IEA", "BNS-IPC")):
            merged[skey].extend(items)
            continue

        sample = items[0]
        sem, core_title = extract_semester_and_core_title(Path(urlparse(sample["url"]).path).stem)
        toks = _significant_title_tokens(core_title)
        num_core = _numeric_code_part(sample["code"])

        target_key: str | None = None
        if sem is not None and core_title and len(core_title) >= 5:
            sig = (sample["course"], sem, core_title)
            if sig in title_to_key:
                target_key = title_to_key[sig]

        if target_key is None and sem is not None and num_core:
            for existing_key, existing_toks in num_to_candidates[(sample["course"], sem, num_core)]:
                if toks & existing_toks:
                    target_key = existing_key
                    break

        if target_key is not None:
            merged[target_key].extend(items)
        else:
            merged[skey].extend(items)
            if sem is not None and core_title and len(core_title) >= 5:
                title_to_key[(sample["course"], sem, core_title)] = skey
            if sem is not None and num_core:
                num_to_candidates[(sample["course"], sem, num_core)].append((skey, toks))

    return merged


def subject_priority_key(subject_key: str, papers: list[dict[str, Any]]) -> tuple[int, int, int, str]:
    """
    Sort pending subjects newest-first:
      1) Highest available paper year descending (e.g. 2026, 2025, 2024...)
      2) Count of recent papers from 2020–2026+ descending
      3) Total paper count descending
      4) Subject key alphabetical ascending (stable tie-breaker)
    """
    max_year = max((p["year"] for p in papers if p["year"] > 0), default=0)
    recent_count = sum(1 for p in papers if p["year"] >= 2020)
    return (-max_year, -recent_count, -len(papers), subject_key)


def infer_course_from_url(url: str) -> str:
    stem = Path(urlparse(url).path).stem.lower()
    known = [
        ("bcomllb", "BCOMLLB"),
        ("ballb", "BALLB"),
        ("babed", "BABED"),
        ("beled", "BELED"),
        ("b-ed", "BED"),
        ("bed", "BED"),
        ("llb", "LLB"),
        ("bcom", "BCOM"),
        ("bsc", "BSC"),
        ("bca", "BCA"),
        ("bba", "BBA"),
        ("bjmc", "BJMC"),
        ("mcom", "MCOM"),
        ("msc", "MSC"),
        ("mba", "MBA"),
        ("mca", "MCA"),
        ("llm", "LLM"),
        ("med", "MED"),
        ("ba", "BA"),
        ("ma", "MA"),
    ]
    for prefix, label in known:
        if stem.startswith(prefix + "-") or f"-{prefix}-" in stem or stem.startswith(f"ccsu-{prefix}"):
            return label
    return "CCSU"


def build_clean_pdf_filename(course: str, code: str, year: int, month: int, reserved: set[str]) -> str:
    c_part = sanitize_filename_part(course or "CCSU")
    code_part = sanitize_filename_part(code or "PAPER")
    yr_part = str(year) if year else "UNKNOWN"
    base_name = f"{c_part}_{code_part}_{yr_part}.pdf"
    if base_name.lower() not in reserved:
        return base_name

    # If multiple exam sessions share the same year (e.g., June vs Dec), disambiguate cleanly.
    if month:
        alt_name = f"{c_part}_{code_part}_{yr_part}_M{month:02d}.pdf"
        if alt_name.lower() not in reserved:
            return alt_name

    idx = 2
    while True:
        candidate = f"{c_part}_{code_part}_{yr_part}_{idx}.pdf"
        if candidate.lower() not in reserved:
            return candidate
        idx += 1


def build_existing_index(*folders: Path) -> set[str]:
    names: set[str] = set()
    for folder in folders:
        if not folder.exists():
            continue
        for item in folder.iterdir():
            if item.is_file():
                names.add(item.name.lower())
    return names


def load_state(reset: bool) -> dict[str, Any]:
    if reset or not STATE_PATH.exists():
        return {"completed_subjects": {}, "updated_at": None}
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("completed_subjects"), dict):
            return data
    except Exception:
        pass
    return {"completed_subjects": {}, "updated_at": None}


def save_state(state: dict[str, Any]) -> None:
    state["updated_at"] = dt.datetime.now().isoformat(timespec="seconds")
    tmp = STATE_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(STATE_PATH)


def is_same_domain(base_url: str, target_url: str) -> bool:
    b_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    t_host = urlparse(target_url).netloc.lower().removeprefix("www.")
    return bool(b_host and t_host and b_host == t_host)


def is_blocked_or_challenge(resp: Any) -> bool:
    text_sample = (resp.text or "")[:3000].lower()
    if resp.status_code in (401, 403) and any(
        marker in text_sample for marker in ("cloudflare", "captcha", "verify you are human", "just a moment", "turnstile")
    ):
        return True
    if any(marker in text_sample for marker in ("cf-browser-verification", "g-recaptcha", "h-captcha", "verify you are human")):
        return True
    return False


class PoliteFetcher:
    def __init__(self, delay: float) -> None:
        import requests

        self.requests = requests
        self.delay = max(0.0, delay)
        self.last_request_ts = 0.0
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-IN,en;q=0.9",
            }
        )

    def _sleep_politely(self) -> None:
        elapsed = time.monotonic() - self.last_request_ts
        if self.last_request_ts > 0 and elapsed < self.delay:
            time.sleep(self.delay - elapsed)

    def get(self, url: str, stream: bool = False, timeout: int = 20) -> Any | None:
        for attempt in range(1, MAX_RETRIES + 1):
            self._sleep_politely()
            try:
                resp = self.session.get(url, timeout=timeout, stream=stream, allow_redirects=True)
                self.last_request_ts = time.monotonic()

                if resp.status_code == 200:
                    if not stream and is_blocked_or_challenge(resp):
                        print(f"  [BLOCKED] Anti-bot/CAPTCHA gate detected at {url}. Stopping requests to this page.")
                        return None
                    return resp

                if resp.status_code in (404, 410):
                    print(f"  [skip-{resp.status_code}] Not found: {url}")
                    return None

                if resp.status_code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                    backoff = max(self.delay, 2.0) * attempt
                    print(f"  [retry {attempt}/{MAX_RETRIES}] HTTP {resp.status_code} at {url} — waiting {backoff:.1f}s")
                    time.sleep(backoff)
                    continue

                if resp.status_code == 403 and is_blocked_or_challenge(resp):
                    print(f"  [BLOCKED] Access/CAPTCHA challenge (HTTP 403) at {url}. Stopping politely.")
                    return None

                print(f"  [skip-{resp.status_code}] {url}")
                return None
            except self.requests.RequestException as exc:
                self.last_request_ts = time.monotonic()
                if attempt < MAX_RETRIES:
                    backoff = max(self.delay, 2.0) * attempt
                    print(f"  [retry {attempt}/{MAX_RETRIES}] Network error ({exc}) — waiting {backoff:.1f}s")
                    time.sleep(backoff)
                    continue
                print(f"  [ERROR] Giving up on {url}: {exc}", file=sys.stderr)
                return None
        return None


def parse_soup(html: str) -> Any:
    from bs4 import BeautifulSoup

    try:
        return BeautifulSoup(html, "lxml")
    except Exception:
        return BeautifulSoup(html, "html.parser")


def _normalize_course_slug(path_lower: str) -> str:
    """Extracts strict course identifier from a listing page path (e.g. ccsu-llb-papers.html -> 'llb')."""
    stem = re.sub(r"\.html?$", "", Path(path_lower).name.lower())
    tokens = [
        t for t in re.split(r"[^a-z0-9]+", stem)
        if t and t not in {
            "ccsu", "paper", "papers", "question", "previous", "past",
            "year", "years", "yr", "all", "old", "new", "syllabus", "notes",
        }
        and not re.fullmatch(r"\d+(?:yr|year|years|sem|semester)?", t)
        and not re.fullmatch(r"sem(?:ester)?\d*", t)
    ]
    return "".join(tokens)


def _normalize_course_label(text: str) -> str:
    """Extracts strict course identifier from anchor text (e.g. 'LL.B. Papers' -> 'llb')."""
    cleaned = re.sub(
        r"\b(?:ccsu|question|previous|past|papers?|years?|yr|all|old|new|integrated|sem(?:ester)?)\b",
        " ",
        str(text or "").lower(),
    )
    cleaned = re.sub(r"\b\d+\s*(?:yr|year|years|st|nd|rd|th)?\b", " ", cleaned)
    return normalize_course_token(cleaned)


def discover_course_pages(base_url: str, html: str, course_filter: str | None) -> list[tuple[str, str]]:
    """Returns list of (course_label, page_url) discovered from the base page."""
    soup = parse_soup(html)
    target_norm = normalize_course_token(course_filter)
    candidates: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#"):
            continue
        full_url = urljoin(base_url, href).split("#")[0]
        lower_url = full_url.lower()
        if any(bad in lower_url for bad in SKIP_LINK_SUBSTRINGS):
            continue
        if not is_same_domain(base_url, full_url):
            continue

        # Exclude individual paper pages at the course-discovery step
        if "/papers/" in lower_url or lower_url.endswith(".pdf"):
            continue

        text = " ".join(a.get_text(" ", strip=True).split())
        path_lower = urlparse(full_url).path.lower()
        looks_like_course = (
            "papers" in path_lower
            or "sem" in path_lower
            or "course" in path_lower
            or re.search(r"ccsu-[a-z0-9-]+", path_lower) is not None
        )
        if not looks_like_course:
            continue

        slug_core = _normalize_course_slug(path_lower)
        text_core = _normalize_course_label(text)

        if target_norm:
            # Strict course matching so e.g. --course LLB matches ccsu-llb-papers.html
            # and NEVER mixes in ballb / bcomllb / babed pages.
            matched = target_norm == slug_core or target_norm == text_core
            if not matched:
                continue

        if full_url not in seen_urls:
            seen_urls.add(full_url)
            label = sanitize_filename_part(course_filter or infer_course_from_url(full_url) or text or "CCSU")
            candidates.append((label, full_url))

    # If filtering matched nothing (e.g., BSC listed directly on homepage like ccsustudy.com), fall back to base_url
    if not candidates:
        fallback_label = sanitize_filename_part(course_filter or infer_course_from_url(base_url) or "CCSU")
        candidates.append((fallback_label, base_url))

    return candidates


def extract_paper_entries(page_url: str, html: str, base_url: str, course_label: str) -> list[dict[str, Any]]:
    """Extracts both direct `.pdf` links and intermediate paper HTML page links."""
    soup = parse_soup(html)
    target_norm = normalize_course_token(course_label)
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()

    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href or href.startswith("#"):
            continue
        full_url = urljoin(page_url, href).split("#")[0]
        lower_url = full_url.lower()
        if any(bad in lower_url for bad in SKIP_LINK_SUBSTRINGS):
            continue
        if not is_same_domain(base_url, full_url):
            continue

        is_pdf = lower_url.endswith(".pdf")
        is_paper_page = (
            lower_url.endswith(".html")
            and (
                "/papers/" in lower_url
                or "/paper/" in lower_url
                or re.search(r"20[1-3]\d", lower_url) is not None
                or "sem-" in lower_url
            )
            and not re.search(r"ccsu-[a-z0-9-]+-papers\.html$", lower_url)
        )
        if not is_pdf and not is_paper_page:
            continue

        if full_url in seen:
            continue

        inferred_course = infer_course_from_url(full_url)
        # Keep only strictly matching course URLs when --course is specified (never mix LLB with BALLB/BCOMLLB)
        if course_label and course_label != "CCSU" and inferred_course != "CCSU":
            if normalize_course_token(inferred_course) != target_norm:
                continue

        seen.add(full_url)
        label_text = " ".join(a.get_text(" ", strip=True).split())
        year, month = extract_year_and_month(f"{full_url} {label_text}")
        resolved_course = course_label if course_label != "CCSU" else inferred_course
        code, subject_key = extract_subject_code_and_slug(full_url, resolved_course)
        semester = infer_subject_semester(full_url, code, label_text, resolved_course)
        entries.append(
            {
                "url": full_url,
                "is_pdf": is_pdf,
                "course": resolved_course,
                "code": code,
                "semester": semester,
                "subject_key": subject_key,
                "year": year,
                "month": month,
                "label": label_text[:80],
            }
        )

    return entries


def find_pdf_link_on_paper_page(page_url: str, html: str) -> str | None:
    soup = parse_soup(html)
    pdf_candidates: list[str] = []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if not href:
            continue
        full_url = urljoin(page_url, href)
        if ".pdf" in urlparse(full_url).path.lower():
            pdf_candidates.append(full_url)
    if pdf_candidates:
        return pdf_candidates[0]

    for tag in soup.find_all(["iframe", "embed", "object"]):
        src = tag.get("src") or tag.get("data") or ""
        if src and ".pdf" in urlparse(urljoin(page_url, src)).path.lower():
            return urljoin(page_url, src)
    return None


def download_pdf_atomically(fetcher: PoliteFetcher, pdf_url: str, dest_path: Path) -> bool:
    part_path = dest_path.parent / f".{dest_path.name}.part"
    resp = fetcher.get(pdf_url, stream=True, timeout=30)
    if resp is None:
        return False

    try:
        ctype = str(resp.headers.get("Content-Type", "")).lower()
        first_chunk = b""
        with part_path.open("wb") as fh:
            for chunk in resp.iter_content(chunk_size=16384):
                if not chunk:
                    continue
                if not first_chunk:
                    first_chunk = chunk[:8]
                    if "pdf" not in ctype and not first_chunk.startswith(b"%PDF"):
                        print(f"    [skip-not-pdf] Unexpected content ({ctype or 'unknown'}) at {pdf_url}")
                        part_path.unlink(missing_ok=True)
                        return False
                fh.write(chunk)

        if not part_path.exists() or part_path.stat().st_size < 512:
            print(f"    [skip-empty] Downloaded file too small from {pdf_url}")
            part_path.unlink(missing_ok=True)
            return False

        part_path.replace(dest_path)
        return True
    except Exception as exc:
        part_path.unlink(missing_ok=True)
        print(f"    [ERROR] Download failed for {pdf_url}: {exc}", file=sys.stderr)
        return False
    finally:
        try:
            resp.close()
        except Exception:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.max_per_subject < 1 or args.limit_subjects < 1:
        print("[ERROR] --max-per-subject and --limit-subjects must both be >= 1.", file=sys.stderr)
        return 1

    base_url = args.url.strip()
    if not re.match(r"^https?://", base_url, flags=re.IGNORECASE):
        base_url = f"https://{base_url}"

    ensure_directories()
    state = load_state(args.reset_state)
    completed: dict[str, Any] = state.setdefault("completed_subjects", {})
    existing_files = build_existing_index(INBOX_DIR, PROCESSED_DIR)
    reserved_names = set(existing_files)

    fetcher = PoliteFetcher(delay=args.delay)
    print(f"[INFO] Fetching base page: {base_url}")
    root_resp = fetcher.get(base_url)
    if root_resp is None:
        print("[ERROR] Could not load starting URL.", file=sys.stderr)
        return 1

    base_effective = root_resp.url or base_url
    course_pages = discover_course_pages(base_effective, root_resp.text, args.course)
    print(f"[INFO] Discovered {len(course_pages)} course/listing page(s):")
    for label, curl in course_pages:
        print(f"  - {label}: {curl}")

    all_entries: list[dict[str, Any]] = []
    for label, curl in course_pages:
        if curl.rstrip("/") == base_effective.rstrip("/"):
            html = root_resp.text
        else:
            resp = fetcher.get(curl)
            if resp is None:
                continue
            html = resp.text
        entries = extract_paper_entries(curl, html, base_effective, label)
        print(f"  [scan] {label}: found {len(entries)} paper link(s)")
        all_entries.extend(entries)

    if not all_entries:
        print("[WARN] No PDF or paper HTML links found on the discovered pages.")
        return 0

    grouped = consolidate_subject_groups(all_entries)

    # Filter consolidated subject groups by --parity (odd: Sem 1,3,5,7,9 | even: Sem 2,4,6,8,10 | all)
    skipped_parity_count = 0
    skipped_unknown_sem = 0
    if args.parity != "all":
        filtered_grouped: dict[str, list[dict[str, Any]]] = {}
        for skey, papers in grouped.items():
            group_sem = next((p.get("semester") for p in papers if p.get("semester") is not None), None)
            if group_sem is None:
                skipped_parity_count += 1
                skipped_unknown_sem += 1
                continue
            if matches_parity(group_sem, args.parity):
                filtered_grouped[skey] = papers
            else:
                skipped_parity_count += 1
        grouped = filtered_grouped
        unknown_note = f" ({skipped_unknown_sem} unknown-semester)" if skipped_unknown_sem else ""
        print(f"[INFO] Parity filter (--parity {args.parity}): kept {len(grouped)} subject(s), skipped {skipped_parity_count}{unknown_note}")

    # Sort each subject's papers strictly newest-first (2026..2020, then 2019..older, unknown year last)
    # with zero hard cutoff so older papers stay available as fallback.
    for skey in grouped:
        grouped[skey].sort(key=lambda x: (x["year"] > 0, x["year"], x["month"], x["url"]), reverse=True)

    sorted_subject_keys = sorted(grouped.keys(), key=lambda k: subject_priority_key(k, grouped[k]))
    pending_keys = [k for k in sorted_subject_keys if k not in completed]
    already_done_count = len(sorted_subject_keys) - len(pending_keys)
    batch_keys = pending_keys[: args.limit_subjects]

    print(
        f"\n[INFO] Total subjects found: {len(sorted_subject_keys)} | "
        f"Already completed (state): {already_done_count} | "
        f"Processing this run: {len(batch_keys)} (max {args.max_per_subject} latest PDFs/subject)"
    )

    stats = {
        "subjects_processed": 0,
        "subjects_already_done": already_done_count,
        "skipped_parity": skipped_parity_count,
        "pdfs_downloaded": 0,
        "skipped_existing": 0,
        "broken_or_skipped": 0,
    }

    try:
        for idx, skey in enumerate(batch_keys, start=1):
            papers = grouped[skey][: args.max_per_subject]
            max_yr = max((p["year"] for p in grouped[skey] if p["year"] > 0), default=0)
            recent_cnt = sum(1 for p in grouped[skey] if p["year"] >= 2020)
            group_sem = next((p.get("semester") for p in grouped[skey] if p.get("semester") is not None), None)
            sem_info = f"sem={group_sem}, " if group_sem is not None else ""
            print(
                f"\n[{idx}/{len(batch_keys)}] Subject {skey} "
                f"({sem_info}latest={max_yr or 'unknown'}, 2020+={recent_cnt}, total={len(grouped[skey])}, picking {len(papers)})"
            )

            session_seen: set[str] = set()
            subject_ok = True
            for paper in papers:
                fname = build_clean_pdf_filename(
                    paper["course"],
                    paper["code"],
                    paper["year"],
                    paper["month"],
                    session_seen,
                )
                session_seen.add(fname.lower())

                if fname.lower() in existing_files:
                    print(f"  [skip-exists] {fname}")
                    stats["skipped_existing"] += 1
                    continue

                if args.dry_run:
                    print(f"  [dry-run] Would save {fname} <- {paper['url']}")
                    continue

                pdf_url = paper["url"]
                if not paper["is_pdf"]:
                    page_resp = fetcher.get(paper["url"])
                    if page_resp is None:
                        stats["broken_or_skipped"] += 1
                        subject_ok = False
                        continue
                    resolved = find_pdf_link_on_paper_page(page_resp.url or paper["url"], page_resp.text)
                    if not resolved:
                        print(f"  [skip-no-pdf] No PDF link found on {paper['url']}")
                        stats["broken_or_skipped"] += 1
                        continue
                    pdf_url = resolved

                dest_path = INBOX_DIR / fname
                print(f"  -> Downloading {fname} ...")
                if download_pdf_atomically(fetcher, pdf_url, dest_path):
                    existing_files.add(fname.lower())
                    reserved_names.add(fname.lower())
                    stats["pdfs_downloaded"] += 1
                    print(f"    [OK] {dest_path.stat().st_size / 1024:.1f} KB -> inbox_pdfs/{fname}")
                else:
                    stats["broken_or_skipped"] += 1
                    subject_ok = False

            stats["subjects_processed"] += 1
            if not args.dry_run and subject_ok:
                completed[skey] = {
                    "completed_at": dt.datetime.now().isoformat(timespec="seconds"),
                    "papers_considered": len(papers),
                }
                save_state(state)
    except KeyboardInterrupt:
        print("\n[INTERRUPTED] Stopped politely. Completed subjects remain saved in scripts/fetch_state.json.")
        if not args.dry_run:
            save_state(state)

    print("\n================ Web Fetch Summary ================")
    print(f"  Subjects processed     : {stats['subjects_processed']}")
    print(f"  Subjects already done  : {stats['subjects_already_done']}")
    if args.parity != "all":
        print(f"  Skipped (parity {args.parity:<4})  : {stats['skipped_parity']}")
    print(f"  PDFs downloaded        : {stats['pdfs_downloaded']}")
    print(f"  Skipped (duplicates)   : {stats['skipped_existing']}")
    print(f"  Broken / skipped links : {stats['broken_or_skipped']}")
    print(f"  Remaining pending      : {max(0, len(pending_keys) - stats['subjects_processed'])}")
    print(f"  State file             : {STATE_PATH}")
    print(f"  Output folder          : {INBOX_DIR}")
    if stats["pdfs_downloaded"] > 0:
        print("\n  Next step:")
        print("    python scripts/auto_magic.py --deploy")
    print("===================================================")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
