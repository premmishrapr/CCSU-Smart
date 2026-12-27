#!/usr/bin/env python3
"""
CCSU Smart — Resumable Full Detailed Hindi/Hinglish Explanation Generator

Adds `explanation_hi_full` alongside existing `answer_en` and `answer_hinglish`
in `data/subjects/*.json` WITHOUT modifying or shortening either existing field.

Features:
  - `--subject BL-5006` (or comma-separated codes) to test one or more subjects first.
  - `--resume` (default behavior unless `--force` is passed): skips questions that
    already have a non-empty `explanation_hi_full`, and saves atomically after EVERY
    single question so progress is never lost on network/quota interruptions.
  - Reads `GEMINI_API_KEY` strictly from env / `.env` (never hardcoded).
  - Reuses `auto_magic.py` Gemini fallback chain + 60s HTTP timeout + retry/backoff.
  - Classroom-lecture structured Roman Hindi/Hinglish explanations:
      * Section C (20 Marks): ~400–800 words
      * Section B (10 Marks): ~200–350 words
      * Section A (4 Marks):  ~100–180 words
  - Enforces dual BNS/IPC, BNSS/CrPC, or BSA/IEA citations for criminal-law subjects
    and forbids inventing fake case laws or section numbers.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import auto_magic as am  # noqa: E402

SUBJECTS_DIR = PROJECT_ROOT / "data" / "subjects"
DEFAULT_DELAY_SECONDS = 1.0


def get_detailed_hindi_schema() -> Any:
    from pydantic import BaseModel, Field

    class DetailedHindiOut(BaseModel):
        explanation_hi_full: str = Field(
            description=(
                "Full detailed classroom-lecture style explanation in simple student-friendly "
                "Roman Hindi/Hinglish (keeping exact legal terms, sections, and case names in English). "
                "Use **Bold Heading** markers and blank lines between sections/bullets."
            )
        )

    return DetailedHindiOut


def format_lecture_markdown(text: str) -> str:
    """Ensures clean paragraph breaks before **Bold Headings** and bullet lists."""
    t = str(text or "").strip()
    if not t:
        return ""
    if "\n\n" not in t:
        t = re.sub(r"\s+(\*\*[^*\n]{4,70}\*\*)", r"\n\n\1\n\n", t)
        t = re.sub(r"\s+-\s+(?=[A-Za-z0-9\*])", r"\n- ", t)
        t = re.sub(r"(?<=[:.])\s+(\d+\.\s+[A-Z])", r"\n\1", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def word_target_for_section(section: str, marks: int) -> str:
    sec = str(section or "C").upper()
    if sec == "C" or marks >= 15:
        return "400–750 words (detailed 20-mark classroom lecture depth)"
    if sec == "B" or marks >= 8:
        return "200–350 words (thorough 10-mark lecture depth)"
    return "100–180 words (complete, crisp 4-mark conceptual explanation — stay under 180 words)"


def build_prompt(subject: dict[str, Any], q: dict[str, Any]) -> str:
    code = str(subject.get("display_code") or subject.get("code") or "")
    title = str(subject.get("title") or "")
    course = str(subject.get("course") or "BALLB")
    semester = subject.get("semester")
    sec = str(q.get("section") or "C").upper()
    marks = int(q.get("marks") or (20 if sec == "C" else 10 if sec == "B" else 4))
    target = word_target_for_section(sec, marks)

    eq_rule = am.find_criminal_law_equivalence(
        code=str(subject.get("code") or ""),
        title=title,
        paper_code=str(subject.get("paper_code") or ""),
    )
    dual_clause = (
        f"- **DUAL CITATIONS MANDATORY:** {am.DUAL_SECTION_CITATION_RULE} "
        "Explain every section mentioned in the verified English answer using the new 2023 Act section FIRST "
        "and the corresponding old Act section in brackets, plus any notable 2023 statutory change already verified in `answer_en`."
        if eq_rule
        else "- If any IPC/BNS, CrPC/BNSS, or IEA/BSA section appears in `answer_en`, preserve its dual citation accurately."
    )

    return f"""You are a beloved, crystal-clear senior law professor teaching CCSU Meerut students in **simple Roman Hindi/Hinglish** (classroom lecture tone — jaise ek professor board par sab kuch aasaan bhasha mein samjha raha ho).

Subject: {course} Sem {semester} — {code}: {title}
Question {q.get('id')} (Section {sec}, {marks} Marks):
English Question: {q.get('question_en', '')}
Hindi Question: {q.get('question_hi', '')}

Verified Exam-Ready English Reference Answer (ground EVERY section number, case law, and legal rule strictly in this verified answer — do NOT invent any fake case laws, years, or section numbers):
\"\"\"
{q.get('answer_en', '')}
\"\"\"

Instructions for `explanation_hi_full`:
- Target length: **{target}**.
- Language: Simple, natural, student-friendly **Roman Hindi / Hinglish** (e.g., *"Samajhiye dosto..."*, *"Iska seedha matlab hai..."*). Keep exact legal terms, section numbers, and case names in English (e.g., *Mens Rea*, *Res Judicata*, *Section 103 BNS (formerly Section 302 IPC)*).
- Structure strictly with these `**Bold Headings**` and blank lines between paragraphs/bullets (no markdown tables, no code fences, no raw HTML):
  1. `**Aasaan Bhasha mein Introduction / Core Concept**` — Sawaal actually kya pooch raha hai aur iska seedha core idea kya hai.
  2. `**Har Heading & Sub-point ki Poori Explanation**` — Verified English answer ke har main heading aur sub-point ko detail mein step-by-step samjhao, kam se kam 1–2 practical / real-life examples ke saath (for Section A, 1 clear example is enough).
  3. `**Sections / Articles & Dual Citations**` — Har relevant Section/Article ko aur uske aasaan matlab ko alag bullet mein clear likho.
  4. `**Case Laws ka Matlab**` — Sirf verified English answer mein diye gaye landmark cases ke **facts, main legal issue, aur court ka faisla** aasaan Hindi/Hinglish mein samjhao (agar reference answer mein koi case law nahi diya hai, toh fake case MAT banao — likho ki exam mein relevant statutory provision par focus karein).
  5. `**Exam Writing Tip / Conclusion**` — {marks}-mark answer mein kaunse points, headings, aur keywords underline karke zaroor likhne hain.
{dual_clause}
- Return strictly valid JSON matching the schema with a single key `explanation_hi_full`.
"""


def generate_for_question(client: Any, model: str | None, subject: dict[str, Any], q: dict[str, Any]) -> str:
    prompt = build_prompt(subject, q)
    data = am.call_gemini_json(
        client=client,
        model=model,
        prompt=prompt,
        temperature=0.3,
        response_schema=get_detailed_hindi_schema(),
        max_output_tokens=am.DEFAULT_MAX_OUTPUT_TOKENS,
    )
    text = format_lecture_markdown(str(data.get("explanation_hi_full") or "").strip())
    if not text:
        raise RuntimeError(f"Empty explanation_hi_full returned for {subject.get('code')} {q.get('id')}")
    return text


def process_subject(
    client: Any,
    model: str | None,
    subject_path: Path,
    *,
    resume: bool,
    force: bool,
    delay: float,
    dry_run: bool,
) -> tuple[int, int, int]:
    """Returns (generated_count, skipped_count, failed_count)."""
    doc = json.loads(subject_path.read_text(encoding="utf-8"))
    code = str(doc.get("code") or subject_path.stem)
    qs = doc.get("questions") or []
    generated = 0
    skipped = 0
    failed = 0

    for q in qs:
        qid = str(q.get("id") or "?")
        existing = str(q.get("explanation_hi_full") or "").strip()
        if existing and resume and not force:
            skipped += 1
            continue
        if am.is_empty_answer(q.get("answer_en")):
            print(f"  [SKIP] {code} {qid}: missing answer_en")
            skipped += 1
            continue
        if dry_run:
            wc = word_target_for_section(str(q.get("section") or "C"), int(q.get("marks") or 20))
            print(f"  [DRY-RUN] Would generate {code} {qid} ({wc})")
            generated += 1
            continue

        try:
            print(f"  [GEN] {code} {qid} ({q.get('section')}, {q.get('marks')}m)...")
            text = generate_for_question(client, model, doc, q)
            q["explanation_hi_full"] = text
            am.atomic_write_json(subject_path, doc)
            generated += 1
            wc = len(text.split())
            print(f"  [SAVED] {code} {qid} -> {wc} words")
            if delay > 0:
                time.sleep(delay)
        except Exception as exc:
            failed += 1
            print(f"  [ERROR] {code} {qid}: {exc}", file=sys.stderr)
            if "All Gemini models in fallback chain" in str(exc):
                print("  [STOP] All Gemini models exhausted; progress safely saved.", file=sys.stderr)
                break

    return generated, skipped, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate Full Detailed Hindi/Hinglish Explanations (`explanation_hi_full`)")
    parser.add_argument("--subject", default="", help="Single subject code or comma-separated codes (e.g., BL-5006 or BL-5006,BL-9010)")
    parser.add_argument("--resume", action="store_true", default=True, help="Skip questions that already have explanation_hi_full (default: True)")
    parser.add_argument("--force", action="store_true", help="Regenerate even if explanation_hi_full already exists")
    parser.add_argument("--model", default=None, help="Preferred Gemini model (uses auto_magic fallback chain if omitted)")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="Delay in seconds between API calls (default: 1.0)")
    parser.add_argument("--dry-run", action="store_true", help="Preview targets without calling Gemini or writing files")
    args = parser.parse_args(argv)

    if args.subject.strip():
        targets: list[Path] = []
        for raw in args.subject.split(","):
            code = am.sanitize_code(raw.strip())
            if not code:
                continue
            fp = SUBJECTS_DIR / f"{code}.json"
            if not fp.exists():
                print(f"[ERROR] Subject file not found: {fp}", file=sys.stderr)
                return 1
            targets.append(fp)
    else:
        targets = sorted(SUBJECTS_DIR.glob("*.json"))

    if not targets:
        print("[INFO] No subject files matched.")
        return 0

    client = None
    if not args.dry_run:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip() or am.load_api_key()
        client = am.make_client(api_key)

    total_gen = total_skip = total_fail = 0
    for fp in targets:
        print(f"\n=== {fp.stem} ===")
        g, s, f = process_subject(
            client,
            args.model,
            fp,
            resume=args.resume,
            force=args.force,
            delay=args.delay,
            dry_run=args.dry_run,
        )
        total_gen += g
        total_skip += s
        total_fail += f
        if total_fail and am.EXHAUSTED_MODELS and len(am.EXHAUSTED_MODELS) >= len(am.MODEL_FALLBACK_CHAIN):
            break

    print(f"\n[DONE] generated={total_gen}, skipped={total_skip}, failed={total_fail}")
    return 0 if total_fail == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
