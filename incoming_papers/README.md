# Incoming Question Papers (`incoming_papers/`)

Drop newly released CCSU Meerut past-year question paper PDFs or scanned images here to trigger the **Rolling Top-5 Years Updater**.

## Filename Convention
Name files clearly with the canonical subject code and exam year:

```text
<CODE>_<YEAR>.pdf
```

Examples:
- `BL-5006_2026.pdf` (BALLB Sem 5 — Law of Crimes: BNS / IPC)
- `BL-9010_2026.pdf` (BALLB Sem 9 — BNSS / CrPC)
- `K-5007_2026.png` (LLB Sem 5 — BSA / Evidence)

## How It Works
1. Run locally:
   - Preview without modifying files: `python scripts/update_top5_papers.py --dry-run`
   - Apply updates: `python scripts/update_top5_papers.py`
2. Or push a file into `incoming_papers/` on GitHub:
   - `.github/workflows/update-papers.yml` reads `GEMINI_API_KEY` from GitHub Secrets, runs the updater, validates JSON + static SEO pages + JS syntax, and opens a **review Pull Request** instead of overwriting `main` directly.
3. For each updated subject:
   - Only the **5 latest distinct exam years** remain active in `data/subjects/<CODE>.json`.
   - Any year pushed out of the Top-5 window is archived safely to `data/archive/<CODE>_<YEAR>.json`.
   - Processed files move to `incoming_papers/processed/` so they are not re-run.
   - `data/catalog.json`, static SEO pages (`build_seo_pages.py`), `sitemap.xml`, and `sw.js` cache version are updated automatically.
