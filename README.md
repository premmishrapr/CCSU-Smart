# CCSU Smart — B.A. LL.B. Study & Audio Revision Platform

**Live App:** [https://ccsu-smart.web.app/](https://ccsu-smart.web.app/)

A zero-build, mobile-first, offline-ready web application for **CCSU Meerut** students featuring **64 subject pages**, 5-year repeating question papers, structured Exam-Ready English answers, 2-minute Hinglish explanations, One-Night Mode, Audio Revision (Web Speech API / TTS), and A4 PDF printing — paired with a local Python batch script powered by **Gemini 2.5 Flash**.

## Live URL
- **Study Portal (Firebase Hosting):** https://ccsu-smart.web.app/

## Project Structure

- `index.html`, `styles.css`, `app.js` — Zero-build SPA (Hash Routing, Dark Mode, responsive split-screen study layout, `@media print` A4 formatting, client-side AI Exam Maker).
- `manifest.json`, `sw.js`, `icons/` — Installable PWA with offline caching for the app shell and visited `data/subjects/*.json` files.
- `ballb/`, `llb/`, `bcomllb/`, `subject/` — Pre-built static SEO pages covering 64 B.A. LL.B. / LL.B. / B.Com. LL.B. subjects.
- `data/catalog.json` — Master course/semester/subject index.
- `data/subjects/*.json` — Structured subject data with repeating questions, English answers, and Hinglish explanations.
- `scripts/process_papers.py` & `scripts/requirements.txt` — Local Python CLI to convert scanned/digital past-year PDFs into clean JSON and auto-update `data/catalog.json`.
- `firebase.json`, `robots.txt`, `sitemap.xml` — Firebase Hosting & SEO configuration.

## Local Preview

```bash
python -m http.server 8000
