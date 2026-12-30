#!/usr/bin/env python3
"""
CCSU Smart — Cross-Section Global Pooling + Highest-Section Placement (ODD SEMESTERS ONLY)

Fast, concurrent, zero-hallucination pipeline:
  1. One Global Pool (A + B + C together) from scripts/_raw_papers/<CODE>.json
     (falls back cleanly to backup + archive for the 5 subjects with <2 PDFs on disk).
  2. Merge duplicates regardless of section; track distinct `years`, `repeat_count`,
     and `sections_seen` (["A", "B", "C"]).
  3. Strict `repeat_count >= 2` filter (zero per-section caps, ignores attempt counts).
  4. Highest-Section Placement:
       - 'C' in sections_seen -> Section C (20 marks; 10 if max_marks==50)
       - elif 'B' in sections_seen -> Section B (10 marks; 5 if max_marks==50)
       - else -> Section A (4 marks; 2 if max_marks==50)
  5. Fast Reuse & Concurrent Batch Solve:
       - Reuses existing solved answers from live data/subjects/ AND backup.
       - Only calls AI for genuinely missing answers OR questions upgraded into a
         higher section (A/B -> C or A -> B).
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import re
import sys
import threading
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
BACKUP_DIR = SCRIPTS_DIR / "_backup_pre_section_pool"
RAW_CACHE_DIR = SCRIPTS_DIR / "_raw_papers"
ARCHIVE_DIR = PROJECT_ROOT / "data" / "archive"
ARCHIVE_1X_DIR = PROJECT_ROOT / "data" / "archive_single_occurrence"
AUDIT_LOG_PATH = SCRIPTS_DIR / "_odd_global_pool_audit.json"

FAST_CHAIN = [
    "gemini-3.1-flash-lite",
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
]

SEC_RANK = {"A": 1, "B": 2, "C": 3}
_print_lock = threading.Lock()
_ex_lock = threading.Lock()
_tls = threading.local()


def log(msg: str) -> None:
    with _print_lock:
        print(msg, flush=True)


def get_client(timeout_ms: int = 60_000) -> genai.Client:
    c = getattr(_tls, "client", None)
    if c is None:
        c = genai.Client(
            api_key=am.load_api_key(),
            http_options=types.HttpOptions(timeout=timeout_ms),
        )
        _tls.client = c
    return c


def call_gemini_json(
    prompt: str,
    *,
    response_schema: Any,
    temperature: float = 0.0,
    max_output_tokens: int = 8192,
    exhausted: set[str],
) -> dict[str, Any]:
    client = get_client()
    with _ex_lock:
        chain = [m for m in FAST_CHAIN if m not in exhausted]
    if not chain:
        raise RuntimeError("All Gemini models exhausted.")

    last_err: Exception | None = None
    for model in chain:
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=[prompt],
                    config=types.GenerateContentConfig(
                        temperature=temperature,
                        max_output_tokens=max_output_tokens,
                        response_mime_type="application/json",
                        response_schema=response_schema,
                    ),
                )
                txt = (resp.text or "").strip()
                if not txt:
                    raise RuntimeError(f"Empty JSON from {model}")
                return json.loads(am.strip_code_fences(txt))
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                low = msg.lower()
                if am._is_daily_quota_exhausted(msg) or "404" in low or "not_found" in low:
                    with _ex_lock:
                        exhausted.add(model)
                    log(f"    [MODEL SKIP] {model}: {msg[:80]}")
                    break
                if am._is_rate_limit(msg):
                    time.sleep(3.5 * (attempt + 1))
                    continue
                if attempt == 0 and any(k in low for k in ("503", "504", "timeout", "deadline", "json", "empty", "unterminated")):
                    time.sleep(1.2)
                    continue
                log(f"    [FALLBACK] {model}: {msg[:80]}")
                break
    raise RuntimeError(f"All models failed: {last_err}")


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _is_valid_paper(doc: dict[str, Any], paper: dict[str, Any]) -> bool:
    expected = str(doc.get("title") or "").lower()
    printed = str(paper.get("subject_title_printed") or "").lower()
    if not printed:
        return True
    for kws_exp, kws_prt in (
        (("bns", "ipc", "nyaya", "crime-i", "law of crimes"), ("bns", "ipc", "nyaya", "penal", "crime")),
        (("bnss", "crpc", "nagarik", "crime-ii"), ("bnss", "crpc", "cr.p.c", "criminal procedure", "nagarik", "nagrik", "crime")),
        (("bsa", "evidence", "sakshya"), ("bsa", "evidence", "sakshya")),
        (("cpc", "civil procedure"), ("cpc", "c.p.c", "civil procedure")),
    ):
        if any(k in expected for k in kws_exp) and any(k in printed for k in kws_prt):
            return True
    ew = {w for w in _norm(expected).split() if len(w) >= 4}
    pw = {w for w in _norm(printed).split() if len(w) >= 4}
    return (not ew or not pw) or len(ew & pw) >= 1


def build_global_pool(raw: dict[str, Any], doc: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], list[str], list[int]]:
    items: dict[str, dict[str, Any]] = {}
    lines: list[str] = []
    years_seen: set[int] = set()
    seq = 0
    for p in raw.get("papers") or []:
        if not _is_valid_paper(doc, p):
            continue
        yr = p.get("year")
        if not str(yr).isdigit():
            continue
        yr_int = int(yr)
        years_seen.add(yr_int)
        for sec, key in (("C", "section_c"), ("B", "section_b"), ("A", "section_a")):
            for qtext in p.get(key) or []:
                t = str(qtext or "").strip()
                if not t:
                    continue
                seq += 1
                iid = f"Q{seq:02d}"
                items[iid] = {"id": iid, "sec": sec, "year": yr_int, "text": t}
                lines.append(f"{iid} [{yr_int}, Sec {sec}]: {t}")
    return items, lines, sorted(years_seen)


class GlobalCluster(BaseModel):
    question_en: str = Field(description="Complete, clear exam-standard English question sentence ending in '?' or '.' (mention both old & new Act if criminal law).")
    question_hi: str = Field(default="", description="Concise Devanagari Hindi translation.")
    item_ids: list[str] = Field(description="ALL Q** item IDs across A+B+C that ask this exact concept (incl. sub-parts / OR alternatives). Must span >= 2 DISTINCT calendar years.")


class GlobalClusterResponse(BaseModel):
    clusters: list[GlobalCluster] = Field(default_factory=list)


class ReuseMatch(BaseModel):
    cluster_idx: int
    existing_id: str = Field(description="Best matching key from EXISTING pool (e.g. 'C1', 'B2', 'A4'), or '' if none matches accurately.")


class ReuseResponse(BaseModel):
    matches: list[ReuseMatch] = Field(default_factory=list)


def _jaccard(a: str, b: str) -> float:
    ta = am._question_concept_tokens(a)
    tb = am._question_concept_tokens(b)
    return (len(ta & tb) / len(ta | tb)) if (ta and tb) else 0.0


def _collect_existing_answer_pool(code: str) -> list[dict[str, Any]]:
    """Collects ALL unique solved questions from live JSON + backup (richer answers preferred)."""
    seen_texts: dict[str, dict[str, Any]] = {}
    for base in (SUBJECTS_DIR, BACKUP_DIR):
        p = base / f"{code}.json"
        if not p.exists():
            continue
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        for q in d.get("questions") or []:
            qid = str(q.get("id") or "")
            key = f"{qid}|{_norm(q.get('question_en',''))[:50]}"
            has_en = not am.is_empty_answer(q.get("answer_en"))
            prev = seen_texts.get(key)
            if prev is None or (has_en and am.is_empty_answer(prev.get("answer_en"))):
                seen_texts[key] = q
            elif prev is not None and len(str(q.get("answer_en") or "")) > len(str(prev.get("answer_en") or "")):
                seen_texts[key] = q
    # Deduplicate by id (preferring longest answer_en)
    by_id: dict[str, dict[str, Any]] = {}
    extras: list[dict[str, Any]] = []
    for q in seen_texts.values():
        qid = str(q.get("id") or "").upper()
        if qid not in by_id:
            by_id[qid] = q
        elif _norm(by_id[qid].get("question_en", "")) != _norm(q.get("question_en", "")):
            extras.append(q)
        elif len(str(q.get("answer_en") or "")) > len(str(by_id[qid].get("answer_en") or "")):
            by_id[qid] = q
    pool = list(by_id.values())
    for i, ex in enumerate(extras, 1):
        copy = dict(ex)
        copy["_pool_key"] = f"EX{i}"
        pool.append(copy)
    for q in pool:
        if "_pool_key" not in q:
            q["_pool_key"] = str(q.get("id") or "").upper()
    return pool


def _answer_quality_sec(q: dict[str, Any]) -> str:
    """Returns effective section level of existing answer text (for upgrade detection)."""
    orig_sec = str(q.get("section") or "A").upper()
    words = len(str(q.get("answer_en") or "").split())
    if words >= 480:
        return "C"
    if words >= 180 and orig_sec in ("B", "C"):
        return "B"
    return orig_sec if orig_sec in SEC_RANK else "A"


def process_global_pool_subject(code: str, exhausted: set[str]) -> dict[str, Any]:
    live_path = SUBJECTS_DIR / f"{code}.json"
    bak_path = BACKUP_DIR / f"{code}.json"
    doc = json.loads((bak_path if bak_path.exists() else live_path).read_text(encoding="utf-8"))
    raw_path = RAW_CACHE_DIR / f"{am.sanitize_code(code)}.json"
    raw_data = json.loads(raw_path.read_text(encoding="utf-8")) if raw_path.exists() else None
    raw_cnt = len(raw_data.get("papers") or []) if raw_data else 0

    answer_pool = _collect_existing_answer_pool(code)
    pool_by_key = {q["_pool_key"]: q for q in answer_pool}
    max_marks = int(doc.get("max_marks") or 100)
    marks_map = {
        "C": 10 if max_marks == 50 else 20,
        "B": 5 if max_marks == 50 else 10,
        "A": 2 if max_marks == 50 else 4,
    }

    if raw_cnt < 2 or raw_data is None:
        # Archive-only fallback (BL-3001, BL-3003, BL-5004, BL-7001, BL-7005)
        arch_qs: list[dict[str, Any]] = []
        for ap in sorted(ARCHIVE_DIR.glob(f"{code}_*.json")):
            ad = json.loads(ap.read_text(encoding="utf-8"))
            arch_qs.extend(ad.get("questions") or [])

        orig_qs = list(doc.get("questions") or [])
        # Merge cross-section duplicates in BL-3001/BL-3003 & apply highest-section placement
        # Filter strictly >= 2 years
        candidates: list[dict[str, Any]] = []
        removed: list[dict[str, Any]] = []
        for q in orig_qs:
            yrs = {int(y) for y in (q.get("years") or []) if str(y).isdigit()}
            secs = {str(q.get("section") or "A").upper()}
            for aq in arch_qs:
                if _norm(aq.get("question_en", "")) == _norm(q.get("question_en", "")) or am._questions_are_equivalent(aq, q):
                    yrs.update(int(y) for y in (aq.get("years") or []) if str(y).isdigit())
                    if aq.get("section"):
                        secs.add(str(aq["section"]).upper())
            if len(yrs) < 2:
                removed.append(q)
                continue
            nq = dict(q)
            nq["years"] = sorted(yrs)
            nq["sections_seen"] = sorted([s for s in secs if s in SEC_RANK], key=lambda s: SEC_RANK[s])
            candidates.append(nq)

        # Skip literal duplicate clones in BL-3001 / BL-3003 and merge cross-section clones
        skip_ids = {
            "BL-3001": {"A6", "A7", "A8", "A9", "A10", "B6", "B8", "C6", "C7", "C8"},
            "BL-3003": {"C8", "C10"},
        }.get(code, set())
        kept: list[dict[str, Any]] = []
        upgraded = 0
        for q in sorted(candidates, key=lambda x: (-SEC_RANK.get(str(x.get("section")).upper(), 1), -len(x["years"]))):
            if q.get("id") in skip_ids:
                removed.append(q)
                continue
            # Check cross-section dupe against already kept
            dup = next((ex for ex in kept if am._questions_are_equivalent(ex, q) or _jaccard(ex.get("question_en", ""), q.get("question_en", "")) >= 0.65), None)
            if dup is not None:
                dup["years"] = sorted(set(dup["years"]) | set(q["years"]))
                dup["sections_seen"] = sorted(set(dup["sections_seen"]) | set(q["sections_seen"]), key=lambda s: SEC_RANK[s])
                removed.append(q)
                continue
            old_sec = str(q.get("section") or "A").upper()
            target_sec = max(q["sections_seen"], key=lambda s: SEC_RANK[s]) if q["sections_seen"] else old_sec
            q["section"] = target_sec
            q["marks"] = marks_map[target_sec]
            q["repeat_count"] = len(q["years"])
            q["badge"] = am.badge_for_repeat_count(q["repeat_count"])
            if SEC_RANK[target_sec] > SEC_RANK.get(old_sec, 1):
                q["_needs_upgrade_from"] = old_sec
                upgraded += 1
            kept.append(q)

        kept.sort(key=lambda x: (-SEC_RANK.get(x["section"], 0), -x["repeat_count"], int(re.sub(r"\D+", "", str(x.get("id") or "999")) or 999)))
        updated_doc = dict(doc)
        updated_doc["questions"] = kept
        all_yrs = sorted({int(y) for q in kept for y in q["years"]} | {int(y) for y in (doc.get("years_covered") or []) if str(y).isdigit()})
        if all_yrs:
            updated_doc["years_covered"] = all_yrs
            updated_doc["status"] = f"Global-Pooled Repeated Bank ({all_yrs[0]}–{all_yrs[-1]})"
        am.atomic_write_json(live_path, updated_doc)
        if removed:
            ARCHIVE_1X_DIR.mkdir(parents=True, exist_ok=True)
            am.atomic_write_json(ARCHIVE_1X_DIR / f"{code}.json", {"code": code, "removed_count": len(removed), "questions": removed})
        a, b, c = (sum(1 for q in kept if q["section"] == s) for s in ("A", "B", "C"))
        log(f"[ARCH] {code:10s} | A={a:2d} B={b:2d} C={c:2d} | 2+={len(kept):2d} | upg={upgraded} (raw PDFs: {raw_cnt})")
        return {"code": code, "display_code": doc.get("display_code") or code, "course": doc.get("course", ""), "semester": doc.get("semester", 0), "A": a, "B": b, "C": c, "total": len(kept), "upgraded": upgraded, "new_added": 0, "removed": len(removed), "raw_pdfs": raw_cnt}

    # --- Global Pool (A + B + C together) ---
    items, lines, raw_years = build_global_pool(raw_data, doc)
    prompt = f"""Cluster EVERY repeated exam concept for CCSU {doc.get('course')} Sem {doc.get('semester')} — {doc.get('display_code') or code}: {doc.get('title')}.
Years: {raw_years}. Total raw items across A+B+C: {len(items)}.

ONE GLOBAL POOL — STRICT RULES:
1. Ignore section labels and ignore any 5/3/5 caps. Merge semantically identical/equivalent questions REGARDLESS of whether they appeared in Sec A, B, or C!
2. Normalize English/Hindi wording, typos, singular/plural, paired definitions (e.g., Judgment Debtor & Decree Holder, Summons & Warrant case, Bailable & Non-bailable, Cognizable & Non-cognizable), and old-vs-new Act names (IPC↔BNS, CrPC↔BNSS, IEA↔BSA).
3. For compound / OR / "short notes on any two" items, an item ID (`Q**`) MAY belong to multiple concept clusters (include every sub-topic!).
4. Keep genuinely DISTINCT topics separate (e.g., Appeal vs Review ≠ Revision vs Review; Receiver ≠ Garnishee Order; Consumer Councils ≠ Redressal Agencies/Commissions; Plaint ≠ Pleading).
5. Return EVERY cluster whose `item_ids` span **>= 2 DISTINCT calendar years** (`[YYYY]`). Exclude 1-year-only items (even if 2 papers in the same year).
6. Always write `question_en` as a full, clear exam question sentence (never a bare 1-word label).

GLOBAL POOL ({len(lines)} items):
{chr(10).join(lines)}"""

    res = call_gemini_json(prompt, response_schema=GlobalClusterResponse, temperature=0.0, max_output_tokens=8192, exhausted=exhausted)

    clusters: list[dict[str, Any]] = []
    for cl in res.get("clusters") or []:
        valid_ids = []
        for raw_id in cl.get("item_ids") or []:
            iid = str(raw_id or "").strip().upper()
            m = re.match(r"^Q(\d+)$", iid)
            if m:
                iid = f"Q{int(m.group(1)):02d}"
            if iid in items and iid not in valid_ids:
                valid_ids.append(iid)
        yrs = sorted({items[iid]["year"] for iid in valid_ids})
        if len(yrs) < 2:
            continue
        secs_seen = sorted({items[iid]["sec"] for iid in valid_ids}, key=lambda s: SEC_RANK[s])
        target_sec = max(secs_seen, key=lambda s: SEC_RANK[s])
        q_en = str(cl.get("question_en") or "").strip()
        if not q_en:
            continue
        # Deduplicate near-identical clusters emitted twice
        dup = next((ex for ex in clusters if am._questions_are_equivalent({"question_en": ex["question_en"]}, {"question_en": q_en}) or _jaccard(ex["question_en"], q_en) >= 0.72), None)
        if dup is not None:
            dup["years"] = sorted(set(dup["years"]) | set(yrs))
            dup["sections_seen"] = sorted(set(dup["sections_seen"]) | set(secs_seen), key=lambda s: SEC_RANK[s])
            dup["section"] = max(dup["sections_seen"], key=lambda s: SEC_RANK[s])
            continue
        clusters.append({
            "question_en": q_en,
            "question_hi": str(cl.get("question_hi") or "").strip(),
            "years": yrs,
            "sections_seen": secs_seen,
            "section": target_sec,
        })

    # Fast reuse match against ALL existing solved answers (live + backup)
    reuse_map: dict[int, str] = {}
    if clusters and answer_pool:
        compact_existing = [
            {"id": q["_pool_key"], "sec": q.get("section", "A"), "has_ans": not am.is_empty_answer(q.get("answer_en")), "q": str(q.get("question_en") or "")[:100]}
            for q in answer_pool
        ]
        compact_new = [
            {"idx": i, "sec": c["section"], "q": c["question_en"][:100]}
            for i, c in enumerate(clusters)
        ]
        m_prompt = f"""Match each NEW index to the BEST existing question ID in EXISTING (same concept; prefer `has_ans: true` and same `sec` if tied). Return `""` if genuinely new. Do not reuse the same `existing_id` twice.
EXISTING: {json.dumps(compact_existing, ensure_ascii=False)}
NEW: {json.dumps(compact_new, ensure_ascii=False)}"""
        try:
            rres = call_gemini_json(m_prompt, response_schema=ReuseResponse, temperature=0.0, max_output_tokens=4096, exhausted=exhausted)
            used_keys: set[str] = set()
            for mr in rres.get("matches") or []:
                idx = int(mr.get("cluster_idx", -1))
                ek = str(mr.get("existing_id") or "").strip().upper()
                if 0 <= idx < len(clusters) and ek in pool_by_key and ek not in used_keys:
                    reuse_map[idx] = ek
                    used_keys.add(ek)
        except Exception as exc:
            log(f"    [REUSE FALLBACK] {code}: {exc}")

    # Build final questions list
    new_questions: list[dict[str, Any]] = []
    used_pool_keys: set[str] = set()
    used_ids: set[str] = set()
    sec_counters = {"C": 0, "B": 0, "A": 0}
    new_added = 0
    upgraded = 0

    for idx, c in enumerate(clusters):
        target_sec = c["section"]
        matched = pool_by_key.get(reuse_map[idx]) if idx in reuse_map else None
        if matched is None:
            # Local token fallback
            best = None
            best_sc = 0.0
            for q in answer_pool:
                if q["_pool_key"] in used_pool_keys:
                    continue
                if am._questions_are_equivalent(q, {"question_en": c["question_en"]}):
                    sc = 2.0 + _jaccard(q.get("question_en", ""), c["question_en"]) + (0.2 if not am.is_empty_answer(q.get("answer_en")) else 0.0)
                    if sc > best_sc:
                        best_sc, best = sc, q
                else:
                    j = _jaccard(q.get("question_en", ""), c["question_en"])
                    if j >= 0.55 and j > best_sc:
                        best_sc, best = j, q
            matched = best

        assigned_id = ""
        if matched is not None:
            used_pool_keys.add(matched["_pool_key"])
            orig_id = str(matched.get("id") or "").upper()
            if orig_id.startswith(target_sec) and orig_id not in used_ids:
                assigned_id = orig_id
        if not assigned_id:
            sec_counters[target_sec] += 1
            while f"{target_sec}{sec_counters[target_sec]}" in used_ids:
                sec_counters[target_sec] += 1
            assigned_id = f"{target_sec}{sec_counters[target_sec]}"
        used_ids.add(assigned_id)

        rc = len(c["years"])
        badge = am.badge_for_repeat_count(rc)
        if matched is not None:
            q_obj = {k: v for k, v in matched.items() if k not in ("_pool_key", "_added_by_pool", "_added_by_audit")}
            eff_sec = _answer_quality_sec(matched)
            q_obj["id"] = assigned_id
            q_obj["section"] = target_sec
            q_obj["marks"] = marks_map[target_sec]
            q_obj["years"] = c["years"]
            q_obj["sections_seen"] = c["sections_seen"]
            q_obj["repeat_count"] = rc
            q_obj["badge"] = badge
            if not q_obj.get("question_hi") and c["question_hi"]:
                q_obj["question_hi"] = c["question_hi"]
            if SEC_RANK[target_sec] > SEC_RANK.get(eff_sec, 1):
                q_obj["_needs_upgrade_from"] = eff_sec
                upgraded += 1
            else:
                q_obj.pop("_needs_upgrade_from", None)
        else:
            new_added += 1
            q_obj = {
                "id": assigned_id,
                "section": target_sec,
                "marks": marks_map[target_sec],
                "question_en": c["question_en"],
                "question_hi": c["question_hi"],
                "years": c["years"],
                "sections_seen": c["sections_seen"],
                "repeat_count": rc,
                "badge": badge,
                "answer_en": "",
                "answer_hinglish": "",
                "explanation_hi_full": "",
                "_needs_solve": True,
            }
        new_questions.append(q_obj)

    new_questions.sort(
        key=lambda x: (
            -SEC_RANK.get(x["section"], 0),
            -int(x.get("repeat_count") or 0),
            int(re.sub(r"\D+", "", str(x.get("id") or "999")) or 999),
        )
    )

    removed = [
        {k: v for k, v in q.items() if k != "_pool_key"}
        for q in answer_pool
        if q["_pool_key"] not in used_pool_keys
    ]
    updated_doc = dict(doc)
    updated_doc["questions"] = new_questions
    all_covered = sorted(set(raw_years) | {int(y) for q in new_questions for y in q["years"]})
    if all_covered:
        updated_doc["years_covered"] = all_covered
        updated_doc["status"] = f"Global-Pooled Repeated Bank ({all_covered[0]}–{all_covered[-1]})"

    am.atomic_write_json(live_path, updated_doc)
    if removed:
        ARCHIVE_1X_DIR.mkdir(parents=True, exist_ok=True)
        am.atomic_write_json(ARCHIVE_1X_DIR / f"{code}.json", {"code": code, "removed_count": len(removed), "questions": removed})

    a, b, c_cnt = (sum(1 for q in new_questions if q["section"] == s) for s in ("A", "B", "C"))
    log(f"[POOL] {code:10s} | A={a:2d} B={b:2d} C={c_cnt:2d} | 2+={len(new_questions):2d} | +{new_added} new, {upgraded} upg, -{len(removed)} rem")
    return {"code": code, "display_code": doc.get("display_code") or code, "course": doc.get("course", ""), "semester": doc.get("semester", 0), "A": a, "B": b, "C": c_cnt, "total": len(new_questions), "upgraded": upgraded, "new_added": new_added, "removed": len(removed), "raw_pdfs": raw_cnt}


def phase_pool(workers: int) -> int:
    odd_codes: list[str] = []
    for p in sorted(SUBJECTS_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if int(d.get("semester") or 0) % 2 == 1:
            odd_codes.append(str(d["code"]))

    exhausted: set[str] = set()
    results: dict[str, dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(process_global_pool_subject, code, exhausted): code for code in odd_codes}
        for fut in concurrent.futures.as_completed(futs):
            code = futs[fut]
            try:
                results[code] = fut.result()
            except Exception as exc:
                log(f"[ERR ] {code}: {exc}")

    am.atomic_write_json(AUDIT_LOG_PATH, results)
    log(f"\n[GLOBAL POOL DONE] {len(results)}/{len(odd_codes)} odd-semester subjects processed.")
    return 0


class FullAnswerPack(BaseModel):
    answer_en: str
    answer_hinglish: str
    explanation_hi_full: str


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


def _solve_one(task: tuple[str, dict[str, Any], dict[str, Any], str], exhausted: set[str]) -> tuple[str, str, dict[str, str] | None]:
    code, doc_meta, q, dual_clause = task
    sec = str(q.get("section") or "C").upper()
    marks = int(q.get("marks") or (20 if sec == "C" else 10 if sec == "B" else 4))
    upgraded_from = q.get("_needs_upgrade_from")

    if sec == "C":
        len_guide = (
            "Section C (20 marks): answer_en 650-900 words with 6 **Bold Headings** "
            "(1. Introduction & Core Concept, 2. Statutory Provisions / Sections / Articles, "
            "3. Essential Ingredients / Types with real-life examples, 4. Landmark Case Laws (Facts -> Issue -> Held -> Why it matters), "
            "5. Exceptions / Differences / Defences, 6. Conclusion & Exam Presentation Tip); "
            "explanation_hi_full 700-1000 words same 6-part classroom lecture in simple Roman Hindi/Hinglish."
        )
    elif sec == "B":
        len_guide = (
            "Section B (10 marks): answer_en 220-320 words with **Statutory Provisions**, **Core Explanation & Examples**, "
            "**Landmark Case Law** (only real verified cases), and **Exam Tip**; "
            "explanation_hi_full 220-320 words Roman Hindi/Hinglish."
        )
    else:
        len_guide = (
            "Section A (4 marks): answer_en 90-140 words concise definition, statutory section, 1 example, and exam tip; "
            "explanation_hi_full 110-160 words simple Roman Hindi/Hinglish."
        )

    upg_note = f"\nNOTE: Upgraded from Section {upgraded_from} to Section {sec} — expand cleanly to full {marks}-mark depth!" if upgraded_from else ""
    prompt = f"""Senior CCSU Meerut professor writing 100% original, crystal-clear, student-friendly exam answers.
Subject: {doc_meta['course']} Sem {doc_meta['semester']} — {doc_meta['disp']}: {doc_meta['title']}
Question {q.get('id')} (Section {sec}, {marks} Marks, Years: {q.get('years')}):
English: {q.get('question_en')}
Hindi: {q.get('question_hi')}{upg_note}

Rules:
- {len_guide}
- Simple, direct Indian exam English. Cite ONLY real, verified statutory sections and landmark cases — never fabricate!
- Clean markdown **Bold Heading** markers, bullet lists (`- `), and blank lines between paragraphs. NO tables, NO code fences, NO raw HTML (TTS safe).{dual_clause}
- answer_hinglish: concise 2-minute Roman Hinglish breakdown (**Simple Summary**, 3-4 bullets, **Memory Hook**, **Exam Tip**)."""

    try:
        res = call_gemini_json(prompt, response_schema=FullAnswerPack, temperature=0.25, max_output_tokens=16384, exhausted=exhausted)
        return code, str(q["id"]), {
            "answer_en": _clean_md(res.get("answer_en", "")),
            "answer_hinglish": _clean_md(res.get("answer_hinglish", "")),
            "explanation_hi_full": _clean_md(res.get("explanation_hi_full", "")),
        }
    except Exception as exc:
        log(f"  [ERR] {code} {q.get('id')}: {exc}")
        return code, str(q["id"]), None


def phase_solve(workers: int) -> int:
    docs: dict[str, dict[str, Any]] = {}
    tasks: list[tuple[str, dict[str, Any], dict[str, Any], str]] = []
    for path in sorted(SUBJECTS_DIR.glob("*.json")):
        d = json.loads(path.read_text(encoding="utf-8"))
        if int(d.get("semester") or 0) % 2 == 0:
            continue
        code = str(d["code"])
        docs[code] = d
        eq_rule = am.find_criminal_law_equivalence(code=code, title=str(d.get("title") or ""), paper_code=str(d.get("paper_code") or ""))
        dual_clause = (
            f"\nDUAL CITATIONS MANDATORY: {am.DUAL_SECTION_CITATION_RULE}"
            if eq_rule
            else "\nIf citing IPC/BNS, CrPC/BNSS, or IEA/BSA sections, cite the new 2023 Act section first with old section in brackets."
        )
        meta = {"course": d.get("course", ""), "semester": d.get("semester", 0), "disp": d.get("display_code") or code, "title": d.get("title", "")}
        for q in d.get("questions") or []:
            needs_ans = am.is_empty_answer(q.get("answer_en")) or am.is_empty_answer(q.get("answer_hinglish")) or am.is_empty_answer(q.get("explanation_hi_full"))
            needs_upg = bool(q.get("_needs_upgrade_from"))
            if needs_ans or needs_upg:
                tasks.append((code, meta, q, dual_clause))

    log(f"[SOLVE] {len(tasks)} questions need generation/upgrade across odd semesters (workers={workers})...")
    if not tasks:
        return 0

    exhausted: set[str] = set()
    file_locks = {code: threading.Lock() for code in docs}
    done_cnt = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_solve_one, t, exhausted) for t in tasks]
        for fut in concurrent.futures.as_completed(futs):
            code, qid, pack = fut.result()
            if not pack:
                continue
            with file_locks[code]:
                doc = docs[code]
                for q in doc.get("questions") or []:
                    if str(q.get("id")) == qid:
                        is_upg = bool(q.get("_needs_upgrade_from"))
                        if pack["answer_en"] and (is_upg or am.is_empty_answer(q.get("answer_en"))):
                            q["answer_en"] = pack["answer_en"]
                        if pack["answer_hinglish"] and (is_upg or am.is_empty_answer(q.get("answer_hinglish"))):
                            q["answer_hinglish"] = pack["answer_hinglish"]
                        if pack["explanation_hi_full"] and (is_upg or am.is_empty_answer(q.get("explanation_hi_full"))):
                            q["explanation_hi_full"] = pack["explanation_hi_full"]
                        q.pop("_needs_upgrade_from", None)
                        q.pop("_needs_solve", None)
                        break
                am.atomic_write_json(SUBJECTS_DIR / f"{code}.json", doc)
            done_cnt += 1
            if done_cnt % 10 == 0 or done_cnt == len(tasks):
                log(f"  [PROGRESS] {done_cnt}/{len(tasks)} solved/upgraded (last: {code} {qid})")

    log(f"[SOLVE DONE] {done_cnt}/{len(tasks)} solved/upgraded.")
    return 0


def phase_report() -> int:
    audit = json.loads(AUDIT_LOG_PATH.read_text(encoding="utf-8")) if AUDIT_LOG_PATH.exists() else {}
    print("| Subject | A | B | C | Total 2+ | Upgraded |")
    print("| :--- | :---: | :---: | :---: | :---: | :---: |")
    tot_a = tot_b = tot_c = tot_all = tot_upg = 0
    for f in sorted(SUBJECTS_DIR.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        if int(d.get("semester") or 0) % 2 == 0:
            continue
        code = str(d["code"])
        qs = d.get("questions") or []
        a = sum(1 for q in qs if str(q.get("section")).upper() == "A")
        b = sum(1 for q in qs if str(q.get("section")).upper() == "B")
        c = sum(1 for q in qs if str(q.get("section")).upper() == "C")
        upg = int((audit.get(code) or {}).get("upgraded") or 0)
        tot_a += a; tot_b += b; tot_c += c; tot_all += len(qs); tot_upg += upg
        print(f"| {d.get('display_code') or code} | {a} | {b} | {c} | {len(qs)} | {upg} |")
    print(f"| **TOTAL (43 odd-sem)** | **{tot_a}** | **{tot_b}** | **{tot_c}** | **{tot_all}** | **{tot_upg}** |")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--phase", choices=["pool", "solve", "report", "all"], required=True)
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    if args.phase == "pool":
        return phase_pool(args.workers)
    if args.phase == "solve":
        return phase_solve(args.workers)
    if args.phase == "report":
        return phase_report()
    rc = phase_pool(args.workers)
    if rc == 0:
        rc = phase_solve(args.workers)
    if rc == 0:
        rc = phase_report()
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
