#!/usr/bin/env python3
"""
CCSU Smart — Simple English Rewrite + Deep Section C (20-Mark) Expansion

Upgrades `data/subjects/*.json` with TWO combined quality improvements:
  1. Rewrites ALL `answer_en` answers into simple, clear, easy-to-memorize
     Indian law-exam English (no heavy/bookish words), keeping exact legal
     keywords, section numbers, dual 2023/old Act citations, and verified cases:
       - Section C (20-mark): 800–1,100 words (6-part deep structure)
       - Section B (10-mark): 220–350 words
       - Section A (4-mark):   80–130 words
  2. Expands Section C `explanation_hi_full` to 1,000–1,400 words
     (classroom-lecture Hindi/Hinglish with the same 6-part deep structure).

Strict safety rules:
  - Leaves `answer_hinglish` (2-minute summary) 100% untouched.
  - Leaves Section B & A `explanation_hi_full` untouched.
  - Backs up each subject's original JSON into `data/archive_pre_v23/<CODE>.json`
    before overwriting anything (never overwrites an existing backup).
  - Tracks completed `(code, qid)` entries in `scripts/upgrade_v23_state.json`
    so `--resume` never re-runs already upgraded questions.
  - Saves atomically after EVERY single question.
  - Reads `GEMINI_API_KEY` strictly from environment / `.env`.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import auto_magic as am  # noqa: E402
import generate_detailed_hindi as gdh  # noqa: E402

SUBJECTS_DIR = PROJECT_ROOT / "data" / "subjects"
BACKUP_DIR = PROJECT_ROOT / "data" / "archive_pre_v23"
STATE_PATH = SCRIPTS_DIR / "upgrade_v23_state.json"
DEFAULT_DELAY_SECONDS = 4.2


def load_state() -> dict[str, Any]:
    if STATE_PATH.exists():
        try:
            data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"completed": {}}


def save_state(state: dict[str, Any]) -> None:
    am.atomic_write_json(STATE_PATH, state)


def backup_subject_once(subject_path: Path) -> Path:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / subject_path.name
    if not dest.exists():
        shutil.copy2(subject_path, dest)
    return dest


def get_simple_en_schema() -> Any:
    from pydantic import BaseModel, Field

    class SimpleEnOut(BaseModel):
        answer_en: str = Field(
            description=(
                "Simple, clear, student-friendly Indian law-exam English answer with "
                "**Bold Heading** markers and blank lines between paragraphs/bullets. "
                "No raw markdown pipe tables or code fences."
            )
        )

    return SimpleEnOut


def get_deep_hi_schema() -> Any:
    from pydantic import BaseModel, Field

    class DeepHiOut(BaseModel):
        explanation_hi_full: str = Field(
            description=(
                "Full 1,000–1,400 word classroom-lecture style explanation in simple "
                "Roman Hindi/Hinglish with **Bold Heading** markers and blank lines "
                "between paragraphs/bullets. No raw markdown pipe tables or code fences."
            )
        )

    return DeepHiOut


def build_dual_rule(subject: dict[str, Any]) -> str:
    eq_rule = am.find_criminal_law_equivalence(
        code=str(subject.get("code") or ""),
        title=str(subject.get("title") or ""),
        paper_code=str(subject.get("paper_code") or ""),
    )
    if eq_rule:
        return (
            f"MANDATORY DUAL CITATIONS: {am.DUAL_SECTION_CITATION_RULE} "
            "Preserve EVERY verified 2023 section number, old Act section number, and IPC/CrPC/IEA -> BNS/BNSS/BSA change note."
        )
    return "Preserve every verified section/article number and dual citation (if any) from the original answer."


def build_en_prompt(subject: dict[str, Any], q: dict[str, Any]) -> str:
    sec = str(q.get("section") or "C").upper()
    marks = int(q.get("marks") or (20 if sec == "C" else 10 if sec == "B" else 4))
    dual = build_dual_rule(subject)

    if sec == "C":
        structure_block = """Target length: **850–1,050 words** (full 20-mark CCSU university long answer — hit every section budget below!):
Follow this exact 6-part structure using `**Bold Heading**` markers and blank lines between headings, paragraphs, and bullets (NO raw pipe tables; use clean point-by-point bullets for distinctions):
1. `**1. Introduction & Core Concept**` (~120 words) — Simple definition + plain meaning of the topic + why it matters.
2. `**2. Statutory Provisions / Sections / Articles**` (~180 words) — Every relevant section/article explained line-by-line in simple words (including ALL sub-clauses, dual new/old citations, and notable 2023 changes where relevant).
3. `**3. Essential Ingredients / Elements / Types**` (~280 words) — Give EACH point its own short bold sub-heading/bullet with a clear **real-life example / illustration** so students can memorize it easily.
4. `**4. Landmark Case Laws**` (~220 words) — Expand EACH verified case law from the original answer with: **Facts → Issue → Held / Judgment → Why it matters** (include ALL steps of multi-step tests; do NOT invent new fake cases or years!).
5. `**5. Exceptions / Differences / Defences**` (~160 words) — Detailed point-by-point distinction or complete list of exceptions/defences where applicable.
6. `**6. Conclusion & 20-Mark Exam Presentation Tip**` (~100 words) — Strong short concluding paragraph + a practical flowchart/diagram idea students can draw in the exam hall + exact legal keywords to underline."""
    elif sec == "B":
        structure_block = """Target length: **220–350 words** (clean 10-mark short answer).
Use `**Bold Heading**` markers: **Introduction**, 3–4 crisp numbered points/sub-headings (with verified sections + 1 real-life example + verified case law if present in original), and **Conclusion**."""
    else:
        structure_block = """Target length: **80–130 words** (crisp 4-mark very-short answer).
Use `**Definition / Core Point**`, 2–3 short bullet points (with verified section/case if present in original), and a 1-line **Conclusion**."""

    return f"""You are a senior CCSU Meerut law professor rewriting an exam answer into **simple, plain, easy-to-memorize Indian law-exam English**.

Subject: {subject.get('course')} Sem {subject.get('semester')} — {subject.get('display_code') or subject.get('code')}: {subject.get('title')}
Question {q.get('id')} (Section {sec}, {marks} Marks): {q.get('question_en', '')}

Verified Reference Answer (keep ALL verified legal facts, sections, years, and case names — NEVER invent fake case laws, sections, or years):
\"\"\"
{q.get('answer_en', '')}
\"\"\"

Writing rules:
- Write short, clear, plain sentences an average Indian law student can memorize in one reading.
- AVOID heavy/bookish words like *hereinafter, notwithstanding, commensurate, obfuscate, dichotomy, quintessential, jurisprudence-laden jargon, hitherto, therein, thereof* (unless directly quoting a statute title).
- KEEP exact legal terms examiners expect (e.g., *Mens Rea, Actus Reus, Res Judicata, Locus Standi, Stare Decisis, Genus, Species*).
- {dual}
- {structure_block}
- Return strictly valid JSON with key `answer_en`. No markdown tables (`|`), no code fences, no HTML.
"""


def build_sec_c_hi_prompt(subject: dict[str, Any], q: dict[str, Any], upgraded_en: str) -> str:
    dual = build_dual_rule(subject)
    return f"""You are a beloved CCSU Meerut law professor delivering a **full 20-mark classroom lecture in simple, crystal-clear Roman Hindi / Hinglish**.

Subject: {subject.get('course')} Sem {subject.get('semester')} — {subject.get('display_code') or subject.get('code')}: {subject.get('title')}
Question {q.get('id')} (Section C, 20 Marks):
English: {q.get('question_en', '')}
Hindi: {q.get('question_hi', '')}

Verified Upgraded 20-Mark English Answer (ground EVERY section, case law, fact, and legal rule strictly in this verified text — NEVER invent fake cases, years, or sections):
\"\"\"
{upgraded_en}
\"\"\"

Rules for `explanation_hi_full`:
- Target length: **1,050–1,350 words** (rich, patient, complete classroom-lecture explanation — hit every section budget below!).
- Language: Natural, simple **Roman Hindi / Hinglish** (exact legal terms, section numbers, and case names in English, e.g., *Mens Rea*, *Section 103(1) BNS (formerly Section 302 IPC)*).
- {dual}
- Follow this exact 6-part structure using `**Bold Heading**` markers and blank lines between EVERY heading, paragraph, and bullet (NO raw pipe tables, NO code fences, NO HTML):
  1. `**1. Aasaan Bhasha mein Introduction & Core Concept**` (~150 words) — Sawaal kya pooch raha hai, plain definition, daily-life analogy se core concept.
  2. `**2. Statutory Provisions / Sections / Articles (Dual Citations)**` (~220 words) — Har relevant section/article aur sub-clause ko alag bullet mein detail mein aur aasaan Hindi mein samjhao (2023 naya Act pehle, purana Act bracket mein, plus notable changes).
  3. `**3. Essential Ingredients / Elements / Types (Real-Life Examples ke Saath)**` (~350 words) — Har ingredient/element/type ko apni alag sub-heading ya numbered block mein detail mein samjhao aur kam se kam 1 clear **real-life example / illustration** do.
  4. `**4. Landmark Case Laws (Facts → Issue → Judgment → Importance)**` (~260 words) — Har verified case ko poori tarah expand karke samjhao: **Facts**, **Issue**, **Court ka Faisla (Held — multi-step test ke saare steps include karo!)**, aur **Exam mein kyun important hai**. (Fake case mat banao!)
  5. `**5. Exceptions / Differences / Defences**` (~200 words) — Point-by-point distinction ya saare exceptions/defences aasaan bhasha mein clear bullets mein.
  6. `**6. Conclusion & 20-Mark Exam Presentation Tip**` (~120 words) — Strong conclusion, copy mein banane ke liye simple **flowchart / diagram idea**, aur underline karne wale exact legal keywords.
- Return strictly valid JSON with key `explanation_hi_full`.
"""


def format_clean_markdown(text: str) -> str:
    t = str(text or "").replace("\r\n", "\n").strip()
    if not t:
        return ""
    # Always split inline numbered bold headings like "... zaroorat hai. **3. Essential..."
    t = re.sub(r"[ \t]+(\*\*\d+\.\s+[^*\n]{2,90}\*\*)", r"\n\n\1\n\n", t)
    # Split standalone bold heading right after a sentence
    t = re.sub(r"([.!?।:])[ \t]+(\*\*[^*\n]{4,80}\*\*)[ \t]+(?=[A-Z])", r"\1\n\n\2\n\n", t)
    # Ensure numbered heading at start of string gets blank line after it
    t = re.sub(r"^(\*\*\d+\.\s+[^*\n]{2,90}\*\*)[ \t]+(?=\S)", r"\1\n\n", t)
    # Split inline asterisk bullets (`: * Foo` or `. * Foo`) onto their own lines
    t = re.sub(r"([.!?।:])[ \t]+\*[ \t]+(?=[A-Z\*])", r"\1\n* ", t)
    # Split inline hyphen bullets (`: - Foo` or `. - Foo`) onto their own lines
    t = re.sub(r"([.!?।:])[ \t]+-[ \t]+(?=[A-Z\*])", r"\1\n- ", t)
    # Split inline numbered items (`: 1. Foo` or `. 2. Foo`)
    t = re.sub(r"([.!?।:])[ \t]+(\d+\.[ \t]+(?=[A-Z\*]))", r"\1\n\2", t)
    t = gdh.format_lecture_markdown(t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def process_subject(
    client: Any,
    model: str | None,
    subject_path: Path,
    state: dict[str, Any],
    *,
    resume: bool,
    force: bool,
    delay: float,
    dry_run: bool,
) -> tuple[int, int, int]:
    doc = json.loads(subject_path.read_text(encoding="utf-8"))
    code = str(doc.get("code") or subject_path.stem)
    completed: dict[str, Any] = state.setdefault("completed", {})
    subj_done = set(completed.get(code, []))

    upgraded = 0
    skipped = 0
    failed = 0
    backed_up = False

    for q in doc.get("questions") or []:
        qid = str(q.get("id") or "?")
        sec = str(q.get("section") or "C").upper()
        if qid in subj_done and resume and not force:
            skipped += 1
            continue
        if am.is_empty_answer(q.get("answer_en")):
            print(f"  [SKIP] {code} {qid}: empty answer_en")
            skipped += 1
            continue

        before_en_wc = len(str(q.get("answer_en") or "").split())
        before_hi_wc = len(str(q.get("explanation_hi_full") or "").split())

        if dry_run:
            action = "EN+HI_FULL" if sec == "C" else "EN_ONLY"
            print(f"  [DRY-RUN] {code} {qid} (Sec {sec}) [{action}] before_en={before_en_wc}w before_hi={before_hi_wc}w")
            upgraded += 1
            continue

        if not backed_up:
            bpath = backup_subject_once(subject_path)
            print(f"  [BACKUP] {bpath.relative_to(PROJECT_ROOT)}")
            backed_up = True

        try:
            print(f"  [EN] {code} {qid} (Sec {sec}, before={before_en_wc}w)...")
            en_data = am.call_gemini_json(
                client=client,
                model=model,
                prompt=build_en_prompt(doc, q),
                temperature=0.25,
                response_schema=get_simple_en_schema(),
                max_output_tokens=am.DEFAULT_MAX_OUTPUT_TOKENS,
            )
            new_en = format_clean_markdown(str(en_data.get("answer_en") or "").strip())
            if not new_en:
                raise RuntimeError(f"Empty answer_en returned for {code} {qid}")

            after_en_wc = len(new_en.split())
            new_hi = str(q.get("explanation_hi_full") or "")
            after_hi_wc = before_hi_wc

            if sec == "C":
                if delay > 0:
                    time.sleep(delay)
                print(f"  [HI-FULL] {code} {qid} (Sec C, before={before_hi_wc}w)...")
                hi_data = am.call_gemini_json(
                    client=client,
                    model=model,
                    prompt=build_sec_c_hi_prompt(doc, q, new_en),
                    temperature=0.3,
                    response_schema=get_deep_hi_schema(),
                    max_output_tokens=am.DEFAULT_MAX_OUTPUT_TOKENS,
                )
                cand_hi = format_clean_markdown(str(hi_data.get("explanation_hi_full") or "").strip())
                if not cand_hi:
                    raise RuntimeError(f"Empty explanation_hi_full returned for {code} {qid}")
                new_hi = cand_hi
                after_hi_wc = len(new_hi.split())

            # Update ONLY allowed fields (answer_hinglish stays 100% untouched!)
            q["answer_en"] = new_en
            if sec == "C":
                q["explanation_hi_full"] = new_hi
            am.atomic_write_json(subject_path, doc)

            subj_done.add(qid)
            completed[code] = sorted(subj_done)
            save_state(state)
            upgraded += 1
            if sec == "C":
                print(f"  [SAVED] {code} {qid} | EN: {before_en_wc}w -> {after_en_wc}w | HI_FULL: {before_hi_wc}w -> {after_hi_wc}w")
            else:
                print(f"  [SAVED] {code} {qid} | EN: {before_en_wc}w -> {after_en_wc}w (HI_FULL untouched)")

            if delay > 0:
                time.sleep(delay)
        except Exception as exc:
            failed += 1
            print(f"  [ERROR] {code} {qid}: {exc}", file=sys.stderr)
            if "All Gemini models in fallback chain" in str(exc):
                print("  [STOP] All Gemini models exhausted; progress safely saved.", file=sys.stderr)
                break

    return upgraded, skipped, failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Upgrade answer_en to simple law-exam English & expand Section C long answers")
    parser.add_argument("--subject", default="", help="Single subject code or comma-separated codes (e.g., BL-5006)")
    parser.add_argument("--resume", action="store_true", default=True, help="Skip questions already recorded in upgrade_v23_state.json")
    parser.add_argument("--force", action="store_true", help="Re-upgrade even if recorded completed")
    parser.add_argument("--model", default=None, help="Preferred Gemini model")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY_SECONDS, help="Seconds between API calls (default: 4.2)")
    parser.add_argument("--dry-run", action="store_true", help="Preview targets without calling Gemini or writing files")
    args = parser.parse_args(argv)

    if args.subject.strip():
        targets: list[Path] = []
        for raw in args.subject.split(","):
            code = am.sanitize_code(raw.strip())
            fp = SUBJECTS_DIR / f"{code}.json"
            if not fp.exists():
                print(f"[ERROR] Subject file not found: {fp}", file=sys.stderr)
                return 1
            targets.append(fp)
    else:
        targets = sorted(SUBJECTS_DIR.glob("*.json"))

    state = load_state()
    client = None
    if not args.dry_run:
        api_key = os.environ.get("GEMINI_API_KEY", "").strip() or am.load_api_key()
        client = am.make_client(api_key)

    total_u = total_s = total_f = 0
    for fp in targets:
        print(f"\n=== {fp.stem} ===")
        u, s, f = process_subject(
            client,
            args.model,
            fp,
            state,
            resume=args.resume,
            force=args.force,
            delay=args.delay,
            dry_run=args.dry_run,
        )
        total_u += u
        total_s += s
        total_f += f
        if total_f and len(am.EXHAUSTED_MODELS) >= len(am.MODEL_FALLBACK_CHAIN):
            break

    print(f"\n[DONE] upgraded={total_u}, skipped={total_s}, failed={total_f}")
    return 0 if total_f == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
