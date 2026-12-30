#!/usr/bin/env python3
"""
CCSU Smart — Static Pre-Rendered SEO Page & Sitemap Generator

Generates clean, crawlable static HTML pages directly from `data/catalog.json`
and `data/subjects/*.json` so Googlebot, WhatsApp, Telegram, and Twitter receive
unique <title>, <meta name="description">, <link rel="canonical">, Open Graph
(with 1200x630 og:image), Twitter Cards, JSON-LD (WebSite / CollectionPage /
BreadcrumbList / FAQPage), and readable fallback HTML — while `/app.js` hydrates
each page seamlessly into the full interactive CCSU Smart study app.

Outputs:
  - `/<course>/sem-<n>/index.html`   (all active semester hub pages)
  - `/subject/<CODE>/index.html`     (all subject pages, e.g. /subject/BL-5006/)
  - `/sitemap.xml`                   (homepage + all semester pages + all subject pages)
  - `/robots.txt`                    (clean crawler rules pointing to sitemap.xml)
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
from pathlib import Path
from typing import Any
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
CATALOG_PATH = DATA_DIR / "catalog.json"
SUBJECTS_DIR = DATA_DIR / "subjects"
INDEX_TEMPLATE_PATH = PROJECT_ROOT / "index.html"
SITEMAP_PATH = PROJECT_ROOT / "sitemap.xml"
ROBOTS_PATH = PROJECT_ROOT / "robots.txt"

SITE_BASE_URL = "https://ccsu-smart.web.app"
OG_IMAGE_URL = f"{SITE_BASE_URL}/icons/og-image.png"
OG_IMAGE_ALT = "CCSU Smart — Free · No Ads · Verified Papers"

COURSE_SHORT_LABELS = {
    "BALLB": "BALLB",
    "LLB": "LLB",
    "BCOMLLB": "BCOMLLB",
}


def course_slug(course_id: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(course_id or "").lower())


def format_years_range(years: list[Any] | None) -> str:
    nums = sorted({int(y) for y in (years or []) if str(y).isdigit()})
    if not nums:
        return ""
    if len(nums) == 1:
        return str(nums[0])
    return f"{nums[0]}–{nums[-1]}"


def strip_markdown_plain(text: Any, max_len: int = 380) -> str:
    s = str(text or "")
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"\*([^*]+)\*", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"^\s*[-*•]\s+", "", s, flags=re.MULTILINE)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_len:
        s = s[: max_len - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"
    return s


def short_subject_title(title: str) -> str:
    return (
        str(title or "")
        .replace(
            "Law of Crimes: BNS / IPC (Bharatiya Nyaya Sanhita, 2023 / Indian Penal Code, 1860)",
            "BNS / IPC",
        )
        .replace(
            "Law of Crime-II: Bharatiya Nagarik Suraksha Sanhita, 2023 (BNSS / CrPC)",
            "BNSS / CrPC",
        )
        .replace(
            "Bharatiya Sakshya Adhiniyam, 2023 (BSA / Law of Evidence)",
            "BSA / Law of Evidence",
        )
        .replace(
            "Law of Crimes: Bharatiya Nyaya Sanhita, 2023 (BNS / IPC)",
            "BNS / IPC",
        )
    )


def json_ld_script(obj: dict[str, Any]) -> str:
    # Escape </script> defensively in JSON-LD payload
    raw = json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return f'  <script type="application/ld+json">{raw}</script>'


def extract_ga4_snippet_from_index() -> str:
    if INDEX_TEMPLATE_PATH.exists():
        txt = INDEX_TEMPLATE_PATH.read_text(encoding="utf-8")
        m = re.search(
            r"<!-- Optional GA4 Analytics.*?<!-- /Optional GA4 Analytics -->",
            txt,
            flags=re.DOTALL,
        )
        if m:
            return m.group(0)
    return (
        "<!-- Optional GA4 Analytics (non-blocking; stays idle with 0 network overhead until you add your Measurement ID) -->\n"
        "  <script>\n"
        "    window.CCSU_GA4_ID = ''; // Set to 'G-XXXXXXXXXX' to enable non-blocking GA4 tracking\n"
        "    (function () {\n"
        "      var id = (window.CCSU_GA4_ID || '').trim();\n"
        "      if (!id || !/^G-[A-Z0-9]+$/i.test(id)) return;\n"
        "      window.dataLayer = window.dataLayer || [];\n"
        "      window.gtag = function () { window.dataLayer.push(arguments); };\n"
        "      window.gtag('js', new Date());\n"
        "      window.gtag('config', id, { anonymize_ip: true });\n"
        "      var s = document.createElement('script');\n"
        "      s.async = true;\n"
        "      s.src = 'https://www.googletagmanager.com/gtag/js?id=' + encodeURIComponent(id);\n"
        "      document.head.appendChild(s);\n"
        "    })();\n"
        "  </script>\n"
        "  <!-- /Optional GA4 Analytics -->"
    )


def render_html_page(
    *,
    title: str,
    description: str,
    keywords: str,
    canonical_url: str,
    og_type: str,
    json_ld_blocks: list[dict[str, Any]],
    main_html: str,
    ga4_snippet: str,
) -> str:
    esc_title = html.escape(title, quote=True)
    esc_desc = html.escape(description, quote=True)
    esc_kw = html.escape(keywords, quote=True)
    esc_url = html.escape(canonical_url, quote=True)
    esc_og_img = html.escape(OG_IMAGE_URL, quote=True)
    esc_og_alt = html.escape(OG_IMAGE_ALT, quote=True)
    ld_html = "\n".join(json_ld_script(b) for b in json_ld_blocks)

    return f"""<!DOCTYPE html>
<html lang="en" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <meta http-equiv="X-UA-Compatible" content="IE=edge" />

  <title>{esc_title}</title>
  <meta name="description" content="{esc_desc}" />
  <meta name="keywords" content="{esc_kw}" />
  <meta name="author" content="Prem Kumar Mishra" />
  <meta name="theme-color" content="#1e2952" />
  <meta name="robots" content="index, follow" />
  <link rel="canonical" href="{esc_url}" />

  <!-- Open Graph / WhatsApp / Telegram / Social Preview -->
  <meta property="og:type" content="{html.escape(og_type, quote=True)}" />
  <meta property="og:site_name" content="CCSU Smart" />
  <meta property="og:title" content="{esc_title}" />
  <meta property="og:description" content="{esc_desc}" />
  <meta property="og:url" content="{esc_url}" />
  <meta property="og:image" content="{esc_og_img}" />
  <meta property="og:image:secure_url" content="{esc_og_img}" />
  <meta property="og:image:type" content="image/png" />
  <meta property="og:image:width" content="1200" />
  <meta property="og:image:height" content="630" />
  <meta property="og:image:alt" content="{esc_og_alt}" />

  <!-- Twitter Card -->
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{esc_title}" />
  <meta name="twitter:description" content="{esc_desc}" />
  <meta name="twitter:image" content="{esc_og_img}" />
  <meta name="twitter:image:alt" content="{esc_og_alt}" />

  <!-- Structured Data (JSON-LD) -->
{ld_html}

  <!-- PWA & Icons -->
  <link rel="manifest" href="/manifest.json" />
  <link rel="icon" href="/icons/icon.svg" type="image/svg+xml" />
  <link rel="icon" href="/icons/icon-192.png" sizes="192x192" type="image/png" />
  <link rel="apple-touch-icon" href="/icons/icon-192.png" />

  <!-- Pre-apply saved theme before paint to prevent flash -->
  <script>
    (function () {{
      try {{
        var saved = localStorage.getItem('ccsu_smart_theme');
        if (saved === 'dark' || saved === 'light') {{
          document.documentElement.setAttribute('data-theme', saved);
        }}
      }} catch (e) {{}}
    }})();
  </script>

  {ga4_snippet}

  <!-- Typography Pairing: Plus Jakarta Sans + Noto Sans Devanagari + JetBrains Mono -->
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600;700&family=Noto+Sans+Devanagari:wght@400;500;600;700&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" />

  <link rel="stylesheet" href="/styles.css" />
</head>
<body>
  <div class="reading-progress-bar no-print" id="readingProgressBar" aria-hidden="true"></div>
  <a class="skip-link" href="#app">Skip to content</a>

  <header class="navbar no-print" role="banner">
    <div class="container navbar-inner">
      <a href="/" class="brand" id="navLogo" aria-label="CCSU Smart Home">
        <span class="brand-mark" aria-hidden="true">
          <img src="/icons/icon.svg" alt="" width="34" height="34" decoding="async" />
        </span>
        <span class="brand-text">
          <strong>CCSU Smart</strong>
          <small>Meerut Exam Companion</small>
        </span>
      </a>

      <nav class="nav-actions" aria-label="Primary actions">
        <a href="/#/ai-maker" class="btn btn-nav-ai" id="navAiBtn" aria-label="Open AI Exam Maker">
          <span aria-hidden="true">✨</span>
          <span class="nav-btn-label">AI Maker</span>
        </a>
        <button type="button" class="btn btn-nav-theme" id="themeToggleBtn" aria-label="Toggle dark mode" aria-pressed="false">
          <span id="themeIcon" aria-hidden="true">🌙</span>
          <span class="nav-btn-label" id="themeLabel">Dark</span>
        </button>
      </nav>
    </div>
  </header>

  <div class="offline-banner no-print" id="offlineBanner" hidden role="status" aria-live="polite">
    <div class="container">
      <span>📶 Offline Mode — Showing cached subjects saved on your device.</span>
    </div>
  </div>

  <main id="app" class="app-main" tabindex="-1">
{main_html}
  </main>

  <footer class="site-footer no-print" role="contentinfo">
    <div class="container footer-inner">
      <div class="footer-meta">
        <p class="footer-tagline">Free · No Ads · Verified Papers · Share with batchmates</p>
        <p class="footer-copy">© 2026 Prem Kumar Mishra. All rights reserved.</p>
        <p class="footer-contact">Contact: <a href="mailto:premkumarmishra.legal@gmail.com">premkumarmishra.legal@gmail.com</a></p>
      </div>
      <nav class="footer-links" aria-label="Legal and contact links">
        <button type="button" class="footer-link-btn" data-legal-modal="privacy">Privacy Policy</button>
        <span class="footer-sep" aria-hidden="true">·</span>
        <button type="button" class="footer-link-btn" data-legal-modal="disclaimer">Disclaimer</button>
      </nav>
    </div>
  </footer>

  <div class="legal-modal-backdrop no-print" id="legalModal" hidden role="dialog" aria-modal="true" aria-labelledby="legalModalTitle">
    <div class="legal-modal-card" role="document">
      <div class="legal-modal-header">
        <h2 id="legalModalTitle"></h2>
        <button type="button" class="legal-modal-close" id="legalModalClose" aria-label="Close dialog">×</button>
      </div>
      <div class="legal-modal-body" id="legalModalBody"></div>
    </div>
  </div>

  <div class="toast-region no-print" id="toastRegion" aria-live="polite" aria-atomic="true"></div>

  <script src="/app.js" defer></script>
</body>
</html>
"""


def write_robots_txt(robots_path: Path = ROBOTS_PATH) -> Path:
    content = (
        "User-agent: OAI-SearchBot\n"
        "Allow: /\n"
        "Disallow: /scripts/\n"
        "Disallow: /raw_pdfs/\n"
        "Disallow: /inbox_pdfs/\n"
        "Disallow: /processed_pdfs/\n"
        "\n"
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /scripts/\n"
        "Disallow: /raw_pdfs/\n"
        "Disallow: /inbox_pdfs/\n"
        "Disallow: /processed_pdfs/\n"
        "\n"
        f"Sitemap: {SITE_BASE_URL}/sitemap.xml\n"
    )
    robots_path.write_text(content, encoding="utf-8")
    return robots_path


def generate_sitemap(catalog: dict[str, Any], sitemap_path: Path = SITEMAP_PATH) -> tuple[Path, int]:
    """Generates sitemap.xml covering homepage, all semester pages, and all subject pages."""
    lastmod = str(catalog.get("generated_at") or dt.date.today().isoformat())
    urls: list[tuple[str, str, str]] = [
        (f"{SITE_BASE_URL}/", "weekly", "1.0"),
    ]

    # Collect active (course, semester) pairs
    sem_pairs: set[tuple[str, int]] = set()
    subjects = catalog.get("subjects") or []
    for subj in subjects:
        course = str(subj.get("course") or "").strip().upper()
        if course:
            sem_pairs.add((course, int(subj.get("semester") or 1)))

    for course, sem in sorted(sem_pairs):
        urls.append((f"{SITE_BASE_URL}/{course_slug(course)}/sem-{sem}/", "weekly", "0.85"))

    for subj in subjects:
        code = str(subj.get("code") or "").strip()
        if not code:
            continue
        sem = int(subj.get("semester") or 0)
        priority = "0.9" if sem in (1, 5, 9) else "0.8"
        urls.append((f"{SITE_BASE_URL}/subject/{quote(code, safe='-')}/", "monthly", priority))

    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">',
    ]
    for loc, changefreq, priority in urls:
        lines.extend(
            [
                "  <url>",
                f"    <loc>{xml_escape(loc)}</loc>",
                f"    <lastmod>{xml_escape(lastmod)}</lastmod>",
                f"    <changefreq>{changefreq}</changefreq>",
                f"    <priority>{priority}</priority>",
                "  </url>",
            ]
        )
    lines.append("</urlset>")

    tmp = sitemap_path.with_suffix(".xml.tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(sitemap_path)
    return sitemap_path, len(urls)


def build_all(catalog: dict[str, Any] | None = None) -> dict[str, int]:
    if catalog is None:
        catalog = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))

    ga4_snippet = extract_ga4_snippet_from_index()
    subjects = catalog.get("subjects") or []
    courses_by_id = {str(c.get("id")).upper(): c for c in (catalog.get("courses") or [])}

    # 1. Clean old generated subject/semester dirs so deleted subjects never leave stale HTML
    subject_root = PROJECT_ROOT / "subject"
    if subject_root.exists():
        shutil.rmtree(subject_root)
    course_dirs_seen: set[str] = set()
    sem_groups: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for s in subjects:
        cid = str(s.get("course") or "").upper()
        sem = int(s.get("semester") or 1)
        sem_groups.setdefault((cid, sem), []).append(s)
        course_dirs_seen.add(course_slug(cid))
    for cs in course_dirs_seen:
        cdir = PROJECT_ROOT / cs
        if cdir.exists():
            shutil.rmtree(cdir)

    # 2. Generate static semester pages (/<course>/sem-<n>/index.html)
    sem_count = 0
    for (cid, sem), items in sorted(sem_groups.items()):
        c_slug = course_slug(cid)
        c_name = str((courses_by_id.get(cid) or {}).get("name") or cid)
        page_url = f"{SITE_BASE_URL}/{c_slug}/sem-{sem}/"
        title = f"CCSU {cid} Semester {sem} Repeating Papers & Solved Answers | CCSU Smart"
        subject_names = ", ".join(
            f"{(it.get('display_code') or it.get('code'))} {short_subject_title(it.get('title', ''))}"
            for it in items
        )
        desc = (
            f"Free CCSU Meerut {c_name} ({cid}) Semester {sem} previous year repeating question papers "
            f"and solved answers in English & Hinglish ({len(items)} subjects): {subject_names}."
        )
        if len(desc) > 295:
            desc = desc[:294].rsplit(" ", 1)[0] + "…"
        kw = f"CCSU {cid} Sem {sem}, {cid} Semester {sem} solved papers, CCSU Meerut, previous year question papers, English Hinglish, " + ", ".join(
            str(it.get("display_code") or it.get("code")) for it in items
        )

        ld_collection = {
            "@context": "https://schema.org",
            "@type": "CollectionPage",
            "name": title,
            "description": desc,
            "url": page_url,
            "inLanguage": ["en", "hi"],
            "hasPart": [
                {
                    "@type": "LearningResource",
                    "name": f"{it.get('display_code') or it.get('code')} — {it.get('title')}",
                    "url": f"{SITE_BASE_URL}/subject/{quote(str(it['code']), safe='-')}/",
                }
                for it in items
            ],
        }
        ld_breadcrumb = {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "CCSU Smart", "item": f"{SITE_BASE_URL}/"},
                {"@type": "ListItem", "position": 2, "name": f"{cid} Sem {sem}", "item": page_url},
            ],
        }

        cards_html = "\n".join(
            f'          <li><a href="/subject/{quote(str(it["code"]), safe="-")}/">'
            f'<strong>{html.escape(str(it.get("display_code") or it["code"]))}</strong>'
            f'{" (" + html.escape(str(it["paper_code"])) + ")" if it.get("paper_code") else ""} — '
            f'{html.escape(str(it.get("title") or it["code"]))}</a> '
            f'<span>({html.escape(format_years_range(it.get("years_covered")))}, {int(it.get("question_count") or 0)} Qs)</span></li>'
            for it in sorted(items, key=lambda x: str(x.get("code")))
        )
        main_html = f"""    <section class="hero">
      <div class="container">
        <nav aria-label="Breadcrumb" style="font-size:0.85rem; margin-bottom:8px;">
          <a href="/" style="color:#c7d2fe;">Home</a> &rsaquo; <span>{html.escape(cid)} Sem {sem}</span>
        </nav>
        <h1>CCSU {html.escape(cid)} Semester {sem} — Repeating Papers &amp; Solved Answers</h1>
        <p>{html.escape(desc)}</p>
      </div>
    </section>
    <div class="container" style="padding:24px 0 40px;">
      <h2>Subjects ({len(items)})</h2>
      <ul style="line-height:1.85; padding-left:20px;">
{cards_html}
      </ul>
    </div>"""

        out_dir = PROJECT_ROOT / c_slug / f"sem-{sem}"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(
            render_html_page(
                title=title,
                description=desc,
                keywords=kw,
                canonical_url=page_url,
                og_type="website",
                json_ld_blocks=[ld_collection, ld_breadcrumb],
                main_html=main_html,
                ga4_snippet=ga4_snippet,
            ),
            encoding="utf-8",
        )
        sem_count += 1

    # 3. Generate static subject pages (/subject/<CODE>/index.html)
    subj_count = 0
    for s in subjects:
        code = str(s.get("code") or "").strip()
        if not code:
            continue
        data_file = PROJECT_ROOT / str(s.get("data_file") or f"data/subjects/{code}.json")
        if not data_file.exists():
            continue
        full = json.loads(data_file.read_text(encoding="utf-8"))
        cid = str(full.get("course") or s.get("course") or "BALLB").upper()
        sem = int(full.get("semester") or s.get("semester") or 1)
        disp_code = str(full.get("display_code") or s.get("display_code") or code).strip()
        subj_title = str(full.get("title") or code).strip()
        paper_code = str(full.get("paper_code") or "").strip()
        yrs_range = format_years_range(full.get("years_covered"))
        yr_suffix = f" ({yrs_range})" if yrs_range else ""
        short_t = short_subject_title(subj_title)

        page_url = f"{SITE_BASE_URL}/subject/{quote(code, safe='-')}/"
        sem_url = f"{SITE_BASE_URL}/{course_slug(cid)}/sem-{sem}/"
        title = f"{disp_code} {short_t} Solved Paper{yr_suffix} | CCSU {cid} Sem {sem}"
        pc_note = f" [{paper_code}]" if paper_code else ""
        qs = full.get("questions") if isinstance(full.get("questions"), list) else []
        desc = (
            f"CCSU Meerut {cid} Sem {sem} {disp_code}{pc_note} — {subj_title}{yr_suffix}. "
            f"{len(qs)} repeated previous year questions (2+ appearances) with Exam-Ready English & Hinglish notes, "
            f"Audio Reader, One-Night Mode, and printable A4 PDF."
        )
        if len(desc) > 295:
            desc = desc[:294].rsplit(" ", 1)[0] + "…"
        aliases = [str(a) for a in (full.get("aliases") or s.get("aliases") or []) if str(a).strip()]
        kw = ", ".join(dict.fromkeys([disp_code, code, paper_code, short_t, f"CCSU {cid} Sem {sem}", "CCSU Smart"] + aliases[:10]))

        ld_breadcrumb = {
            "@context": "https://schema.org",
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "CCSU Smart", "item": f"{SITE_BASE_URL}/"},
                {"@type": "ListItem", "position": 2, "name": f"{cid} Sem {sem}", "item": sem_url},
                {"@type": "ListItem", "position": 3, "name": f"{disp_code} — {short_t}", "item": page_url},
            ],
        }
        ld_blocks: list[dict[str, Any]] = [ld_breadcrumb]

        # Build 2–3 strictly repo-grounded exam-focused FAQ items (rendered visibly AND emitted as matching FAQPage JSON-LD)
        faq_items: list[tuple[str, str]] = []
        yrs_list = sorted({int(y) for y in (full.get("years_covered") or []) if str(y).isdigit()})
        yrs_str = ", ".join(str(y) for y in yrs_list) if yrs_list else yrs_range
        sure_cnt = sum(1 for q in qs if str(q.get("badge") or "").lower() == "sure-shot")
        high_cnt = sum(1 for q in qs if int(q.get("repeat_count") or 0) >= 2 and str(q.get("badge") or "").lower() != "sure-shot")
        c_cnt = sum(1 for q in qs if str(q.get("section") or "").upper() == "C")
        b_cnt = sum(1 for q in qs if str(q.get("section") or "").upper() == "B")
        a_cnt = sum(1 for q in qs if str(q.get("section") or "").upper() == "A")

        if yrs_str:
            pc_part = f" (paper code(s): {paper_code})" if paper_code else ""
            faq_items.append((
                f"Which exam years and paper codes are covered in {disp_code} ({short_t})?",
                f"This combined CCSU {cid} Sem {sem} sheet covers {len(yrs_list) or 'multiple'} verified past-year exam papers from {yrs_str}{pc_part}, organized into {len(qs)} questions across Section C ({c_cnt}), Section B ({b_cnt}), and Section A ({a_cnt}).",
            ))

        low_title = subj_title.lower()
        old_act = None
        if re.search(r"\b(bnss|crpc|nagarik suraksha)\b", low_title):
            old_act = "BNSS 2023 and former CrPC 1973"
        elif re.search(r"\b(bns|ipc|nyaya)\b", low_title):
            old_act = "BNS 2023 and former IPC 1860"
        elif re.search(r"\b(bsa|evidence|sakshya)\b", low_title):
            old_act = "BSA 2023 and former Indian Evidence Act 1872"
        if old_act:
            faq_items.append((
                f"Does {disp_code} include dual new 2023 Act and old Act sections?",
                f"Yes. Answers for {disp_code} cite {old_act} provisions side by side (new 2023 section first, old section in brackets) in both English and 2-Minute Hinglish.",
            ))

        if qs:
            imp_cnt = max(0, len(qs) - sure_cnt - high_cnt)
            parts = [f"{sure_cnt} Sure-Shot (4x+ repeated)", f"{high_cnt} High-Chance (2–3x repeated)"]
            if imp_cnt > 0:
                parts.append(f"{imp_cnt} Important (1x)")
            breakdown = ", ".join(parts[:-1]) + f" and {parts[-1]}" if len(parts) > 1 else parts[0]
            faq_items.append((
                f"How many repeating questions are in {disp_code}?",
                f"There are {len(qs)} exam questions in {disp_code}: {breakdown}, sorted highest-repeat first inside each section.",
            ))

        faq_entities = [
            {
                "@type": "Question",
                "name": q_text,
                "acceptedAnswer": {"@type": "Answer", "text": a_text},
            }
            for q_text, a_text in faq_items
        ]
        if faq_entities:
            ld_blocks.append(
                {
                    "@context": "https://schema.org",
                    "@type": "FAQPage",
                    "mainEntity": faq_entities,
                }
            )

        faq_html = ""
        if faq_items:
            faq_rows = "\n".join(
                f'        <details style="margin-bottom:10px;"><summary><strong>{html.escape(qt)}</strong></summary>'
                f'<p style="margin:6px 0 0;">{html.escape(at)}</p></details>'
                for qt, at in faq_items
            )
            faq_html = f"""
      <section class="seo-faq" aria-label="Frequently Asked Questions" style="margin-top:28px;">
        <h2>Frequently Asked Questions</h2>
{faq_rows}
      </section>"""

        q_items_html = []
        for q in qs:
            rc = int(q.get("repeat_count") or len(q.get("years") or []) or 1)
            q_yrs = ", ".join(str(y) for y in (q.get("years") or []))
            badge_txt = f"Repeated {rc}x" if rc >= 2 else "Important (1x)"
            ans_preview = strip_markdown_plain(q.get("answer_en") or "", max_len=280)
            q_items_html.append(
                f'        <article style="margin-bottom:18px;">'
                f'<h3>{html.escape(str(q.get("id") or ""))} ({int(q.get("marks") or 0)} Marks · {html.escape(badge_txt)}): '
                f'{html.escape(str(q.get("question_en") or ""))}</h3>'
                f'{"<p><small>Years: " + html.escape(q_yrs) + "</small></p>" if q_yrs else ""}'
                f'{"<p>" + html.escape(ans_preview) + "</p>" if ans_preview else ""}'
                f'</article>'
            )

        main_html = f"""    <section class="study-header">
      <div class="container">
        <nav aria-label="Breadcrumb" style="font-size:0.85rem; margin-bottom:8px;">
          <a href="/">Home</a> &rsaquo; <a href="/{course_slug(cid)}/sem-{sem}/">{html.escape(cid)} Sem {sem}</a> &rsaquo; <span>{html.escape(disp_code)}</span>
        </nav>
        <h1>{html.escape(disp_code)}{" (" + html.escape(paper_code) + ")" if paper_code else ""} — {html.escape(subj_title)}</h1>
        <p>{html.escape(desc)}</p>
      </div>
    </section>
    <div class="container" style="padding:20px 0 40px;">
      <h2>Most Repeating Questions ({len(qs)})</h2>
{chr(10).join(q_items_html)}{faq_html}
    </div>"""

        out_dir = subject_root / code
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(
            render_html_page(
                title=title,
                description=desc,
                keywords=kw,
                canonical_url=page_url,
                og_type="article",
                json_ld_blocks=ld_blocks,
                main_html=main_html,
                ga4_snippet=ga4_snippet,
            ),
            encoding="utf-8",
        )
        subj_count += 1

    # 4. Write robots.txt and sitemap.xml
    write_robots_txt()
    _, url_count = generate_sitemap(catalog)
    print(f"[SEO] Built {sem_count} semester page(s), {subj_count} subject page(s), sitemap.xml ({url_count} URLs), and robots.txt.")
    return {"semester_pages": sem_count, "subject_pages": subj_count, "sitemap_urls": url_count}


if __name__ == "__main__":
    build_all()
