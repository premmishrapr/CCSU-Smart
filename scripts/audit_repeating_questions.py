#!/usr/bin/env python3
"""
CCSU Smart — Read-Only Repeating Questions Audit

Inspects every JSON file in `data/subjects/*.json` (and checks matching verified
PDFs in `processed_pdfs/`) WITHOUT modifying any live data files.

Reports:
  1. Verified exam years covered (< 5 years, == 5, > 5).
  2. Question counts per section (Section C, B, A) and totals.
  3. Repeat distribution (5x, 4x, 3x, 2x, 1x), total repeating (2x+), and repeat %.
  4. Missing/inconsistent metadata (`years`, `repeat_count`, `badge`, `answer_en`,
     `answer_hinglish`, years outside `years_covered`, `repeat_count != len(years)`).
  5. Subjects with suspiciously low repeating question counts compared to the dataset average.
  6. Suspected duplicate / paraphrased questions within the same subject that may be
     under-counted repeats (token overlap + SequenceMatcher similarity).
"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import auto_magic as am  # noqa: E402

SUBJECTS_DIR = PROJECT_ROOT / "data" / "subjects"
EXPECTED_BADGES = {"sure-shot", "high-chance", "important"}
MIN_SLOTS = {"C": 5, "B": 3, "A": 5}


def _norm_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(text or "").lower()).strip()


def _pair_similarity(q1: dict[str, Any], q2: dict[str, Any]) -> tuple[float, float, float, set[str]]:
    t1 = am._question_concept_tokens(str(q1.get("question_en") or ""))
    t2 = am._question_concept_tokens(str(q2.get("question_en") or ""))
    r1 = _norm_text(str(q1.get("question_en") or ""))
    r2 = _norm_text(str(q2.get("question_en") or ""))
    seq = difflib.SequenceMatcher(None, r1, r2).ratio() if (r1 and r2) else 0.0
    if not t1 or not t2:
        return 0.0, 0.0, seq, set()
    inter = t1 & t2
    jacc = len(inter) / len(t1 | t2)
    contain = len(inter) / min(len(t1), len(t2))
    return jacc, contain, seq, inter


def _year_tokens_from_pdf(path: Path) -> int | None:
    matches = re.findall(r"(?:^|[_\-\s])(19\d{2}|20[0-3]\d)(?:$|[_\-\s])", path.stem)
    if not matches:
        return None
    return int(matches[-1])


def audit_subject(json_path: Path) -> dict[str, Any]:
    data = json.loads(json_path.read_text(encoding="utf-8"))
    code = str(data.get("code") or json_path.stem)
    display_code = str(data.get("display_code") or code)
    course = str(data.get("course") or "")
    semester = int(data.get("semester") or 0)
    title = str(data.get("title") or code)

    raw_yc = data.get("years_covered") or []
    years_covered = sorted({int(y) for y in raw_yc if str(y).isdigit()})
    yc_set = set(years_covered)

    qs = data.get("questions") if isinstance(data.get("questions"), list) else []
    sec_counts = {"C": 0, "B": 0, "A": 0}
    rep_buckets = {"5+": 0, "4": 0, "3": 0, "2": 0, "1": 0}
    issues: list[str] = []
    missing_answers: list[str] = []
    meta_mismatches: list[str] = []
    out_of_range_years: list[str] = []
    suspected_pairs: list[dict[str, Any]] = []

    for idx, q in enumerate(qs):
        qid = str(q.get("id") or f"idx{idx}")
        sec = str(q.get("section") or "").upper()
        if sec in sec_counts:
            sec_counts[sec] += 1
        else:
            meta_mismatches.append(f"{qid}: invalid section '{sec}'")

        q_years_raw = q.get("years")
        if q_years_raw is None:
            meta_mismatches.append(f"{qid}: missing 'years'")
            q_years: list[int] = []
        elif not isinstance(q_years_raw, list):
            meta_mismatches.append(f"{qid}: 'years' is not a list")
            q_years = []
        else:
            q_years = sorted({int(y) for y in q_years_raw if str(y).isdigit()})
            if len(q_years) != len(q_years_raw):
                meta_mismatches.append(f"{qid}: duplicate/non-int entries in years {q_years_raw}")

        outside = [y for y in q_years if yc_set and y not in yc_set]
        if outside:
            out_of_range_years.append(f"{qid}:{outside}")

        rc = q.get("repeat_count")
        if rc is None:
            meta_mismatches.append(f"{qid}: missing 'repeat_count'")
            rc_int = len(q_years) or 1
        else:
            try:
                rc_int = int(rc)
            except (TypeError, ValueError):
                meta_mismatches.append(f"{qid}: non-int repeat_count={rc!r}")
                rc_int = len(q_years) or 1

        if q_years and rc_int != len(q_years):
            meta_mismatches.append(f"{qid}: repeat_count={rc_int} != len(years)={len(q_years)}")
        if not q_years and rc_int >= 2:
            meta_mismatches.append(f"{qid}: repeat_count={rc_int} but years=[]")

        badge = str(q.get("badge") or "").strip().lower()
        expected_badge = am.badge_for_repeat_count(rc_int)
        if not badge:
            meta_mismatches.append(f"{qid}: missing 'badge' (expected '{expected_badge}')")
        elif badge not in EXPECTED_BADGES:
            meta_mismatches.append(f"{qid}: unknown badge '{badge}'")
        elif badge != expected_badge:
            meta_mismatches.append(f"{qid}: badge '{badge}' != expected '{expected_badge}' for {rc_int}x")

        if rc_int >= 5:
            rep_buckets["5+"] += 1
        elif rc_int == 4:
            rep_buckets["4"] += 1
        elif rc_int == 3:
            rep_buckets["3"] += 1
        elif rc_int == 2:
            rep_buckets["2"] += 1
        else:
            rep_buckets["1"] += 1

        if am.is_empty_answer(q.get("answer_en")):
            missing_answers.append(f"{qid}:answer_en")
        if am.is_empty_answer(q.get("answer_hinglish")):
            missing_answers.append(f"{qid}:answer_hinglish")

    # Pairwise duplicate / paraphrase scan within the subject
    for i in range(len(qs)):
        for j in range(i + 1, len(qs)):
            q1, q2 = qs[i], qs[j]
            jacc, contain, seq, inter = _pair_similarity(q1, q2)
            same_sec = str(q1.get("section") or "").upper() == str(q2.get("section") or "").upper()
            is_eq = am._questions_are_equivalent(q1, q2)
            # Flag strongly similar pairs (either equivalent helper OR high Jaccard/SequenceMatcher)
            if is_eq or jacc >= 0.48 or seq >= 0.72 or (len(inter) >= 3 and contain >= 0.75):
                y1 = sorted({int(y) for y in (q1.get("years") or []) if str(y).isdigit()})
                y2 = sorted({int(y) for y in (q2.get("years") or []) if str(y).isdigit()})
                suspected_pairs.append(
                    {
                        "q1_id": str(q1.get("id")),
                        "q2_id": str(q2.get("id")),
                        "same_section": same_sec,
                        "jaccard": round(jacc, 2),
                        "contain": round(contain, 2),
                        "seq": round(seq, 2),
                        "shared_tokens": sorted(inter),
                        "q1_years": y1,
                        "q2_years": y2,
                        "q1_text": str(q1.get("question_en") or "")[:95],
                        "q2_text": str(q2.get("question_en") or "")[:95],
                        "adds_new_years": bool(set(y1) ^ set(y2)),
                    }
                )

    for sec, minimum in MIN_SLOTS.items():
        if sec_counts[sec] < minimum:
            issues.append(f"Sec {sec} has {sec_counts[sec]} (< {minimum})")

    if len(years_covered) < 5:
        issues.append(f"<5 years ({len(years_covered)})")
    elif len(years_covered) > 5:
        issues.append(f">5 years ({len(years_covered)}; rolling Top-5 candidate)")

    total_qs = len(qs)
    repeating_qs = rep_buckets["5+"] + rep_buckets["4"] + rep_buckets["3"] + rep_buckets["2"]
    repeat_pct = round((repeating_qs / total_qs) * 100, 1) if total_qs else 0.0

    # Read-only check against processed_pdfs/
    try:
        matched_pdfs = am.find_processed_pdfs_for_subject(data)
    except Exception:
        matched_pdfs = []
    pdf_years = sorted({y for p in matched_pdfs if (y := _year_tokens_from_pdf(p)) is not None})
    extra_pdf_years = [y for y in pdf_years if y not in yc_set]

    return {
        "file": json_path.name,
        "code": code,
        "display_code": display_code,
        "course": course,
        "semester": semester,
        "title": title,
        "years_count": len(years_covered),
        "years_covered": years_covered,
        "total_qs": total_qs,
        "sec_C": sec_counts["C"],
        "sec_B": sec_counts["B"],
        "sec_A": sec_counts["A"],
        "rep_5p": rep_buckets["5+"],
        "rep_4": rep_buckets["4"],
        "rep_3": rep_buckets["3"],
        "rep_2": rep_buckets["2"],
        "rep_1": rep_buckets["1"],
        "repeating_qs": repeating_qs,
        "repeat_pct": repeat_pct,
        "missing_answers": missing_answers,
        "meta_mismatches": meta_mismatches,
        "out_of_range_years": out_of_range_years,
        "suspected_pairs": suspected_pairs,
        "issues": issues,
        "pdf_count": len(matched_pdfs),
        "pdf_years": pdf_years,
        "extra_pdf_years": extra_pdf_years,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only audit of repeating questions across data/subjects/*.json")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional path to save machine-readable audit JSON")
    parser.add_argument("--show-all", action="store_true", help="Print full table for all subjects, not just flagged ones")
    args = parser.parse_args(argv)

    paths = sorted(SUBJECTS_DIR.glob("*.json"))
    if not paths:
        print("No subject JSON files found.", file=sys.stderr)
        return 1

    rows = [audit_subject(p) for p in paths]
    avg_total = statistics.mean(r["total_qs"] for r in rows)
    avg_rep = statistics.mean(r["repeating_qs"] for r in rows)
    low_rep_threshold = max(6, round(avg_rep * 0.65))

    low_rep_rows = []
    for r in rows:
        if r["years_count"] >= 4 and (r["repeating_qs"] < low_rep_threshold or (r["total_qs"] > 0 and r["rep_1"] / r["total_qs"] > 0.45)):
            r["issues"].append(f"Low repeating ({r['repeating_qs']} < avg {avg_rep:.1f}; 1x={r['rep_1']})")
            low_rep_rows.append(r)

    lt5 = [r for r in rows if r["years_count"] < 5]
    gt5 = [r for r in rows if r["years_count"] > 5]
    meta_bad = [r for r in rows if r["meta_mismatches"] or r["out_of_range_years"]]
    ans_bad = [r for r in rows if r["missing_answers"]]
    pair_rows = [r for r in rows if r["suspected_pairs"]]
    extra_pdf_rows = [r for r in rows if r["extra_pdf_years"]]
    below_slots = [r for r in rows if any("Sec " in x for x in r["issues"])]

    print("=== CCSU SMART REPEATING QUESTIONS AUDIT (READ-ONLY) ===")
    print(f"Total subjects audited : {len(rows)}")
    print(f"Dataset avg total Qs   : {avg_total:.1f}")
    print(f"Dataset avg repeating  : {avg_rep:.1f} (2x+); low-repeat flag threshold: < {low_rep_threshold}")
    print(f"Subjects < 5 years     : {len(lt5)}")
    print(f"Subjects > 5 years     : {len(gt5)} (rolling Top-5 archive candidates)")
    print(f"Subjects below C/B/A   : {len(below_slots)}")
    print(f"Low-repeating (4+ yrs) : {len(low_rep_rows)}")
    print(f"Metadata mismatches    : {len(meta_bad)}")
    print(f"Missing answers        : {len(ans_bad)}")
    print(f"Suspected dup/para     : {len(pair_rows)} subjects ({sum(len(r['suspected_pairs']) for r in pair_rows)} pairs)")
    print(f"Unused processed PDFs  : {len(extra_pdf_rows)} subjects with extra PDF years not in years_covered")

    print("\n--- SUBJECTS WITH ISSUES (<5 yrs, >5 yrs, low repeating, <min C/B/A, metadata, missing answers) ---")
    flagged = [
        r for r in rows
        if r["issues"] or r["meta_mismatches"] or r["out_of_range_years"] or r["missing_answers"] or r["extra_pdf_years"]
    ]
    print("| Code | Course | Sem | Yrs | Years Covered | Qs (C/B/A) | 5+/4/3/2/1x | Rep% | Flags |")
    print("|---|---|---:|---:|---|---|---|---|---|")
    for r in (rows if args.show_all else flagged):
        flags = list(r["issues"])
        if r["meta_mismatches"]:
            flags.append(f"meta:{len(r['meta_mismatches'])}")
        if r["out_of_range_years"]:
            flags.append(f"oor:{len(r['out_of_range_years'])}")
        if r["missing_answers"]:
            flags.append(f"noans:{len(r['missing_answers'])}")
        if r["extra_pdf_years"]:
            flags.append(f"extra_pdf_yrs:{r['extra_pdf_years']}")
        yrs_lbl = f"{r['years_covered'][0]}–{r['years_covered'][-1]}" if r["years_covered"] else "-"
        print(
            f"| {r['display_code']} | {r['course']} | {r['semester']} | {r['years_count']} | {yrs_lbl} | "
            f"{r['total_qs']} ({r['sec_C']}/{r['sec_B']}/{r['sec_A']}) | "
            f"{r['rep_5p']}/{r['rep_4']}/{r['rep_3']}/{r['rep_2']}/{r['rep_1']} | {r['repeat_pct']}% | "
            f"{'; '.join(flags) or 'OK'} |"
        )

    if meta_bad:
        print("\n--- METADATA / YEAR RANGE MISMATCHES ---")
        for r in meta_bad:
            print(f"* {r['display_code']} ({r['file']}):")
            for m in r["meta_mismatches"]:
                print(f"  - {m}")
            for o in r["out_of_range_years"]:
                print(f"  - year outside years_covered: {o}")

    if pair_rows:
        print("\n--- SUSPECTED PARAPHRASED / DUPLICATE PAIRS (REVIEW BEFORE MERGING) ---")
        for r in pair_rows:
            for pair in r["suspected_pairs"]:
                sec_note = "SAME-SEC" if pair["same_section"] else "CROSS-SEC"
                print(
                    f"* {r['display_code']} {pair['q1_id']} <-> {pair['q2_id']} [{sec_note}] "
                    f"(jacc={pair['jaccard']}, contain={pair['contain']}, seq={pair['seq']}, "
                    f"years={pair['q1_years']} vs {pair['q2_years']}, adds_yrs={pair['adds_new_years']})"
                )
                print(f"    {pair['q1_id']}: {pair['q1_text']}")
                print(f"    {pair['q2_id']}: {pair['q2_text']}")
                print(f"    shared={pair['shared_tokens']}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(
                {
                    "summary": {
                        "total_subjects": len(rows),
                        "avg_total_qs": round(avg_total, 2),
                        "avg_repeating_qs": round(avg_rep, 2),
                        "low_rep_threshold": low_rep_threshold,
                        "lt5_years": len(lt5),
                        "gt5_years": len(gt5),
                        "low_rep_count": len(low_rep_rows),
                        "meta_mismatch_subjects": len(meta_bad),
                        "missing_answer_subjects": len(ans_bad),
                        "suspected_pair_subjects": len(pair_rows),
                        "suspected_pair_total": sum(len(r["suspected_pairs"]) for r in pair_rows),
                    },
                    "subjects": rows,
                },
                indent=2,
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        print(f"\nSaved JSON report to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
