#!/usr/bin/env python3
"""
CCSU Smart — Batch Past-Year Exam PDF/Image Processor (Gemini 2.5 Flash Vision)

Reads scanned or digital past-year question papers (PDF, PNG, JPG, JPEG, WEBP)
from an input folder, calls Google Gemini 2.5 Flash to extract repeating
questions (ignoring watermarks/stamps), generates fresh original Exam-Ready
English + 2-Minute Hinglish solved answers in the exact CCSU Smart JSON schema,
saves data/subjects/<code>.json, and registers/updates data/catalog.json.

Usage example:
    python scripts/process_papers.py \
        --course BALLB \
        --sem 9 \
        --code BL-9004 \
        --title "Drafting, Pleading & Conveyancing" \
        --input ./raw_pdfs/BL-9004/
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import mimetypes
import os
import re
import sys
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}
MIME_MAP = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
}
DEFAULT_MODEL = "gemini-2.5-flash"
INLINE_SIZE_LIMIT_BYTES = 15 * 1024 * 1024  # 15 MB per batch before switching to Files API

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="process_papers.py",
        description=(
            "Convert past-year CCSU exam PDFs/images into clean CCSU Smart JSON "
            "using Gemini 2.5 Flash Vision and auto-update data/catalog.json."
        ),
    )
    parser.add_argument(
        "--course",
        required=True,
        help="Course code, e.g. BALLB, LLB, B.SC, B.COM, BA, BCA, BBA, B.ED",
    )
    parser.add_argument(
        "--sem",
        required=True,
        type=int,
        choices=range(1, 11),
        metavar="1-10",
        help="Semester number (1 to 10).",
    )
    parser.add_argument(
        "--code",
        required=True,
        help="Paper code, e.g. BL-9004.",
    )
    parser.add_argument(
        "--title",
        required=True,
        help='Full subject title, e.g. "Drafting, Pleading & Conveyancing".',
    )
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="Folder containing past-year PDF/image files, e.g. ./raw_pdfs/BL-9004/",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "data" / "subjects",
        help="Directory to write <code>.json (default: data/subjects).",
    )
    parser.add_argument(
        "--catalog",
        type=Path,
        default=PROJECT_ROOT / "data" / "catalog.json",
        help="Path to master catalog JSON (default: data/catalog.json).",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Gemini model ID (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=None,
        help="Optional path to .env file containing GEMINI_API_KEY.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate input files and show what would be processed without calling Gemini.",
    )
    return parser


def collect_input_files(input_dir: Path) -> list[Path]:
    if not input_dir.exists() or not input_dir.is_dir():
        raise FileNotFoundError(f"Input directory does not exist or is not a folder: {input_dir}")

    files = sorted(
        path
        for path in input_dir.iterdir()
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        exts = ", ".join(sorted(SUPPORTED_EXTENSIONS))
        raise ValueError(f"No supported PDF/image files ({exts}) found in: {input_dir}")
    return files


def detect_mime_type(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in MIME_MAP:
        return MIME_MAP[ext]
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def build_prompt(course: str, sem: int, code: str, title: str, file_names: list[str]) -> str:
    today = dt.date.today().isoformat()
    files_list = "\n".join(f"  - {name}" for name in file_names)

    return f"""You are a senior university professor creating original, exam-ready study material for Chaudhary Charan Singh University (CCSU), Meerut.

Analyze ALL attached past-year exam paper files for:
- Course: {course}
- Semester: {sem}
- Paper Code: {code}
- Subject Title: {title}
- Input Files:
{files_list}

STRICT INSTRUCTIONS:
1. Ignore EVERY watermark, coaching logo, website URL, Telegram handle, phone number, handwritten scribble, or scanner artifact on the pages.
2. Extract all exam questions across the uploaded papers, cluster equivalent/rephrased questions, and count exact years repeated (e.g., [2021, 2022, 2023, 2024, 2025]).
3. Output CCSU's exact 100-mark exam pattern instructions while including ALL genuinely repeated questions (NO per-section cap of 5 / 3 / 5!):
   - Section C (Detailed Answer Questions): 20 marks each, "Attempt any three questions. Each question carries 20 marks." (totalMarks: 60). Include EVERY distinct question that repeated in 2+ years (add 1x syllabus-central questions only if fewer than 5 exist), sorted highest repeatCount first.
   - Section B (Short Answer Questions): 10 marks each, "Attempt any two questions. Each question carries 10 marks." (totalMarks: 20). Include EVERY distinct question that repeated in 2+ years (add 1x questions only if fewer than 3 exist), sorted highest repeatCount first.
   - Section A (Very Short Answer Questions): 4 marks each, "Attempt all five questions. Each question carries 4 marks." (totalMarks: 20). Include EVERY distinct question that repeated in 2+ years (add 1x questions only if fewer than 5 exist), sorted highest repeatCount first.
4. Write 100% FRESH, ORIGINAL, legally/academically accurate answers (do NOT copy copyrighted guide text).
   - For Section C English answers, follow the 20-Mark Blueprint: clear Introduction -> 5 to 6 bold Headings with concrete sub-points -> Landmark Case Laws/Examples (only real, well-verified cases/examples; empty array if none apply) -> crisp Conclusion.
   - For Sections B and A English answers, provide concise structured answers proportional to marks.
   - For EVERY question, write a simple, high-retention 2-Minute Hinglish Explanation with: summary, keyPoints (2–5 bullets), memoryHook, and examTip.
5. Assign repeatTier strictly to one of:
   - "sure_shot" (repeatLabel: "Sure-Shot (4–5x Repeated)") for questions appearing 4 or more times
   - "high_chance" (repeatLabel: "High Chance (2–3x Repeated)") for questions appearing 2–3 times
   - "ai_important" (repeatLabel: "AI Important") for core syllabus high-probability questions
6. Use sequential question IDs within each section: {code}-C1..Cn, {code}-B1..Bn, {code}-A1..An, and sequential paper numbers "1" through the total question count.
7. Return ONLY valid JSON matching the exact schema below (no markdown code fences, no commentary):

{{
  "schemaVersion": "1.0",
  "course": "{course}",
  "semester": {sem},
  "paperCode": "{code}",
  "subjectTitle": "{title}",
  "university": "Chaudhary Charan Singh University, Meerut",
  "examPattern": {{
    "maxMarks": 100,
    "durationHours": 3,
    "paperLabel": "Semester {sem} Examination",
    "yearsAnalyzed": [2021, 2022, 2023, 2024, 2025]
  }},
  "lastUpdated": "{today}",
  "sections": [
    {{
      "id": "C",
      "title": "Section C — Detailed Answer Questions",
      "shortTitle": "Section C",
      "marksPerQuestion": 20,
      "attemptInstruction": "Attempt any three questions. Each question carries 20 marks.",
      "totalMarks": 60,
      "questions": [
        {{
          "id": "{code}-C1",
          "number": "1",
          "question": "...",
          "marks": 20,
          "repeatTier": "sure_shot",
          "repeatCount": 4,
          "repeatLabel": "Sure-Shot (4–5x Repeated)",
          "yearsRepeated": [2021, 2023, 2024, 2025],
          "englishAnswer": {{
            "introduction": "...",
            "headings": [
              {{ "title": "1. Heading", "points": ["Point 1", "Point 2"] }}
            ],
            "caseLaws": [
              {{ "name": "Case Name (Year)", "holding": "Brief legal holding." }}
            ],
            "conclusion": "..."
          }},
          "hinglishExplanation": {{
            "summary": "...",
            "keyPoints": ["...", "..."],
            "memoryHook": "...",
            "examTip": "..."
          }}
        }}
      ]
    }},
    {{
      "id": "B",
      "title": "Section B — Short Answer Questions",
      "shortTitle": "Section B",
      "marksPerQuestion": 10,
      "attemptInstruction": "Attempt any two questions. Each question carries 10 marks.",
      "totalMarks": 20,
      "questions": []
    }},
    {{
      "id": "A",
      "title": "Section A — Very Short Answer Questions",
      "shortTitle": "Section A",
      "marksPerQuestion": 4,
      "attemptInstruction": "Attempt all five questions. Each question carries 4 marks.",
      "totalMarks": 20,
      "questions": []
    }}
  ]
}}
"""


def strip_code_fences(raw: str) -> str:
    cleaned = raw.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def validate_and_normalize(data: dict[str, Any], course: str, sem: int, code: str, title: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("Model output JSON is not an object.")
    sections = data.get("sections")
    if not isinstance(sections, list) or not sections:
        raise ValueError("Model output JSON is missing a non-empty 'sections' array.")

    data["schemaVersion"] = "1.0"
    data["course"] = course
    data["semester"] = sem
    data["paperCode"] = code
    data["subjectTitle"] = title
    data.setdefault("university", "Chaudhary Charan Singh University, Meerut")
    data["lastUpdated"] = dt.date.today().isoformat()

    valid_tiers = {"sure_shot", "high_chance", "ai_important"}
    for sec in sections:
        if not isinstance(sec, dict) or not isinstance(sec.get("questions"), list):
            raise ValueError("Each section must be an object with a 'questions' list.")
        for q in sec["questions"]:
            if q.get("repeatTier") not in valid_tiers:
                count = int(q.get("repeatCount") or 0)
                if count >= 4:
                    q["repeatTier"] = "sure_shot"
                    q["repeatLabel"] = "Sure-Shot (4–5x Repeated)"
                elif count >= 2:
                    q["repeatTier"] = "high_chance"
                    q["repeatLabel"] = "High Chance (2–3x Repeated)"
                else:
                    q["repeatTier"] = "ai_important"
                    q["repeatLabel"] = "AI Important"
    return data


def compute_keywords(data: dict[str, Any]) -> list[str]:
    keywords: list[str] = [data["paperCode"], data["subjectTitle"]]
    stopwords = {
        "of", "and", "the", "in", "to", "for", "with", "on", "a", "an", "under",
        "law", "laws", "act", "code", "explain", "discuss", "define", "write",
        "short", "note", "what", "are", "how", "is", "its", "their", "distinguish",
        "between", "principle", "principles", "sections", "section",
    }
    words = re.findall(r"[A-Za-z][A-Za-z0-9-]{2,}", data["subjectTitle"])
    for w in words:
        if w.lower() not in stopwords and w not in keywords:
            keywords.append(w)

    # Pull top heading words / question nouns as extra searchable keywords (bounded)
    for sec in data.get("sections", []):
        for q in sec.get("questions", [])[:4]:
            for term in re.findall(r"'([^']{3,32})'", q.get("question", "")):
                clean = term.strip()
                if clean and clean not in keywords and len(keywords) < 18:
                    keywords.append(clean)
    return keywords


def update_catalog(catalog_path: Path, subject_data: dict[str, Any], subject_file: Path) -> None:
    if catalog_path.exists():
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    else:
        catalog = {
            "schemaVersion": "1.0",
            "university": "Chaudhary Charan Singh University, Meerut",
            "brand": "CCSU Smart",
            "lastUpdated": dt.date.today().isoformat(),
            "courses": [
                {"id": "BALLB", "label": "BALLB", "fullName": "B.A. LL.B. (5-Year Integrated)", "defaultSem": 9, "totalSemesters": 10},
                {"id": "LLB", "label": "LLB", "fullName": "LL.B. (3-Year)", "defaultSem": 1, "totalSemesters": 6},
                {"id": "B.SC", "label": "B.SC", "fullName": "Bachelor of Science", "defaultSem": 1, "totalSemesters": 6},
                {"id": "B.COM", "label": "B.COM", "fullName": "Bachelor of Commerce", "defaultSem": 1, "totalSemesters": 6},
                {"id": "BA", "label": "BA", "fullName": "Bachelor of Arts", "defaultSem": 1, "totalSemesters": 6},
                {"id": "BCA", "label": "BCA", "fullName": "Bachelor of Computer Applications", "defaultSem": 1, "totalSemesters": 6},
                {"id": "BBA", "label": "BBA", "fullName": "Bachelor of Business Administration", "defaultSem": 1, "totalSemesters": 6},
                {"id": "B.ED", "label": "B.ED", "fullName": "Bachelor of Education", "defaultSem": 1, "totalSemesters": 4},
            ],
            "subjects": [],
        }

    all_questions = [q for sec in subject_data.get("sections", []) for q in sec.get("questions", [])]
    sure_shot_count = sum(1 for q in all_questions if q.get("repeatTier") == "sure_shot")
    years = subject_data.get("examPattern", {}).get("yearsAnalyzed", [2021, 2022, 2023, 2024, 2025])
    years_covered = f"{min(years)}–{max(years)}" if years else "2021–2025"

    try:
        rel_path = subject_file.resolve().relative_to(PROJECT_ROOT.resolve()).as_posix()
        data_path = f"./{rel_path}"
    except ValueError:
        data_path = f"./data/subjects/{subject_file.name}"

    entry = {
        "paperCode": subject_data["paperCode"],
        "course": subject_data["course"],
        "semester": subject_data["semester"],
        "subjectTitle": subject_data["subjectTitle"],
        "shortTitle": subject_data["subjectTitle"],
        "status": "ready",
        "badge": "5-Year Repeating Ready",
        "dataPath": data_path,
        "questionCount": len(all_questions),
        "sureShotCount": sure_shot_count,
        "maxMarks": subject_data.get("examPattern", {}).get("maxMarks", 100),
        "yearsCovered": years_covered,
        "keywords": compute_keywords(subject_data),
    }

    subjects = catalog.setdefault("subjects", [])
    replaced = False
    for idx, existing in enumerate(subjects):
        if str(existing.get("paperCode", "")).upper() == entry["paperCode"].upper():
            subjects[idx] = entry
            replaced = True
            break
    if not replaced:
        subjects.append(entry)

    subjects.sort(key=lambda s: (str(s.get("course", "")), int(s.get("semester", 0)), str(s.get("paperCode", ""))))
    catalog["lastUpdated"] = dt.date.today().isoformat()

    catalog_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = catalog_path.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(catalog, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_path.replace(catalog_path)


def generate_with_gemini(
    files: list[Path],
    course: str,
    sem: int,
    code: str,
    title: str,
    model_name: str,
    api_key: str,
) -> dict[str, Any]:
    # Lazy imports so --help works cleanly before dependencies are installed.
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    prompt = build_prompt(course, sem, code, title, [f.name for f in files])
    total_bytes = sum(f.stat().st_size for f in files)
    use_files_api = total_bytes > INLINE_SIZE_LIMIT_BYTES

    uploaded_refs = []
    contents: list[Any] = [prompt]

    try:
        if use_files_api:
            print(f"[INFO] Combined size ({total_bytes / (1024 * 1024):.1f} MB) > 15 MB; using Gemini Files API...")
            for path in files:
                mime = detect_mime_type(path)
                print(f"  Uploading {path.name} ({mime})...")
                ref = client.files.upload(file=str(path), config={"mime_type": mime})
                uploaded_refs.append(ref)
                contents.append(ref)
        else:
            for path in files:
                mime = detect_mime_type(path)
                print(f"  Attaching {path.name} ({path.stat().st_size / 1024:.1f} KB, {mime})...")
                contents.append(types.Part.from_bytes(data=path.read_bytes(), mime_type=mime))

        print(f"[INFO] Calling {model_name} to analyze papers and generate English + Hinglish answers...")
        response = client.models.generate_content(
            model=model_name,
            contents=contents,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.3,
            ),
        )

        raw_text = response.text or ""
        if not raw_text.strip():
            raise RuntimeError("Gemini returned an empty response.")

        parsed = json.loads(strip_code_fences(raw_text))
        return validate_and_normalize(parsed, course, sem, code, title)
    finally:
        for ref in uploaded_refs:
            try:
                client.files.delete(name=ref.name)
            except Exception:
                pass


def load_api_key(env_file: Path | None) -> str:
    try:
        from dotenv import load_dotenv
    except ImportError:
        load_dotenv = None

    if load_dotenv is not None:
        if env_file and env_file.exists():
            load_dotenv(env_file)
        else:
            load_dotenv(PROJECT_ROOT / ".env")
            load_dotenv(Path(__file__).resolve().parent / ".env")

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise EnvironmentError(
            "GEMINI_API_KEY is missing. Copy .env.example to .env and add your Gemini API key."
        )
    return api_key


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    course = args.course.strip().upper()
    code = args.code.strip().upper()
    title = args.title.strip()

    try:
        files = collect_input_files(args.input)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    print(f"[INFO] Found {len(files)} file(s) for {course} Sem {args.sem} — {code} ({title}):")
    for f in files:
        print(f"  - {f.name} ({f.stat().st_size / 1024:.1f} KB)")

    if args.dry_run:
        print("[DRY-RUN] Validation succeeded. Skipping Gemini API call and file writes.")
        return 0

    try:
        api_key = load_api_key(args.env_file)
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    try:
        subject_data = generate_with_gemini(
            files=files,
            course=course,
            sem=args.sem,
            code=code,
            title=title,
            model_name=args.model,
            api_key=api_key,
        )
    except ImportError as exc:
        print(
            f"[ERROR] Missing dependency ({exc}). Install requirements first:\n"
            f"    pip install -r scripts/requirements.txt",
            file=sys.stderr,
        )
        return 1
    except Exception as exc:
        print(f"[ERROR] Processing failed: {exc}", file=sys.stderr)
        return 1

    args.output_dir.mkdir(parents=True, exist_ok=True)
    output_file = args.output_dir / f"{code}.json"
    tmp_file = output_file.with_suffix(".json.tmp")
    tmp_file.write_text(json.dumps(subject_data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp_file.replace(output_file)

    update_catalog(args.catalog, subject_data, output_file)

    q_count = sum(len(s.get("questions", [])) for s in subject_data.get("sections", []))
    print(f"[OK] Saved {output_file} ({q_count} questions, {output_file.stat().st_size / 1024:.1f} KB)")
    print(f"[OK] Updated catalog: {args.catalog}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
