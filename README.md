# CCSU Smart

A zero-build, mobile-first, offline-ready web application for **CCSU Meerut** students featuring 5-year repeating question papers, structured Exam-Ready English answers, 2-minute Hinglish explanations, One-Night Mode, Audio Revision (Web Speech API), and A4 PDF printing — paired with a local Python batch script powered by **Gemini 2.5 Flash**.

## Project Structure

- `index.html`, `styles.css`, `app.js` — Zero-build SPA (Hash Routing, Dark Mode, responsive split-screen study layout, `@media print` A4 formatting, client-side AI Exam Maker).
- `manifest.json`, `sw.js`, `icons/` — Installable PWA with offline caching for the app shell and visited `data/subjects/*.json` files.
- `data/catalog.json` — Master course/semester/subject index.
- `data/subjects/BL-9001.json`, `BL-9002.json`, `BL-9003.json` — Sample BALLB Sem 9 papers (CPC & Limitation Act, Interpretation of Statutes, Land Laws of UP).
- `scripts/process_papers.py` & `scripts/requirements.txt` — Local Python CLI to convert scanned/digital past-year PDFs into clean JSON and auto-update `data/catalog.json`.
- `firebase.json`, `robots.txt`, `sitemap.xml` — Firebase Hosting & SEO configuration.

## Local Preview

```bash
python -m http.server 8000
```

Open `http://localhost:8000` in your browser.

## Batch Processing Past-Year PDFs (Python + Gemini 2.5 Flash)

1. Install dependencies:
   ```bash
   pip install -r scripts/requirements.txt
   ```
2. Copy `.env.example` to `.env` and add your `GEMINI_API_KEY`.
3. Place past-year PDF/image files inside `./raw_pdfs/BL-9004/` (ignored by `.gitignore`).
4. Run:
   ```bash
   python scripts/process_papers.py \
     --course BALLB \
     --sem 9 \
     --code BL-9004 \
     --title "Drafting, Pleading & Conveyancing" \
     --input ./raw_pdfs/BL-9004/
   ```
   This saves `data/subjects/BL-9004.json` and registers/updates the entry inside `data/catalog.json`.

## Monetization Links

Update placeholder Razorpay/Cosmofeed and Amazon Affiliate links in `MONETIZATION_CONFIG` at the top of `app.js`.

## Deploy to Firebase Hosting

```bash
npm install -g firebase-tools
firebase login
firebase init hosting   # select existing firebase.json / public directory "."
firebase deploy --only hosting
```
