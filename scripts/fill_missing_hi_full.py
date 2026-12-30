#!/usr/bin/env python3
"""
CCSU Smart — Fill Missing Detailed Hindi Explanations (`explanation_hi_full`)

Finds every odd-semester 2+ question across `data/subjects/*.json` where
`explanation_hi_full` is missing or empty, and generates ONLY `explanation_hi_full`
using the existing `answer_en` as the authoritative source.

Guarantees:
  - NEVER overwrites existing `answer_en`, `answer_hinglish`, or non-empty `explanation_hi_full`.
  - Clean **Bold Heading** markdown, `- ` bullets, blank lines, NO tables/HTML/code fences (TTS safe).
  - Rate-limit-safe paced execution (default 4.2s spacing) with retryDelay handling.
  - Atomic save after every single question (fully resumable).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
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
MODELS = ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.8-flash"]


class HindiExplanationPack(BaseModel):
    explanation_hi_full: str = Field(
        description="Full detailed classroom-lecture Roman Hindi/Hinglish explanation with clean **Bold Headings**, `- ` bullets, blank lines between paragraphs, and NO tables/HTML/code fences."
    )


def clean_md(text: str) -> str:
    t = str(text or "").strip()
    if not t:
        return ""
    if "\n\n" not in t:
        t = re.sub(r"\s+(\*\*[^*\n]{3,80}\*\*)\s+", r"\n\n\1\n\n", t)
        t = re.sub(r"^(\*\*[^*\n]{3,80}\*\*)\s+", r"\1\n\n", t)
        t = re.sub(r"\s+-\s+(?=[A-Za-z0-9\*'\"])", r"\n- ", t)
    t = re.sub(r"\s+(\*\*\d+\.[^*\n]{3,80}\*\*)", r"\n\n\1\n\n", t)
    # Strip any accidental HTML tags or code fences to keep TTS word/line wrapping 100% safe
    t = re.sub(r"```[a-zA-Z]*", "", t)
    t = re.sub(r"</?(?:table|tr|td|th|div|span|br|p|h[1-6]|ul|ol|li|b|i|strong|em)[^>]*>", "", t, flags=re.I)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def build_prompt(doc: dict[str, Any], q: dict[str, Any], dual_clause: str) -> str:
    code = str(doc.get("display_code") or doc.get("code") or "")
    sec = str(q.get("section") or "C").upper()
    marks = int(q.get("marks") or (20 if sec == "C" else 10 if sec == "B" else 4))
    en_ref = str(q.get("answer_en") or "").strip()

    if sec == "C":
        len_guide = (
            "Write 750–1,050 words structured with EXACTLY these 6 **Bold Headings** (each on its own line with a blank line after):\n"
            "**1. Aasaan Bhasha mein Introduction & Core Concept**\n"
            "**2. Statutory Provisions / Sections / Articles**\n"
            "**3. Essential Ingredients / Elements / Types (Real-Life Examples ke Saath)**\n"
            "**4. Landmark Case Laws (Facts -> Issue -> Judgment -> Importance)**\n"
            "**5. Exceptions / Differences / Defences**\n"
            "**6. Conclusion & 20-Mark Exam Presentation Tip**"
        )
    elif sec == "B":
        len_guide = (
            "Write 250–380 words structured with clean **Bold Headings**:\n"
            "**1. Aasaan Bhasha mein Concept & Introduction**\n"
            "**2. Statutory Provisions / Key Points (Examples ke Saath)**\n"
            "**3. Important Case Law / Difference (if applicable)**\n"
            "**4. Exam Tip**"
        )
    else:
        len_guide = (
            "Write 120–180 words structured with clean **Bold Headings**:\n"
            "**1. Simple Definition & Section**\n"
            "**2. Key Example**\n"
            "**3. Exam Tip**"
        )

    return f"""You are a friendly senior CCSU Meerut law professor teaching in simple, crisp Roman Hindi/Hinglish (just like a classroom revision lecture).
Subject: {doc.get('course')} Sem {doc.get('semester')} — {code}: {doc.get('title')}
Question {q.get('id')} (Section {sec}, {marks} Marks, Years: {q.get('years')}):
English: {q.get('question_en')}
Hindi: {q.get('question_hi')}

AUTHORITATIVE ENGLISH ANSWER (keep ALL statutes, sections, case names, facts, and holdings 100% consistent with this — NEVER invent fake cases or sections!):
{en_ref[:5500]}

STRICT FORMAT RULES:
- {len_guide}
- Language: simple Roman Hindi/Hinglish (Latin script, easy to read aloud by en-IN/hi-IN TTS voices).
- Use `- ` bullet points where helpful and leave a blank line between paragraphs.
- NO markdown tables (`|`), NO HTML tags, NO code fences (must stay 100% safe for TTS word/line wrapping).{dual_clause}
- Return strictly valid JSON with only the `explanation_hi_full` field."""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--delay", type=float, default=4.2)
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    queue: list[tuple[Path, str]] = []
    for p in sorted(SUBJECTS_DIR.glob("*.json")):
        d = json.loads(p.read_text(encoding="utf-8"))
        if int(d.get("semester") or 0) % 2 == 0:
            continue
        for q in d.get("questions") or []:
            yrs = q.get("years") or []
            if len(set(yrs)) >= 2 and am.is_empty_answer(q.get("explanation_hi_full")):
                queue.append((p, str(q["id"])))

    if args.limit > 0:
        queue = queue[: args.limit]

    print(f"[HI-FULL] Queue: {len(queue)} odd-sem 2+ questions missing explanation_hi_full (delay={args.delay}s)", flush=True)
    if not queue:
        return 0

    client = genai.Client(
        api_key=am.load_api_key(),
        http_options=types.HttpOptions(timeout=75_000),
    )
    dead_models: set[str] = set()
    solved = 0
    failed: list[str] = []

    for idx, (path, qid) in enumerate(queue, 1):
        # Always reload fresh from disk and double-check emptiness (never overwrite!)
        doc = json.loads(path.read_text(encoding="utf-8"))
        code = str(doc["code"])
        q = next((x for x in (doc.get("questions") or []) if str(x.get("id")) == qid), None)
        if q is None or not am.is_empty_answer(q.get("explanation_hi_full")):
            continue

        eq_rule = am.find_criminal_law_equivalence(
            code=code, title=str(doc.get("title") or ""), paper_code=str(doc.get("paper_code") or "")
        )
        dual_clause = (
            f"\n- DUAL CITATIONS: {am.DUAL_SECTION_CITATION_RULE}"
            if eq_rule
            else "\n- When citing IPC/BNS, CrPC/BNSS, or IEA/BSA sections, cite the new 2023 Act section first with the old section in brackets."
        )
        prompt = build_prompt(doc, q, dual_clause)
        t0 = time.monotonic()

        active_models = [m for m in MODELS if m not in dead_models]
        if not active_models:
            print("[STOP] All models hit daily quota/unavailable. Re-run later to resume!", flush=True)
            break

        ok = False
        for model in active_models:
            for attempt in range(3):
                try:
                    resp = client.models.generate_content(
                        model=model,
                        contents=[prompt],
                        config=types.GenerateContentConfig(
                            temperature=0.25,
                            max_output_tokens=8192,
                            response_mime_type="application/json",
                            response_schema=HindiExplanationPack,
                        ),
                    )
                    txt = (resp.text or "").strip()
                    if not txt:
                        raise RuntimeError(f"Empty response from {model}")
                    res = json.loads(am.strip_code_fences(txt))
                    hi_full = clean_md(res.get("explanation_hi_full", ""))
                    if len(hi_full.split()) < 40:
                        raise RuntimeError(f"Too short ({len(hi_full.split())}w) from {model}")

                    # STRICTLY update ONLY explanation_hi_full — never touch answer_en or answer_hinglish!
                    q["explanation_hi_full"] = hi_full
                    am.atomic_write_json(path, doc)
                    solved += 1
                    ok = True
                    print(
                        f"[{idx}/{len(queue)}] {code:10s} {qid:4s} (Sec {q.get('section')}) OK via {model} ({len(hi_full.split())}w)",
                        flush=True,
                    )
                    break
                except Exception as exc:
                    msg = str(exc)
                    low = msg.lower()
                    if am._is_daily_quota_exhausted(msg) or "perday" in low or "per_day" in low or "404" in low or "not_found" in low:
                        dead_models.add(model)
                        print(f"  [MODEL SKIP] {model}: {msg[:85]}", flush=True)
                        break
                    if "429" in low or "resource_exhausted" in low:
                        m_rd = re.search(r"retry\s+in\s+([\d.]+)s", low)
                        wait_s = min(65.0, float(m_rd.group(1)) + 2.0) if m_rd else 15.0
                        print(f"  [429] {model} sleeping {wait_s:.1f}s...", flush=True)
                        time.sleep(wait_s)
                        continue
                    if any(k in low for k in ("503", "504", "timeout", "deadline", "empty", "json", "unterminated")):
                        time.sleep(3.5)
                        continue
                    print(f"  [ERR] {model}: {msg[:95]}", flush=True)
                    break
            if ok:
                break

        if not ok:
            failed.append(f"{code}:{qid}")
            print(f"  [FAILED] {code} {qid}", flush=True)

        # Rate-limit-safe pacing: guarantee at least args.delay seconds from start of call
        if idx < len(queue):
            elapsed = time.monotonic() - t0
            sleep_for = max(0.0, args.delay - elapsed)
            if sleep_for > 0:
                time.sleep(sleep_for)

    print(f"\n[HI-FULL DONE] solved={solved}/{len(queue)}, failed={len(failed)} {failed[:20]}", flush=True)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
