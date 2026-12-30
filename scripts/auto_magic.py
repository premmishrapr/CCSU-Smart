#!/usr/bin/env python3
"""
CCSU Smart — Zero-Friction Automation Script (Gemini 2.5 Flash)

Modes:
  1. Default mode (`python scripts/auto_magic.py`):
     - Scans all PDF/image files dropped directly into `inbox_pdfs/`.
     - Auto-detects course, semester, subject code, title, paper_code, year, and max_marks.
     - Groups files by subject code, merges them into a combined repeating paper (Sections C, B, A),
       generates Exam-Ready English (`answer_en`) and 2-Minute Hinglish (`answer_hinglish`) answers,
       saves `data/subjects/<code>.json`, moves processed files to `processed_pdfs/`,
       and automatically rebuilds `data/catalog.json`.

  2. Fill Missing Answers mode (`python scripts/auto_magic.py --fill-answers`):
     - Scans all `data/subjects/*.json` files for questions where `answer_en` or
       `answer_hinglish` is empty `""`, fills them using Gemini 2.5 Flash (1s delay
       between API calls), saves progress after every subject, and updates `data/catalog.json`.

  3. Auto-Deploy (`--deploy`):
     - Optionally runs `firebase deploy --only hosting` after updating `data/catalog.json`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INBOX_DIR = PROJECT_ROOT / "inbox_pdfs"
PROCESSED_DIR = PROJECT_ROOT / "processed_pdfs"
DATA_DIR = PROJECT_ROOT / "data"
SUBJECTS_DIR = DATA_DIR / "subjects"
CATALOG_PATH = DATA_DIR / "catalog.json"
SITEMAP_PATH = PROJECT_ROOT / "sitemap.xml"
SITE_BASE_URL = "https://ccsu-smart.web.app"

# Step B (answer writing) uses fast active Flash-Lite models first (2.5-* deprecated -> 404).
MODEL_FALLBACK_CHAIN: list[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
]
# Step A (cross-PDF repetition analysis) prioritizes reliable active models first.
STEP_A_MODEL_CHAIN: list[str] = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-3.6-flash",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.5-flash",
]
DEFAULT_MODEL = MODEL_FALLBACK_CHAIN[0]
ANSWER_BATCH_SIZE = 3
MIN_SECTION_SLOTS = {"C": 5, "B": 3, "A": 5}
DEFAULT_MAX_OUTPUT_TOKENS = 65536
# Models skipped for the remainder of the current run (404 NOT_FOUND or daily 429 quota exhausted).
EXHAUSTED_MODELS: set[str] = set()
SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
MIME_MAP = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
INLINE_SIZE_LIMIT_BYTES = 14 * 1024 * 1024  # Switch to Gemini Files API above ~14 MB
RATE_LIMIT_DELAY_SECONDS = 1.0
MAX_RETRIES = 3
GEMINI_HTTP_TIMEOUT_MS = 60_000  # 60s HTTP timeout (google-genai HttpOptions.timeout is in milliseconds)

COURSE_NAMES = {
    "BALLB": "B.A. LL.B. (5-Year Integrated)",
    "BCOMLLB": "B.Com. LL.B. (5-Year Integrated)",
    "BBALLB": "BBA LL.B. (5-Year Integrated)",
    "LLB": "LL.B. (3-Year)",
    "B.SC": "Bachelor of Science",
    "BSC": "Bachelor of Science",
    "B.COM": "Bachelor of Commerce",
    "BCOM": "Bachelor of Commerce",
    "BA": "Bachelor of Arts",
    "BCA": "Bachelor of Computer Applications",
    "BBA": "Bachelor of Business Administration",
    "B.ED": "Bachelor of Education",
    "BED": "Bachelor of Education",
}


def normalize_course_id(raw: str | None) -> str:
    """
    Strictly normalizes course names so duplicates never split across catalog/subjects:
      - `B.COM.LL.B`, `B.Com LL.B`, `BCOM-LLB`, `BCOMLLB` -> `BCOMLLB`
      - `BA LLB`, `B.A. LL.B.`, `BALLB` -> `BALLB`
      - `LL.B`, `LL.B.`, `LLB (3-Year)` -> `LLB`
      - `BCOM` / `B.COM` -> `B.COM`, `BSC` / `B.SC` -> `B.SC`, `BED` / `B.ED` -> `B.ED`
    """
    up = str(raw or "BALLB").strip().upper()
    if not up:
        return "BALLB"
    compact = re.sub(r"[^A-Z0-9]+", "", up)
    compact = re.sub(r"(?:5YEAR|3YEAR|INTEGRATED|HONOURS|HONS)+$", "", compact)

    if compact.startswith("BCOMLLB"):
        return "BCOMLLB"
    if compact.startswith("BALLB"):
        return "BALLB"
    if compact.startswith("BBALLB"):
        return "BBALLB"
    if compact.startswith("BABED"):
        return "BABED"
    if compact.startswith("BELED"):
        return "BELED"
    if compact == "LLB" or re.fullmatch(r"LLB\d*Y(?:EA)?R", compact):
        return "LLB"
    exact_map = {
        "BCOM": "B.COM",
        "BSC": "B.SC",
        "BED": "B.ED",
        "BA": "BA",
        "BCA": "BCA",
        "BBA": "BBA",
        "LLM": "LLM",
        "MCOM": "M.COM",
        "MSC": "M.SC",
        "MED": "M.ED",
        "MBA": "MBA",
        "MCA": "MCA",
    }
    return exact_map.get(compact, re.sub(r"\s+", "", up))


_ROMAN_TOKEN_MAP = {
    "i": "1",
    "ii": "2",
    "iii": "3",
    "iv": "4",
    "v": "5",
    "vi": "6",
    "vii": "7",
    "viii": "8",
    "ix": "9",
    "x": "10",
}


def canonical_subject_title_key(title: str, code: str = "", paper_code: str = "") -> str:
    """
    Normalizes subject titles so equivalent papers in the same (course, semester)
    always collapse to the exact same deduplication key (e.g., BNSS/CrPC, BSA/IEA,
    BNS/IPC, or minor punctuation/casing/Roman-numeral differences).
    """
    eq_rule = find_criminal_law_equivalence(code=code, title=title, paper_code=paper_code)
    if eq_rule:
        return f"__crim__{eq_rule['key']}"

    low = str(title or "").lower().replace("&", " and ")
    tokens = re.findall(r"[a-z0-9]+", low)
    normalized = [_ROMAN_TOKEN_MAP.get(tok, tok) for tok in tokens]
    return " ".join(normalized).strip()


def code_sort_key(code: str) -> tuple[int, str, str]:
    """Sort key so numerically higher paper code wins (e.g., K-5006 > K-5002, K-5007 > K-5003)."""
    cleaned = sanitize_code(code)
    m = re.fullmatch(r"([A-Z]+)-?(\d+)([A-Z]*)", cleaned)
    if m:
        return (int(m.group(2)), m.group(3), cleaned)
    return (0, "", cleaned)


def strip_conflicting_criminal_aliases(aliases: list[str], eq_rule: dict[str, Any] | None) -> list[str]:
    """Removes aliases that belong exclusively to a different Indian criminal-law bucket."""
    if not eq_rule:
        return aliases
    own_lower = {str(a).strip().lower() for a in eq_rule.get("aliases", [])}
    other_lower: set[str] = set()
    for rule in CRIMINAL_LAW_EQUIVALENCES:
        if rule["key"] != eq_rule["key"]:
            for a in rule.get("aliases", []):
                al = str(a).strip().lower()
                if al not in own_lower:
                    other_lower.add(al)
    return [a for a in aliases if str(a).strip().lower() not in other_lower]

# Canonical equivalences uniting old Indian criminal laws with the 2023 Sanhitas/Adhiniyam.
CRIMINAL_LAW_EQUIVALENCES: list[dict[str, Any]] = [
    {
        "key": "bnss_crpc",
        "ballb_code": "BL-9010",
        "ballb_semester": 9,
        "title": "Law of Crime-II: Bharatiya Nagarik Suraksha Sanhita, 2023 (BNSS / CrPC)",
        "match_codes": {"BL-9001", "BL-9010", "NS-3563", "NS-3816"},
        "match_terms": (
            "bnss",
            "bharatiya nagarik suraksha sanhita",
            "bhartiya nagrik suraksha",
            "crpc",
            "cr.p.c",
            "code of criminal procedure",
            "criminal procedure code",
            "law of crime-ii",
            "law of crime ii",
        ),
        "aliases": [
            "CrPC",
            "BNSS",
            "Code of Criminal Procedure",
            "Criminal Procedure Code",
            "Bharatiya Nagarik Suraksha Sanhita",
            "BL-9001",
            "BL-9010",
            "NS-3563",
            "NS-3816",
        ],
    },
    {
        "key": "bsa_iea",
        "ballb_code": "BL-9011",
        "ballb_semester": 9,
        "title": "Bharatiya Sakshya Adhiniyam, 2023 (BSA / Law of Evidence)",
        "match_codes": {"BL-9011", "NS-3565", "NS-3817"},
        "match_terms": (
            "bsa",
            "bharatiya sakshya adhiniyam",
            "bhartiya sakshya",
            "indian evidence act",
            "law of evidence",
            "iea",
            "evidence act",
        ),
        "aliases": [
            "IEA",
            "BSA",
            "Indian Evidence Act",
            "Law of Evidence",
            "Bharatiya Sakshya Adhiniyam",
            "BL-9011",
            "NS-3565",
            "NS-3817",
        ],
    },
    {
        "key": "bns_ipc",
        "ballb_code": "BL-6001",
        "ballb_semester": 6,
        "title": "Law of Crimes: Bharatiya Nyaya Sanhita, 2023 (BNS / IPC)",
        "match_codes": {"BL-6001", "2093", "6114", "2086N", "K-1004", "K-1006", "11203", "11313"},
        "match_terms": (
            "bns",
            "bharatiya nyaya sanhita",
            "bhartiya nyaya sanhita",
            "indian penal code",
            "penal code",
            "ipc",
            "law of crime-i",
            "law of crime i",
            "law of crimes",
        ),
        "aliases": [
            "IPC",
            "BNS",
            "Indian Penal Code",
            "Law of Crimes",
            "Bharatiya Nyaya Sanhita",
            "BL-6001",
            "2093",
            "6114",
            "2086N",
        ],
    },
]

DUAL_SECTION_CITATION_RULE = (
    "DUAL-SECTION RULE (Mandatory for IPC/BNS, CrPC/BNSS, and IEA/BSA questions): "
    "In BOTH `answer_en` and `answer_hinglish`, ALWAYS cite the NEW 2023 Act section FIRST "
    "followed by the corresponding old Act section in brackets — e.g. "
    "`Section 103 BNS (formerly Section 302 IPC)`, "
    "`Section 173 BNSS (formerly Section 154 CrPC)`, "
    "`Section 183 BNSS (formerly Section 164 CrPC)`, "
    "`Section 26 BSA (formerly Section 32 Indian Evidence Act)`. "
    "Verify every section number accurately; never fabricate sections or case names."
)


def find_criminal_law_equivalence(
    code: str = "",
    title: str = "",
    paper_code: str = "",
) -> dict[str, Any] | None:
    """Returns canonical criminal law equivalence spec if subject matches CrPC/BNSS, IEA/BSA, or IPC/BNS."""
    code_up = sanitize_code(code)
    pc_tokens = {sanitize_code(tok) for tok in re.split(r"[/,\s]+", str(paper_code or "")) if tok.strip()}
    haystack = f"{title} {code} {paper_code}".lower()

    for rule in CRIMINAL_LAW_EQUIVALENCES:
        if code_up in rule["match_codes"] or (pc_tokens & rule["match_codes"]):
            return rule
        if any(re.search(rf"\b{re.escape(term)}\b", haystack) for term in rule["match_terms"]):
            # Avoid misclassifying Law of Crime-II (BNSS) as Law of Crimes (BNS)
            if rule["key"] == "bns_ipc" and any(
                t in haystack for t in ("crime-ii", "crime ii", "bnss", "crpc", "criminal procedure", "sakshya", "evidence")
            ):
                continue
            return rule
    return None


def merge_aliases(*groups: Any) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for grp in groups:
        if not grp:
            continue
        items = [grp] if isinstance(grp, str) else list(grp)
        for item in items:
            clean = str(item or "").strip()
            if clean and clean.lower() not in seen:
                seen.add(clean.lower())
                result.append(clean)
    return result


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


def canonicalize_subject_code(raw_code: str, course: str = "BALLB") -> tuple[str, list[str]]:
    """
    Canonicalizes CCSU Old Course 3-digit codes to New Course 4-digit codes:
      - `301` / `BL-301` -> (`BL-3001`, aliases including `301`, `BL-301`)
      - `103` / `BL-103` -> (`BL-1003`, aliases including `103`, `BL-103`)
      - `704A` / `BL-704A` -> (`BL-7004A`, aliases including `704A`, `BL-704A`)
      - `K-101` -> (`K-1001`, aliases including `K-101`, `101`)
      - `101-BCL-1001` -> (`BL-1001`, aliases including `101-BCL-1001`, `101`, `BCL-1001`)
    Guard: ONLY expands 3-digit `<sem>0<num>` (`^[1-9]0[1-9]$`) so genuinely distinct numbers
    like `310` vs `3001` are NEVER merged.
    """
    cleaned = sanitize_code(raw_code)
    if not cleaned or cleaned == "UNKNOWN-PAPER":
        return cleaned or "UNKNOWN-PAPER", []

    course_up = normalize_course_id(course or "BALLB")
    default_prefix = COURSE_DEFAULT_PREFIX.get(course_up, re.sub(r"[^A-Z0-9]+", "", course_up) or "CCSU")
    extra_aliases: list[str] = []

    def _add(val: str) -> None:
        v = str(val or "").strip().upper()
        if v and v not in extra_aliases:
            extra_aliases.append(v)

    _add(cleaned)

    # Compound old/new code strings e.g. 101-BCL-1001, 304-BCL3004, 305-BCL-3005
    compound_m = re.fullmatch(r"(\d{3,4}[A-D]?)-([A-Z]+)-?(\d{3,4}[A-D]?)", cleaned)
    if compound_m:
        left_digits, mid_prefix, right_digits = compound_m.group(1), compound_m.group(2), compound_m.group(3)
        _add(left_digits)
        _add(f"{mid_prefix}-{right_digits}")
        _add(f"{mid_prefix}{right_digits}")
        if course_up == "BALLB" and mid_prefix == "BCL":
            mid_prefix = "BL"
        cleaned = f"{mid_prefix}-{right_digits}"

    # Prefixed code e.g. BL-301, BL-3001, BL-4002-A, BL-704-A, K-101, BL-9010
    m = re.fullmatch(r"([A-Z]{1,4})-?(\d{3,5})-?([A-Z]?)", cleaned)
    if m:
        prefix, digits, suffix = m.group(1), m.group(2), m.group(3)
        if course_up == "BALLB" and prefix == "BCL":
            prefix = "BL"
        if suffix:
            _add(f"{prefix}-{digits}-{suffix}")
            _add(f"{digits}-{suffix}")
            _add(f"{digits}{suffix}")
        if len(digits) == 3 and re.fullmatch(r"[1-9]0[1-9]", digits):
            old_short = f"{digits}{suffix}"
            old_prefixed = f"{prefix}-{digits}{suffix}"
            digits = f"{digits[0]}00{digits[2]}"
            _add(old_short)
            _add(old_prefixed)
            canonical = f"{prefix}-{digits}{suffix}"
            return canonical, [a for a in extra_aliases if a != canonical]
        if len(digits) == 4 and re.fullmatch(r"[1-9]00[1-9]", digits):
            old_short = f"{digits[0]}0{digits[3]}{suffix}"
            old_prefixed = f"{prefix}-{old_short}"
            _add(old_short)
            _add(old_prefixed)
        canonical = f"{prefix}-{digits}{suffix}"
        return canonical, [a for a in extra_aliases if a != canonical]

    # Bare numeric code e.g. 301, 103, 704A, 704-A, 3001
    nm = re.fullmatch(r"(\d{3,4})-?([A-Z]?)", cleaned)
    if nm:
        digits, suffix = nm.group(1), nm.group(2)
        if len(digits) == 3 and re.fullmatch(r"[1-9]0[1-9]", digits):
            old_short = f"{digits}{suffix}"
            old_prefixed = f"{default_prefix}-{old_short}"
            digits = f"{digits[0]}00{digits[2]}"
            _add(old_short)
            _add(old_prefixed)
            canonical = f"{default_prefix}-{digits}{suffix}"
            return canonical, [a for a in extra_aliases if a != canonical]
        if len(digits) == 4 and re.fullmatch(r"[1-9]00[1-9]|[1-9]0[1-9]\d", digits):
            if re.fullmatch(r"[1-9]00[1-9]", digits):
                old_short = f"{digits[0]}0{digits[3]}{suffix}"
                _add(old_short)
                _add(f"{default_prefix}-{old_short}")
            canonical = f"{default_prefix}-{digits}{suffix}"
            return canonical, [a for a in extra_aliases if a != canonical]

    return cleaned, [a for a in extra_aliases if a != cleaned]


def is_ballb_sem5_bns_ipc(course: str, semester: Any, code: str, paper_code: str = "", title: str = "") -> bool:
    """Strictly identifies BALLB Sem 5 Law of Crimes (BL-5006 BNS / BL-5001 IPC) without colliding with BL-6001/BCL-5006/K-1006."""
    if normalize_course_id(course) != "BALLB":
        return False
    code_up = sanitize_code(code)
    pc_tokens = {sanitize_code(tok) for tok in re.split(r"[/,\s]+", str(paper_code or "")) if tok.strip()}
    try:
        sem_int = int(semester) if semester is not None else 0
    except (TypeError, ValueError):
        sem_int = 0
    if code_up in {"BL-5001", "BL-5006", "BL-501", "BL-506"}:
        return True
    if sem_int == 5 and (
        bool(pc_tokens & {"NS-3441", "NS-3815", "3441", "3815"})
        or find_criminal_law_equivalence(code=code_up, title=title, paper_code=paper_code) == next(
            (r for r in CRIMINAL_LAW_EQUIVALENCES if r["key"] == "bns_ipc"), None
        )
    ):
        return True
    return False


BALLB_SEM5_CRIMES_SPEC: dict[str, Any] = {
    "code": "BL-5006",
    "display_code": "BL-5006 / BL-5001",
    "semester": 5,
    "title": "Law of Crimes: BNS / IPC (Bharatiya Nyaya Sanhita, 2023 / Indian Penal Code, 1860)",
    "aliases": [
        "BL-5006", "BL-5001", "BL5006", "BL5001", "BL-506", "BL-501", "506", "501",
        "BNS", "IPC", "Bharatiya Nyaya Sanhita", "Indian Penal Code", "Law of Crimes",
        "NS-3441", "NS-3815",
    ],
}


def apply_criminal_law_equivalence(meta: dict[str, Any]) -> dict[str, Any]:
    """Normalizes course IDs, old/new zero-padded codes, AND Indian criminal law equivalences onto canonical codes & aliases."""
    course = normalize_course_id(meta.get("course") or "BALLB")
    raw_code = sanitize_code(meta.get("code") or "")
    canon_code, pad_aliases = canonicalize_subject_code(raw_code, course=course)
    title = str(meta.get("title") or "").strip()
    paper_code = str(meta.get("paper_code") or "").strip()

    updated = dict(meta)
    updated["course"] = course
    updated["code"] = canon_code
    merged_aliases = merge_aliases(meta.get("aliases"), pad_aliases)

    # Dedicated rule: BALLB Sem 5 Law of Crimes combines BNS (BL-5006) & IPC (BL-5001) under BL-5006
    # without colliding with BALLB Sem 6 BL-6001, BCOMLLB BCL-5006, or LLB K-1006.
    if is_ballb_sem5_bns_ipc(course, meta.get("semester"), canon_code, paper_code, title):
        updated["code"] = BALLB_SEM5_CRIMES_SPEC["code"]
        updated["display_code"] = BALLB_SEM5_CRIMES_SPEC["display_code"]
        updated["semester"] = BALLB_SEM5_CRIMES_SPEC["semester"]
        updated["title"] = BALLB_SEM5_CRIMES_SPEC["title"]
        merged_aliases = merge_aliases(
            merged_aliases,
            BALLB_SEM5_CRIMES_SPEC["aliases"],
            raw_code if raw_code and raw_code != "UNKNOWN-PAPER" else None,
            [pc.strip() for pc in re.split(r"[/,]+", paper_code) if pc.strip()],
        )
        bns_rule = next((r for r in CRIMINAL_LAW_EQUIVALENCES if r["key"] == "bns_ipc"), None)
        merged_aliases = strip_conflicting_criminal_aliases(merged_aliases, bns_rule)
        if merged_aliases:
            updated["aliases"] = merged_aliases
        return updated

    rule = find_criminal_law_equivalence(code=canon_code, title=title, paper_code=paper_code) or find_criminal_law_equivalence(code=raw_code, title=title, paper_code=paper_code)
    if rule:
        if course == "BALLB":
            updated["code"] = rule["ballb_code"]
            updated["semester"] = rule["ballb_semester"]
        updated["title"] = rule["title"]
        merged_aliases = merge_aliases(
            merged_aliases,
            rule["aliases"],
            raw_code if raw_code and raw_code != "UNKNOWN-PAPER" else None,
            [pc.strip() for pc in re.split(r"[/,]+", paper_code) if pc.strip()],
        )
        merged_aliases = strip_conflicting_criminal_aliases(merged_aliases, rule)

    if merged_aliases:
        updated["aliases"] = merged_aliases
    return updated


def ensure_directories() -> None:
    """Automatically create required workflow directories if missing."""
    for folder in (INBOX_DIR, PROCESSED_DIR, SUBJECTS_DIR):
        folder.mkdir(parents=True, exist_ok=True)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="auto_magic.py",
        description=(
            "Zero-friction CCSU Smart processor: auto-detect, merge, solve inbox PDFs, "
            "fill missing answers in existing subject JSONs, rebuild catalog.json, and "
            "optionally deploy to Firebase Hosting."
        ),
    )
    parser.add_argument(
        "--fill-answers",
        action="store_true",
        help="Scan data/subjects/*.json and generate missing answer_en / answer_hinglish entries.",
    )
    parser.add_argument(
        "--deploy",
        action="store_true",
        help="Run `firebase deploy --only hosting` after updating data/catalog.json.",
    )
    parser.add_argument(
        "--code",
        default=None,
        help="Optional subject code filter when using --fill-answers (e.g. BL-9002).",
    )
    parser.add_argument(
        "--re-extract",
        default=None,
        help="Re-run Step A + Step B from processed_pdfs/ for one or comma-separated codes (e.g. BL-9010 or BL-9010,K-5006).",
    )
    parser.add_argument(
        "--model",
        default=None,
        help="Optional primary Gemini model name (overrides GEMINI_MODELS env var / default fallback chain).",
    )
    parser.add_argument(
        "--delay",
        type=float,
        default=RATE_LIMIT_DELAY_SECONDS,
        help=f"Delay in seconds between Gemini API calls (default: {RATE_LIMIT_DELAY_SECONDS}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview files or missing answers without calling Gemini or modifying files.",
    )
    return parser


def load_api_key() -> str:
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None

    if load_dotenv is not None:
        load_dotenv(PROJECT_ROOT / ".env")
        load_dotenv(Path(__file__).resolve().parent / ".env")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or api_key in {"your_key_here", "your_gemini_api_key_here"}:
        raise EnvironmentError(
            "GEMINI_API_KEY is missing or still set to the placeholder value.\n"
            "Copy .env.example to .env and paste your real Google AI Studio API key."
        )
    return api_key


def make_client(api_key: str) -> Any:
    from google import genai
    from google.genai import types
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=GEMINI_HTTP_TIMEOUT_MS,
            retry_options=types.HttpRetryOptions(attempts=1),
        ),
    )


def detect_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in MIME_MAP:
        return MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def sanitize_code(raw_code: str) -> str:
    code = re.sub(r"[^A-Za-z0-9-]+", "-", str(raw_code or "").strip().upper()).strip("-")
    return code or "UNKNOWN-PAPER"


def strip_code_fences(raw: str) -> str:
    cleaned = str(raw or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def unique_destination(folder: Path, filename: str) -> Path:
    dest = folder / filename
    if not dest.exists():
        return dest
    stem = dest.stem
    suffix = dest.suffix
    counter = 1
    while True:
        candidate = folder / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def get_answer_schema() -> Any:
    from pydantic import BaseModel, Field

    class QuestionAnswerSchema(BaseModel):
        answer_en: str = Field(description="Exam-ready structured English answer")
        answer_hinglish: str = Field(description="Concise 2-minute Roman Hinglish explanation")

    return QuestionAnswerSchema


def get_answer_batch_schema() -> Any:
    from pydantic import BaseModel, Field

    class SingleBatchAnswer(BaseModel):
        id: str = Field(description="Question ID exactly as provided, e.g. C1")
        answer_en: str = Field(description="Exam-ready structured English answer")
        answer_hinglish: str = Field(description="Concise 2-minute Roman Hinglish explanation")

    class AnswerBatchSchema(BaseModel):
        answers: list[SingleBatchAnswer]

    return AnswerBatchSchema


def get_question_list_schema() -> Any:
    from pydantic import BaseModel, Field

    class ExtractedQuestion(BaseModel):
        id: str = Field(description="Section-prefixed ID such as C1, B1, A1")
        section: str = Field(description="C, B, or A")
        marks: int
        question_en: str
        question_hi: str = Field(default="")
        years: list[int] = Field(default_factory=list)
        repeat_count: int = Field(default=1)
        badge: str = Field(default="high-chance")

    class CombinedPaperSchema(BaseModel):
        course: str
        semester: int
        code: str
        title: str
        paper_code: str = Field(default="")
        max_marks: int = Field(default=100)
        years_covered: list[int] = Field(default_factory=list)
        questions: list[ExtractedQuestion]

    return CombinedPaperSchema


def get_metadata_schema() -> Any:
    from pydantic import BaseModel, Field

    class FileMetadataSchema(BaseModel):
        course: str = Field(description="Uppercase course ID such as BALLB, LLB, B.SC, B.COM, BA, BCA, BBA, B.ED")
        semester: int = Field(description="Semester number 1 to 10")
        code: str = Field(description="Uppercase subject code without spaces, e.g. BL-9002")
        title: str = Field(description="Subject title")
        paper_code: str = Field(default="", description="Printed university paper code e.g. NS-3564")
        year: int | None = Field(default=None, description="4-digit exam year or null")
        max_marks: int = Field(default=100, description="Maximum marks, typically 100 or 50")

    return FileMetadataSchema


def resolve_model_chain(
    preferred_model: str | None = None,
    base_chain_override: list[str] | None = None,
) -> list[str]:
    """Builds ordered Gemini fallback chain from override, GEMINI_MODELS env var, or MODEL_FALLBACK_CHAIN."""
    env_raw = os.environ.get("GEMINI_MODELS", "").strip()
    if base_chain_override:
        base_chain = list(base_chain_override)
    elif env_raw:
        base_chain = [m.strip() for m in env_raw.split(",") if m.strip()]
    else:
        base_chain = list(MODEL_FALLBACK_CHAIN)

    if not base_chain:
        base_chain = list(MODEL_FALLBACK_CHAIN)

    ordered: list[str] = []
    if preferred_model and preferred_model.strip():
        ordered.append(preferred_model.strip())
    for m in base_chain:
        if m not in ordered:
            ordered.append(m)
    return ordered


def _is_model_not_found(err_msg: str) -> bool:
    low = err_msg.lower()
    return ("404" in low or "not_found" in low or "not found" in low) and (
        "model" in low or "not_found" in low or "not supported" in low
    )


def _is_daily_quota_exhausted(err_msg: str) -> bool:
    low = err_msg.lower()
    is_429 = any(k in low for k in ("429", "resource_exhausted", "quota"))
    is_daily = any(
        k in low
        for k in ("generaterequestsperday", "perday", "per day", "daily", "limit: 0")
    )
    return is_429 and is_daily


def _is_rate_limit(err_msg: str) -> bool:
    low = err_msg.lower()
    return any(k in low for k in ("429", "resource_exhausted", "rate limit", "too many requests"))


def _parse_retry_delay_seconds(err_msg: str) -> float | None:
    patterns = (
        r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s",
        r"retry\s+in\s+(\d+(?:\.\d+)?)\s*s",
    )
    for pat in patterns:
        m = re.search(pat, err_msg, flags=re.IGNORECASE)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
    return None


def call_gemini_json(
    client: Any,
    model: str | None,
    prompt: str,
    files: list[Path] | None = None,
    temperature: float = 0.25,
    response_schema: Any = None,
    max_output_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS,
    model_chain_override: list[str] | None = None,
) -> dict[str, Any]:
    """
    Calls Gemini expecting strict JSON with automatic model fallback:
      - 404 NOT_FOUND or daily 429 RESOURCE_EXHAUSTED (GenerateRequestsPerDay):
        marks model skipped for the rest of this run and switches immediately.
      - Short per-minute 429 rate limit: waits briefly and retries before switching.
      - Fails only when ALL models in the chain are exhausted.
    """
    from google.genai import types

    files = files or []
    total_bytes = sum(f.stat().st_size for f in files)
    use_files_api = total_bytes > INLINE_SIZE_LIMIT_BYTES

    chain = resolve_model_chain(model, base_chain_override=model_chain_override)
    active_models = [m for m in chain if m not in EXHAUSTED_MODELS]
    if not active_models:
        raise RuntimeError(
            f"All Gemini models in fallback chain ({', '.join(chain)}) are exhausted or unavailable."
        )

    uploaded_refs: list[Any] = []
    contents: list[Any] = [prompt]

    try:
        if files:
            if use_files_api:
                for path in files:
                    mime = detect_mime_type(path)
                    print(f"    [upload] {path.name} ({path.stat().st_size / (1024 * 1024):.1f} MB)")
                    ref = client.files.upload(file=str(path), config={"mime_type": mime})
                    uploaded_refs.append(ref)
                    contents.append(ref)
            else:
                for path in files:
                    mime = detect_mime_type(path)
                    contents.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime))

        config_kwargs: dict[str, Any] = {
            "response_mime_type": "application/json",
            "temperature": temperature,
            "max_output_tokens": max_output_tokens,
        }
        if response_schema is not None:
            config_kwargs["response_schema"] = response_schema

        last_err: Exception | None = None
        for idx, current_model in enumerate(active_models):
            if current_model in EXHAUSTED_MODELS:
                continue
            remaining_next = [m for m in active_models[idx + 1 :] if m not in EXHAUSTED_MODELS]
            next_model = remaining_next[0] if remaining_next else None

            for attempt in range(1, MAX_RETRIES + 1):
                try:
                    response = client.models.generate_content(
                        model=current_model,
                        contents=contents,
                        config=types.GenerateContentConfig(**config_kwargs),
                    )
                    parsed_obj = getattr(response, "parsed", None)
                    if parsed_obj is not None:
                        if hasattr(parsed_obj, "model_dump"):
                            parsed = parsed_obj.model_dump()
                        elif isinstance(parsed_obj, dict):
                            parsed = parsed_obj
                        else:
                            parsed = dict(parsed_obj)
                        return parsed

                    raw = response.text or ""
                    if not raw.strip():
                        raise RuntimeError("Gemini returned an empty response.")
                    parsed = json.loads(strip_code_fences(raw))
                    if not isinstance(parsed, dict):
                        raise ValueError("Gemini JSON output was not an object.")
                    return parsed
                except Exception as exc:
                    last_err = exc
                    err_str = str(exc)

                    # If a model rejects high max_output_tokens (e.g. 65536), clamp down and retry once.
                    if "max_output_tokens" in err_str.lower() and config_kwargs.get("max_output_tokens", 0) > 8192:
                        print(f"    [clamp] Lowering max_output_tokens to 8192 for {current_model}...")
                        config_kwargs["max_output_tokens"] = 8192
                        continue

                    # 404 NOT_FOUND -> permanently skip model for this run & fail over immediately
                    if _is_model_not_found(err_str):
                        EXHAUSTED_MODELS.add(current_model)
                        if next_model:
                            print(f"    [FALLBACK] Switching model from {current_model} -> {next_model} (404 NOT_FOUND)")
                        else:
                            print(f"    [FALLBACK] Model {current_model} returned 404 NOT_FOUND (no fallback models left).")
                        break

                    # Daily 429 RESOURCE_EXHAUSTED -> permanently skip model for this run & fail over immediately
                    if _is_daily_quota_exhausted(err_str):
                        EXHAUSTED_MODELS.add(current_model)
                        if next_model:
                            print(f"    [FALLBACK] Switching model from {current_model} -> {next_model} (daily 429 quota exhausted)")
                        else:
                            print(f"    [FALLBACK] Model {current_model} hit daily 429 quota (no fallback models left).")
                        break

                    # Per-minute 429 rate limit -> brief wait & retry before switching
                    if _is_rate_limit(err_str):
                        retry_s = _parse_retry_delay_seconds(err_str)
                        if attempt < 2 and (retry_s is None or retry_s <= 30.0):
                            wait_s = min(30.0, max(2.0, retry_s if retry_s is not None else 4.0 * attempt))
                            print(f"    [rate-limit {current_model}] waiting {wait_s:.1f}s before retry...")
                            time.sleep(wait_s)
                            continue
                        if next_model:
                            print(f"    [FALLBACK] Switching model from {current_model} -> {next_model} (429 rate limit)")
                        break

                    # Transient 5xx / timeout / network / JSON / empty response -> retry briefly, then fail over if another model exists
                    low = f"{type(exc).__name__}: {err_str}".lower()
                    retryable = isinstance(exc, TimeoutError) or any(
                        k in low
                        for k in (
                            "503", "502", "504", "500",
                            "timeout", "timed out", "deadline", "unavailable",
                            "connection", "remoteprotocol", "readerror",
                            "json", "empty", "expecting", "delimiter",
                        )
                    )
                    if attempt < MAX_RETRIES and retryable:
                        wait_s = 2.0 * attempt
                        print(f"    [retry {attempt}/{MAX_RETRIES} on {current_model}] {exc} — waiting {wait_s:.0f}s...")
                        time.sleep(wait_s)
                        continue
                    if next_model and retryable:
                        print(f"    [FALLBACK] Switching model from {current_model} -> {next_model} ({type(exc).__name__})")
                        break
                    raise

        raise last_err or RuntimeError("All Gemini models in fallback chain failed.")
    finally:
        for ref in uploaded_refs:
            try:
                client.files.delete(name=ref.name)
            except Exception:
                pass


def detect_file_metadata(client: Any, model: str, file_path: Path) -> dict[str, Any]:
    """Uses Gemini 2.5 Flash to auto-detect metadata from a single exam PDF/image."""
    prompt = f"""Inspect this CCSU Meerut (Chaudhary Charan Singh University) past-year exam paper (filename hint: "{file_path.name}").
Ignore scanner watermarks, coaching logos, websites, phone numbers, and stamps.

Extract metadata and return ONLY valid JSON:
{{
  "course": "BALLB",
  "semester": 9,
  "code": "BL-9002",
  "title": "Exact Subject Title",
  "paper_code": "NS-3564",
  "year": 2024,
  "max_marks": 100
}}

Rules:
- course: uppercase short ID (e.g., BALLB, LLB, B.SC, B.COM, BA, BCA, BBA, B.ED).
- semester: integer 1..10 (infer from paper code like BL-9002 -> 9 if printed semester is faint).
- code: uppercase subject code (e.g., BL-3001, BL-7004A, BL-9002). Never include spaces.
- paper_code: university printed paper code (e.g., NS-3564) or "" if absent.
- year: 4-digit exam year integer (or null if truly undetectable).
- max_marks: integer (typically 100 or 50).

CCSU CRIMINAL LAW EQUIVALENCE (Always map old papers to the canonical new 2023 subject code & title):
- CrPC (Code of Criminal Procedure, 1973 / NS-3563 / BL-9001) == BNSS (Bharatiya Nagarik Suraksha Sanhita, 2023 / NS-3816) -> For BALLB use code "BL-9010", semester 9, title "Law of Crime-II: Bharatiya Nagarik Suraksha Sanhita, 2023 (BNSS / CrPC)" (keep original paper_code e.g. "NS-3563" or "NS-3816").
- Indian Evidence Act, 1872 (IEA / NS-3565) == BSA (Bharatiya Sakshya Adhiniyam, 2023 / NS-3817) -> For BALLB use code "BL-9011", semester 9, title "Bharatiya Sakshya Adhiniyam, 2023 (BSA / Law of Evidence)".
- IPC (Indian Penal Code, 1860 / 2093 / 6114 / 2086N) == BNS (Bharatiya Nyaya Sanhita, 2023) -> For BALLB use code "BL-6001", semester 6, title "Law of Crimes: Bharatiya Nyaya Sanhita, 2023 (BNS / IPC)".
"""
    meta = call_gemini_json(
        client,
        model,
        prompt,
        files=[file_path],
        temperature=0.1,
        response_schema=get_metadata_schema(),
    )
    course = normalize_course_id(meta.get("course") or "BALLB")
    code = sanitize_code(meta.get("code") or file_path.stem)
    try:
        semester = int(meta.get("semester") or 1)
    except (TypeError, ValueError):
        m = re.search(r"(\d)\d{3}", code)
        semester = int(m.group(1)) if m else 1
    semester = max(1, min(10, semester))
    try:
        max_marks = int(meta.get("max_marks") or 100)
    except (TypeError, ValueError):
        max_marks = 100
    year_val = meta.get("year")
    try:
        year = int(year_val) if year_val is not None else None
    except (TypeError, ValueError):
        year = None

    raw_meta = {
        "course": course,
        "semester": semester,
        "code": code,
        "title": str(meta.get("title") or code).strip(),
        "paper_code": str(meta.get("paper_code") or "").strip(),
        "year": year,
        "max_marks": max_marks,
    }
    return apply_criminal_law_equivalence(raw_meta)


def generate_answers_batch(
    client: Any,
    model: str | None,
    subject: dict[str, Any],
    batch_questions: list[dict[str, Any]],
) -> dict[str, dict[str, str]]:
    """Generates answer_en and answer_hinglish for a small batch of up to 3 questions."""
    compact_qs = [
        {
            "id": q.get("id"),
            "section": q.get("section"),
            "marks": q.get("marks"),
            "question_en": q.get("question_en", ""),
            "question_hi": q.get("question_hi", ""),
            "years": q.get("years", []),
        }
        for q in batch_questions
    ]
    eq_rule = find_criminal_law_equivalence(
        code=str(subject.get("code") or ""),
        title=str(subject.get("title") or ""),
        paper_code=str(subject.get("paper_code") or ""),
    )
    dual_note = (
        f"4. {DUAL_SECTION_CITATION_RULE} Where relevant to the question, also add a brief 1–2 line note highlighting notable IPC 1860 -> BNS 2023 / CrPC 1973 -> BNSS 2023 / IEA 1872 -> BSA 2023 statutory changes (e.g., repealed/modified/renumbered provisions or newly introduced offences; never guess section numbers)."
        if eq_rule
        else f"4. If any question involves IPC/BNS, CrPC/BNSS, or IEA/BSA, follow: {DUAL_SECTION_CITATION_RULE}"
    )
    prompt = f"""You are a senior CCSU Meerut university professor writing original, exam-ready solved answers.

Subject: {subject.get("course")} Sem {subject.get("semester")} — {subject.get("code")}: {subject.get("title")}
Questions to solve (return an entry for EVERY id in `answers`):
{json.dumps(compact_qs, ensure_ascii=False, indent=2)}

Instructions:
1. `answer_en`: Structured Exam-Ready English answer using `**Bold Heading**` markers and blank lines between paragraphs (Section C = **Introduction** -> 5–6 bold headings with bullet points -> **Landmark Case Laws / Examples** -> **Conclusion**; Section B = concise 3–4 headings + example/conclusion; Section A = crisp definition + 2–3 bullets + 1-line conclusion).
2. `answer_hinglish`: Simple 2-Minute Roman Hinglish breakdown covering **Simple Summary**, 2–4 bullets, **Memory Hook**, and **Exam Tip**.
3. Cite only real, verified Indian statutes/cases; no markdown tables or code fences.
{dual_note}
5. Return strictly valid JSON matching the schema with `answers: [{{id, answer_en, answer_hinglish}}]`.
"""
    data = call_gemini_json(
        client,
        model,
        prompt,
        temperature=0.25,
        response_schema=get_answer_batch_schema(),
        max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
    )
    out_map: dict[str, dict[str, str]] = {}
    for item in data.get("answers") or []:
        if not isinstance(item, dict):
            continue
        qid = str(item.get("id") or "").strip().upper()
        if qid:
            out_map[qid] = {
                "answer_en": str(item.get("answer_en") or "").strip(),
                "answer_hinglish": str(item.get("answer_hinglish") or "").strip(),
            }
    return out_map


def format_repeat_breakdown(subject: dict[str, Any]) -> str:
    """Returns a concise breakdown string like '5x: 1, 4x: 2, 3x: 4, 2x: 7, 1x: 3 | C:7 B:5 A:5'."""
    qs = subject.get("questions") if isinstance(subject.get("questions"), list) else []
    counts: dict[int, int] = defaultdict(int)
    sec_counts: dict[str, int] = defaultdict(int)
    for q in qs:
        rc = int(q.get("repeat_count") or len(q.get("years") or []) or 1)
        bucket = 5 if rc >= 5 else max(1, rc)
        counts[bucket] += 1
        sec = str(q.get("section") or "C").upper()
        sec_counts[sec] += 1
    rep_parts = [f"{k}x: {counts[k]}" for k in (5, 4, 3, 2, 1)]
    sec_parts = [f"{s}:{sec_counts[s]}" for s in ("C", "B", "A")]
    return f"{', '.join(rep_parts)} | {' '.join(sec_parts)} (total={len(qs)})"


def badge_for_repeat_count(repeat_count: int) -> str:
    if repeat_count >= 4:
        return "sure-shot"
    if repeat_count >= 2:
        return "high-chance"
    return "important"


def merge_and_solve_group(
    client: Any,
    model: str | None,
    code: str,
    metas: list[dict[str, Any]],
    files: list[Path],
    existing_data: dict[str, Any] | None,
    re_extract: bool = False,
) -> dict[str, Any]:
    """
    Two-step anti-truncation pipeline:
      Step A: Cross-PDF semantic repetition analysis using the stronger model
              (`gemini-3.8-flash` -> fallback `gemini-3.5-flash-lite`). Captures ALL
              2+ year repeats and sorts each section by repeat_count descending.
      Step B: Fill missing `answer_en` and `answer_hinglish` in batches of 3 using
              `MODEL_FALLBACK_CHAIN` (`gemini-3.5-flash-lite` first for speed).
    """
    primary = metas[0]
    course = normalize_course_id(primary["course"])
    semester = int(primary["semester"])
    title = primary["title"]
    paper_codes: list[str] = []
    for m in metas:
        for pc in re.split(r"[/,]+", str(m.get("paper_code") or "")):
            if pc.strip() and pc.strip() not in paper_codes:
                paper_codes.append(pc.strip())
    if existing_data and existing_data.get("paper_code"):
        for pc in re.split(r"[/,]+", str(existing_data["paper_code"])):
            if pc.strip() and pc.strip() not in paper_codes:
                paper_codes.append(pc.strip())
    paper_code = " / ".join(sorted(set(paper_codes)))
    max_marks = primary["max_marks"] or (existing_data.get("max_marks") if existing_data else 100) or 100

    years_detected = sorted({m["year"] for m in metas if isinstance(m.get("year"), int)})
    if not re_extract and existing_data and isinstance(existing_data.get("years_covered"), list):
        years_detected = sorted(set(years_detected) | {int(y) for y in existing_data["years_covered"] if str(y).isdigit()})

    existing_context = ""
    if not re_extract and existing_data and isinstance(existing_data.get("questions"), list) and existing_data["questions"]:
        existing_qs = [
            {
                "id": q.get("id"),
                "section": q.get("section"),
                "marks": q.get("marks"),
                "question_en": q.get("question_en"),
                "years": q.get("years"),
            }
            for q in existing_data["questions"]
        ]
        existing_context = (
            "\nEXISTING COMBINED QUESTIONS (merge any overlapping new questions into these and preserve their years):\n"
            + json.dumps(existing_qs, ensure_ascii=False, indent=2)
        )

    c_marks, b_marks, a_marks = (10, 5, 2) if max_marks == 50 else (20, 10, 4)
    aliases = merge_aliases(
        existing_data.get("aliases") if existing_data else None,
        *[m.get("aliases") for m in metas],
        [pc.strip() for pc in paper_codes if pc.strip()],
    )

    step_a_chain = resolve_model_chain(model, base_chain_override=STEP_A_MODEL_CHAIN)
    # Step A: Cross-PDF semantic repetition analysis (stronger model first, tiny JSON, zero truncation).
    print(f"    [Step A | {step_a_chain[0]}] Analyzing ALL {len(files)} PDF(s) for multi-year repeating questions in {code}...")
    extract_prompt = f"""You are a senior CCSU Meerut university professor manually compiling a DEFINITIVE 5-year repeating question paper across ALL attached exam PDFs.

Subject metadata:
- Course: {course}
- Semester: {semester}
- Subject Code: {code}
- Subject Title: {title}
- Paper Code: {paper_code}
- Max Marks: {max_marks} (Section C={c_marks}, Section B={b_marks}, Section A={a_marks})
- Detected Years from filenames: {years_detected or "read exact year printed on each PDF"}
- Attached Files ({len(files)}): {[f.name for f in files]}
{existing_context}

STRICT MANUAL-COMPILATION METHODOLOGY (Follow step-by-step):
1. Ignore EVERY scanner watermark, coaching logo, website URL, Telegram link, phone number, or stamp.
2. Read and list EVERY SINGLE question from Section C, Section B, and Section A across ALL {len(files)} attached year PDFs. Do NOT skip pages or skim only the first PDF.
3. STRICT SEMANTIC REPETITION GROUPING:
   - Merge questions that test the **same legal concept, doctrine, statute/provision, or topic** even when phrased differently in different years (e.g., "Discuss provisions for maintenance of wife under CrPC" == "Who can claim maintenance under BNSS? Is daughter liable?"; "FIR and police procedure in cognizable offence" == "Explain registration of FIR and evidentiary value"; "Expert opinion when relevant" == "Define expert and admissibility of expert evidence").
   - Also recognize old-Act vs new-2023-Act phrasing equivalents (CrPC == BNSS, IEA == BSA, IPC == BNS).
   - Pick the clearest, most exam-standard wording (preferring new 2023 Act wording where applicable) as `question_en`, with an accurate Devanagari Hindi translation as `question_hi`.
   - Record the EXACT sorted list of distinct exam `years` (e.g., `[2021, 2023, 2024, 2025]`) where that concept actually appeared in the PDFs. NEVER invent or guess a year that is not present in the PDFs! Set `repeat_count = len(years)`.
4. NO PER-SECTION CAP (NEVER CAP AT 5/3/5 OR 13–15) — INCLUDE ALL 2+ YEAR REPEATS:
   - Include **EVERY** unique question/concept that appeared in **2 or more years** (`repeat_count >= 2`) across Sections A, B, and C. Do NOT drop any genuine 2x/3x/4x/5x repeat to fit an arbitrary limit!
   - Also preserve any existing solved questions listed above even if single-occurrence (`repeat_count == 1`).
   - Add new 1-year questions (`repeat_count == 1`, selecting the most syllabus-central exam topics) **ONLY** if a section has fewer than its minimum exam slots:
     * Section C minimum: 5 questions
     * Section B minimum: 3 questions
     * Section A minimum: 5 questions
   - If a section already meets or exceeds its minimum using 2+ year repeats, do NOT pad it with unnecessary new 1-year questions.
5. SORTING & BADGES:
   - Within EACH section (`C`, `B`, `A`), strictly sort questions by **`repeat_count` descending** (5x -> 4x -> 3x -> 2x -> 1x).
   - Assign sequential IDs after sorting: `C1, C2, ...`, `B1, B2, ...`, `A1, A2, ...`.
   - Set `badge` strictly as:
     * `"sure-shot"` if `repeat_count >= 4`
     * `"high-chance"` if `repeat_count` is `2` or `3`
     * `"important"` if `repeat_count == 1`
6. DO NOT generate answers in this step (metadata + `question_en` + `question_hi` + `years` + `repeat_count` + `badge` ONLY).
"""
    raw_structure = call_gemini_json(
        client,
        model,
        extract_prompt,
        files=files,
        temperature=0.15,
        response_schema=get_question_list_schema(),
        max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
        model_chain_override=STEP_A_MODEL_CHAIN,
    )
    subject_doc = normalize_subject_data(
        raw_structure,
        course,
        semester,
        code,
        title,
        paper_code,
        max_marks,
        years_detected,
        existing_data,
        extra_aliases=aliases,
    )

    # Step B: Solve any missing answers in small batches of ANSWER_BATCH_SIZE (3) questions (flash-lite first).
    missing_qs = [
        q for q in subject_doc["questions"]
        if is_empty_answer(q.get("answer_en")) or is_empty_answer(q.get("answer_hinglish"))
    ]
    if missing_qs:
        total_batches = (len(missing_qs) + ANSWER_BATCH_SIZE - 1) // ANSWER_BATCH_SIZE
        step_b_chain = resolve_model_chain(model, base_chain_override=MODEL_FALLBACK_CHAIN)
        print(f"    [Step B | {step_b_chain[0]}] Solving {len(missing_qs)} new/unmatched question(s) in {total_batches} batch(es) of up to {ANSWER_BATCH_SIZE}...")
        for b_idx in range(0, len(missing_qs), ANSWER_BATCH_SIZE):
            batch = missing_qs[b_idx : b_idx + ANSWER_BATCH_SIZE]
            b_num = (b_idx // ANSWER_BATCH_SIZE) + 1
            b_ids = [q["id"] for q in batch]
            print(f"      [batch {b_num}/{total_batches}] {b_ids}")
            batch_map: dict[str, dict[str, str]] = {}
            try:
                batch_map = generate_answers_batch(client, model, subject_doc, batch)
            except Exception as exc:
                print(f"      [WARN] Batch {b_ids} failed ({exc}); falling back to single-question calls...")

            for q in batch:
                qid = str(q.get("id") or "").upper()
                got = batch_map.get(qid, {})
                if is_empty_answer(q.get("answer_en")) and got.get("answer_en"):
                    q["answer_en"] = got["answer_en"]
                if is_empty_answer(q.get("answer_hinglish")) and got.get("answer_hinglish"):
                    q["answer_hinglish"] = got["answer_hinglish"]

                # Single-question fallback if anything in the batch was omitted or failed
                if is_empty_answer(q.get("answer_en")) or is_empty_answer(q.get("answer_hinglish")):
                    print(f"      [single fallback] Solving {code} {qid}...")
                    try:
                        single = generate_single_question_answers(client, model, subject_doc, q)
                        if is_empty_answer(q.get("answer_en")) and single.get("answer_en"):
                            q["answer_en"] = single["answer_en"]
                        if is_empty_answer(q.get("answer_hinglish")) and single.get("answer_hinglish"):
                            q["answer_hinglish"] = single["answer_hinglish"]
                    except Exception as s_exc:
                        print(f"      [ERROR] Single fallback failed for {code} {qid}: {s_exc}", file=sys.stderr)
            if b_idx + ANSWER_BATCH_SIZE < len(missing_qs):
                time.sleep(RATE_LIMIT_DELAY_SECONDS)

    return subject_doc


def normalize_subject_data(
    data: dict[str, Any],
    course: str,
    semester: int,
    code: str,
    title: str,
    paper_code: str,
    max_marks: int,
    years_hint: list[int],
    existing_data: dict[str, Any] | None = None,
    extra_aliases: list[str] | None = None,
) -> dict[str, Any]:
    questions = data.get("questions")
    if not isinstance(questions, list) or not questions:
        raise ValueError(f"Generated JSON for {code} has no 'questions' list.")

    canon = apply_criminal_law_equivalence(
        {
            "course": course,
            "semester": semester,
            "code": code,
            "title": title,
            "paper_code": paper_code,
            "aliases": merge_aliases(
                extra_aliases,
                data.get("aliases"),
                existing_data.get("aliases") if existing_data else None,
            ),
        }
    )
    course = canon["course"]
    semester = canon["semester"]
    code = canon["code"]
    title = canon["title"]
    aliases = canon.get("aliases", [])

    # Carry over already-populated answers (including explanation_hi_full) ONLY when question_en matches closely.
    existing_by_text: list[tuple[set[str], str, Any, Any, Any]] = []
    if existing_data and isinstance(existing_data.get("questions"), list):
        for eq in existing_data["questions"]:
            en_text = str(eq.get("question_en") or "").strip()
            if en_text:
                existing_by_text.append((
                    _question_concept_tokens(en_text),
                    en_text.lower(),
                    eq.get("answer_en", ""),
                    eq.get("answer_hinglish", ""),
                    eq.get("explanation_hi_full", ""),
                ))

    def _find_matching_existing_answer(new_q_text: str) -> tuple[Any, Any, Any]:
        low = str(new_q_text or "").strip().lower()
        if not low:
            return "", "", ""
        new_toks = _question_concept_tokens(low)
        best_score, best_triple = 0.0, ("", "", "")
        for old_toks, old_low, old_en, old_hi, old_hi_full in existing_by_text:
            if low == old_low:
                return old_en, old_hi, old_hi_full
            if new_toks and old_toks:
                score = len(new_toks & old_toks) / len(new_toks | old_toks)
                if score > best_score:
                    best_score, best_triple = score, (old_en, old_hi, old_hi_full)
        return best_triple if best_score >= 0.55 else ("", "", "")

    all_years = set(years_hint)
    c_marks, b_marks, a_marks = (10, 5, 2) if max_marks == 50 else (20, 10, 4)
    default_marks_map = {"C": c_marks, "B": b_marks, "A": a_marks}

    normalized_qs: list[dict[str, Any]] = []
    for orig_idx, q in enumerate(questions):
        if not isinstance(q, dict):
            continue
        sec = str(q.get("section") or "C").strip().upper()
        if sec not in {"C", "B", "A"}:
            sec = "C"

        yrs_raw = q.get("years") if isinstance(q.get("years"), list) else []
        yrs = sorted({int(y) for y in yrs_raw if str(y).isdigit()})
        all_years.update(yrs)

        if yrs:
            repeat_count = len(yrs)
        else:
            rc_raw = q.get("repeat_count")
            try:
                repeat_count = max(1, int(rc_raw)) if rc_raw is not None else 1
            except (TypeError, ValueError):
                repeat_count = 1

        badge = badge_for_repeat_count(repeat_count)
        try:
            marks = int(q.get("marks") or default_marks_map[sec])
        except (TypeError, ValueError):
            marks = default_marks_map[sec]

        ans_en = q.get("answer_en")
        ans_hi = q.get("answer_hinglish")
        ans_hi_full = q.get("explanation_hi_full")
        old_en, old_hi, old_hi_full = _find_matching_existing_answer(str(q.get("question_en") or ""))
        if not str(ans_en or "").strip() and str(old_en or "").strip():
            ans_en = old_en
        if not str(ans_hi or "").strip() and str(old_hi or "").strip():
            ans_hi = old_hi
        if not str(ans_hi_full or "").strip() and str(old_hi_full or "").strip():
            ans_hi_full = old_hi_full

        item_out = {
            "_orig_idx": orig_idx,
            "id": "",
            "section": sec,
            "marks": marks,
            "question_en": str(q.get("question_en") or "").strip(),
            "question_hi": str(q.get("question_hi") or "").strip(),
            "years": yrs,
            "repeat_count": repeat_count,
            "badge": badge,
            "answer_en": ans_en if ans_en is not None else "",
            "answer_hinglish": ans_hi if ans_hi is not None else "",
        }
        if str(ans_hi_full or "").strip():
            item_out["explanation_hi_full"] = str(ans_hi_full).strip()
        normalized_qs.append(item_out)

    # Strictly sort within each section by repeat_count descending (5x -> 4x -> 3x -> 2x -> 1x),
    # then most recent year descending, then assign clean sequential IDs (C1..Cn, B1..Bn, A1..An).
    sec_order = {"C": 0, "B": 1, "A": 2}
    normalized_qs.sort(
        key=lambda item: (
            sec_order.get(item["section"], 9),
            -item["repeat_count"],
            -(max(item["years"]) if item["years"] else 0),
            item["_orig_idx"],
        )
    )
    sec_counters: dict[str, int] = defaultdict(int)
    for item in normalized_qs:
        item.pop("_orig_idx", None)
        sec_counters[item["section"]] += 1
        item["id"] = f"{item['section']}{sec_counters[item['section']]}"

    out_obj: dict[str, Any] = {
        "course": course,
        "semester": semester,
        "code": code,
        "title": title,
        "paper_code": paper_code,
        "max_marks": max_marks,
        "years_covered": sorted(all_years) if all_years else [2021, 2022, 2023, 2024, 2025],
        "status": "Auto-Processed via Gemini 2.5 Flash",
        "questions": normalized_qs,
    }
    if aliases:
        out_obj["aliases"] = aliases
    display_code = str(canon.get("display_code") or (existing_data.get("display_code") if existing_data else "") or "").strip()
    if display_code:
        out_obj["display_code"] = display_code
    return out_obj


_Q_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "also", "into", "may", "can", "are",
    "does", "their", "your", "about", "its", "has", "have", "been", "will", "would", "should",
    "not", "all", "any", "made", "being", "there", "was", "were", "such", "other", "than",
    "what", "who", "how", "when", "whom", "which", "why", "where", "explain", "discuss",
    "describe", "define", "write", "short", "note", "notes", "mean", "meant", "meaning",
    "state", "elaborate", "mention", "laid", "down", "distinguish", "between", "brief",
    "relating", "related", "cases", "case", "circumstances", "various", "types", "kind",
    "kinds", "indian", "act", "code", "law", "laws", "provision", "provisions", "section",
    "sec", "under", "bnss", "crpc", "bsa", "iea", "evidence", "bns", "ipc", "bharatiya",
    "bhartiya", "nagarik", "suraksha", "sanhita", "sakshya", "adhiniyam", "nyaya",
    "procedure", "2023", "1973", "1872", "1860", "give", "detail", "details", "elucidate",
    "enumerate", "differentiate", "difference", "differences", "follow", "followed", "shall",
    "person", "power", "powers", "right", "rights", "rule", "rules", "purpose", "extent",
}

_Q_SYNONYMS = {
    "offense": "offence",
    "offenses": "offence",
    "offences": "offence",
    "cognisable": "cognizable",
    "criminal": "criminal",
    "courts": "court",
    "reports": "report",
    "cases": "case",
    "appeals": "appeal",
    "appellate": "appeal",
    "charges": "charge",
    "alteration": "alter",
    "complaints": "complaint",
    "opinions": "opinion",
    "experts": "expert",
    "confessions": "confession",
    "admissions": "admission",
    "declarations": "declaration",
    "documents": "document",
    "documentary": "document",
    "judgments": "judgment",
    "judgements": "judgment",
    "witnesses": "witness",
    "accomplices": "accomplice",
    "questions": "question",
    "wives": "wife",
    "children": "child",
    "magistrates": "magistrate",
    "trials": "trial",
    "arrests": "arrest",
    "arrested": "arrest",
    "warrants": "warrant",
    "registration": "register",
    "lodged": "register",
    "filed": "file",
    "cannot": "no",
    "exceptions": "exception",
    "essentials": "essential",
    "constituents": "essential",
    "constitution": "class",
    "classes": "class",
    "jurisdiction": "class",
    "sentences": "sentence",
    "prosecutors": "prosecutor",
    "limitations": "limitation",
    "relevancy": "relevant",
    "admissibility": "admissible",
    "admitted": "admissible",
    "proved": "proof",
    "prove": "proof",
    "hearsay": "hearsay",
    "estoppel": "estoppel",
    "burden": "burden",
    "secondary": "secondary",
    "primary": "primary",
}


def _question_concept_tokens(text: str) -> set[str]:
    cleaned = str(text or "").lower()
    cleaned = re.sub(r"\bf\.?\s*i\.?\s*r\.?\b", "fir", cleaned)
    cleaned = re.sub(r"\bcr\.?\s*p\.?\s*c\.?\b", "crpc", cleaned)
    raw_tokens = re.findall(r"[a-z]{2,}", cleaned)
    out: set[str] = set()
    for tok in raw_tokens:
        norm = _Q_SYNONYMS.get(tok, tok)
        if norm in _Q_STOPWORDS:
            continue
        if len(norm) >= 3 or norm == "fir":
            out.add(norm)
    return out


def _questions_are_equivalent(q1: dict[str, Any], q2: dict[str, Any]) -> bool:
    t1 = _question_concept_tokens(str(q1.get("question_en") or ""))
    t2 = _question_concept_tokens(str(q2.get("question_en") or ""))
    raw1 = re.sub(r"[^a-z0-9]+", " ", str(q1.get("question_en") or "").lower()).strip()
    raw2 = re.sub(r"[^a-z0-9]+", " ", str(q2.get("question_en") or "").lower()).strip()
    if raw1 and raw1 == raw2:
        return True
    if not t1 or not t2:
        return False
    inter = t1 & t2
    if not inter:
        return False
    jaccard = len(inter) / len(t1 | t2)
    min_contain = len(inter) / min(len(t1), len(t2))
    if jaccard >= 0.45:
        return True
    if len(inter) >= 2 and min_contain >= 0.66:
        return True
    if len(inter) == 1 and min(len(t1), len(t2)) <= 2:
        only = next(iter(inter))
        if only in {"estoppel", "fir", "complaint", "cognizable", "accomplice", "hearsay", "confession", "admission", "secondary", "appeal"}:
            return True
    if "fir" in inter and ("register" in inter or "cognizable" in t1 or "cognizable" in t2):
        return True
    if {"court", "class"} <= inter:
        return True
    return False


def _natural_qid_key(q: dict[str, Any]) -> tuple[int, int, str]:
    sec_order = {"C": 0, "B": 1, "A": 2}
    sec = str(q.get("section") or "C").upper()
    qid = str(q.get("id") or "")
    m = re.search(r"(\d+)", qid)
    num = int(m.group(1)) if m else 999
    return (sec_order.get(sec, 9), num, qid)


def merge_subject_documents(docs: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    """
    Merges 2+ subject JSON dicts sharing (course, semester, canonical_subject_title_key).
    Always keeps the NUMERICALLY HIGHER paper code (e.g., K-5006 over K-5002, K-5007 over K-5003).
    Returns (merged_doc, stats_dict).
    """
    if not docs:
        raise ValueError("Cannot merge empty subject document list.")

    ranked = sorted(
        docs,
        key=lambda d: (code_sort_key(str(d.get("code") or "")), len(d.get("years_covered") or []), len(d.get("questions") or [])),
        reverse=True,
    )
    winner = ranked[0]
    losers = ranked[1:]

    course = normalize_course_id(winner.get("course") or "BALLB")
    semester = int(winner.get("semester") or 1)
    code = sanitize_code(winner.get("code") or "")
    title = str(winner.get("title") or code).strip()

    all_paper_codes: set[str] = set()
    all_years: set[int] = set()
    alias_sources: list[Any] = []
    for d in ranked:
        pc_raw = str(d.get("paper_code") or "")
        for part in re.split(r"[/,]+", pc_raw):
            clean_pc = part.strip()
            if clean_pc:
                all_paper_codes.add(clean_pc)
                alias_sources.append(clean_pc)
        d_code = sanitize_code(d.get("code") or "")
        if d_code:
            alias_sources.append(d_code)
            _, pad_aliases = canonicalize_subject_code(d_code, course=course)
            alias_sources.append(pad_aliases)
        alias_sources.append(d.get("aliases"))
        for y in d.get("years_covered") or []:
            if str(y).isdigit():
                all_years.add(int(y))

    paper_code = " / ".join(sorted(all_paper_codes))
    eq_rule = find_criminal_law_equivalence(code=code, title=title, paper_code=paper_code)
    if eq_rule:
        title = eq_rule["title"]
        alias_sources.append(eq_rule["aliases"])

    aliases = merge_aliases(*alias_sources)
    aliases = strip_conflicting_criminal_aliases(aliases, eq_rule)

    # Deduplicate questions within each section, starting from winner so newer 2023 wording leads.
    kept_qs: list[dict[str, Any]] = []
    sec_max_num: dict[str, int] = {"C": 0, "B": 0, "A": 0}
    deduped_q_count = 0
    added_q_count = 0

    for d_idx, doc in enumerate(ranked):
        qs = doc.get("questions") if isinstance(doc.get("questions"), list) else []
        for raw_q in sorted(qs, key=_natural_qid_key):
            if not isinstance(raw_q, dict):
                continue
            sec = str(raw_q.get("section") or "C").strip().upper()
            if sec not in {"C", "B", "A"}:
                sec = "C"
            yrs = sorted({int(y) for y in (raw_q.get("years") or []) if str(y).isdigit()})
            all_years.update(yrs)

            matched_target: dict[str, Any] | None = None
            if d_idx > 0:
                for cand in kept_qs:
                    if str(cand.get("section") or "").upper() == sec and _questions_are_equivalent(cand, raw_q):
                        matched_target = cand
                        break

            if matched_target is not None:
                merged_yrs = sorted(set(matched_target.get("years") or []) | set(yrs))
                matched_target["years"] = merged_yrs
                rc = max(
                    int(matched_target.get("repeat_count") or 0),
                    int(raw_q.get("repeat_count") or 0),
                    len(merged_yrs),
                )
                matched_target["repeat_count"] = rc
                matched_target["badge"] = badge_for_repeat_count(rc)
                if not str(matched_target.get("question_hi") or "").strip() and str(raw_q.get("question_hi") or "").strip():
                    matched_target["question_hi"] = str(raw_q["question_hi"]).strip()
                if is_empty_answer(matched_target.get("answer_en")) and not is_empty_answer(raw_q.get("answer_en")):
                    matched_target["answer_en"] = raw_q["answer_en"]
                if is_empty_answer(matched_target.get("answer_hinglish")) and not is_empty_answer(raw_q.get("answer_hinglish")):
                    matched_target["answer_hinglish"] = raw_q["answer_hinglish"]
                deduped_q_count += 1
            else:
                q_copy = dict(raw_q)
                q_copy["section"] = sec
                q_copy["years"] = yrs
                rc = max(int(q_copy.get("repeat_count") or 0), len(yrs))
                q_copy["repeat_count"] = rc
                q_copy["badge"] = badge_for_repeat_count(rc)
                existing_ids = {str(x.get("id") or "").upper() for x in kept_qs}
                desired_id = str(q_copy.get("id") or "").strip().upper()
                if not desired_id or desired_id in existing_ids:
                    sec_max_num[sec] += 1
                    desired_id = f"{sec}{sec_max_num[sec]}"
                    while desired_id in existing_ids:
                        sec_max_num[sec] += 1
                        desired_id = f"{sec}{sec_max_num[sec]}"
                q_copy["id"] = desired_id
                m_num = re.search(r"(\d+)", desired_id)
                if m_num:
                    sec_max_num[sec] = max(sec_max_num[sec], int(m_num.group(1)))
                kept_qs.append(q_copy)
                if d_idx > 0:
                    added_q_count += 1

    kept_qs.sort(key=_natural_qid_key)
    merged_doc: dict[str, Any] = {
        "course": course,
        "semester": semester,
        "code": code,
        "title": title,
        "paper_code": paper_code,
        "max_marks": int(winner.get("max_marks") or 100),
        "years_covered": sorted(all_years),
        "status": winner.get("status") or "Auto-Processed via Gemini 2.5 Flash",
        "questions": kept_qs,
    }
    if aliases:
        merged_doc["aliases"] = aliases
    display_code = str(winner.get("display_code") or "").strip()
    if display_code:
        merged_doc["display_code"] = display_code
    stats = {
        "kept_code": code,
        "merged_from": [sanitize_code(str(l.get("code") or "")) for l in losers],
        "deduped_questions": deduped_q_count,
        "added_questions": added_q_count,
        "total_questions": len(kept_qs),
    }
    return merged_doc, stats


def rebuild_catalog() -> dict[str, Any]:
    """
    Rebuilds data/catalog.json dynamically from all files in data/subjects/*.json.
    Permanently enforces:
      1. Strict course normalization (`B.COM.LL.B` -> `BCOMLLB`, `BA LLB` -> `BALLB`, `LL.B` -> `LLB`).
      2. Deduplication within `(course, semester, canonical_subject_title_key)` where the
         numerically higher paper code ALWAYS wins, lower-code files are merged & removed,
         and old codes/paper IDs are preserved in `aliases`.
      3. Automatic `sitemap.xml` regeneration.
    """
    existing_course_names = dict(COURSE_NAMES)
    if CATALOG_PATH.exists():
        try:
            old = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
            for c in old.get("courses", []):
                if c.get("id") and c.get("name"):
                    norm_cid = normalize_course_id(str(c["id"]))
                    if norm_cid not in existing_course_names:
                        existing_course_names[norm_cid] = str(c["name"])
        except Exception:
            pass

    grouped_files: dict[tuple[str, int, str], list[tuple[Path, dict[str, Any], bool]]] = defaultdict(list)
    for json_path in sorted(SUBJECTS_DIR.glob("*.json")):
        try:
            data = json.loads(json_path.read_text(encoding="utf-8"))
        except Exception as exc:
            print(f"[WARN] Skipping unreadable JSON {json_path.name}: {exc}", file=sys.stderr)
            continue

        orig_course = str(data.get("course") or "BALLB").strip()
        course = normalize_course_id(orig_course)
        raw_code = sanitize_code(str(data.get("code") or json_path.stem))
        canon_code, pad_aliases = canonicalize_subject_code(raw_code, course=course)
        try:
            semester = int(data.get("semester") or 1)
        except (TypeError, ValueError):
            semester = 1
        title = str(data.get("title") or canon_code).strip()
        paper_code = str(data.get("paper_code") or "").strip()

        eq_rule = find_criminal_law_equivalence(code=canon_code, title=title, paper_code=paper_code)
        aliases = merge_aliases(
            data.get("aliases"),
            pad_aliases,
            eq_rule["aliases"] if eq_rule else None,
        )
        aliases = strip_conflicting_criminal_aliases(aliases, eq_rule)

        changed_single = (
            data.get("course") != course
            or data.get("code") != canon_code
            or (aliases and data.get("aliases") != aliases)
        )
        if changed_single:
            data["course"] = course
            data["code"] = canon_code
            if aliases:
                data["aliases"] = aliases

        tkey = canonical_subject_title_key(title, code=canon_code, paper_code=paper_code)
        grouped_files[(course, semester, tkey)].append((json_path, data, changed_single))

    course_sems: dict[str, set[int]] = defaultdict(set)
    subjects_list: list[dict[str, Any]] = []
    merged_summary: list[dict[str, Any]] = []

    for (course, semester, _tkey), items in sorted(grouped_files.items()):
        if len(items) > 1:
            merged_doc, stats = merge_subject_documents([doc for _, doc, _ in items])
            winner_code = merged_doc["code"]
            winner_path = SUBJECTS_DIR / f"{winner_code}.json"
            atomic_write_json(winner_path, merged_doc)
            for old_path, _, _ in items:
                if old_path.resolve() != winner_path.resolve() and old_path.exists():
                    old_path.unlink()
            merged_summary.append(stats)
            print(
                f"[DEDUPE] {course} Sem {semester}: merged {', '.join(stats['merged_from'])} -> {winner_code} "
                f"(deduped {stats['deduped_questions']} Qs, added {stats['added_questions']} unique Qs, total {stats['total_questions']})"
            )
            final_path, final_data = winner_path, merged_doc
        else:
            orig_path, doc, changed_single = items[0]
            target_path = SUBJECTS_DIR / f"{doc['code']}.json"
            if changed_single or orig_path.resolve() != target_path.resolve():
                atomic_write_json(target_path, doc)
                if orig_path.resolve() != target_path.resolve() and orig_path.exists():
                    orig_path.unlink()
                print(f"[NORM] Normalized {orig_path.name} -> {target_path.name} (course={doc['course']})")
            final_path, final_data = target_path, doc

        code = str(final_data.get("code") or final_path.stem).strip()
        course_sems[course].add(semester)

        years = final_data.get("years_covered") if isinstance(final_data.get("years_covered"), list) else []
        questions = final_data.get("questions") if isinstance(final_data.get("questions"), list) else []

        entry_obj: dict[str, Any] = {
            "course": course,
            "semester": semester,
            "code": code,
            "title": str(final_data.get("title") or code).strip(),
            "paper_code": str(final_data.get("paper_code") or "").strip(),
            "max_marks": int(final_data.get("max_marks") or 100),
            "years_covered": sorted({int(y) for y in years if str(y).isdigit()}),
            "question_count": len(questions),
            "data_file": f"data/subjects/{final_path.name}",
        }
        disp_code = str(final_data.get("display_code") or "").strip()
        if disp_code:
            entry_obj["display_code"] = disp_code
        eq_rule = find_criminal_law_equivalence(
            code=entry_obj["code"],
            title=entry_obj["title"],
            paper_code=entry_obj["paper_code"],
        )
        aliases = merge_aliases(
            final_data.get("aliases"),
            canonicalize_subject_code(code, course=course)[1],
            eq_rule["aliases"] if eq_rule else None,
        )
        aliases = strip_conflicting_criminal_aliases(aliases, eq_rule)
        if aliases:
            entry_obj["aliases"] = aliases
        subjects_list.append(entry_obj)

    subjects_list.sort(key=lambda s: (s["course"], s["semester"], s["code"]))
    courses_list = [
        {
            "id": cid,
            "name": existing_course_names.get(cid, COURSE_NAMES.get(cid, cid)),
            "semesters": sorted(sems),
        }
        for cid, sems in sorted(course_sems.items())
    ]

    catalog = {
        "university": "Chaudhary Charan Singh University (CCSU), Meerut",
        "generated_at": dt.date.today().isoformat(),
        "courses": courses_list,
        "subjects": subjects_list,
    }
    atomic_write_json(CATALOG_PATH, catalog)
    try:
        display_path = CATALOG_PATH.resolve().relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        display_path = CATALOG_PATH
    print(f"[OK] Rebuilt {display_path} ({len(courses_list)} course(s), {len(subjects_list)} subject(s)).")
    if merged_summary:
        print(f"[OK] Deduplicated {len(merged_summary)} duplicate subject group(s).")

    # Regenerate static SEO pages, sitemap.xml & robots.txt automatically for live workspace catalog
    if CATALOG_PATH.resolve() == (PROJECT_ROOT / "data" / "catalog.json").resolve():
        try:
            import build_seo_pages
            build_seo_pages.build_all(catalog)
        except Exception as seo_exc:
            print(f"[WARN] Static SEO page rebuild failed ({seo_exc}); falling back to sitemap only.", file=sys.stderr)
            rebuild_sitemap(catalog)
    return catalog


def rebuild_sitemap(catalog: dict[str, Any], sitemap_path: Path = SITEMAP_PATH) -> Path:
    """Generates SEO sitemap.xml with homepage and every crawlable /?subject=CODE URL."""
    from urllib.parse import quote
    from xml.sax.saxutils import escape as xml_escape

    lastmod = str(catalog.get("generated_at") or dt.date.today().isoformat())
    urls: list[tuple[str, str, str]] = [
        (f"{SITE_BASE_URL}/", "weekly", "1.0"),
    ]
    for subj in catalog.get("subjects") or []:
        code = str(subj.get("code") or "").strip()
        if not code:
            continue
        sem = int(subj.get("semester") or 0)
        priority = "0.9" if sem in (1, 9) else "0.8"
        urls.append((f"{SITE_BASE_URL}/?subject={quote(code, safe='-')}", "monthly", priority))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, changefreq, priority in urls:
        lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(loc)}</loc>",
                f"    <lastmod>{xml_escape(lastmod)}</lastmod>",
                f"    <changefreq>{changefreq}</changefreq>",
                f"    <priority>{priority}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")

    tmp = sitemap_path.with_suffix(".xml.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(sitemap_path)
    try:
        display = sitemap_path.resolve().relative_to(PROJECT_ROOT.resolve())
    except ValueError:
        display = sitemap_path
    print(f"[OK] Regenerated {display} ({len(urls)} URL(s)).")
    return sitemap_path


def run_inbox_mode(model: str, delay: float, dry_run: bool) -> int:
    files = sorted(
        p for p in INBOX_DIR.iterdir()
        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        print("[INFO] inbox_pdfs/ is currently empty. Drop past-year PDF/image files into inbox_pdfs/ and re-run!")
        print("       Tip: Run `python scripts/auto_magic.py --fill-answers` to generate missing answers in existing subjects.")
        return 0

    print(f"[INFO] Found {len(files)} file(s) in inbox_pdfs/:")
    for f in files:
        print(f"  - {f.name} ({f.stat().st_size / 1024:.1f} KB)")

    if dry_run:
        print("[DRY-RUN] Skipping Gemini metadata detection, merge, file move, and catalog rebuild.")
        return 0

    api_key = load_api_key()
    client = make_client(api_key)

    print("\n[STEP 1/3] Auto-detecting subject metadata via Gemini 2.5 Flash...")
    existing_by_group: dict[tuple[str, int, str], list[tuple[Path, dict[str, Any]]]] = defaultdict(list)
    for json_path in sorted(SUBJECTS_DIR.glob("*.json")):
        try:
            ex_doc = json.loads(json_path.read_text(encoding="utf-8"))
            ex_course = normalize_course_id(ex_doc.get("course") or "BALLB")
            ex_sem = int(ex_doc.get("semester") or 1)
            ex_code = sanitize_code(ex_doc.get("code") or json_path.stem)
            ex_title = str(ex_doc.get("title") or ex_code)
            ex_pc = str(ex_doc.get("paper_code") or "")
            ex_tkey = canonical_subject_title_key(ex_title, code=ex_code, paper_code=ex_pc)
            existing_by_group[(ex_course, ex_sem, ex_tkey)].append((json_path, ex_doc))
        except Exception:
            continue

    groups: dict[tuple[str, int, str], list[tuple[Path, dict[str, Any]]]] = defaultdict(list)
    failed_files: list[Path] = []

    for idx, file_path in enumerate(files):
        try:
            meta = detect_file_metadata(client, model, file_path)
            tkey = canonical_subject_title_key(meta["title"], code=meta["code"], paper_code=meta.get("paper_code", ""))
            gkey = (meta["course"], meta["semester"], tkey)
            print(
                f"  [{idx + 1}/{len(files)}] {file_path.name} -> "
                f"{meta['course']} Sem {meta['semester']} | {meta['code']} | "
                f"{meta['title']} | year={meta['year']}"
            )
            groups[gkey].append((file_path, meta))
        except Exception as exc:
            print(f"  [ERROR] Failed to inspect {file_path.name}: {exc}", file=sys.stderr)
            failed_files.append(file_path)
        if idx < len(files) - 1 and delay > 0:
            time.sleep(delay)

    if not groups:
        print("[ERROR] No files could be classified.", file=sys.stderr)
        return 1

    print(f"\n[STEP 2/3] Merging & solving {len(groups)} subject group(s)...")
    processed_any = False

    for gkey, items in sorted(groups.items()):
        group_files = [p for p, _ in items]
        group_metas = [m for _, m in items]
        existing_items = existing_by_group.get(gkey, [])

        # Higher paper code wins across all incoming PDFs AND matching existing subject JSONs.
        candidate_codes = [sanitize_code(m["code"]) for m in group_metas] + [
            sanitize_code(str(ed.get("code") or ep.stem)) for ep, ed in existing_items
        ]
        code = max(candidate_codes, key=code_sort_key)
        all_group_aliases = merge_aliases(
            *[m.get("aliases") for m in group_metas],
            [c for c in candidate_codes if c != code],
        )
        for m in group_metas:
            m["code"] = code
            m["aliases"] = merge_aliases(m.get("aliases"), all_group_aliases)

        out_path = SUBJECTS_DIR / f"{code}.json"
        existing_data = None
        if len(existing_items) > 1:
            existing_data, _ = merge_subject_documents([ed for _, ed in existing_items])
        elif len(existing_items) == 1:
            existing_data = existing_items[0][1]
        elif out_path.exists():
            try:
                existing_data = json.loads(out_path.read_text(encoding="utf-8"))
            except Exception:
                existing_data = None

        print(f"  -> Processing {code} ({len(group_files)} file(s))...")
        try:
            merged = merge_and_solve_group(client, model, code, group_metas, group_files, existing_data)
            atomic_write_json(out_path, merged)
            for ep, _ in existing_items:
                if ep.resolve() != out_path.resolve() and ep.exists():
                    ep.unlink()
                    print(f"  [DEDUPE] Removed lower-code file {ep.name} (merged into {code}.json)")
            print(f"  [OK] Saved {out_path.relative_to(PROJECT_ROOT)} ({len(merged['questions'])} questions)")

            for src in group_files:
                dest = unique_destination(PROCESSED_DIR, src.name)
                shutil.move(str(src), str(dest))
                print(f"  [moved] {src.name} -> processed_pdfs/{dest.name}")
            processed_any = True
        except Exception as exc:
            print(f"  [ERROR] Failed group {code}: {exc}", file=sys.stderr)

        if delay > 0:
            time.sleep(delay)

    if processed_any:
        print("\n[STEP 3/3] Rebuilding data/catalog.json...")
        rebuild_catalog()

    if failed_files:
        print(f"[WARN] {len(failed_files)} file(s) stayed in inbox_pdfs/ due to errors.")
        return 1
    return 0


def generate_single_question_answers(
    client: Any,
    model: str,
    subject: dict[str, Any],
    question: dict[str, Any],
) -> dict[str, str]:
    marks = int(question.get("marks") or 10)
    section = str(question.get("section") or "C").upper()
    if section == "C":
        en_depth = (
            f"Write a full {marks}-mark Exam-Ready English Answer following the blueprint: "
            "**Introduction** -> 5 to 6 numbered **Bold Headings** with crisp bullet points -> "
            "**Landmark Case Laws / Examples** (only real, accurate cases) -> **Conclusion**."
        )
    elif section == "B":
        en_depth = (
            f"Write a concise {marks}-mark Exam-Ready English Answer: "
            "**Introduction** -> 3 to 4 **Bold Headings** with key points -> brief **Case Law / Example** (if applicable) -> **Conclusion**."
        )
    else:
        en_depth = (
            f"Write a crisp, high-scoring {marks}-mark Exam-Ready English Answer with definition/provision, "
            "2–3 concise bullet points, and a 1-line conclusion."
        )

    schema = get_answer_schema()
    eq_rule = find_criminal_law_equivalence(
        code=str(subject.get("code") or ""),
        title=str(subject.get("title") or ""),
        paper_code=str(subject.get("paper_code") or ""),
    )
    dual_instruction = (
        f"5. {DUAL_SECTION_CITATION_RULE}"
        if eq_rule
        else f"5. If the question references IPC/BNS, CrPC/BNSS, or IEA/BSA provisions, apply this rule: {DUAL_SECTION_CITATION_RULE}"
    )
    prompt = f"""You are a senior CCSU Meerut university professor writing original, exam-ready solved answers.

Subject: {subject.get("course")} Sem {subject.get("semester")} — {subject.get("code")}: {subject.get("title")}
Section: {section} ({marks} Marks)
Question (English): {question.get("question_en", "")}
Question (Hindi): {question.get("question_hi", "")}
Repeated Years: {question.get("years", [])}

Instructions:
1. {en_depth}
2. Write a memorable **2-Minute Hinglish Explanation** in simple conversational Roman Hinglish (no Devanagari script needed) covering: **Simple Summary**, 2–4 bullet key points, **Memory Hook**, and **Exam Tip**.
3. Use clean plain text with `**Bold Heading**` markers and blank lines between paragraphs. No markdown tables or code fences.
4. Cite only real, well-verified Indian statutes and landmark cases; never fabricate citations.
{dual_instruction}
6. Return strictly valid JSON matching the schema with fields `answer_en` and `answer_hinglish`.
"""
    try:
        data = call_gemini_json(
            client,
            model,
            prompt,
            temperature=0.25,
            response_schema=schema,
            max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
        )
        ans_en = str(data.get("answer_en") or "").strip()
        ans_hi = str(data.get("answer_hinglish") or "").strip()
        if ans_en and ans_hi:
            return {"answer_en": ans_en, "answer_hinglish": ans_hi}
        raise RuntimeError("Gemini returned empty answer_en or answer_hinglish.")
    except Exception as first_err:
        print(f"    [fallback retry] Primary attempt failed ({first_err}); retrying with simplified prompt...")
        time.sleep(2.0)
        simplified_prompt = f"""Write two concise, original CCSU exam study fields for this law question.
Subject: {subject.get("title")} ({subject.get("code")}), Section {section} ({marks} marks).
Question: {question.get("question_en", "")}
{"For IPC/BNS, CrPC/BNSS, or IEA/BSA sections, cite the NEW 2023 Act section first and the old Act section in brackets (e.g. Section 103 BNS (formerly Section 302 IPC))." if eq_rule else ""}

Return JSON with:
- answer_en: Structured academic English answer with **Introduction**, numbered **Bold Headings** with brief points, real legal provisions/cases if applicable, and **Conclusion**. Keep it clear and concise.
- answer_hinglish: Short 2-minute Roman Hinglish breakdown with **Simple Summary**, 3 bullet points, **Memory Hook**, and **Exam Tip**.
"""
        data = call_gemini_json(
            client,
            model,
            simplified_prompt,
            temperature=0.2,
            response_schema=schema,
            max_output_tokens=DEFAULT_MAX_OUTPUT_TOKENS,
        )
        return {
            "answer_en": str(data.get("answer_en") or "").strip(),
            "answer_hinglish": str(data.get("answer_hinglish") or "").strip(),
        }


def is_empty_answer(val: Any) -> bool:
    return not (isinstance(val, str) and val.strip()) and not (isinstance(val, dict) and bool(val))


def run_fill_answers_mode(model: str, delay: float, code_filter: str | None, dry_run: bool) -> int:
    subject_files = sorted(SUBJECTS_DIR.glob("*.json"))
    if code_filter:
        wanted = sanitize_code(code_filter)
        subject_files = [p for p in subject_files if p.stem.upper() == wanted]
        if not subject_files:
            print(f"[ERROR] No subject file found for code: {wanted}", file=sys.stderr)
            return 1

    # Count missing answers first
    total_missing = 0
    plan: list[tuple[Path, dict[str, Any], list[dict[str, Any]]]] = []
    for path in subject_files:
        data = json.loads(path.read_text(encoding="utf-8"))
        qs = data.get("questions") if isinstance(data.get("questions"), list) else []
        missing = [q for q in qs if is_empty_answer(q.get("answer_en")) or is_empty_answer(q.get("answer_hinglish"))]
        if missing:
            plan.append((path, data, missing))
            total_missing += len(missing)

    if total_missing == 0:
        print("[OK] All questions across selected subject JSONs already have answer_en and answer_hinglish!")
        rebuild_catalog()
        return 0

    print(f"[INFO] Found {total_missing} question(s) missing answers across {len(plan)} subject(s):")
    for path, data, missing in plan:
        print(f"  - {data.get('code', path.stem)}: {len(missing)} missing")

    if dry_run:
        print("[DRY-RUN] Skipping Gemini API calls and file writes.")
        return 0

    api_key = load_api_key()
    client = make_client(api_key)

    filled_total = 0
    try:
        for path, data, missing in plan:
            code = data.get("code", path.stem)
            print(f"\n[SUBJECT] {code} — {data.get('title', '')} ({len(missing)} question(s) to fill)")
            subject_changed = False

            for idx, q in enumerate(missing, start=1):
                qid = q.get("id", f"Q{idx}")
                print(f"  [{idx}/{len(missing)}] Solving {code} {qid}...")
                try:
                    ans = generate_single_question_answers(client, model, data, q)
                    if is_empty_answer(q.get("answer_en")) and ans["answer_en"]:
                        q["answer_en"] = ans["answer_en"]
                        subject_changed = True
                    if is_empty_answer(q.get("answer_hinglish")) and ans["answer_hinglish"]:
                        q["answer_hinglish"] = ans["answer_hinglish"]
                        subject_changed = True
                    filled_total += 1
                except KeyboardInterrupt:
                    if subject_changed:
                        atomic_write_json(path, data)
                        print(f"\n  [SAVED] Partial progress saved to {path.relative_to(PROJECT_ROOT)}")
                    raise
                except Exception as exc:
                    print(f"  [ERROR] Could not generate {code} {qid}: {exc}", file=sys.stderr)

                if delay > 0:
                    time.sleep(delay)

            if subject_changed:
                atomic_write_json(path, data)
                print(f"  [SAVED] Progress saved to {path.relative_to(PROJECT_ROOT)}")
    except KeyboardInterrupt:
        print("\n[INTERRUPTED] Stopped by user. Saving completed subject progress and updating catalog...")
        rebuild_catalog()
        return 130

    print(f"\n[OK] Filled answers for {filled_total}/{total_missing} question(s).")
    rebuild_catalog()
    return 0


def run_firebase_deploy() -> int:
    firebase_bin = (
        (shutil.which("firebase.cmd") if os.name == "nt" else None)
        or shutil.which("firebase")
        or shutil.which("firebase.cmd")
    )
    if not firebase_bin:
        print("[ERROR] Firebase CLI not found in PATH. Install via `npm install -g firebase-tools`.", file=sys.stderr)
        return 1
    print("\n[DEPLOY] Running `firebase deploy --only hosting`...")
    proc = subprocess.run([firebase_bin, "deploy", "--only", "hosting"], cwd=str(PROJECT_ROOT))
    return proc.returncode


def find_processed_pdfs_for_subject(subject: dict[str, Any]) -> list[Path]:
    """
    Matches PDFs in `processed_pdfs/` belonging to `subject` using strict exact token
    matching on its own `paper_code` tokens + `code` + padded old code (so `NS-3439`
    never grabs `NS-3439A`, and `K-5006` never grabs BALLB's `NS-3816`).
    Deduplicates identical files by SHA-256 hash.
    """
    import hashlib

    course = normalize_course_id(subject.get("course") or "BALLB")
    code = sanitize_code(subject.get("code") or "")
    _, pad_aliases = canonicalize_subject_code(code, course=course)

    strict_tokens: set[str] = set()
    numeric_tokens: set[str] = set()

    def _register(raw_tok: str) -> None:
        t = re.sub(r"\s+", "", str(raw_tok or "").strip().upper())
        if not t:
            return
        # Strip non-elective flags like (N), (O), (CV-III), while preserving elective letter e.g. NS-3439(A) -> NS-3439A
        opt_m = re.fullmatch(r"([A-Z]{1,4}-?\d{3,6})\(([A-D])\)", t)
        if opt_m:
            t = f"{opt_m.group(1)}{opt_m.group(2)}"
        else:
            t = re.sub(r"\((?:N|O|NEW|OLD|CV[-_A-Z0-9]*)\)$", "", t)
        t_clean = sanitize_code(t)
        if not t_clean:
            return
        strict_tokens.add(t_clean)
        strict_tokens.add(t_clean.replace("-", ""))
        if re.fullmatch(r"\d{4,6}", t_clean):
            numeric_tokens.add(t_clean)
        # Also allow bare 4-6 digit match for printed series paper codes like NS-3563 -> 3563
        # (but NOT for BL-9010 / K-5006 style codes or elective-suffix codes like NS-3439A).
        pm = re.fullmatch(r"(?:NS|NP|ND|A)-(\d{4,6})", t_clean)
        if pm:
            numeric_tokens.add(pm.group(1))

    for part in re.split(r"[/,\s]+", str(subject.get("paper_code") or "")):
        _register(part)
    _register(code)
    for pa in pad_aliases:
        _register(pa)
    if is_ballb_sem5_bns_ipc(course, subject.get("semester"), code, str(subject.get("paper_code") or ""), str(subject.get("title") or "")):
        _register("BL-5001")
        _register("BL-5006")

    matched: list[Path] = []
    seen_hashes: set[str] = set()
    if not PROCESSED_DIR.exists():
        return []

    for pdf in sorted(PROCESSED_DIR.glob("*.pdf")):
        stem_up = pdf.stem.upper()
        # Filename format from web_fetch.py: <COURSE>_<FILECODE>_<YEAR>[_<SUFFIX>].pdf
        parts = stem_up.split("_")
        if len(parts) < 2:
            continue
        file_code = sanitize_code(parts[1])
        file_code_compact = file_code.replace("-", "")

        is_hit = file_code in strict_tokens or file_code_compact in strict_tokens
        if not is_hit and numeric_tokens:
            for num in numeric_tokens:
                if re.fullmatch(rf"(?:[A-Z]+-)?{re.escape(num)}", file_code):
                    is_hit = True
                    break
        if not is_hit:
            continue

        digest = hashlib.sha256(pdf.read_bytes()).hexdigest()
        if digest in seen_hashes:
            continue
        seen_hashes.add(digest)
        matched.append(pdf)

    def _pdf_sort_key(p: Path) -> tuple[int, str]:
        ym = re.findall(r"(20[1-3]\d)", p.stem)
        return (int(ym[-1]) if ym else 0, p.name)

    matched.sort(key=_pdf_sort_key)
    return matched


def _resolve_subject_path(raw_code: str) -> tuple[Path | None, dict[str, Any] | None]:
    wanted = sanitize_code(raw_code)
    direct = SUBJECTS_DIR / f"{wanted}.json"
    if direct.exists():
        return direct, json.loads(direct.read_text(encoding="utf-8"))
    for p in sorted(SUBJECTS_DIR.glob("*.json")):
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if sanitize_code(doc.get("code") or p.stem) == wanted:
            return p, doc
        aliases_up = {sanitize_code(str(a)) for a in (doc.get("aliases") or []) if str(a).strip()}
        if wanted in aliases_up:
            return p, doc
    return None, None


def run_re_extract_mode(model: str | None, delay: float, codes_raw: str, dry_run: bool) -> int:
    codes = [c.strip() for c in str(codes_raw or "").split(",") if c.strip()]
    if not codes:
        print("[ERROR] --re-extract requires at least one subject code (e.g., --re-extract BL-9010).", file=sys.stderr)
        return 1

    client = None
    if not dry_run:
        api_key = load_api_key()
        client = make_client(api_key)

    processed_any = False
    had_error = False

    for idx, raw_code in enumerate(codes):
        subj_path, existing_data = _resolve_subject_path(raw_code)
        if subj_path is None or existing_data is None:
            print(f"[ERROR] Could not find existing subject JSON for code: {raw_code}", file=sys.stderr)
            had_error = True
            continue

        code = sanitize_code(existing_data.get("code") or subj_path.stem)
        pdfs = find_processed_pdfs_for_subject(existing_data)
        print(f"\n[RE-EXTRACT] {code} — {existing_data.get('title', '')}")
        print(f"  Matched {len(pdfs)} PDF(s) in processed_pdfs/:")
        for p in pdfs:
            print(f"    - {p.name} ({p.stat().st_size / 1024:.1f} KB)")

        if not pdfs:
            print(f"  [WARN] No matching PDFs found in processed_pdfs/ for {code} (paper_code={existing_data.get('paper_code')}).", file=sys.stderr)
            had_error = True
            continue

        if dry_run:
            print(f"  [DRY-RUN] Current breakdown: {format_repeat_breakdown(existing_data)}")
            print(f"  [DRY-RUN] Would run Step A with {STEP_A_MODEL_CHAIN[0]} and Step B with {MODEL_FALLBACK_CHAIN[0]}.")
            continue

        group_metas: list[dict[str, Any]] = []
        for p in pdfs:
            ym = re.findall(r"(20[1-3]\d)", p.stem)
            yr = int(ym[-1]) if ym else None
            group_metas.append(
                {
                    "course": normalize_course_id(existing_data.get("course") or "BALLB"),
                    "semester": int(existing_data.get("semester") or 1),
                    "code": code,
                    "title": str(existing_data.get("title") or code),
                    "paper_code": str(existing_data.get("paper_code") or ""),
                    "year": yr,
                    "max_marks": int(existing_data.get("max_marks") or 100),
                    "aliases": existing_data.get("aliases") or [],
                    "display_code": existing_data.get("display_code") or "",
                }
            )

        try:
            merged = merge_and_solve_group(
                client,
                model,
                code,
                group_metas,
                pdfs,
                existing_data,
                re_extract=True,
            )
            atomic_write_json(subj_path, merged)
            print(f"  [OK] Updated {subj_path.relative_to(PROJECT_ROOT)}")
            print(f"  [BREAKDOWN] {format_repeat_breakdown(merged)}")
            processed_any = True
        except Exception as exc:
            print(f"  [ERROR] Failed --re-extract for {code}: {exc}", file=sys.stderr)
            had_error = True

        if idx < len(codes) - 1 and delay > 0:
            time.sleep(delay)

    if processed_any:
        print("\n[CATALOG] Rebuilding data/catalog.json & sitemap.xml...")
        rebuild_catalog()

    return 1 if had_error and not processed_any else 0


def main(argv: list[str] | None = None) -> int:
    ensure_directories()
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.re_extract:
            rc = run_re_extract_mode(args.model, max(0.0, args.delay), args.re_extract, args.dry_run)
        elif args.fill_answers:
            rc = run_fill_answers_mode(args.model, max(0.0, args.delay), args.code, args.dry_run)
        else:
            rc = run_inbox_mode(args.model, max(0.0, args.delay), args.dry_run)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if rc == 0 and args.deploy and not args.dry_run:
        rc = run_firebase_deploy()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
