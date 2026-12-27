#!/usr/bin/env python3
"""
CCSU Smart — Automated Rolling Top-5 Years Question Paper Updater

Reads newly dropped PDF/image question papers from `incoming_papers/`,
extracts subject metadata + Section C/B/A questions using Gemini API
(`GEMINI_API_KEY` from environment / `.env`), applies a strict rolling
Top-5 latest years window (archiving displaced oldest year snapshots to
`data/archive/<CODE>_<YEAR>.json`), merges exact & paraphrased repeats,
generates Exam-Ready English + 2-Minute Hinglish answers (with dual BNS/IPC,
BNSS/CrPC, or BSA/IEA citations for criminal law) ONLY for new questions
missing answers, moves processed files to `incoming_papers/processed/`,
rebuilds `data/catalog.json` + static SEO pages (`build_seo_pages.py`),
and bumps `sw.js` CACHE_VERSION.

Safety:
  - Never invents questions, paper codes, or unverified exam years.
  - Supports `--dry-run` (zero mutations to live data/archive/sw.js/files).
  - Supports `--fixture-json` for offline schema & rolling Top-5 testing.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import auto_magic as am  # noqa: E402

INCOMING_DIR = PROJECT_ROOT / "incoming_papers"
INCOMING_PROCESSED_DIR = INCOMING_DIR / "processed"
ARCHIVE_DIR = PROJECT_ROOT / "data" / "archive"
SUBJECTS_DIR = PROJECT_ROOT / "data" / "subjects"
SW_PATH = PROJECT_ROOT / "sw.js"

TOP_N_YEARS = 5
SUPPORTED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
DEFAULT_MODEL = "gemini-2.5-flash"


def parse_filename_hint(path: Path) -> tuple[str | None, int | None]:
    """Extracts optional (CODE, YEAR) hint from filenames like `BL-5006_2026.pdf`."""
    stem = path.stem.strip()
    ym = re.search(r"(?:^|[_\-\s])(20\d{2}|19\d{2})(?:$|[_\-\s])", stem)
    year = int(ym.group(1)) if ym else None
    code_part = stem[: ym.start()] if ym else stem
    code_part = re.sub(r"^(BALLB|BCOMLLB|BBALLB|LLB|BCOM|BSC|BED|BCA|BBA|BA)[_\-\s]+", "", code_part, flags=re.I)
    code_part = code_part.strip(" _-").upper()
    code_hint = code_part if re.match(r"^[A-Z]{1,4}-?\d{3,4}[A-Z]?$", code_part) else None
    if code_hint and "-" not in code_hint:
        m = re.match(r"^([A-Z]{1,4})(\d{3,4}[A-Z]?)$", code_hint)
        if m:
            code_hint = f"{m.group(1)}-{m.group(2)}"
    return code_hint, year


def get_extracted_paper_schema() -> Any:
    """Typed Pydantic schema for extracting a single incoming question paper."""
    from pydantic import BaseModel, Field

    class ExtractedQ(BaseModel):
        section: str = Field(description="One of 'C', 'B', or 'A'")
        marks: int = Field(description="Marks for this question (e.g., 20, 10, 4)")
        question_en: str = Field(description="Verbatim cleaned English question text (no watermarks)")
        question_hi: str = Field(default="", description="Hindi Devanagari text if printed, else empty string")

    class ExtractedPaper(BaseModel):
        course: str = Field(description="Course code e.g. BALLB, LLB, BCOMLLB")
        semester: int = Field(description="Semester number 1-10")
        code: str = Field(description="Subject code printed on paper e.g. BL-5006, K-1006")
        title: str = Field(description="Subject title printed on paper")
        paper_code: str = Field(default="", description="University paper ID e.g. NS-3441 or NP-3441")
        year: int = Field(description="4-digit exam year printed on paper")
        max_marks: int = Field(default=100, description="Maximum marks printed on paper")
        questions: list[ExtractedQ]

    return ExtractedPaper


def extract_paper_with_gemini(client: Any, model: str, file_path: Path) -> dict[str, Any]:
    prompt = (
        "You are reading a scanned CCSU Meerut university exam question paper.\n"
        "Extract ONLY genuine questions actually printed on this paper (NEVER invent questions or guess missing pages).\n"
        "Ignore scanner watermarks, phone numbers, Telegram/website stamps, and advertisements.\n"
        "Return:\n"
        "- course (e.g., BALLB, LLB, BCOMLLB)\n"
        "- semester (integer)\n"
        "- code (e.g., BL-5006, BL-9010, K-5006)\n"
        "- title (subject title)\n"
        "- paper_code (exact printed ID like NS-3441 or NP-3561 if visible)\n"
        "- year (exact 4-digit exam year printed on paper)\n"
        "- max_marks\n"
        "- questions: every question grouped into Section 'C' (long), 'B' (short), or 'A' (very short) with exact marks, "
        "clean English text (`question_en`), and Hindi Devanagari (`question_hi`) if printed."
    )

    return am.call_gemini_json(
        client=client,
        model=model,
        prompt=prompt,
        files=[file_path],
        temperature=0.1,
        response_schema=get_extracted_paper_schema(),
        model_chain_override=[model] + [m for m in am.STEP_A_MODEL_CHAIN if m != model],
    )


def _merge_paper_codes(*values: str) -> str:
    seen: list[str] = []
    for val in values:
        for tok in re.split(r"[/,]+", str(val or "")):
            clean = tok.strip().upper()
            if clean and clean not in seen:
                seen.append(clean)
    return " / ".join(seen)


def _archive_year_snapshot(subject_doc: dict[str, Any], dropped_year: int) -> dict[str, Any]:
    """Builds an archive record for a year pushed out of the rolling Top-5 window."""
    affected_qs = [
        {
            "id": q.get("id"),
            "section": q.get("section"),
            "marks": q.get("marks"),
            "question_en": q.get("question_en"),
            "question_hi": q.get("question_hi", ""),
            "years": q.get("years", []),
        }
        for q in (subject_doc.get("questions") or [])
        if dropped_year in {int(y) for y in (q.get("years") or []) if str(y).isdigit()}
    ]
    return {
        "code": subject_doc.get("code"),
        "display_code": subject_doc.get("display_code", subject_doc.get("code")),
        "course": subject_doc.get("course"),
        "semester": subject_doc.get("semester"),
        "title": subject_doc.get("title"),
        "archived_year": dropped_year,
        "archived_at": dt.date.today().isoformat(),
        "reason": f"Rolled out of Top-{TOP_N_YEARS} latest years window",
        "questions": affected_qs,
    }


def _re_sort_and_reindex_questions(questions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sec_order = {"C": 0, "B": 1, "A": 2}
    marks_default = {"C": 20, "B": 10, "A": 4}
    grouped: dict[str, list[dict[str, Any]]] = {"C": [], "B": [], "A": []}
    for q in questions:
        sec = str(q.get("section") or "C").upper()
        if sec not in grouped:
            sec = "C"
        yrs = sorted({int(y) for y in (q.get("years") or []) if str(y).isdigit()})
        q["section"] = sec
        q["marks"] = int(q.get("marks") or marks_default[sec])
        q["years"] = yrs
        q["repeat_count"] = len(yrs)
        q["badge"] = am.badge_for_repeat_count(len(yrs))
        grouped[sec].append(q)

    out: list[dict[str, Any]] = []
    for sec in ("C", "B", "A"):
        items = grouped[sec]
        items.sort(key=lambda item: (-int(item["repeat_count"]), -(item["years"][-1] if item["years"] else 0), str(item.get("question_en") or "")))
        for idx, item in enumerate(items, start=1):
            item["id"] = f"{sec}{idx}"
            out.append(item)
    out.sort(key=lambda item: (sec_order.get(item["section"], 9), int(re.sub(r"\D+", "", item["id"]) or 99)))
    return out


def apply_incoming_paper_to_subject(
    existing_doc: dict[str, Any] | None,
    extracted: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Merges an extracted single-year paper into `existing_doc`, applies the strict
    rolling Top-5 latest years window, re-evaluates repeating questions, and returns:
      (updated_doc, archive_payloads, new_unanswered_questions)
    """
    course = am.normalize_course_id(str(extracted.get("course") or (existing_doc or {}).get("course") or "BALLB"))
    semester = int(extracted.get("semester") or (existing_doc or {}).get("semester") or 1)
    raw_code = str(extracted.get("code") or (existing_doc or {}).get("code") or "").strip().upper()
    canon_code, pad_aliases = am.canonicalize_subject_code(raw_code, course=course)

    eq_meta = am.apply_criminal_law_equivalence(
        {
            "course": course,
            "semester": semester,
            "code": canon_code,
            "title": str(extracted.get("title") or (existing_doc or {}).get("title") or canon_code),
            "paper_code": str(extracted.get("paper_code") or ""),
            "aliases": pad_aliases,
        }
    )
    final_code = str(eq_meta["code"])
    new_year = int(extracted["year"])

    if existing_doc is None:
        doc: dict[str, Any] = {
            "course": eq_meta["course"],
            "semester": eq_meta["semester"],
            "code": final_code,
            "title": eq_meta["title"],
            "paper_code": str(extracted.get("paper_code") or "").strip().upper(),
            "max_marks": int(extracted.get("max_marks") or 100),
            "years_covered": [],
            "aliases": am.merge_aliases(eq_meta.get("aliases"), final_code, raw_code),
            "status": f"Rolling Top-{TOP_N_YEARS} Auto-Updated",
            "questions": [],
        }
        if eq_meta.get("display_code"):
            doc["display_code"] = eq_meta["display_code"]
    else:
        doc = json.loads(json.dumps(existing_doc))
        doc["paper_code"] = _merge_paper_codes(doc.get("paper_code", ""), str(extracted.get("paper_code") or ""))
        doc["aliases"] = am.merge_aliases(doc.get("aliases"), eq_meta.get("aliases"), raw_code, str(extracted.get("paper_code") or ""))

    all_years = sorted({int(y) for y in (doc.get("years_covered") or []) if str(y).isdigit()} | {new_year})
    dropped_years: list[int] = []
    if len(all_years) > TOP_N_YEARS:
        dropped_years = all_years[:-TOP_N_YEARS]
        kept_years = all_years[-TOP_N_YEARS:]
    else:
        kept_years = all_years
    kept_set = set(kept_years)

    # Snapshot archived years BEFORE pruning
    archive_payloads = [_archive_year_snapshot(doc, yr) for yr in dropped_years]

    # Merge incoming questions into existing pool (matching exact/paraphrased repeats)
    pool: list[dict[str, Any]] = list(doc.get("questions") or [])
    for inc in extracted.get("questions") or []:
        inc_q = {
            "section": str(inc.get("section") or "C").upper(),
            "marks": int(inc.get("marks") or (20 if str(inc.get("section") or "C").upper() == "C" else 10 if str(inc.get("section") or "").upper() == "B" else 4)),
            "question_en": str(inc.get("question_en") or "").strip(),
            "question_hi": str(inc.get("question_hi") or "").strip(),
            "years": [new_year],
            "answer_en": "",
            "answer_hinglish": "",
        }
        if not inc_q["question_en"]:
            continue

        matched = None
        for existing_q in pool:
            if am._questions_are_equivalent(existing_q, inc_q):
                matched = existing_q
                break

        if matched is not None:
            merged_yrs = sorted({int(y) for y in (matched.get("years") or []) if str(y).isdigit()} | {new_year})
            matched["years"] = merged_yrs
            if not matched.get("question_hi") and inc_q["question_hi"]:
                matched["question_hi"] = inc_q["question_hi"]
        else:
            pool.append(inc_q)

    # Prune dropped years and drop questions that have zero years remaining in Top-5
    retained: list[dict[str, Any]] = []
    for q in pool:
        pruned_yrs = sorted(y for y in {int(v) for v in (q.get("years") or []) if str(v).isdigit()} if y in kept_set)
        if not pruned_yrs:
            continue
        q["years"] = pruned_yrs
        retained.append(q)

    doc["years_covered"] = kept_years
    doc["questions"] = _re_sort_and_reindex_questions(retained)
    doc["status"] = f"Rolling Top-{TOP_N_YEARS} ({kept_years[0]}–{kept_years[-1]})"

    new_unanswered = [
        q for q in doc["questions"]
        if am.is_empty_answer(q.get("answer_en")) or am.is_empty_answer(q.get("answer_hinglish"))
    ]
    return doc, archive_payloads, new_unanswered


def bump_sw_cache_version(sw_path: Path = SW_PATH) -> tuple[str, str]:
    txt = sw_path.read_text(encoding="utf-8")
    m = re.search(r"(const\s+CACHE_VERSION\s*=\s*'ccsu-smart-v)(\d+)(')", txt)
    if not m:
        raise RuntimeError("Could not locate CACHE_VERSION in sw.js")
    old_num = int(m.group(2))
    new_num = old_num + 1
    new_txt = txt[: m.start()] + f"{m.group(1)}{new_num}{m.group(3)}" + txt[m.end() :]
    sw_path.write_text(new_txt, encoding="utf-8")
    return f"ccsu-smart-v{old_num}", f"ccsu-smart-v{new_num}"


def find_existing_subject_file(extracted: dict[str, Any]) -> tuple[Path, dict[str, Any] | None]:
    course = am.normalize_course_id(str(extracted.get("course") or "BALLB"))
    semester = int(extracted.get("semester") or 1)
    raw_code = str(extracted.get("code") or "").strip().upper()
    canon_code, _ = am.canonicalize_subject_code(raw_code, course=course)
    eq_meta = am.apply_criminal_law_equivalence(
        {
            "course": course,
            "semester": semester,
            "code": canon_code,
            "title": str(extracted.get("title") or canon_code),
            "paper_code": str(extracted.get("paper_code") or ""),
            "aliases": [],
        }
    )
    final_code = str(eq_meta["code"])
    target = SUBJECTS_DIR / f"{am.sanitize_code(final_code)}.json"
    if target.exists():
        return target, json.loads(target.read_text(encoding="utf-8"))
    # Fallback: check aliases across existing subjects
    for fp in sorted(SUBJECTS_DIR.glob("*.json")):
        data = json.loads(fp.read_text(encoding="utf-8"))
        aliases = {str(a).upper() for a in (data.get("aliases") or [])}
        if str(data.get("course") or "").upper() == course and int(data.get("semester") or 0) == semester:
            if final_code.upper() in aliases or raw_code in aliases:
                return fp, data
    return target, None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CCSU Smart Rolling Top-5 Years Question Paper Updater")
    parser.add_argument("--dry-run", action="store_true", help="Simulate extraction/merge/archiving without writing files")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Primary Gemini model (default: {DEFAULT_MODEL})")
    parser.add_argument("--fixture-json", type=Path, default=None, help="Offline test JSON matching ExtractedPaper schema (no API call)")
    parser.add_argument("--skip-seo", action="store_true", help="Skip build_seo_pages.py / catalog rebuild")
    parser.add_argument("--no-sw-bump", action="store_true", help="Skip bumping sw.js CACHE_VERSION")
    args = parser.parse_args(argv)

    INCOMING_DIR.mkdir(parents=True, exist_ok=True)
    INCOMING_PROCESSED_DIR.mkdir(parents=True, exist_ok=True)
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)

    extracted_items: list[tuple[Path | None, dict[str, Any]]] = []
    if args.fixture_json:
        fixture_data = json.loads(args.fixture_json.read_text(encoding="utf-8"))
        extracted_items.append((None, fixture_data))
        print(f"[FIXTURE] Loaded {args.fixture_json} ({fixture_data.get('code')} {fixture_data.get('year')}, {len(fixture_data.get('questions') or [])} Qs)")
    else:
        files = sorted(
            p for p in INCOMING_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in SUPPORTED_EXTS
        )
        if not files:
            print("[INFO] No PDF/image files found in incoming_papers/. Nothing to update.")
            return 0

        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if not api_key:
            try:
                api_key = am.load_api_key()
            except Exception:
                api_key = ""
        if not api_key:
            print("[ERROR] GEMINI_API_KEY is not set in environment or .env.", file=sys.stderr)
            return 1
        client = am.make_client(api_key)

        for fp in files:
            code_hint, yr_hint = parse_filename_hint(fp)
            print(f"[EXTRACT] {fp.name} (hint: code={code_hint}, year={yr_hint})")
            data = extract_paper_with_gemini(client, args.model, fp)
            if code_hint and not data.get("code"):
                data["code"] = code_hint
            if yr_hint and not data.get("year"):
                data["year"] = yr_hint
            extracted_items.append((fp, data))

    if not extracted_items:
        return 0

    client_for_answers = None
    updated_count = 0
    for src_path, extracted in extracted_items:
        target_path, existing_doc = find_existing_subject_file(extracted)
        updated_doc, archives, unanswered = apply_incoming_paper_to_subject(existing_doc, extracted)

        old_yrs = (existing_doc or {}).get("years_covered") or []
        new_yrs = updated_doc["years_covered"]
        print(
            f"[TOP-5] {updated_doc.get('display_code') or updated_doc['code']} ({target_path.name}): "
            f"years {old_yrs} -> {new_yrs} | archived={[a['archived_year'] for a in archives]} | "
            f"questions={len(updated_doc['questions'])} | new_unanswered={len(unanswered)}"
        )
        print(f"        {am.format_repeat_breakdown(updated_doc)}")

        if args.dry_run:
            for arc in archives:
                print(f"        [DRY-RUN] Would archive {arc['code']}_{arc['archived_year']}.json ({len(arc['questions'])} Qs)")
            continue

        # Generate bilingual answers ONLY for genuinely new unanswered questions
        if unanswered and not args.fixture_json:
            if client_for_answers is None:
                client_for_answers = am.make_client(os.environ.get("GEMINI_API_KEY") or am.load_api_key())
            for i in range(0, len(unanswered), am.ANSWER_BATCH_SIZE):
                batch = unanswered[i : i + am.ANSWER_BATCH_SIZE]
                ans_map = am.generate_answers_batch(
                    client_for_answers,
                    args.model,
                    updated_doc,
                    batch,
                )
                for q in batch:
                    pair = ans_map.get(q["id"])
                    if pair:
                        if am.is_empty_answer(q.get("answer_en")):
                            q["answer_en"] = pair.get("answer_en", "")
                        if am.is_empty_answer(q.get("answer_hinglish")):
                            q["answer_hinglish"] = pair.get("answer_hinglish", "")

        # Write archive snapshots before updating live subject JSON
        for arc in archives:
            arc_path = ARCHIVE_DIR / f"{am.sanitize_code(str(arc['code']))}_{arc['archived_year']}.json"
            am.atomic_write_json(arc_path, arc)
            print(f"[ARCHIVE] Saved {arc_path.relative_to(PROJECT_ROOT)}")

        am.atomic_write_json(target_path, updated_doc)
        print(f"[SAVED] {target_path.relative_to(PROJECT_ROOT)}")
        updated_count += 1

        if src_path is not None and src_path.exists():
            dest = am.unique_destination(INCOMING_PROCESSED_DIR, src_path.name)
            shutil.move(str(src_path), str(dest))
            print(f"[MOVED] {src_path.name} -> incoming_papers/processed/{dest.name}")

    if args.dry_run:
        print("[DRY-RUN] Complete. Zero live files modified.")
        return 0

    if updated_count > 0:
        if not args.skip_seo:
            am.rebuild_catalog()  # Also triggers build_seo_pages.build_all() + sitemap.xml
        if not args.no_sw_bump:
            old_v, new_v = bump_sw_cache_version()
            print(f"[SW] Bumped cache version: {old_v} -> {new_v}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
