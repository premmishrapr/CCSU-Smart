#!/usr/bin/env python3
"""
CCSU Smart — Permanent Repo-Wide Repeated-Question Scanner, Merger & Solver

Phases (all resumable, atomic-saved, zero-data-loss):
  1. `--phase scan`:
     Reads ALL matching PDFs in `processed_pdfs/` for every subject across all courses
     and transcribes every printed question (Section A, B, C) per year into
     `scripts/_raw_papers/<CODE>.json`. Never invents questions or years.

  2. `--phase merge`:
     Compares every subject's transcribed papers in `scripts/_raw_papers/<CODE>.json`
     against its live `data/subjects/<CODE>.json`:
       - Deduplicates Hindi/English phrasing variations & Act renamings (CrPC/BNSS, IEA/BSA, IPC/BNS).
       - Updates `years`, `repeat_count`, and `badge` on existing questions when PDFs confirm extra years.
       - NEVER deletes any existing solved question (keeps 1x important questions tagged `important`).
       - Appends EVERY unique repeated question (frequency >= 2) missing from the subject, with NO 5/3/5 cap!
       - Records before/after A/B/C counts in `scripts/_repeat_audit_report.json`.

  3. `--phase solve`:
     For every newly added question (empty `answer_en`, `answer_hinglish`, or `explanation_hi_full`),
     generates complete, verified Exam-Ready English, 2-Minute Hinglish, and Full Detailed
     Hindi/Hinglish classroom-lecture explanation (clean **Bold Heading** markdown, TTS-safe).
     Saves atomically after EVERY single question.

  4. `--phase report`:
     Prints the compact Markdown audit table across ALL 64 subjects.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from google import genai  # noqa: E402
from google.genai import types  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

import auto_magic as am  # noqa: E402

SUBJECTS_DIR = PROJECT_ROOT / "data" / "subjects"
PROCESSED_DIR = PROJECT_ROOT / "processed_pdfs"
RAW_CACHE_DIR = SCRIPTS_DIR / "_raw_papers"
MERGE_LOG_PATH = SCRIPTS_DIR / "_repeat_audit_report.json"

FAST_CHAIN = ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite"]


def make_fast_client(timeout_ms: int = 90_000) -> genai.Client:
    return genai.Client(
        api_key=am.load_api_key(),
        http_options=types.HttpOptions(timeout=timeout_ms),
    )


def match_all_pdfs_for_subject(subject: dict[str, Any]) -> list[Path]:
    """
    Matches PDFs in `processed_pdfs/` belonging to `subject` using paper_code,
    numeric IDs, code, and aliases (ignoring course prefix mismatch such as
    LLB_NS-3816 / LLB_NS-3022), deduplicated by SHA-256 and sorted by year ascending.
    """
    import hashlib

    code = str(subject.get("code") or "").upper()
    course = str(subject.get("course") or "").upper()
    tokens: set[str] = set()

    pc = str(subject.get("paper_code") or "")
    for part in re.split(r"[/,\s]+", pc):
        part = part.strip().upper()
        if len(part) >= 4:
            tokens.add(part)
            tokens.add(part.replace("-", ""))
            num = re.sub(r"^[A-Z]+-?", "", part)
            if len(num) >= 4 and num.isdigit():
                tokens.add(num)

    for al in subject.get("aliases") or []:
        al = str(al).strip().upper()
        if re.match(r"^(?:NS|NP|ND|BL|BCL|K|BAR|ENV|A)-?\d{4,6}[A-Z]?$", al) or re.match(r"^\d{4,6}$", al):
            tokens.add(al)
            tokens.add(al.replace("-", ""))
            # Guard against cross-course code pollution for BNS/IPC/BNSS/BSA aliases
            if al in {"BL-6001", "BL-9001"} and course != "BALLB":
                tokens.discard(al)
                tokens.discard(al.replace("-", ""))

    tokens.add(code)
    tokens.add(code.replace("-", ""))

    # Guard: keep BL-5006 strictly on BALLB Sem 5 (do not pull BCL-5006 / K-1006 PDFs)
    if code == "BL-5006":
        tokens.discard("K-1006")
        tokens.discard("BCL-5006")

    hits: list[Path] = []
    seen_hash: set[str] = set()
    for pdf in sorted(PROCESSED_DIR.glob("*.pdf")):
        bnu = pdf.name.upper()
        matched = False
        for t in tokens:
            if re.search(r"(?:^|[_\-])" + re.escape(t) + r"(?:[_\-.]|$)", bnu):
                matched = True
                break
        if not matched:
            continue
        # Double-guard: BALLB_ vs LLB_ when code itself is course-specific (e.g. BL-5006 vs K-5006)
        if code == "BL-5006" and not bnu.startswith("BALLB_"):
            continue
        if code == "BCL-5006" and not (bnu.startswith("BCOMLLB_") or "3021" in bnu or "3818" in bnu):
            continue
        if code == "BCL-5002" and "3022" not in bnu:
            continue
        if code == "BL-9010" and not ("3563" in bnu or "3816" in bnu or "9010" in bnu):
            continue
        if code == "BL-9011" and not ("3565" in bnu or "3817" in bnu or "9011" in bnu):
            continue
        if code == "K-5006" and not bnu.startswith("LLB_"):
            continue
        if code == "K-5007" and not bnu.startswith("LLB_"):
            continue

        h = hashlib.sha256(pdf.read_bytes()).hexdigest()
        if h in seen_hash:
            continue
        seen_hash.add(h)
        hits.append(pdf)

    def sort_key(p: Path) -> tuple[int, str]:
        ym = re.findall(r"(20[1-3]\d)", p.stem)
        return (int(ym[-1]) if ym else 0, p.name)

    hits.sort(key=sort_key)
    return hits


def priority_sort_subjects(files: list[Path]) -> list[tuple[Path, dict[str, Any]]]:
    loaded = [(p, json.loads(p.read_text(encoding="utf-8"))) for p in files]

    def key(item: tuple[Path, dict[str, Any]]) -> tuple[int, int, int, str]:
        d = item[1]
        code = str(d.get("code") or "")
        if code == "BL-9002":
            return (0, 0, 0, code)
        sem = int(d.get("semester") or 1)
        course = str(d.get("course") or "")
        is_odd = 0 if sem % 2 == 1 else 1
        course_rank = {"BALLB": 0, "LLB": 1, "BCOMLLB": 2}.get(course, 3)
        sem_rank = -sem if sem % 2 == 1 else sem
        return (1, is_odd, course_rank * 100 + sem_rank, code)

    loaded.sort(key=key)
    return loaded


def call_gemini_with_fast_chain(
    client: genai.Client,
    prompt: str,
    *,
    files: list[Path] | None = None,
    response_schema: Any = None,
    temperature: float = 0.0,
    max_output_tokens: int = 32768,
    exhausted: set[str] | None = None,
) -> dict[str, Any]:
    parts: list[Any] = []
    if files:
        for f in files:
            parts.append(
                types.Part.from_bytes(
                    data=f.read_bytes(),
                    mime_type="application/pdf",
                )
            )
    parts.append(prompt)

    ex = exhausted if exhausted is not None else set()
    chain = [m for m in FAST_CHAIN if m not in ex]
    if not chain:
        raise RuntimeError("All models in FAST_CHAIN are exhausted (daily quota or unavailable).")

    last_err: Exception | None = None
    for model in chain:
        for attempt in range(2):
            try:
                cfg_kwargs: dict[str, Any] = {
                    "temperature": temperature,
                    "max_output_tokens": max_output_tokens,
                    "response_mime_type": "application/json",
                }
                if response_schema is not None:
                    cfg_kwargs["response_schema"] = response_schema
                resp = client.models.generate_content(
                    model=model,
                    contents=parts,
                    config=types.GenerateContentConfig(**cfg_kwargs),
                )
                txt = (resp.text or "").strip()
                if not txt:
                    raise RuntimeError(f"Empty JSON response from {model}")
                return json.loads(am.strip_code_fences(txt))
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                low = msg.lower()
                if am._is_daily_quota_exhausted(msg) or "404" in low or "not_found" in low:
                    ex.add(model)
                    print(f"    [MODEL SKIP] {model} exhausted/404 -> next model", flush=True)
                    break
                if am._is_rate_limit(msg):
                    wait_s = 4.0 * (attempt + 1)
                    print(f"    [429] {model} waiting {wait_s:.0f}s...", flush=True)
                    time.sleep(wait_s)
                    continue
                if attempt == 0 and any(k in low for k in ("503", "504", "timeout", "deadline", "json", "empty", "unterminated")):
                    time.sleep(1.5)
                    continue
                print(f"    [FALLBACK] {model} err: {msg[:110]}", flush=True)
                break
    raise RuntimeError(f"All models failed: {last_err}")


class PaperTranscript(BaseModel):
    file: str
    year: int
    paper_code_printed: str = ""
    subject_title_printed: str = ""
    section_a: list[str] = Field(default_factory=list)
    section_b: list[str] = Field(default_factory=list)
    section_c: list[str] = Field(default_factory=list)


class SubjectTranscript(BaseModel):
    code: str
    papers: list[PaperTranscript]


class YearUpdate(BaseModel):
    id: str = Field(description="Existing question ID, e.g. C1, B2, A3")
    added_years: list[int] = Field(default_factory=list, description="ONLY genuinely NEW years present in RAW_PAPERS where this exact concept was asked (do NOT list years where it was NOT asked!)")
    evidence: list[str] = Field(default_factory=list, description="For each year in added_years, '<YEAR>: <exact short substring copied from RAW_PAPERS that year>'")


class AddedQuestion(BaseModel):
    section: str = Field(description="Section where it most frequently appeared ('A', 'B', or 'C')")
    question_en: str = Field(description="Clear, exam-standard English question text")
    question_hi: str = Field(description="Accurate Devanagari Hindi translation")
    years: list[int] = Field(description="Exact sorted distinct exam years (len >= 2)")
    evidence: list[str] = Field(default_factory=list, description="For each year, '<YEAR>: <exact short substring copied from RAW_PAPERS that year>'")


class MergeDecision(BaseModel):
    updates: list[YearUpdate] = Field(default_factory=list)
    additions: list[AddedQuestion] = Field(default_factory=list)


def phase_scan(client: genai.Client, codes_filter: set[str] | None, delay: float) -> int:
    RAW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    subjects = priority_sort_subjects(sorted(SUBJECTS_DIR.glob("*.json")))
    exhausted: set[str] = set()
    scanned = 0
    skipped = 0
    no_pdfs: list[str] = []

    for path, doc in subjects:
        code = str(doc.get("code") or path.stem)
        if codes_filter and code.upper() not in codes_filter:
            continue
        out_path = RAW_CACHE_DIR / f"{am.sanitize_code(code)}.json"
        if out_path.exists():
            skipped += 1
            continue

        pdfs = match_all_pdfs_for_subject(doc)
        if not pdfs:
            no_pdfs.append(code)
            print(f"[SKIP NO-PDF] {code} ({doc.get('course')} S{doc.get('semester')})", flush=True)
            continue

        # Chunk large PDF sets (>5 PDFs) into batches of 5 so inline uploads stay fast and never time out
        chunks = [pdfs[i : i + 5] for i in range(0, len(pdfs), 5)]
        all_papers: list[dict[str, Any]] = []
        chunk_ok = True
        for c_idx, chunk in enumerate(chunks, 1):
            total_bytes = sum(p.stat().st_size for p in chunk)
            lbl = f" [batch {c_idx}/{len(chunks)}]" if len(chunks) > 1 else ""
            print(f"[SCAN] {code:10s} {doc.get('course'):7s} S{doc.get('semester')}{lbl} | {len(chunk)} PDFs ({total_bytes/1024:.0f} KB)...", flush=True)
            prompt = f"""Transcribe ALL questions from ALL {len(chunk)} attached CCSU Meerut past-year exam PDFs for {doc.get('course')} Sem {doc.get('semester')} {code} ({doc.get('title')}).
Files attached (in order): {[p.name for p in chunk]}

Rules:
- Read EVERY page of EVERY attached PDF. Do NOT skip any question or page!
- Ignore scanner watermarks, coaching stamps, URLs, Telegram handles, and phone numbers.
- For each PDF, record exact `file`, printed exam `year` (integer, e.g., 2020..2026), `paper_code_printed`, `subject_title_printed`, and lists `section_a`, `section_b`, `section_c` containing concise, exact English wording of EVERY question (note any 'OR' alternative question as its own item in that section).
- If a PDF is for an unrelated subject (different title), still record its `subject_title_printed` accurately so we can filter it out.
- NEVER invent questions or guess years."""
            try:
                cdata = call_gemini_with_fast_chain(
                    client,
                    prompt,
                    files=chunk,
                    response_schema=SubjectTranscript,
                    temperature=0.0,
                    max_output_tokens=16384,
                    exhausted=exhausted,
                )
                all_papers.extend(cdata.get("papers") or [])
            except Exception as exc:
                print(f"  -> ERROR {code}{lbl}: {exc}", flush=True)
                chunk_ok = False
                if "exhausted" in str(exc).lower():
                    print("[STOP] Daily quota exhausted across active models. Re-run `--phase scan` later to resume.", flush=True)
                    return 2
                break
            if len(chunks) > 1 and c_idx < len(chunks) and delay > 0:
                time.sleep(delay)

        if chunk_ok:
            data = {
                "code": code,
                "expected_title": doc.get("title", ""),
                "source_files": [p.name for p in pdfs],
                "papers": all_papers,
            }
            am.atomic_write_json(out_path, data)
            p_cnt = len(all_papers)
            q_cnt = sum(len(p.get("section_a", [])) + len(p.get("section_b", [])) + len(p.get("section_c", [])) for p in all_papers)
            print(f"  -> OK: {p_cnt} papers, {q_cnt} raw Qs cached.", flush=True)
            scanned += 1
        if delay > 0:
            time.sleep(delay)

    print(f"\n[SCAN DONE] scanned={scanned}, already_cached={skipped}, no_pdfs={no_pdfs}", flush=True)
    return 0


def _merge_single_subject(
    client: genai.Client,
    doc: dict[str, Any],
    raw: dict[str, Any],
    exhausted: set[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    code = str(doc["code"])
    qs = list(doc.get("questions") or [])
    before_a = sum(1 for q in qs if str(q.get("section")).upper() == "A")
    before_b = sum(1 for q in qs if str(q.get("section")).upper() == "B")
    before_c = sum(1 for q in qs if str(q.get("section")).upper() == "C")

    existing_compact = [
        {
            "id": q.get("id"),
            "section": q.get("section"),
            "years": q.get("years", []),
            "question_en": q.get("question_en", ""),
        }
        for q in qs
    ]
    papers = raw.get("papers") or []
    prompt = f"""You are a senior CCSU Meerut university professor auditing repeating questions for:
{doc.get('course')} Sem {doc.get('semester')} — {code}: {doc.get('title')}

First, IGNORE any paper in `RAW_PAPERS` whose `subject_title_printed` is clearly a DIFFERENT, unrelated subject. (Equivalences ARE the same subject: CrPC==BNSS, IEA==BSA, IPC==BNS, old-code==new-code.)

EXISTING QUESTIONS currently on the website (DO NOT DELETE ANY OF THESE):
{json.dumps(existing_compact, ensure_ascii=False, indent=2)}

RAW_PAPERS transcribed from ALL verified PDFs on disk:
{json.dumps(papers, ensure_ascii=False, indent=2)}

TASK — STRICT UNIVERSAL RULE (NO 5/3/5 CAP!):
1. Group semantically identical or closely paraphrased questions across ALL valid years in RAW_PAPERS (normalize English/Hindi wording, punctuation, singular/plural, and old-vs-new Act names like CrPC/BNSS, IEA/BSA, IPC/BNS).
2. **`updates`**: Be VERY CONSERVATIVE and precise! For an existing question ID, ONLY include a year in `added_years` if that exact topic was genuinely asked in that year's paper in RAW_PAPERS. Copy a verbatim snippet into `evidence` formatted as `"<YEAR>: <exact snippet from that year's paper>"`. Never mix up similar-sounding topics (e.g., Appeal vs Review is NOT Revision vs Review; Attachment before judgment is NOT Execution of decree).
3. **`additions`**: Find **EVERY unique concept/question** in RAW_PAPERS that appeared in **2 or more DISTINCT years** (`len(years) >= 2`) and is **NOT already represented** by any existing question above!
   - Do NOT cap additions! Add ALL genuine `>= 2` year repeats across Section A, B, and C.
   - For each year in `years`, copy a verbatim snippet into `evidence` formatted as `"<YEAR>: <exact snippet from that year's paper>"`.
   - Assign `section` (`"A"`, `"B"`, or `"C"`) based on where the question most often appeared (if tied, prefer the higher-marks section where fuller study material helps: C > B > A).
   - Provide clean, exam-standard English wording in `question_en` (mentioning both old & new Act if criminal law) and accurate Devanagari Hindi in `question_hi`.
   - Do NOT add 1-year-only questions. Do NOT duplicate any existing question or duplicate within `additions`."""

    decision = call_gemini_with_fast_chain(
        client,
        prompt,
        response_schema=MergeDecision,
        temperature=0.1,
        max_output_tokens=16384,
        exhausted=exhausted,
    )

    q_by_id = {str(q.get("id")).upper(): q for q in qs}
    updated_ids: list[str] = []
    valid_years_from_raw = {
        int(p["year"]) for p in papers if str(p.get("year", "")).isdigit()
    }
    max_marks = int(doc.get("max_marks") or 100)
    marks_map = {"C": 10 if max_marks == 50 else 20, "B": 5 if max_marks == 50 else 10, "A": 2 if max_marks == 50 else 4}

    # Build per-year concatenated lowercase text for programmatic evidence verification
    year_blob: dict[int, str] = defaultdict(str)
    for p in papers:
        if str(p.get("year", "")).isdigit():
            yr = int(p["year"])
            combined = " ".join(p.get("section_a", []) + p.get("section_b", []) + p.get("section_c", []))
            year_blob[yr] += " " + re.sub(r"[^a-z0-9]+", " ", combined.lower())

    def _verify_evidence(yr: int, ev_list: list[str]) -> bool:
        blob = year_blob.get(yr, "")
        if not blob:
            return False
        for ev in ev_list:
            m = re.match(r"^\s*(\d{4})\s*[:\-]\s*(.+)$", str(ev))
            if not m or int(m.group(1)) != yr:
                continue
            snip_norm = re.sub(r"[^a-z0-9]+", " ", m.group(2).lower()).strip()
            toks = [t for t in snip_norm.split() if len(t) >= 3]
            if not toks:
                continue
            if snip_norm in blob or sum(1 for t in toks if t in blob) / len(toks) >= 0.75:
                return True
        return False

    for upd in decision.get("updates") or []:
        uid = str(upd.get("id") or "").upper()
        if uid not in q_by_id:
            continue
        target = q_by_id[uid]
        old_yrs = {int(y) for y in (target.get("years") or []) if str(y).isdigit()}
        ev_list = upd.get("evidence") or []
        verified_new = {
            int(y)
            for y in (upd.get("added_years") or [])
            if str(y).isdigit() and int(y) not in old_yrs and _verify_evidence(int(y), ev_list)
        }
        if verified_new:
            merged_yrs = sorted(old_yrs | verified_new)
            target["years"] = merged_yrs
            target["repeat_count"] = len(merged_yrs)
            target["badge"] = am.badge_for_repeat_count(len(merged_yrs))
            updated_ids.append(uid)

    # Deduplicate additions against existing & each other
    added_items: list[dict[str, Any]] = []
    existing_en_pool = list(qs)
    sec_counters = {
        "A": max([int(re.sub(r"\D+", "", q["id"]) or 0) for q in qs if str(q.get("section")).upper() == "A"] or [0]),
        "B": max([int(re.sub(r"\D+", "", q["id"]) or 0) for q in qs if str(q.get("section")).upper() == "B"] or [0]),
        "C": max([int(re.sub(r"\D+", "", q["id"]) or 0) for q in qs if str(q.get("section")).upper() == "C"] or [0]),
    }

    for add in decision.get("additions") or []:
        sec = str(add.get("section") or "C").upper()
        if sec not in {"A", "B", "C"}:
            sec = "C"
        ev_list = add.get("evidence") or []
        yrs = sorted({
            int(y)
            for y in (add.get("years") or [])
            if str(y).isdigit() and (int(y) in valid_years_from_raw) and (not ev_list or _verify_evidence(int(y), ev_list))
        })
        if len(yrs) < 2:
            continue
        q_en = str(add.get("question_en") or "").strip()
        if not q_en:
            continue
        cand = {"question_en": q_en}
        if any(am._questions_are_equivalent(ex, cand) for ex in existing_en_pool):
            continue
        sec_counters[sec] += 1
        new_q = {
            "id": f"{sec}{sec_counters[sec]}",
            "section": sec,
            "marks": marks_map[sec],
            "question_en": q_en,
            "question_hi": str(add.get("question_hi") or "").strip(),
            "years": yrs,
            "repeat_count": len(yrs),
            "badge": am.badge_for_repeat_count(len(yrs)),
            "answer_en": "",
            "answer_hinglish": "",
            "explanation_hi_full": "",
            "_added_by_audit": True,
        }
        qs.append(new_q)
        existing_en_pool.append(new_q)
        added_items.append(new_q)

    # Re-sort within each section by repeat_count desc (keep existing IDs stable? NO — wait:
    # check if localStorage progress uses question.id! Keeping original C1..Cn IDs stable and appending
    # OR keeping sorted order: let's re-sort carefully only when adding, or keep IDs of existing intact
    # so existing revision checkboxes & BL-9002 C2 stay accurate!)
    # YES! Preserving existing question IDs guarantees C2 stays C2 and students' localStorage checkmarks aren't scrambled!
    sec_order = {"C": 0, "B": 1, "A": 2}
    qs.sort(
        key=lambda item: (
            sec_order.get(str(item.get("section")).upper(), 9),
            -int(item.get("repeat_count") or len(item.get("years") or []) or 1),
            int(re.sub(r"\D+", "", str(item.get("id") or "999")) or 999),
        )
    )

    doc["questions"] = qs
    all_yrs = sorted({int(y) for y in (doc.get("years_covered") or []) if str(y).isdigit()} | {int(y) for q in qs for y in (q.get("years") or []) if str(y).isdigit()})
    if all_yrs:
        doc["years_covered"] = all_yrs

    after_a = sum(1 for q in qs if str(q.get("section")).upper() == "A")
    after_b = sum(1 for q in qs if str(q.get("section")).upper() == "B")
    after_c = sum(1 for q in qs if str(q.get("section")).upper() == "C")
    stat = {
        "code": code,
        "course": doc.get("course", ""),
        "semester": doc.get("semester", 0),
        "before": {"A": before_a, "B": before_b, "C": before_c},
        "after": {"A": after_a, "B": after_b, "C": after_c},
        "added_count": len(added_items),
        "updated_ids": updated_ids,
        "added_questions": [
            {"id": q["id"], "section": q["section"], "years": q["years"], "question_en": q["question_en"]}
            for q in added_items
        ],
    }
    return doc, stat


def phase_merge(client: genai.Client, codes_filter: set[str] | None, delay: float, dry_run: bool) -> int:
    report: dict[str, Any] = {}
    if MERGE_LOG_PATH.exists():
        report = json.loads(MERGE_LOG_PATH.read_text(encoding="utf-8"))

    subjects = priority_sort_subjects(sorted(SUBJECTS_DIR.glob("*.json")))
    exhausted: set[str] = set()
    merged = 0
    total_added = 0

    for path, doc in subjects:
        code = str(doc.get("code") or path.stem)
        if codes_filter and code.upper() not in codes_filter:
            continue
        raw_path = RAW_CACHE_DIR / f"{am.sanitize_code(code)}.json"
        if not raw_path.exists():
            continue
        if code in report and not codes_filter:
            continue

        raw = json.loads(raw_path.read_text(encoding="utf-8"))
        print(f"[MERGE] {code:10s} ({doc.get('course')} S{doc.get('semester')})...", flush=True)
        try:
            updated_doc, stat = _merge_single_subject(client, doc, raw, exhausted)
            report[code] = stat
            total_added += stat["added_count"]
            print(
                f"  -> A {stat['before']['A']}->{stat['after']['A']} | "
                f"B {stat['before']['B']}->{stat['after']['B']} | "
                f"C {stat['before']['C']}->{stat['after']['C']} | "
                f"+{stat['added_count']} new, {len(stat['updated_ids'])} yrs updated",
                flush=True,
            )
            if not dry_run:
                am.atomic_write_json(path, updated_doc)
                am.atomic_write_json(MERGE_LOG_PATH, report)
            else:
                for aq in stat["added_questions"]:
                    print(f"     + {aq['id']} [Sec {aq['section']}] {aq['years']}: {aq['question_en']}", flush=True)
                print(f"     updated_ids: {stat['updated_ids']}", flush=True)
            merged += 1
        except Exception as exc:
            print(f"  -> ERROR {code}: {exc}", flush=True)
            if "exhausted" in str(exc).lower():
                return 2
        if delay > 0:
            time.sleep(delay)

    print(f"\n[MERGE DONE] merged={merged}, total_added={total_added}", flush=True)
    return 0


class FullAnswerPack(BaseModel):
    answer_en: str = Field(
        description="Complete simple exam-ready English answer (Section C: 700-1000 words with 6 structured **Bold Headings**, Section B: 220-350 words, Section A: 90-140 words). Clean markdown **Bold Headings** and blank lines, NO tables/HTML."
    )
    answer_hinglish: str = Field(
        description="Short 2-Minute Roman Hinglish summary with **Simple Summary**, 3-4 bullet points, **Memory Hook**, and **Exam Tip**."
    )
    explanation_hi_full: str = Field(
        description="Full detailed classroom-lecture Roman Hindi/Hinglish explanation (Section C: 850-1200 words, Section B: 220-350 words, Section A: 110-180 words) covering core concept, statutory provisions (dual citations where applicable), examples, landmark case laws (Facts->Issue->Held->Importance), and exam writing tip. Clean **Bold Headings** and blank lines, NO tables/HTML."
    )


def _clean_md(text: str) -> str:
    t = str(text or "").strip()
    if not t:
        return ""
    if "\n\n" not in t:
        t = re.sub(r"\s+(\*\*[^*\n]{3,75}\*\*)\s+", r"\n\n\1\n\n", t)
        t = re.sub(r"^(\*\*[^*\n]{3,75}\*\*)\s+", r"\1\n\n", t)
        t = re.sub(r"\s+-\s+(?=[A-Za-z0-9\*'\"])", r"\n- ", t)
    t = re.sub(r"\s+(\*\*\d+\.[^*\n]{3,75}\*\*)", r"\n\n\1\n\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def phase_solve(client: genai.Client, codes_filter: set[str] | None, delay: float) -> int:
    subjects = priority_sort_subjects(sorted(SUBJECTS_DIR.glob("*.json")))
    exhausted: set[str] = set()
    solved_total = 0

    for path, doc in subjects:
        code = str(doc.get("code") or path.stem)
        if codes_filter and code.upper() not in codes_filter:
            continue
        qs = doc.get("questions") or []
        need = [
            q for q in qs
            if (
                am.is_empty_answer(q.get("answer_en"))
                or am.is_empty_answer(q.get("answer_hinglish"))
                or (q.get("_added_by_audit") and am.is_empty_answer(q.get("explanation_hi_full")))
            )
        ]
        if not need:
            continue

        eq_rule = am.find_criminal_law_equivalence(
            code=code,
            title=str(doc.get("title") or ""),
            paper_code=str(doc.get("paper_code") or ""),
        )
        dual_clause = (
            f"\nDUAL CITATIONS MANDATORY: {am.DUAL_SECTION_CITATION_RULE}"
            if eq_rule
            else "\nIf citing IPC/BNS, CrPC/BNSS, or IEA/BSA sections, include the new 2023 Act section first with old section in brackets."
        )

        print(f"[SOLVE] {code:10s} ({len(need)} new/incomplete Qs)...", flush=True)
        for idx, q in enumerate(need, 1):
            sec = str(q.get("section") or "C").upper()
            marks = int(q.get("marks") or (20 if sec == "C" else 10 if sec == "B" else 4))
            if sec == "C":
                len_guide = "Section C (20 marks): answer_en 700–1000 words (6-part blueprint: 1. Intro & Core Concept, 2. Statutory Provisions, 3. Essential Ingredients/Types with real-life examples, 4. Landmark Case Laws with Facts->Issue->Held->Importance, 5. Exceptions/Differences/Defences, 6. Conclusion & 20-Mark Exam Presentation Tip); explanation_hi_full 850–1200 words (same 6-part classroom lecture in simple Roman Hindi/Hinglish)."
            elif sec == "B":
                len_guide = "Section B (10 marks): answer_en 220–350 words; explanation_hi_full 220–350 words with statutory provisions, 1–2 examples, verified case law if applicable, and exam tip."
            else:
                len_guide = "Section A (4 marks): answer_en 90–140 words; explanation_hi_full 110–180 words crisp explanation with statutory section and 1 example."

            prompt = f"""You are a senior CCSU Meerut law/academic professor writing 100% original, simple, student-friendly exam answers.
Subject: {doc.get('course')} Sem {doc.get('semester')} — {doc.get('display_code') or code}: {doc.get('title')}
Question {q.get('id')} (Section {sec}, {marks} Marks, Years: {q.get('years')}):
English: {q.get('question_en')}
Hindi: {q.get('question_hi')}

Rules:
- {len_guide}
- Write simple, clear Indian exam English (no heavy/archaic words like hereinafter, notwithstanding, quintessential).
- Cite ONLY real, well-verified statutory sections and landmark Supreme Court/High Court cases — NEVER invent fake cases, years, or sections!
- Use clean `**Bold Heading**` markers, bullet lists (`- `), and blank lines between paragraphs. NO markdown tables, NO code fences, NO raw HTML (must work smoothly with word-by-word TTS highlighting).{dual_clause}
- `answer_hinglish`: concise 2-minute Roman Hinglish breakdown (**Simple Summary**, 3–4 bullets, **Memory Hook**, **Exam Tip**).
- Return strictly valid JSON with `answer_en`, `answer_hinglish`, `explanation_hi_full`."""

            try:
                res = call_gemini_with_fast_chain(
                    client,
                    prompt,
                    response_schema=FullAnswerPack,
                    temperature=0.25,
                    max_output_tokens=16384,
                    exhausted=exhausted,
                )
                if res.get("answer_en"):
                    q["answer_en"] = _clean_md(res["answer_en"])
                if res.get("answer_hinglish"):
                    q["answer_hinglish"] = _clean_md(res["answer_hinglish"])
                if res.get("explanation_hi_full"):
                    q["explanation_hi_full"] = _clean_md(res["explanation_hi_full"])
                if q["answer_en"] and q["answer_hinglish"] and q["explanation_hi_full"]:
                    q.pop("_added_by_audit", None)
                am.atomic_write_json(path, doc)
                solved_total += 1
                en_w = len(str(q.get("answer_en") or "").split())
                hi_w = len(str(q.get("explanation_hi_full") or "").split())
                print(f"  [{idx}/{len(need)}] {code} {q['id']} OK (EN={en_w}w, HI={hi_w}w)", flush=True)
            except Exception as exc:
                print(f"  -> ERROR {code} {q['id']}: {exc}", flush=True)
                if "exhausted" in str(exc).lower():
                    return 2
            if delay > 0:
                time.sleep(delay)

    print(f"\n[SOLVE DONE] solved={solved_total}", flush=True)
    return 0


def phase_report() -> int:
    report = json.loads(MERGE_LOG_PATH.read_text(encoding="utf-8")) if MERGE_LOG_PATH.exists() else {}
    print("| Course | Subject Code | Section A (before -> after) | Section B (before -> after) | Section C (before -> after) | New Qs Added |")
    print("| :--- | :--- | :---: | :---: | :---: | :---: |")
    total_new = 0
    for f in sorted(SUBJECTS_DIR.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        code = str(d.get("code") or f.stem)
        qs = d.get("questions") or []
        aa = sum(1 for q in qs if str(q.get("section")).upper() == "A")
        ab = sum(1 for q in qs if str(q.get("section")).upper() == "B")
        ac = sum(1 for q in qs if str(q.get("section")).upper() == "C")
        st = report.get(code)
        if st:
            ba, bb, bc = st["before"]["A"], st["before"]["B"], st["before"]["C"]
            add = st["added_count"]
        else:
            ba, bb, bc, add = aa, ab, ac, 0
        total_new += add
        print(f"| {d.get('course')} | {d.get('display_code') or code} | {ba} -> {aa} | {bb} -> {ab} | {bc} -> {ac} | {add} |")
    print(f"\nTotal New Qs Added: {total_new}")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--phase", choices=["scan", "merge", "solve", "report"], required=True)
    p.add_argument("--codes", default="", help="Optional comma-separated codes filter")
    p.add_argument("--delay", type=float, default=0.8)
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()

    codes_filter = {c.strip().upper() for c in args.codes.split(",") if c.strip()} or None
    if args.phase == "report":
        return phase_report()

    client = make_fast_client()
    if args.phase == "scan":
        return phase_scan(client, codes_filter, args.delay)
    if args.phase == "merge":
        return phase_merge(client, codes_filter, args.delay, args.dry_run)
    if args.phase == "solve":
        return phase_solve(client, codes_filter, args.delay)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
