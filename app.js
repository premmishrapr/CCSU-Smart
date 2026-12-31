/* ==========================================================================
   CCSU Smart — Zero-Build Vanilla JS Single-Page Application
   Dynamically driven by data/catalog.json & data/subjects/BL-*.json
   Views: Home Explorer | Solved Answers | Repeating Paper | AI Exam Maker
   Features: Live Search, Bilingual EN/HI Questions, Dark Mode, One-Night Mode,
             Web Speech Audio Revision, localStorage Progress, WhatsApp Share,
             A4 Print, Offline PWA
   ========================================================================== */

(function () {
  'use strict';

  /* ------------------------------------------------------------------------
     Monetization & Configuration (Replace placeholder links before launch)
     ------------------------------------------------------------------------ */
  const MONETIZATION_CONFIG = {
    semesterPack: {
      badge: 'Optional Exam Pack • Zero Pop-ups',
      title: 'Full Semester Printable PDF Pack (BALLB Sem 3, 5, 7 & 9)',
      description:
        'Clean, ad-free A4 print-ready bundle of 5-year repeating question papers, Hindi + English bilingual sheets, and revision checklists. One-time student pricing.',
      priceLabel: 'Get PDF Pack — ₹99',
      url: 'https://pages.razorpay.com/ccsu-smart-placeholder',
      isPlaceholder: true
    }
  };

  const ALL_CCSU_COURSES = [
    { id: 'BALLB', name: 'B.A. LL.B. (5-Year Integrated)', semesters: [3, 5, 7, 9], defaultSem: 9 },
    { id: 'LLB', name: 'LL.B. (3-Year)', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'BA', name: 'Bachelor of Arts', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'B.COM', name: 'Bachelor of Commerce', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'B.SC', name: 'Bachelor of Science', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'BCA', name: 'Bachelor of Computer Applications', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'BBA', name: 'Bachelor of Business Administration', semesters: [1, 2, 3, 4, 5, 6], defaultSem: 1 },
    { id: 'B.ED', name: 'Bachelor of Education', semesters: [1, 2, 3, 4], defaultSem: 1 }
  ];

  const STORAGE_KEYS = {
    theme: 'ccsu_smart_theme',
    progress: 'ccsu_smart_progress_v2',
    showHindi: 'ccsu_smart_show_hi',
    voicePrefs: 'ccsu_smart_tts_voice_v1',
    syncScale: 'ccsu_smart_tts_sync_v1',
    fontScale: 'ccsu_smart_font_scale_v1',
    homeScroll: 'ccsu_smart_home_scroll_v1',
    sessionApiKey: 'ccsu_smart_gemini_key_session'
  };

  function loadFontScale() {
    try {
      const raw = parseFloat(localStorage.getItem(STORAGE_KEYS.fontScale));
      if (!Number.isNaN(raw) && raw >= 0.88 && raw <= 1.28) {
        return Math.round(raw * 100) / 100;
      }
    } catch (e) {}
    return 1.0;
  }

  function applyFontScale(val) {
    const clamped = Math.max(0.88, Math.min(1.28, Math.round((Number(val) || 1.0) * 100) / 100));
    state.readerFontScale = clamped;
    document.documentElement.style.setProperty('--reader-font-scale', String(clamped));
    try { localStorage.setItem(STORAGE_KEYS.fontScale, String(clamped)); } catch (e) {}
    document.querySelectorAll('[data-font-scale-label]').forEach((el) => {
      el.textContent = `${Math.round(clamped * 100)}%`;
    });
    return clamped;
  }

  function loadSyncScale() {
    try {
      const raw = parseFloat(localStorage.getItem(STORAGE_KEYS.syncScale));
      if (!Number.isNaN(raw) && raw >= 0.75 && raw <= 1.4) {
        return Math.round(raw * 100) / 100;
      }
    } catch (e) {}
    return 1.0;
  }

  function saveSyncScale(val) {
    const clamped = Math.max(0.75, Math.min(1.4, Math.round((Number(val) || 1.0) * 100) / 100));
    state.speech.syncScale = clamped;
    try {
      localStorage.setItem(STORAGE_KEYS.syncScale, String(clamped));
    } catch (e) {}
    return clamped;
  }

  function loadVoicePrefs() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.voicePrefs);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === 'object') {
          return { hi: String(parsed.hi || ''), en: String(parsed.en || '') };
        }
      }
    } catch (e) {}
    return { hi: '', en: '' };
  }

  function saveVoicePref(bucket, voiceURI) {
    state.speech.selectedVoices[bucket] = voiceURI || '';
    try {
      localStorage.setItem(STORAGE_KEYS.voicePrefs, JSON.stringify(state.speech.selectedVoices));
    } catch (e) {}
  }

  function saveHomeScrollState() {
    try {
      sessionStorage.setItem(
        STORAGE_KEYS.homeScroll,
        JSON.stringify({
          y: window.scrollY || window.pageYOffset || 0,
          course: state.selectedCourse,
          semester: state.selectedSemester,
          query: state.searchQuery || '',
          pendingRestore: true
        })
      );
    } catch (e) {}
  }

  function consumeHomeScrollState() {
    try {
      const raw = sessionStorage.getItem(STORAGE_KEYS.homeScroll);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      sessionStorage.removeItem(STORAGE_KEYS.homeScroll);
      if (parsed && parsed.pendingRestore) return parsed;
    } catch (e) {}
    return null;
  }

  const GEMINI_ENDPOINT = 'https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent';

  /* ------------------------------------------------------------------------
     Application State
     ------------------------------------------------------------------------ */
  const state = {
    catalog: null,
    subjectCache: new Map(),
    selectedCourse: null,
    selectedSemester: null,
    searchQuery: '',
    searchDebounceTimer: null,
    currentSubject: null,
    oneNightMode: false,
    zenMode: false,
    readerFontScale: loadFontScale(),
    showHindi: loadShowHindi(),
    langModeByQ: new Map(), // questionId -> 'en' | 'hinglish'
    globalLang: 'en',
    progress: loadProgress(),
    // Remember last tap coordinates for origin-aware container morph & modal pop
    lastTapOrigin: null,
    // Remember previous elastic pill rects across renders
    pillRects: new WeakMap(),
    aiFiles: [],
    aiApiKey: '',
    aiRememberTab: false,
    aiStatus: null,
    aiResult: null,
    aiPreviewTab: 'answers',
    // Speech synthesis manager (Live Word/Line Highlight + Pause-Safe Seeking)
    speech: {
      supported: typeof window !== 'undefined' && 'speechSynthesis' in window && 'SpeechSynthesisUtterance' in window,
      activeQId: null,
      activeTitle: '',
      activeLangMode: 'en',
      loading: false,
      paused: false,
      rate: 1.0,
      syncScale: loadSyncScale(),
      pitch: 1.0,
      fullText: '',
      words: [],
      lines: [],
      charOffset: 0,
      chunkEndChar: 0,
      currentWordIdx: 0,
      currentLineIdx: 0,
      currentCharIdx: 0,
      pausedWordIdx: 0,
      pausedLineIdx: 0,
      pausedCharIdx: 0,
      boundarySeen: false,
      timerOnly: false,
      syncMode: 'idle',
      fallbackTimer: null,
      activeUtterance: null,
      activeWordEl: null,
      activeLineIdxRendered: -1,
      isPlaying: false,
      isPaused: false,
      savedWordIndex: 0,
      savedCharIndex: 0,
      utteranceRunId: 0,
      pendingCancelTimer: null,
      pendingSpeakTimer: null,
      langCode: 'en-IN',
      mode: 'en',
      voices: [],
      voicesLoaded: false,
      selectedVoices: loadVoicePrefs(),
      openPopover: null,
      token: 0
    }
  };

  try {
    const savedSessionKey = sessionStorage.getItem(STORAGE_KEYS.sessionApiKey);
    if (savedSessionKey) {
      state.aiApiKey = savedSessionKey;
      state.aiRememberTab = true;
    }
  } catch (e) {}

  const appEl = document.getElementById('app');
  const toastRegion = document.getElementById('toastRegion');

  /* ------------------------------------------------------------------------
     Utilities
     ------------------------------------------------------------------------ */
  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    return String(str)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function safeUrl(url) {
    if (!url) return '#';
    const trimmed = String(url).trim();
    if (/^(https?:\/\/|#\/|\.\/|\/)/i.test(trimmed)) return trimmed;
    return '#';
  }

  function formatBytes(bytes) {
    if (bytes < 1024) return `${bytes} B`;
    if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
    return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  }

  function formatYearsRange(years) {
    if (!Array.isArray(years) || !years.length) return '';
    const nums = years.map(Number).filter((n) => !Number.isNaN(n)).sort((a, b) => a - b);
    if (!nums.length) return String(years);
    if (nums.length === 1) return String(nums[0]);
    return `${nums[0]}–${nums[nums.length - 1]}`;
  }

  function showToast(message, optionsOrMs = 3000) {
    if (!toastRegion) return;
    const opts =
      typeof optionsOrMs === 'number'
        ? { durationMs: optionsOrMs }
        : (optionsOrMs || {});
    const durationMs = typeof opts.durationMs === 'number' ? opts.durationMs : 3000;
    const toast = document.createElement('div');
    toast.className = 'toast';
    const msgSpan = document.createElement('span');
    msgSpan.className = 'toast-msg';
    msgSpan.textContent = message;
    toast.appendChild(msgSpan);

    let removed = false;
    const dismiss = () => {
      if (removed) return;
      removed = true;
      toast.style.opacity = '0';
      toast.style.transition = 'opacity 0.2s ease';
      window.setTimeout(() => toast.remove(), 220);
    };

    if (opts.actionLabel && typeof opts.onAction === 'function') {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'toast-action';
      btn.textContent = opts.actionLabel;
      btn.addEventListener('click', () => {
        try { opts.onAction(); } catch (e) {}
        dismiss();
      });
      toast.appendChild(btn);
    }

    toastRegion.appendChild(toast);
    window.setTimeout(dismiss, durationMs);
  }

  function loadShowHindi() {
    try {
      const saved = localStorage.getItem(STORAGE_KEYS.showHindi);
      return saved === null ? true : saved === 'true';
    } catch (e) {
      return true;
    }
  }

  function saveShowHindi(val) {
    state.showHindi = Boolean(val);
    try {
      localStorage.setItem(STORAGE_KEYS.showHindi, String(state.showHindi));
    } catch (e) {}
  }

  function loadProgress() {
    try {
      const raw = localStorage.getItem(STORAGE_KEYS.progress);
      return raw ? JSON.parse(raw) : {};
    } catch (e) {
      return {};
    }
  }

  function saveProgress() {
    try {
      localStorage.setItem(STORAGE_KEYS.progress, JSON.stringify(state.progress));
    } catch (e) {
      showToast('Could not save progress (storage full or blocked).');
    }
  }

  function isQuestionDone(code, questionId) {
    return Boolean(state.progress[code] && state.progress[code][questionId]);
  }

  function setQuestionDone(code, questionId, done) {
    if (!state.progress[code]) state.progress[code] = {};
    if (done) {
      state.progress[code][questionId] = true;
    } else {
      delete state.progress[code][questionId];
    }
    saveProgress();
  }

  function countSubjectProgress(code, totalQuestions, questionsArray) {
    const map = state.progress[code] || {};
    let doneCount = 0;
    if (Array.isArray(questionsArray)) {
      questionsArray.forEach((q) => {
        if (map[q.id]) doneCount += 1;
      });
    } else {
      doneCount = Object.values(map).filter(Boolean).length;
    }
    const total = Math.max(0, Number(totalQuestions) || 0);
    const pct = total > 0 ? Math.min(100, Math.round((doneCount / total) * 100)) : 0;
    return { doneCount, total, pct };
  }

  function getQuestionLang(questionId) {
    return state.langModeByQ.get(questionId) || state.globalLang || 'en';
  }

  function getBadgeMeta(q) {
    const raw = String(q.badge || q.repeatTier || '').toLowerCase();
    const rc = Number(q.repeat_count ?? q.repeatCount ?? 0);
    if (raw === 'sure-shot' || raw === 'sure_shot') {
      return {
        cls: 'heat-sure_shot',
        icon: '🔥',
        shortLabel: 'Sure-Shot',
        label: rc >= 2 ? `Sure-Shot (Repeated ${rc}x)` : 'Sure-Shot',
        isSureShot: true
      };
    }
    if ((raw === 'high-chance' || raw === 'high_chance') && rc >= 2) {
      return {
        cls: 'heat-high_chance',
        icon: '⚡',
        shortLabel: 'High Chance',
        label: `High Chance (Repeated ${rc}x)`,
        isSureShot: false
      };
    }
    if (raw === 'important' || rc === 1) {
      return {
        cls: 'heat-ai_important',
        icon: '⭐',
        shortLabel: 'Important (1x)',
        label: 'Important (1x)',
        isSureShot: false
      };
    }
    return {
      cls: 'heat-ai_important',
      icon: '⭐',
      shortLabel: 'Important',
      label: rc >= 2 ? `Important (Repeated ${rc}x)` : 'Important (1x)',
      isSureShot: false
    };
  }

  function hasContent(val) {
    if (val === null || val === undefined) return false;
    if (typeof val === 'string') return val.trim().length > 0;
    if (typeof val === 'object') return Object.keys(val).length > 0;
    return false;
  }

  function trackEvent(eventName, params = {}) {
    try {
      if (typeof window.gtag === 'function') {
        window.gtag('event', eventName, params);
      }
    } catch (e) {}
  }

  function courseSlug(courseId) {
    return String(courseId || '').toLowerCase().replace(/[^a-z0-9]+/g, '');
  }

  function buildSemesterUrl(courseId, semester) {
    const origin = window.location.origin && window.location.origin !== 'null'
      ? window.location.origin
      : 'https://ccsu-smart.web.app';
    return `${origin}/${courseSlug(courseId)}/sem-${encodeURIComponent(semester)}/`;
  }

  function buildSemesterWhatsAppUrl(courseId, semester, count) {
    const url = buildSemesterUrl(courseId, semester);
    const text =
      `📚 *CCSU ${courseId} Semester ${semester}* (${count} Verified Papers)\n` +
      `🔥 Free · No Ads · 5-Year Repeating Questions (English + हिंदी) + One-Night Mode!\n\n` +
      `Study & share on CCSU Smart:\n${url}`;
    return `https://wa.me/?text=${encodeURIComponent(text)}`;
  }

  function copyShareLink(url, meta = {}) {
    const done = () => {
      showToast('Link copied! Share with batchmates.');
      trackEvent('copy_link', meta);
    };
    const fallbackCopy = () => {
      try {
        const ta = document.createElement('textarea');
        ta.value = url;
        ta.setAttribute('readonly', '');
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        ta.remove();
        done();
      } catch (e) {
        showToast('Could not copy link automatically.');
      }
    };
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(url).then(done).catch(fallbackCopy);
    } else {
      fallbackCopy();
    }
  }

  function copyIconSvg() {
    return `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`;
  }

  function buildDirectSubjectUrl(code, viewType = 'answers') {
    const origin = window.location.origin && window.location.origin !== 'null'
      ? window.location.origin
      : 'https://ccsu-smart.web.app';
    const base = `${origin}/subject/${encodeURIComponent(code)}/`;
    return viewType === 'paper' ? `${base}?view=paper` : base;
  }

  function buildAiMakerPrefillUrl(subject) {
    const params = new URLSearchParams({
      course: subject.course || 'BALLB',
      sem: String(subject.semester || 9),
      code: subject.code || '',
      title: subject.title || ''
    });
    return `#/ai-maker?${params.toString()}`;
  }

  function buildWhatsAppShareUrl(subject, viewType = 'answers') {
    const url = buildDirectSubjectUrl(subject.code, viewType);
    const title = subject.title || subject.code;
    const pCode = subject.paper_code ? ` | ${subject.paper_code}` : '';
    const yrs = formatYearsRange(subject.years_covered);
    const dispCode = subject.display_code || subject.code;
    const text =
      `📚 *${title} (${dispCode}${pCode})* — CCSU Meerut\n` +
      `🔥 ${yrs ? `${yrs} ` : ''}Repeating Questions (English + हिंदी) + One-Night Mode!\n\n` +
      `Study free on CCSU Smart:\n${url}`;
    return `https://wa.me/?text=${encodeURIComponent(text)}`;
  }

  function normalizeDataUrl(path) {
    const p = String(path || '').trim().replace(/^\.?\//, '');
    return `/${p}`;
  }

  function groupQuestionsIntoSections(subject) {
    const questions = Array.isArray(subject.questions) ? subject.questions : [];
    const maxMarks = Number(subject.max_marks) || 100;
    const metaById = {
      C: {
        id: 'C',
        title: 'Section C — Detailed Answer Questions',
        shortTitle: 'Section C',
        defaultMarks: maxMarks === 50 ? 10 : 20
      },
      B: {
        id: 'B',
        title: 'Section B — Short Answer Questions',
        shortTitle: 'Section B',
        defaultMarks: maxMarks === 50 ? 5 : 10
      },
      A: {
        id: 'A',
        title: 'Section A — Very Short Answer Questions',
        shortTitle: 'Section A',
        defaultMarks: maxMarks === 50 ? 2 : 4
      }
    };

    const grouped = new Map();
    questions.forEach((q) => {
      const secId = String(q.section || 'C').toUpperCase();
      if (!grouped.has(secId)) grouped.set(secId, []);
      grouped.get(secId).push(q);
    });

    const sections = [];
    for (const [secId, qList] of grouped.entries()) {
      const m = metaById[secId] || {
        id: secId,
        title: `Section ${secId}`,
        shortTitle: `Section ${secId}`,
        defaultMarks: qList[0]?.marks || 0
      };
      const marksPerQ = Number(qList[0]?.marks) || m.defaultMarks;
      const repCount = qList.filter((q) => {
        const rc = Number(q.repeat_count) || (Array.isArray(q.years) ? q.years.length : 0);
        return rc >= 2;
      }).length;
      const impCount = qList.length - repCount;
      const qWord = qList.length === 1 ? 'Question' : 'Questions';
      const countSummary = impCount === 0
        ? `Section ${secId} — ${qList.length} Repeated ${qWord} (${marksPerQ} Marks each)`
        : repCount === 0
          ? `Section ${secId} — ${qList.length} ${qWord} (${marksPerQ} Marks each)`
          : `Section ${secId} — ${qList.length} ${qWord} (${repCount} Repeated · ${marksPerQ} Marks each)`;
      sections.push({
        id: secId,
        title: m.title,
        shortTitle: m.shortTitle,
        marksPerQuestion: marksPerQ,
        attemptInstruction: countSummary,
        totalMarks: marksPerQ * qList.length,
        questions: qList
      });
    }
    return sections;
  }

  function orderSectionsCBA(sections) {
    const order = { C: 1, B: 2, A: 3 };
    return [...sections].sort((a, b) => (order[a.id] || 99) - (order[b.id] || 99));
  }

  function orderSectionsABC(sections) {
    const order = { A: 1, B: 2, C: 3 };
    return [...sections].sort((a, b) => (order[a.id] || 99) - (order[b.id] || 99));
  }

  /* ------------------------------------------------------------------------
     Theme (Dark Mode persisted in localStorage)
     ------------------------------------------------------------------------ */
  function initTheme() {
    const btn = document.getElementById('themeToggleBtn');
    const saved = (() => {
      try { return localStorage.getItem(STORAGE_KEYS.theme); } catch (e) { return null; }
    })();
    applyTheme(saved === 'dark' ? 'dark' : 'light');

    if (btn) {
      btn.addEventListener('click', (e) => {
        const current = document.documentElement.getAttribute('data-theme');
        const next = current === 'dark' ? 'light' : 'dark';
        const rect = btn.getBoundingClientRect();
        const x = e.clientX || (rect.left + rect.width / 2);
        const y = e.clientY || (rect.top + rect.height / 2);
        document.documentElement.style.setProperty('--vt-x', `${Math.round(x)}px`);
        document.documentElement.style.setProperty('--vt-y', `${Math.round(y)}px`);
        if (typeof document.startViewTransition === 'function' && !prefersReducedMotion()) {
          document.startViewTransition(() => applyTheme(next));
        } else {
          applyTheme(next);
        }
      });
    }
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    try { localStorage.setItem(STORAGE_KEYS.theme, theme); } catch (e) {}

    const btn = document.getElementById('themeToggleBtn');
    const icon = document.getElementById('themeIcon');
    const label = document.getElementById('themeLabel');
    const metaTheme = document.querySelector('meta[name="theme-color"]');

    if (theme === 'dark') {
      if (icon) icon.textContent = '☀️';
      if (label) label.textContent = 'Light';
      if (btn) btn.setAttribute('aria-pressed', 'true');
      if (metaTheme) metaTheme.setAttribute('content', '#0b1120');
    } else {
      if (icon) icon.textContent = '🌙';
      if (label) label.textContent = 'Dark';
      if (btn) btn.setAttribute('aria-pressed', 'false');
      if (metaTheme) metaTheme.setAttribute('content', '#1e2952');
    }
  }

  /* ------------------------------------------------------------------------
     Offline Status & Service Worker Registration
     ------------------------------------------------------------------------ */
  function initOfflineAndSw() {
    const banner = document.getElementById('offlineBanner');
    const updateStatus = () => {
      if (banner) banner.hidden = navigator.onLine;
    };
    window.addEventListener('online', () => {
      updateStatus();
      showToast('Back online!');
    });
    window.addEventListener('offline', updateStatus);
    updateStatus();

    document.addEventListener('click', (e) => {
      const copyBtn = e.target.closest('[data-copy-link]');
      if (copyBtn) {
        e.preventDefault();
        const url = copyBtn.getAttribute('data-copy-link');
        const label = copyBtn.getAttribute('data-share-label') || '';
        const type = copyBtn.getAttribute('data-share-type') || 'subject';
        if (url) {
          copyShareLink(url, { share_type: type, item_id: label });
          const origHtml = copyBtn.getAttribute('data-orig-html') || copyBtn.innerHTML;
          if (!copyBtn.getAttribute('data-orig-html')) copyBtn.setAttribute('data-orig-html', origHtml);
          copyBtn.classList.add('is-copied');
          const txtEl = copyBtn.querySelector('.copy-label');
          if (txtEl) txtEl.textContent = 'Copied!';
          window.setTimeout(() => {
            copyBtn.classList.remove('is-copied');
            if (txtEl) txtEl.textContent = copyBtn.getAttribute('data-copy-text') || 'Copy link';
          }, 1600);
        }
        return;
      }
      const waLink = e.target.closest('[data-wa-share]');
      if (waLink) {
        trackEvent('share_whatsapp', {
          share_type: waLink.getAttribute('data-share-type') || 'subject',
          item_id: waLink.getAttribute('data-share-label') || ''
        });
        return;
      }
      const backHome = e.target.closest('[data-back-home]');
      if (backHome) {
        const bc = backHome.getAttribute('data-back-course');
        const bs = Number(backHome.getAttribute('data-back-sem'));
        if (bc) state.selectedCourse = bc;
        if (bs) state.selectedSemester = bs;
        return;
      }
      const subjLink = e.target.closest('a[href^="/subject/"]');
      if (subjLink && document.getElementById('subjectResultsArea')) {
        saveHomeScrollState();
      }
    });

    if ('serviceWorker' in navigator && /^https?:$/i.test(window.location.protocol)) {
      window.addEventListener('load', () => {
        const hadController = Boolean(navigator.serviceWorker.controller);
        let swReloading = false;
        navigator.serviceWorker.addEventListener('controllerchange', () => {
          if (!hadController || swReloading) return;
          swReloading = true;
          window.location.reload();
        });
        navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).then((reg) => {
          reg.addEventListener('updatefound', () => {
            const installing = reg.installing;
            if (!installing) return;
            installing.addEventListener('statechange', () => {
              if (installing.state === 'installed' && navigator.serviceWorker.controller) {
                // New SW activates immediately via skipWaiting() -> triggers controllerchange once
              }
            });
          });
          if (typeof reg.update === 'function') reg.update().catch(() => {});
        }).catch(() => {});
      });
    }
  }

  /* ------------------------------------------------------------------------
     Data Loading (Dynamic Catalog & Subject data_file)
     ------------------------------------------------------------------------ */
  async function loadCatalog() {
    if (state.catalog) return state.catalog;
    try {
      const resp = await fetch('/data/catalog.json', { cache: 'no-cache' });
      if (!resp.ok) throw new Error('Failed to load catalog');
      state.catalog = await resp.json();
    } catch (e) {
      state.catalog = { university: 'Chaudhary Charan Singh University (CCSU), Meerut', courses: [], subjects: [] };
      showToast('Unable to load subject catalog right now.');
    }

    // Initialize default course & semester (BALLB default)
    const courses = getDisplayCourses(state.catalog);
    if (!state.selectedCourse && courses.length) {
      state.selectedCourse = 'BALLB';
    }
    if (state.selectedSemester === null && courses.length) {
      const cMeta = courses.find((c) => c.id === state.selectedCourse) || courses[0];
      const sems = Array.isArray(cMeta.semesters) ? cMeta.semesters : [];
      if (sems.includes(9)) {
        state.selectedSemester = 9;
      } else if (cMeta.defaultSem && sems.includes(cMeta.defaultSem)) {
        state.selectedSemester = cMeta.defaultSem;
      } else if (sems.length) {
        state.selectedSemester = Math.max(...sems);
      } else {
        state.selectedSemester = 1;
      }
    }
    return state.catalog;
  }

  function getDisplayCourses(catalog) {
    const fromCatalog = (catalog && Array.isArray(catalog.courses)) ? catalog.courses : [];
    const byId = new Map();
    fromCatalog.forEach((c) => {
      if (c && c.id) byId.set(String(c.id).toUpperCase(), c);
    });

    const merged = ALL_CCSU_COURSES.map((base) => {
      const live = byId.get(base.id);
      if (live) {
        byId.delete(base.id);
        return {
          id: base.id,
          name: live.name || live.fullName || base.name,
          semesters: Array.isArray(live.semesters) && live.semesters.length ? live.semesters : base.semesters,
          defaultSem: base.defaultSem
        };
      }
      return { ...base };
    });

    // Include any extra courses added later in data/catalog.json
    for (const extra of byId.values()) {
      const sems = Array.isArray(extra.semesters) && extra.semesters.length ? extra.semesters : [1, 2, 3, 4, 5, 6];
      merged.push({
        id: String(extra.id).toUpperCase(),
        name: extra.name || extra.fullName || extra.id,
        semesters: sems,
        defaultSem: sems[0]
      });
    }
    return merged;
  }

  async function loadSubject(code) {
    const upper = String(code || '').toUpperCase();
    if (state.aiResult && String(state.aiResult.code || state.aiResult.paperCode || '').toUpperCase() === upper) {
      return state.aiResult;
    }
    if (state.subjectCache.has(upper)) {
      return state.subjectCache.get(upper);
    }

    const catalog = await loadCatalog();
    const entry = (catalog.subjects || []).find((s) => String(s.code || '').toUpperCase() === upper);
    const dataPath = entry && entry.data_file ? normalizeDataUrl(entry.data_file) : `/data/subjects/${upper}.json`;

    const resp = await fetch(dataPath);
    if (!resp.ok) {
      throw new Error(`Paper "${upper}" could not be loaded from ${dataPath} (HTTP ${resp.status}).`);
    }
    const data = await resp.json();
    state.subjectCache.set(upper, data);
    return data;
  }

  /* ------------------------------------------------------------------------
     Web Speech API Audio Revision Engine (Live Highlight, Pause-Safe, Seek)
     ------------------------------------------------------------------------ */
  function prefersReducedMotion() {
    try {
      return Boolean(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    } catch (e) {
      return false;
    }
  }

  function clearFallbackTimer() {
    if (state.speech.fallbackTimer) {
      window.clearTimeout(state.speech.fallbackTimer);
      state.speech.fallbackTimer = null;
    }
  }

  function clearPendingSpeechTimers() {
    if (state.speech.pendingCancelTimer) {
      window.clearTimeout(state.speech.pendingCancelTimer);
      state.speech.pendingCancelTimer = null;
    }
    if (state.speech.pendingSpeakTimer) {
      window.clearTimeout(state.speech.pendingSpeakTimer);
      state.speech.pendingSpeakTimer = null;
    }
  }

  function detachActiveUtterance() {
    if (state.speech.activeUtterance) {
      state.speech.activeUtterance.onstart = null;
      state.speech.activeUtterance.onboundary = null;
      state.speech.activeUtterance.onend = null;
      state.speech.activeUtterance.onerror = null;
      state.speech.activeUtterance = null;
    }
  }

  function cancelActiveUtterance() {
    detachActiveUtterance();
    try {
      window.speechSynthesis.cancel();
    } catch (e) {}
  }

  function scheduleCancelSpeech(runId) {
    if (state.speech.pendingCancelTimer) {
      window.clearTimeout(state.speech.pendingCancelTimer);
    }
    state.speech.pendingCancelTimer = window.setTimeout(() => {
      state.speech.pendingCancelTimer = null;
      if (state.speech.utteranceRunId !== runId) return;
      try {
        window.speechSynthesis.cancel();
      } catch (e) {}
    }, 0);
  }

  function clearTtsHighlight() {
    if (state.speech.activeWordEl) {
      state.speech.activeWordEl.classList.remove('is-active', 'is-tts-active');
      state.speech.activeWordEl = null;
    }
    state.speech.readingQuestion = false;
    if (state.speech.activeLineIdxRendered >= 0 && state.speech.lines[state.speech.activeLineIdxRendered]) {
      state.speech.lines[state.speech.activeLineIdxRendered].els.forEach((el) => {
        el.classList.remove('is-line-active');
      });
    }
    state.speech.activeLineIdxRendered = -1;
  }

  function stopSpeech(rerenderButtons = true) {
    if (!state.speech.supported) return;
    state.speech.utteranceRunId += 1;
    state.speech.token += 1;
    const cancelRunId = state.speech.utteranceRunId;
    clearFallbackTimer();
    clearPendingSpeechTimers();
    detachActiveUtterance();
    clearTtsHighlight();

    const prevId = state.speech.activeQId;
    state.speech.activeQId = null;
    state.speech.activeTitle = '';
    state.speech.loading = false;
    state.speech.isPlaying = false;
    state.speech.isPaused = false;
    state.speech.paused = false;
    state.speech.savedWordIndex = 0;
    state.speech.savedCharIndex = 0;
    state.speech.words = [];
    state.speech.lines = [];
    state.speech.fullText = '';
    state.speech.charOffset = 0;
    state.speech.chunkEndChar = 0;
    state.speech.currentWordIdx = 0;
    state.speech.currentLineIdx = 0;
    state.speech.currentCharIdx = 0;
    state.speech.pausedWordIdx = 0;
    state.speech.pausedLineIdx = 0;
    state.speech.pausedCharIdx = 0;
    state.speech.boundarySeen = false;
    state.speech.timerOnly = false;
    state.speech.syncMode = 'idle';
    closeAllPopovers();
    if (rerenderButtons && prevId) updateAudioCardUI(prevId);
    updateMiniPlayerUI();
    scheduleCancelSpeech(cancelRunId);
  }

  function scoreIndianVoice(voice, target) {
    const lang = String(voice.lang || '').toLowerCase().replace('_', '-');
    const name = String(voice.name || '');
    const lowerName = name.toLowerCase();
    const isNatural = /natural|neural|online|wavenet|multilingual/.test(lowerName);
    let score = 0;

    if (target === 'hi') {
      if (lang.startsWith('hi-in') || lang === 'hi') score += 1000;
      else if (lang.startsWith('en-in')) score += 650;
      else if (lang.startsWith('en-gb') || lang.startsWith('en-us') || lang.startsWith('en')) score += 120;

      if (isNatural) score += 200;
      if (/google\s*(हिन्दी|hindi)/i.test(name)) score += 170;
      else if (/swara/i.test(name)) score += 160;
      else if (/neerja/i.test(name)) score += 155;
      else if (/heera/i.test(name)) score += 150;
      else if (/lekha/i.test(name)) score += 145;
      else if (/google.*india/i.test(name)) score += 130;
      else if (/kalpana/i.test(name)) score += 125;
      else if (/veena/i.test(name)) score += 120;
      else if (/madhur|prabhat/i.test(name)) score += 110;
      else if (/rishi/i.test(name)) score += 100;
      else if (lang.startsWith('hi') || lang.startsWith('en-in')) score += 80;
    } else {
      if (lang.startsWith('en-in')) score += 1000;
      else if (lang.startsWith('en-gb')) score += 220;
      else if (lang.startsWith('en-us')) score += 180;
      else if (lang.startsWith('en')) score += 120;
      else if (lang.startsWith('hi-in')) score += 90;

      if (isNatural) score += 200;
      if (/neerja/i.test(name)) score += 170;
      else if (/google.*english.*india/i.test(name)) score += 160;
      else if (/heera/i.test(name)) score += 150;
      else if (/veena/i.test(name)) score += 145;
      else if (/rishi/i.test(name)) score += 130;
      else if (/prabhat/i.test(name)) score += 115;
      else if (/kalpana/i.test(name)) score += 100;
      else if (lang.startsWith('en-in')) score += 80;
      else if (/samantha|karen|moira|aria|sonia|google uk english female/i.test(name)) score += 35;
    }

    if (/david|mark|george|espeak|festival/i.test(lowerName) && !lang.startsWith('en-in') && !lang.startsWith('hi')) {
      score -= 40;
    }
    return score;
  }

  function rankIndianVoices(voices, target) {
    if (!Array.isArray(voices) || !voices.length) return [];
    return voices
      .slice()
      .map((voice, idx) => ({ voice, score: scoreIndianVoice(voice, target), idx }))
      .sort((a, b) => (b.score - a.score) || (a.idx - b.idx))
      .map((entry) => entry.voice);
  }

  function getAvailableIndianVoices(voices, bucket) {
    const list = Array.isArray(voices) ? voices : state.speech.voices;
    return list.filter((v) => {
      const lang = String(v.lang || '').toLowerCase().replace('_', '-');
      const name = String(v.name || '');
      if (bucket === 'hi') {
        return lang.startsWith('hi-in') || lang === 'hi' || /हिन्दी|hindi/i.test(name);
      }
      return lang.startsWith('hi-in') || lang === 'hi' || lang.startsWith('en-in') || /india|हिन्दी|hindi|neerja|swara|heera|lekha|veena|rishi|prabhat|madhur|kalpana/i.test(name);
    });
  }

  function hasHindiVoice(voices) {
    const list = Array.isArray(voices) ? voices : syncSpeechVoices();
    return list.some((v) => {
      const lang = String(v.lang || '').toLowerCase().replace('_', '-');
      const name = String(v.name || '');
      return lang.startsWith('hi-in') || lang === 'hi' || /हिन्दी|hindi/i.test(name);
    });
  }

  function isHinglishText(text) {
    if (!text) return false;
    if (/[\u0900-\u097F]/.test(text)) return true;
    const hits = text.match(/\b(hai|hain|kya|kaise|matlab|samjho|faisla|kehte|hota|hoti|nahi|aur|mein|bhai|agar|toh|jab|tab|wala|wali|karna|hoga|sakta|sakte|mamla|maamle|kanoon|antargat|kehta|kehti|de diya|ja sakta)\b/gi);
    return Boolean(hits && hits.length >= 2);
  }

  function syncSpeechVoices() {
    if (!state.speech.supported) return [];
    try {
      const list = window.speechSynthesis.getVoices() || [];
      if (list.length) {
        state.speech.voices = list;
        state.speech.voicesLoaded = true;
      }
      return state.speech.voices;
    } catch (e) {
      return [];
    }
  }

  function ensureVoicesLoaded(timeoutMs = 800) {
    if (!state.speech.supported) return Promise.resolve([]);
    const existing = syncSpeechVoices();
    if (existing.length) return Promise.resolve(existing);

    return new Promise((resolve) => {
      let settled = false;
      const done = () => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        try {
          if (typeof window.speechSynthesis.removeEventListener === 'function') {
            window.speechSynthesis.removeEventListener('voiceschanged', onChanged);
          }
        } catch (e) {}
        resolve(syncSpeechVoices());
      };
      const onChanged = () => {
        if (syncSpeechVoices().length) done();
      };
      const timer = window.setTimeout(done, timeoutMs);
      try {
        if (typeof window.speechSynthesis.addEventListener === 'function') {
          window.speechSynthesis.addEventListener('voiceschanged', onChanged);
        } else {
          window.speechSynthesis.onvoiceschanged = onChanged;
        }
      } catch (e) {
        done();
      }
    });
  }

  function formatVoiceOptionLabel(voice) {
    const cleanName = String(voice.name || 'Voice')
      .replace(/^Microsoft\s+/i, '')
      .replace(/\s+Online\s+\(Natural\)\s*-\s*/i, ' Natural · ')
      .replace(/\s+Desktop\s*-\s*/i, ' · ');
    const langTag = String(voice.lang || '').replace('_', '-');
    return `${cleanName} (${langTag})`;
  }

  function refreshVoiceSelectors() {
    const activeBucket = (state.globalLang === 'hinglish' || state.globalLang === 'hi-full') ? 'hi' : 'en';
    const allIndian = getAvailableIndianVoices();

    document.querySelectorAll('[data-voice-wrapper]').forEach((wrap) => {
      const sel = wrap.querySelector('[data-audio-voice]');
      if (!sel) {
        wrap.hidden = allIndian.length <= 1;
        return;
      }
      const target = sel.getAttribute('data-voice-bucket') || activeBucket;
      const bucketVoices = rankIndianVoices(getAvailableIndianVoices(allIndian, target), target);
      wrap.hidden = bucketVoices.length <= 1;
      if (bucketVoices.length <= 1) return;

      const bucketSaved = state.speech.selectedVoices[target] || '';
      const bestAuto = bucketVoices[0] || null;
      const autoLabel = bestAuto ? `Auto: ${formatVoiceOptionLabel(bestAuto)}` : 'Auto (Best Indian Voice)';
      const opts = [
        `<option value="">${escapeHtml(autoLabel)}</option>`,
        ...bucketVoices.map(
          (v) =>
            `<option value="${escapeHtml(v.voiceURI)}" ${bucketSaved === v.voiceURI ? 'selected' : ''}>${escapeHtml(formatVoiceOptionLabel(v))}</option>`
        )
      ];
      sel.innerHTML = opts.join('');
      sel.value = bucketSaved && bucketVoices.some((v) => v.voiceURI === bucketSaved) ? bucketSaved : '';
    });
  }

  function handleVoiceSelection(sel) {
    const bucket = sel.getAttribute('data-voice-bucket') || 'en';
    const chosenUri = sel.value || '';
    saveVoicePref(bucket, chosenUri);
    refreshVoiceSelectors();
    showToast(chosenUri ? 'Indian voice preference saved.' : 'Using auto-selected best Indian voice.');
    if (state.speech.activeQId && state.speech.words.length && !state.speech.paused) {
      speakFromWord(state.speech.currentWordIdx);
    }
    updateMiniPlayerUI();
  }

  function initSpeechVoices() {
    if (!state.speech.supported) return;
    syncSpeechVoices();
    const handleChange = () => {
      syncSpeechVoices();
      refreshVoiceSelectors();
    };
    try {
      if (typeof window.speechSynthesis.addEventListener === 'function') {
        window.speechSynthesis.addEventListener('voiceschanged', handleChange);
      } else {
        window.speechSynthesis.onvoiceschanged = handleChange;
      }
    } catch (e) {}
  }

  const TTS_KEEP_ACRONYMS = new Set([
    'FIR', 'PIL', 'AIR', 'SCC', 'RTI', 'ADR', 'ICJ', 'ILO', 'WTO', 'IMF', 'GDP',
    'RBI', 'SEBI', 'CBI', 'NIA', 'NGO', 'CSR', 'UN', 'UK', 'US', 'USA', 'EU', 'COI'
  ]);

  function normalizeSpeechText(rawText) {
    if (!rawText) return '';
    let t = String(rawText);

    // 1. Strip zero-width, invisible control chars, and non-breaking spaces
    t = t.replace(/[\u200B-\u200D\uFEFF\u2060\u00AD]/g, '').replace(/\u00A0/g, ' ');

    // 2. Strip emojis, pictographs, variation selectors
    try {
      t = t.replace(/\p{Extended_Pictographic}/gu, ' ').replace(/[\uFE0E\uFE0F]/g, '');
    } catch (e) {
      t = t.replace(/[\u2600-\u27BF\uD83C-\uDBFF\uDC00-\uDFFF]/g, ' ');
    }

    // 3. Remove markdown formatting, bullets, and normalize line breaks without double full-stop pauses
    t = t.replace(/\r\n?/g, '\n');
    t = t.replace(/^\s*#{1,6}\s*/gm, '');
    t = t.replace(/^\s*>\s*/gm, '');
    t = t.replace(/^\s*[-•*▪▸–—]+\s+/gm, '');
    t = t.replace(/\*\*|__|~~|[`*_~|]/g, '');
    t = t.replace(/\n{2,}/g, '. ');
    t = t.replace(/([.,;:!?।])\s*\n+/g, '$1 ');
    t = t.replace(/\n+/g, ', ');

    // 4. Expand legal abbreviations & acronyms before ALL-CAPS normalization
    t = t
      .replace(/\bu\s*\/\s*s\b\.?/gi, 'under section')
      .replace(/\bsecs?\.\s*(?=\d|\(|[a-z])/gi, 'Section ')
      .replace(/\bsecs?\.(?=\s|$)/gi, 'Section')
      .replace(/\barts?\.\s*(?=\d|\(|[a-z])/gi, 'Article ')
      .replace(/\barts?\.(?=\s|$)/gi, 'Article')
      .replace(/\bhon'?ble\b\.?/gi, 'Honourable')
      .replace(/\b(?:vs|v)\.\s*/gi, 'versus ')
      .replace(/\bIPC\b/g, 'Indian Penal Code')
      .replace(/\bBNS\b/g, 'Bharatiya Nyaya Sanhita')
      .replace(/\bCr\.?\s*P\.?\s*C\.?\b/g, 'Criminal Procedure Code')
      .replace(/\bBNSS\b/g, 'Bharatiya Nagarik Suraksha Sanhita')
      .replace(/\bIEA\b/g, 'Indian Evidence Act')
      .replace(/\bBSA\b/g, 'Bharatiya Sakshya Adhiniyam')
      .replace(/\bCPC\b/g, 'Code of Civil Procedure');

    // 5. Convert ALL-CAPS words/headings to lowercase/Title Case so TTS never spells them letter-by-letter
    t = t.replace(/\b[A-Z]{2,}\b/g, (word, offset, full) => {
      if (TTS_KEEP_ACRONYMS.has(word)) return word;
      if (word.length === 2 && !/^(OF|IN|TO|BY|OR|ON|IS|AS|AT|IT|BE|NO|SO|WE|HE|IF|UP|DO|GO|AN)$/.test(word)) {
        return word;
      }
      const lower = word.toLowerCase();
      const prev = full.slice(Math.max(0, offset - 2), offset);
      if (offset === 0 || /[.!?।]\s*$/.test(prev)) {
        return lower.charAt(0).toUpperCase() + lower.slice(1);
      }
      return lower;
    });

    // 6. Tighten pause-heavy punctuation (`..`, `...`, `:.`, `,.`, `;;`) & whitespace
    t = t
      .replace(/\.{2,}/g, '.')
      .replace(/:\s*\./g, ':')
      .replace(/,\s*\./g, ',')
      .replace(/;\s*\./g, ';')
      .replace(/,\s*,+/g, ',')
      .replace(/\s+([.,;:!?।])/g, '$1')
      .replace(/\s+/g, ' ')
      .trim();
    return t;
  }

  function prepareTtsDom(card) {
    const body = card ? card.querySelector('[data-answer-body]') : null;
    if (!body) return null;
    if (body.querySelector('.answer-coming-soon')) return null;

    // Collect existing wrapped spans if already tokenized (idempotent)
    let wordEls = Array.from(body.querySelectorAll('.tts-word'));
    if (!wordEls.length) {
      const blocks = Array.from(
        body.querySelectorAll('p, li, h4, .case-law-item, .conclusion-box, .hinglish-summary')
      ).filter((el) => {
        if (el.closest('.answer-block-label')) return false;
        // Skip wrapper blocks that contain nested block elements we already visit
        return !el.querySelector('p, li, h4');
      });

      let wCounter = 0;
      let lCounter = 0;
      blocks.forEach((block) => {
        const walker = document.createTreeWalker(block, NodeFilter.SHOW_TEXT, null);
        const textNodes = [];
        let node;
        while ((node = walker.nextNode())) {
          if (!node.nodeValue || !node.nodeValue.trim()) continue;
          if (node.parentElement && node.parentElement.closest('.answer-block-label, .tts-word')) continue;
          textNodes.push(node);
        }
        if (!textNodes.length) return;

        let lineHasWord = false;
        textNodes.forEach((tn) => {
          const raw = tn.nodeValue || '';
          const parts = raw.split(/(\s+)/);
          const frag = document.createDocumentFragment();
          parts.forEach((part) => {
            if (!part) return;
            if (/^\s+$/.test(part)) {
              frag.appendChild(document.createTextNode(part));
              return;
            }
            const span = document.createElement('span');
            span.className = 'tts-word';
            span.setAttribute('data-word-idx', String(wCounter));
            span.setAttribute('data-line-idx', String(lCounter));
            span.textContent = part;
            frag.appendChild(span);
            wCounter += 1;
            lineHasWord = true;
            if (/[.!?।]$/.test(part) && !/^(sec|art|vs|v|hon|dr|mr|mrs|ms|no|fig|eg|ie|etc)\.?$/i.test(part)) {
              lCounter += 1;
              lineHasWord = false;
            }
          });
          tn.parentNode.replaceChild(frag, tn);
        });
        // Check <br> inside block by splitting lines if present
        if (lineHasWord) lCounter += 1;
      });
      wordEls = Array.from(body.querySelectorAll('.tts-word'));
    }

    if (!wordEls.length) return null;

    // Build exact 1:1 spoken map directly from DOM word spans
    const words = [];
    const linesMap = new Map();
    const spokenParts = [];
    let cursor = 0;

    wordEls.forEach((el) => {
      const idx = words.length;
      const lineIdx = Number(el.getAttribute('data-line-idx')) || 0;
      const rawText = el.textContent || '';
      const norm = normalizeSpeechText(rawText);
      const spokenText = norm || rawText.trim();
      if (!spokenText) return;

      el.setAttribute('data-word-idx', String(idx));
      if (idx > 0) cursor += 1; // single space separator
      const charStart = cursor;
      cursor += spokenText.length;
      const charEnd = cursor;
      spokenParts.push(spokenText);

      words.push({ idx, lineIdx, rawText, spokenText, charStart, charEnd, el });
      if (!linesMap.has(lineIdx)) {
        linesMap.set(lineIdx, { idx: linesMap.size, rawLine: lineIdx, firstWordIdx: idx, lastWordIdx: idx, els: [] });
      }
      const lineObj = linesMap.get(lineIdx);
      lineObj.lastWordIdx = idx;
      lineObj.els.push(el);
    });

    const lines = Array.from(linesMap.values());
    // Normalize sequential line indices on word records & DOM
    lines.forEach((lineObj, seqIdx) => {
      lineObj.idx = seqIdx;
      lineObj.els.forEach((el) => el.setAttribute('data-line-idx', String(seqIdx)));
      for (let wi = lineObj.firstWordIdx; wi <= lineObj.lastWordIdx; wi++) {
        if (words[wi]) words[wi].lineIdx = seqIdx;
      }
    });

    return {
      words,
      lines,
      fullText: spokenParts.join(' ')
    };
  }

  function findWordIndexByChar(words, globalCharIdx) {
    if (!words || !words.length) return 0;
    let lo = 0;
    let hi = words.length - 1;
    while (lo <= hi) {
      const mid = (lo + hi) >> 1;
      const w = words[mid];
      if (globalCharIdx < w.charStart) hi = mid - 1;
      else if (globalCharIdx > w.charEnd) lo = mid + 1;
      else return mid;
    }
    return Math.max(0, Math.min(words.length - 1, lo));
  }

  function setActiveTtsWord(wordIdx, allowAutoScroll = true) {
    const words = state.speech.words;
    if (!words.length) return;
    const clamped = Math.max(0, Math.min(words.length - 1, wordIdx));
    const wordObj = words[clamped];
    const lineChanged = wordObj.lineIdx !== state.speech.activeLineIdxRendered;

      if (state.speech.activeWordEl && state.speech.activeWordEl !== wordObj.el) {
      state.speech.activeWordEl.classList.remove('is-active', 'is-tts-active');
    }
    if (lineChanged) {
      if (state.speech.activeLineIdxRendered >= 0 && state.speech.lines[state.speech.activeLineIdxRendered]) {
        state.speech.lines[state.speech.activeLineIdxRendered].els.forEach((el) => el.classList.remove('is-line-active'));
      }
      if (state.speech.lines[wordObj.lineIdx]) {
        state.speech.lines[wordObj.lineIdx].els.forEach((el) => el.classList.add('is-line-active'));
      }
      state.speech.activeLineIdxRendered = wordObj.lineIdx;
    }

    wordObj.el.classList.add('is-active', 'is-tts-active');
    state.speech.activeWordEl = wordObj.el;
    state.speech.currentWordIdx = clamped;
    state.speech.currentLineIdx = wordObj.lineIdx;
    state.speech.currentCharIdx = wordObj.charStart;

    // Only read layout & scroll when the active line changes (zero per-word reflow on budget Android)
    if (allowAutoScroll && lineChanged) {
      const rect = wordObj.el.getBoundingClientRect();
      const topSafe = 148;
      const bottomSafe = window.innerHeight - 172;
      if (rect.top < topSafe || rect.bottom > bottomSafe) {
        try {
          wordObj.el.scrollIntoView({
            behavior: prefersReducedMotion() ? 'auto' : 'smooth',
            block: 'center'
          });
        } catch (e) {}
      }
    }

    updateMiniPlayerUI();
  }

  function computeChunkSliceEnd(fullText, startChar, limit) {
    if (startChar + limit >= fullText.length) return fullText.length;
    const windowEnd = startChar + limit;
    // Prefer sentence end within last 40% of window
    const sentenceSlice = fullText.slice(startChar, windowEnd);
    const minBreak = Math.floor(limit * 0.55);
    let lastSent = -1;
    const re = /[.!?।](?:\s|$)/g;
    let m;
    while ((m = re.exec(sentenceSlice))) {
      if (m.index >= minBreak) lastSent = m.index + 1;
    }
    if (lastSent > 0) return startChar + lastSent;
    const lastSpace = fullText.lastIndexOf(' ', windowEnd);
    if (lastSpace > startChar + 20) return lastSpace;
    return windowEnd;
  }

  function computeWordDurationMs(wordObj, nextWordObj, mode, rate, syncScale) {
    const raw = String((wordObj && (wordObj.rawText || wordObj.spokenText)) || '');
    const spoken = String((wordObj && wordObj.spokenText) || raw);
    const hasDevanagari = /[\u0900-\u097F]/.test(raw);
    const isHindiLike = mode === 'hinglish' || hasDevanagari;

    // Devanagari-aware effective spoken length: count base consonants/vowels, not combining matras/halant/nukta
    let effLen;
    if (hasDevanagari) {
      const stripped = raw.replace(/[\u0900-\u0903\u093A-\u094F\u0951-\u0957\u0962-\u0963]/g, '').replace(/[^\u0900-\u097F\w]/g, '');
      const matraCount = (raw.match(/[\u093E-\u094C]/g) || []).length;
      effLen = Math.min(13, Math.max(1, stripped.length + matraCount * 0.25));
    } else {
      effLen = Math.min(14, Math.max(1, spoken.replace(/[^\w]/g, '').length));
    }

    // Calibrated to real Chrome/Edge Indian voices (~160 WPM HI, ~175 WPM EN at 1.0x)
    let ms = isHindiLike ? (190 + effLen * 32) : (165 + effLen * 28);

    // Weighted punctuation pauses (natural breath on ., ?, !, ।, ;, :, ,, and line breaks)
    if (/[.!?।]["')\]»]*$/.test(raw)) ms += 180;
    else if (/[;:—–]["')\]»]*$/.test(raw)) ms += 110;
    else if (/[,]["')\]»]*$/.test(raw)) ms += 80;
    else if (nextWordObj && nextWordObj.lineIdx !== wordObj.lineIdx) ms += 95;

    const effectiveSpeed = Math.max(0.6, (rate || 1.0) * (syncScale || 1.0));
    return Math.max(95, Math.round(ms / effectiveSpeed));
  }

  function buildChunkTimeline(startWordIdx, endChar, runThroughEnd, mode, rate, syncScale) {
    const words = state.speech.words;
    const entries = [];
    let cumMs = 0;
    for (let i = startWordIdx; i < words.length; i++) {
      const w = words[i];
      if (!w) break;
      if (!runThroughEnd && w.charStart >= endChar) break;
      entries.push({ wordIdx: i, startMs: cumMs });
      const nextW = words[i + 1] || null;
      cumMs += computeWordDurationMs(w, nextW, mode, rate, syncScale);
    }
    return { entries, totalMs: cumMs };
  }

  function startFallbackWordTimer(myToken, wordIdx, endChar, runThroughEnd = false) {
    clearFallbackTimer();
    const startPerf = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
    const timeline = buildChunkTimeline(
      wordIdx,
      endChar,
      runThroughEnd,
      state.speech.mode,
      state.speech.rate,
      state.speech.syncScale
    );
    const { entries, totalMs } = timeline;
    if (!entries.length) return;

    state.speech.clockStartPerf = startPerf;
    let lastShownPos = 0;

    // Drift-free absolute clock scheduler: computes expected word index straight from
    // elapsed time since utterance.onstart (never accumulates setInterval/setTimeout lag!)
    const tick = () => {
      if (myToken !== state.speech.token || state.speech.isPaused || state.speech.paused) return;
      if (!runThroughEnd && state.speech.boundarySeen) return;

      const now = (typeof performance !== 'undefined' && performance.now) ? performance.now() : Date.now();
      const elapsed = Math.max(0, now - startPerf);

      // Binary search latest entry whose startMs <= elapsed
      let lo = lastShownPos;
      let hi = entries.length - 1;
      let pos = lastShownPos;
      while (lo <= hi) {
        const mid = (lo + hi) >> 1;
        if (entries[mid].startMs <= elapsed) {
          pos = mid;
          lo = mid + 1;
        } else {
          hi = mid - 1;
        }
      }

      if (pos !== lastShownPos || elapsed < 60) {
        lastShownPos = pos;
        const targetIdx = entries[pos].wordIdx;
        const w = state.speech.words[targetIdx];
        if (w) {
          state.speech.syncMode = 'timer';
          state.speech.savedWordIndex = targetIdx;
          state.speech.savedCharIndex = w.charStart;
          setActiveTtsWord(targetIdx, true);
        }
      }

      if (pos + 1 < entries.length) {
        const waitMs = Math.max(18, Math.round(entries[pos + 1].startMs - elapsed));
        state.speech.fallbackTimer = window.setTimeout(tick, waitMs);
      } else if (runThroughEnd) {
        const tailMs = Math.max(40, Math.round(totalMs - elapsed));
        state.speech.fallbackTimer = window.setTimeout(() => {
          if (myToken !== state.speech.token || state.speech.isPaused || state.speech.paused) return;
          showToast('Finished reading answer.');
          stopSpeech(true);
        }, tailMs);
      }
    };

    // Short 90ms grace on onstart so true onboundary cancels this immediately when supported
    const firstWait = Math.min(90, entries.length > 1 ? Math.max(45, entries[1].startMs) : 90);
    state.speech.fallbackTimer = window.setTimeout(tick, firstWait);
  }

  function speakFromWord(startWordIdx) {
    const words = state.speech.words;
    if (!state.speech.supported || !words.length) return;
    const clampedIdx = Math.max(0, Math.min(words.length - 1, startWordIdx));
    const startChar = words[clampedIdx].charStart;
    const fullText = state.speech.fullText;
    if (startChar >= fullText.length) {
      stopSpeech(true);
      return;
    }

    const myRunId = ++state.speech.utteranceRunId;
    const myToken = ++state.speech.token;
    clearFallbackTimer();
    clearPendingSpeechTimers();
    detachActiveUtterance();

    state.speech.loading = false;
    state.speech.isPaused = false;
    state.speech.paused = false;
    state.speech.isPlaying = true;
    state.speech.savedWordIndex = clampedIdx;
    state.speech.savedCharIndex = startChar;
    setActiveTtsWord(clampedIdx, true);
    updateAudioCardUI(state.speech.activeQId);

    // If this browser/voice previously ended instantaneously without speaking,
    // keep the mini-player + live word/line highlight + Pause/Resume/Seek smooth via timer sync.
    if (state.speech.timerOnly) {
      state.speech.syncMode = 'timer';
      updateMiniPlayerUI();
      startFallbackWordTimer(myToken, clampedIdx, fullText.length, true);
      return;
    }

    const chunkLimit = getSpeechChunkLimit();
    const endChar = computeChunkSliceEnd(fullText, startChar, chunkLimit);
    const sliceText = fullText.slice(startChar, endChar).trim();
    if (!sliceText) {
      stopSpeech(true);
      return;
    }
    const sliceWordCount = sliceText.split(/\s+/).filter(Boolean).length;

    state.speech.charOffset = startChar;
    state.speech.chunkEndChar = endChar;
    state.speech.boundarySeen = false;

    const utterance = new SpeechSynthesisUtterance(sliceText);
    state.speech.activeUtterance = utterance;
    const isHi = state.speech.mode === 'hinglish';
    const voice = pickPreferredVoice(state.speech.mode);
    utterance.lang = isHi ? 'hi-IN' : 'en-IN';
    if (voice) {
      utterance.voice = voice;
      if (!isHi) utterance.lang = /en-in/i.test(voice.lang) ? 'en-IN' : (voice.lang || 'en-IN');
    }
    utterance.rate = state.speech.rate;
    utterance.pitch = state.speech.pitch;

    let spokenAt = Date.now();

    try {
      console.debug('[CCSU TTS]', {
        runId: myRunId,
        mode: state.speech.mode,
        lang: utterance.lang,
        voice: utterance.voice ? utterance.voice.name : null,
        rate: utterance.rate,
        startWordIdx: clampedIdx,
        charOffset: startChar,
        chars: sliceText.length
      });
    } catch (e) {}

    utterance.onstart = () => {
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      spokenAt = Date.now();
      startFallbackWordTimer(myToken, clampedIdx, endChar, false);
    };

    utterance.onboundary = (evt) => {
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      if (evt && evt.name && evt.name !== 'word') return;
      if (!state.speech.boundarySeen) {
        state.speech.boundarySeen = true;
        state.speech.syncMode = 'boundary';
        // Permanently kill fallback clock for this utterance so the two never fight!
        clearFallbackTimer();
      }
      const globalChar = state.speech.charOffset + (typeof evt.charIndex === 'number' ? evt.charIndex : 0);
      const wIdx = findWordIndexByChar(state.speech.words, globalChar);
      state.speech.savedWordIndex = wIdx;
      state.speech.savedCharIndex = state.speech.words[wIdx] ? state.speech.words[wIdx].charStart : globalChar;
      setActiveTtsWord(wIdx, true);
    };

    utterance.onend = () => {
      utterance.onstart = null;
      utterance.onboundary = null;
      utterance.onend = null;
      utterance.onerror = null;
      if (state.speech.activeUtterance === utterance) state.speech.activeUtterance = null;
      clearFallbackTimer();
      // Silently ignore stale cancelled/interrupted utterances from rapid Pause/Play clicking
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;

      const elapsedMs = Date.now() - spokenAt;
      // Guard against engines/headless browsers that fire onend instantly with zero audio
      if (sliceWordCount >= 4 && elapsedMs < 220 && !state.speech.boundarySeen) {
        state.speech.timerOnly = true;
        state.speech.syncMode = 'timer';
        updateMiniPlayerUI();
        showToast('Audio output unavailable here — continuing with live reading highlight & seek controls.', 4500);
        startFallbackWordTimer(myToken, state.speech.currentWordIdx || clampedIdx, fullText.length, true);
        return;
      }

      if (endChar < fullText.length) {
        const nextWordIdx = findWordIndexByChar(state.speech.words, endChar + 1);
        if (nextWordIdx > clampedIdx && nextWordIdx < words.length) {
          speakFromWord(nextWordIdx);
          return;
        }
      }
      // Finished reading entire answer
      showToast('Finished reading answer.');
      stopSpeech(true);
    };

    utterance.onerror = (evt) => {
      utterance.onstart = null;
      utterance.onboundary = null;
      utterance.onend = null;
      utterance.onerror = null;
      if (state.speech.activeUtterance === utterance) state.speech.activeUtterance = null;
      clearFallbackTimer();
      // Silently ignore canceled/interrupted events from our instant pause or rapid clicking
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      const errType = evt && evt.error ? String(evt.error) : '';
      if (errType && errType !== 'canceled' && errType !== 'interrupted') {
        stopSpeech(true);
        showToast('Audio playback unavailable (no TTS voice active on this device).');
      }
    };

    // Defer cancel()+speak() off the click frame so UI paints "Playing" instantaneously (0ms perceived latency)
    // and rapid Pause/Play clicking cancels stale timers before they ever hit speechSynthesis.
    state.speech.pendingSpeakTimer = window.setTimeout(() => {
      state.speech.pendingSpeakTimer = null;
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      try {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(utterance);
      } catch (e) {
        if (myRunId === state.speech.utteranceRunId) stopSpeech(true);
      }
    }, 0);
  }

  async function playQuestionAudio(question, langMode, startWordIdx = 0) {
    if (!state.speech.supported) {
      showToast('Audio Revision is not supported in this browser.');
      return;
    }

    if (state.speech.activeQId === question.id && state.speech.paused && startWordIdx === null) {
      resumeQuestionAudio();
      return;
    }

    const card = document.querySelector(`[data-question-card="${CSS.escape(question.id)}"]`);
    const tokenized = prepareTtsDom(card);
    if (!tokenized || !tokenized.words.length) {
      showToast('No answer text available to read yet.');
      return;
    }

    const useHinglish = langMode === 'hinglish' || langMode === 'hi-full' || isHinglishText(tokenized.fullText);
    // Reset any prior utterance before mounting new question
    state.speech.utteranceRunId += 1;
    state.speech.token += 1;
    clearFallbackTimer();
    clearPendingSpeechTimers();
    detachActiveUtterance();
    clearTtsHighlight();

    const prevId = state.speech.activeQId;
    state.speech.activeQId = question.id;
    state.speech.activeTitle = `${question.id} · ${String(question.question_en || '').slice(0, 42)}`;
    state.speech.activeLangMode = langMode;
    state.speech.words = tokenized.words;
    state.speech.lines = tokenized.lines;
    state.speech.fullText = tokenized.fullText;
    state.speech.mode = useHinglish ? 'hinglish' : 'en';
    state.speech.langCode = useHinglish ? 'hi-IN' : 'en-IN';
    state.speech.loading = true;
    state.speech.isPlaying = false;
    state.speech.isPaused = false;
    state.speech.paused = false;
    state.speech.timerOnly = false;
    state.speech.syncMode = 'idle';
    const myToken = state.speech.token;

    if (prevId && prevId !== question.id) updateAudioCardUI(prevId);
    updateAudioCardUI(question.id);
    updateMiniPlayerUI();
    scheduleCancelSpeech(state.speech.utteranceRunId);

    await ensureVoicesLoaded(800);
    if (myToken !== state.speech.token) return;
    refreshVoiceSelectors();
    if (useHinglish && syncSpeechVoices().length && !hasHindiVoice()) {
      showToast('No Hindi (hi-IN) voice installed — Hinglish words may be spelled out. Install a Hindi voice or switch to English Answer.', 4500);
    }

    const targetIdx = typeof startWordIdx === 'number' ? startWordIdx : 0;
    const rawQuestion = useHinglish
      ? (question.question_hi || question.question_en || '')
      : (question.question_en || question.question_hi || '');
    const questionSpeech = normalizeSpeechText(rawQuestion);

    // Speak the Question FIRST when starting from the beginning, pause ~500ms, then start Answer
    if (targetIdx === 0 && questionSpeech) {
      speakQuestionIntroThenAnswer(questionSpeech, useHinglish, myToken);
      return;
    }
    state.speech.readingQuestion = false;
    speakFromWord(targetIdx);
  }

  function speakQuestionIntroThenAnswer(questionSpeech, useHinglish, myToken) {
    const myRunId = ++state.speech.utteranceRunId;
    clearFallbackTimer();
    clearPendingSpeechTimers();
    detachActiveUtterance();

    state.speech.readingQuestion = true;
    state.speech.loading = false;
    state.speech.isPaused = false;
    state.speech.paused = false;
    state.speech.isPlaying = true;
    state.speech.savedWordIndex = 0;
    state.speech.savedCharIndex = 0;
    state.speech.currentWordIdx = 0;
    state.speech.currentLineIdx = 0;
    updateAudioCardUI(state.speech.activeQId);
    updateMiniPlayerUI();

    const qUtterance = new SpeechSynthesisUtterance(questionSpeech);
    state.speech.activeUtterance = qUtterance;
    const voice = pickPreferredVoice(state.speech.mode);
    qUtterance.lang = useHinglish ? 'hi-IN' : 'en-IN';
    if (voice) {
      qUtterance.voice = voice;
      if (!useHinglish) qUtterance.lang = /en-in/i.test(voice.lang) ? 'en-IN' : (voice.lang || 'en-IN');
    }
    qUtterance.rate = state.speech.rate;
    qUtterance.pitch = state.speech.pitch;

    let startedAt = Date.now();
    qUtterance.onstart = () => {
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      startedAt = Date.now();
    };

    const advanceToAnswer = (pauseMs) => {
      if (myRunId !== state.speech.utteranceRunId || myToken !== state.speech.token) return;
      if (!state.speech.isPlaying || state.speech.isPaused) return;
      state.speech.readingQuestion = false;
      state.speech.pendingSpeakTimer = window.setTimeout(() => {
        state.speech.pendingSpeakTimer = null;
        if (myRunId !== state.speech.utteranceRunId || myToken !== state.speech.token) return;
        if (!state.speech.isPlaying || state.speech.isPaused) return;
        // speakFromWord(0) launches answer utterance & resets buildChunkTimeline() on answer's onstart
        speakFromWord(0);
      }, pauseMs);
    };

    qUtterance.onend = () => {
      qUtterance.onstart = null;
      qUtterance.onend = null;
      qUtterance.onerror = null;
      if (state.speech.activeUtterance === qUtterance) state.speech.activeUtterance = null;
      const elapsed = Date.now() - startedAt;
      // Shorten pause cleanly if engine ended immediately (no audio output)
      advanceToAnswer(elapsed < 180 ? 50 : 500);
    };

    qUtterance.onerror = (evt) => {
      qUtterance.onstart = null;
      qUtterance.onend = null;
      qUtterance.onerror = null;
      if (state.speech.activeUtterance === qUtterance) state.speech.activeUtterance = null;
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      const errType = evt && evt.error ? String(evt.error) : '';
      if (errType && errType !== 'canceled' && errType !== 'interrupted') {
        advanceToAnswer(150);
      }
    };

    state.speech.pendingSpeakTimer = window.setTimeout(() => {
      state.speech.pendingSpeakTimer = null;
      if (myRunId !== state.speech.utteranceRunId || !state.speech.isPlaying || state.speech.isPaused) return;
      try {
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(qUtterance);
      } catch (e) {
        if (myRunId === state.speech.utteranceRunId) advanceToAnswer(100);
      }
    }, 0);
  }

  function pauseQuestionAudio(questionId) {
    if (!state.speech.supported) return;
    if (questionId && state.speech.activeQId !== questionId) return;
    if (!state.speech.activeQId || state.speech.isPaused) return;

    // INSTANT PAUSE (0ms perceived latency):
    // 1. Freeze/save exact word & char index from latest onboundary or fallback timer.
    const curW = Math.max(0, Math.min(state.speech.words.length - 1, state.speech.currentWordIdx));
    const curChar = state.speech.words[curW] ? state.speech.words[curW].charStart : 0;
    state.speech.savedWordIndex = curW;
    state.speech.savedCharIndex = curChar;
    state.speech.pausedWordIdx = curW;
    state.speech.pausedLineIdx = state.speech.currentLineIdx;
    state.speech.pausedCharIdx = curChar;

    // 2. Flip state & invalidate old utterance callbacks immediately.
    state.speech.isPaused = true;
    state.speech.paused = true;
    state.speech.isPlaying = false;
    state.speech.loading = false;
    state.speech.readingQuestion = false;
    const myRunId = ++state.speech.utteranceRunId;
    state.speech.token += 1;

    // 3. Stop highlight & queued timers and detach stale handlers synchronously.
    clearFallbackTimer();
    clearPendingSpeechTimers();
    detachActiveUtterance();

    // 4. Paint "Paused" button, icon & badge FIRST (before speechSynthesis.cancel IPC).
    updateAudioCardUI(state.speech.activeQId);
    updateMiniPlayerUI();

    // 5. Cut audio immediately via cancel() off the click frame (never blocks UI paint).
    scheduleCancelSpeech(myRunId);
  }

  function resumeQuestionAudio() {
    if (!state.speech.supported || !state.speech.activeQId || !state.speech.words.length) return;
    const resumeIdx = Math.max(
      0,
      Math.min(state.speech.words.length - 1, state.speech.savedWordIndex || state.speech.pausedWordIdx || state.speech.currentWordIdx || 0)
    );
    speakFromWord(resumeIdx);
  }

  function togglePlayPauseActive() {
    if (!state.speech.supported) {
      showToast('Audio Revision is not supported in this browser.');
      return;
    }
    if (state.speech.activeQId) {
      if (state.speech.paused) resumeQuestionAudio();
      else pauseQuestionAudio(state.speech.activeQId);
      return;
    }
    // Start reading the first visible question card if on Study View
    const firstCard = document.querySelector('[data-question-card]');
    if (firstCard && state.currentSubject) {
      const qId = firstCard.getAttribute('data-question-card');
      const qObj = findQuestionById(state.currentSubject, qId);
      if (qObj) playQuestionAudio(qObj, getQuestionLang(qId), 0);
    }
  }

  function seekTtsByWords(delta) {
    if (!state.speech.activeQId || !state.speech.words.length) return;
    const base = state.speech.paused ? state.speech.pausedWordIdx : state.speech.currentWordIdx;
    const target = Math.max(0, Math.min(state.speech.words.length - 1, base + delta));
    jumpTtsToWord(target, !state.speech.paused);
  }

  function seekTtsByLines(delta) {
    if (!state.speech.activeQId || !state.speech.lines.length) return;
    const baseLine = state.speech.paused ? state.speech.pausedLineIdx : state.speech.currentLineIdx;
    const targetLine = Math.max(0, Math.min(state.speech.lines.length - 1, baseLine + delta));
    const targetWord = state.speech.lines[targetLine].firstWordIdx;
    jumpTtsToWord(targetWord, !state.speech.paused);
  }

  function jumpTtsToWord(wordIdx, autoPlay = true) {
    if (!state.speech.words.length) return;
    const clamped = Math.max(0, Math.min(state.speech.words.length - 1, wordIdx));
    const charStart = state.speech.words[clamped].charStart;
    state.speech.savedWordIndex = clamped;
    state.speech.savedCharIndex = charStart;
    state.speech.pausedWordIdx = clamped;
    state.speech.pausedLineIdx = state.speech.words[clamped].lineIdx;
    state.speech.pausedCharIdx = charStart;
    state.speech.readingQuestion = false;
    if (autoPlay) {
      speakFromWord(clamped);
    } else {
      setActiveTtsWord(clamped, true);
      updateAudioCardUI(state.speech.activeQId);
    }
  }

  function updateAudioCardUI(questionId) {
    const card = questionId ? document.querySelector(`[data-question-card="${CSS.escape(questionId)}"]`) : null;
    if (!card) return;
    const isActive = state.speech.activeQId === questionId;
    card.classList.toggle('is-speaking', isActive);

    const playBtn = card.querySelector('[data-audio-action="play"]');
    const pauseBtn = card.querySelector('[data-audio-action="pause"]');
    const stopBtn = card.querySelector('[data-audio-action="stop"]');

    if (playBtn) {
      playBtn.classList.toggle('is-playing', isActive && !state.speech.paused && !state.speech.loading);
      if (isActive && state.speech.loading) {
        playBtn.textContent = 'Loading…';
        playBtn.setAttribute('aria-label', 'Loading voice');
      } else if (isActive && !state.speech.paused) {
        playBtn.textContent = 'Playing';
        playBtn.setAttribute('aria-label', 'Audio playing');
      } else if (isActive && state.speech.paused) {
        playBtn.textContent = '▶ Resume';
        playBtn.setAttribute('aria-label', 'Resume audio');
      } else {
        playBtn.textContent = '🔊 Listen / Suno';
        playBtn.setAttribute('aria-label', 'Listen to answer');
      }
    }
    if (pauseBtn) pauseBtn.disabled = !isActive || state.speech.paused;
    if (stopBtn) stopBtn.disabled = !isActive;
  }

  function findQuestionById(subject, questionId) {
    return (subject.questions || []).find((q) => q.id === questionId) || null;
  }

  /* ------------------------------------------------------------------------
     Dynamic SEO Metadata Helper (Title, Meta Description, OG, Canonical)
     ------------------------------------------------------------------------ */
  const SITE_BASE_URL = 'https://ccsu-smart.web.app';
  const OG_IMAGE_URL = `${SITE_BASE_URL}/icons/og-image.png`;
  const SEO_DEFAULTS = {
    title: 'CCSU Smart — CCSU B.A. LL.B., LL.B. & B.Com. LL.B. Previous Year Questions, Notes & Audio Reader',
    description:
      'Free CCSU Meerut B.A. LL.B., LL.B. & B.Com. LL.B. previous year repeated questions, English & Hinglish solved notes, dual BNS/IPC, BNSS/CrPC & BSA/IEA citations, One-Night Mode, Audio Reader, and printable A4 PDFs (64 subjects).',
    url: `${SITE_BASE_URL}/`
  };

  function setMetaContent(selector, value) {
    const el = document.querySelector(selector);
    if (el) el.setAttribute('content', value);
  }

  function updatePageSeo({ title, description, canonicalUrl }) {
    const finalTitle = title || SEO_DEFAULTS.title;
    const finalDesc = description || SEO_DEFAULTS.description;
    const finalUrl = canonicalUrl || SEO_DEFAULTS.url;

    document.title = finalTitle;
    setMetaContent('meta[name="description"]', finalDesc);
    setMetaContent('meta[property="og:title"]', finalTitle);
    setMetaContent('meta[property="og:description"]', finalDesc);
    setMetaContent('meta[property="og:url"]', finalUrl);
    setMetaContent('meta[property="og:image"]', OG_IMAGE_URL);
    setMetaContent('meta[name="twitter:title"]', finalTitle);
    setMetaContent('meta[name="twitter:description"]', finalDesc);
    setMetaContent('meta[name="twitter:image"]', OG_IMAGE_URL);

    const canonical = document.querySelector('link[rel="canonical"]');
    if (canonical) canonical.setAttribute('href', finalUrl);
  }

  function buildSubjectSeo(subject, isPaperView = false) {
    const yrs = formatYearsRange(subject.years_covered);
    const yrLabel = yrs ? ` (${yrs})` : '';
    const shortTitle = String(subject.title || subject.code)
      .replace('Law of Crimes: BNS / IPC (Bharatiya Nyaya Sanhita, 2023 / Indian Penal Code, 1860)', 'BNS / IPC')
      .replace('Law of Crime-II: Bharatiya Nagarik Suraksha Sanhita, 2023 (BNSS / CrPC)', 'BNSS / CrPC')
      .replace('Bharatiya Sakshya Adhiniyam, 2023 (BSA / Law of Evidence)', 'BSA / Law of Evidence')
      .replace('Law of Crimes: Bharatiya Nyaya Sanhita, 2023 (BNS / IPC)', 'BNS / IPC');
    const kind = isPaperView ? 'Repeating Paper' : 'Solved Paper';
    const dispCode = subject.display_code || subject.code;
    const title = `${dispCode} ${shortTitle} ${kind}${yrLabel} | CCSU ${subject.course} Sem ${subject.semester}`;
    const description = `CCSU Meerut ${subject.course} Sem ${subject.semester} ${dispCode} — ${subject.title}${yrLabel}. View ${isPaperView ? 'most-repeating question paper blueprint' : 'exam-ready English & 2-Minute Hinglish solved answers'}, One-Night Mode, and printable A4 PDF.`;
    const canonicalUrl = `${SITE_BASE_URL}/subject/${encodeURIComponent(subject.code)}/`;
    return { title, description, canonicalUrl };
  }

  /* ------------------------------------------------------------------------
     Clean Pathname + Hash + Legacy Query-Param Router
       - /subject/BL-5006/  |  /ballb/sem-5/  |  /#/subject/BL-5006/paper
       - /?subject=BL-5006 (backward-compatible)
     ------------------------------------------------------------------------ */
  function parseRoute() {
    const searchParams = new URLSearchParams(window.location.search || '');
    const pathname = window.location.pathname || '/';
    const rawHash = (window.location.hash || '').replace(/^#/, '');
    const [pathPart, queryPart] = rawHash.split('?');
    const cleanPath = pathPart || '/';
    const parts = cleanPath.split('/').filter(Boolean);
    const params = new URLSearchParams(queryPart || '');

    // Priority 1: Explicit hash route (including #/ to return home)
    if (parts[0] === 'ai-maker') return { view: 'ai-maker', params };
    if (parts[0] === 'subject' && parts[1]) {
      const code = decodeURIComponent(parts[1]).toUpperCase();
      const subView = parts[2] === 'paper' ? 'paper' : 'answers';
      return { view: subView, code, params };
    }
    if (window.location.hash && cleanPath === '/') {
      return { view: 'home', params, forceHome: true };
    }

    // Priority 2: Pre-rendered clean SEO pathname routes
    const subjMatch = pathname.match(/^\/subject\/([^/]+?)(?:\/(paper|answers))?\/?$/i);
    if (subjMatch) {
      const code = decodeURIComponent(subjMatch[1]).toUpperCase();
      const subView = (subjMatch[2] || searchParams.get('view') || '').toLowerCase() === 'paper' ? 'paper' : 'answers';
      return { view: subView, code, params: searchParams };
    }
    const semMatch = pathname.match(/^\/([a-z0-9.-]+)\/sem-(\d{1,2})\/?$/i);
    if (semMatch) {
      const courseMap = { ballb: 'BALLB', llb: 'LLB', bcomllb: 'BCOMLLB', bcom: 'B.COM', bsc: 'B.SC', bed: 'B.ED', ba: 'BA', bca: 'BCA', bba: 'BBA' };
      const cRaw = semMatch[1].toLowerCase().replace(/[^a-z0-9]/g, '');
      const courseId = courseMap[cRaw] || semMatch[1].toUpperCase();
      const semNum = Number(semMatch[2]);
      return { view: 'home', course: courseId, semester: semNum, params: searchParams };
    }

    // Priority 3: Backward-compatible query-param URL (/?subject=BL-9010[&view=paper])
    const qSubject = searchParams.get('subject');
    if (qSubject) {
      const subView = searchParams.get('view') === 'paper' ? 'paper' : 'answers';
      return { view: subView, code: qSubject.trim().toUpperCase(), params: searchParams };
    }

    // Pre-populate search box from schema SearchAction (/?q=...)
    const qSearch = searchParams.get('q');
    if (qSearch && !state.searchQuery) {
      state.searchQuery = qSearch;
    }

    return { view: 'home', params };
  }

  async function renderCurrentRoute() {
    stopSpeech(false);
    const route = parseRoute();

    const navAiBtn = document.getElementById('navAiBtn');
    if (navAiBtn) navAiBtn.classList.toggle('active', route.view === 'ai-maker');

    if (route.view === 'home') {
      if (route.course) state.selectedCourse = route.course;
      if (route.semester) state.selectedSemester = route.semester;
      await renderHomeView(route);
      return;
    }
    if (route.view === 'ai-maker') {
      await loadCatalog();
      const mountAi = () => {
        renderAiMakerView(route.params);
        applyOriginMorph(appEl);
        window.scrollTo({ top: 0, behavior: 'auto' });
      };
      if (typeof document.startViewTransition === 'function' && !prefersReducedMotion() && state.lastTapOrigin) {
        document.startViewTransition(mountAi);
      } else {
        mountAi();
      }
      return;
    }
    if (route.view === 'answers' || route.view === 'paper') {
      await renderSubjectRoute(route.code, route.view);
    }
  }

  /* ------------------------------------------------------------------------
     VIEW A: Home / Explorer View
     ------------------------------------------------------------------------ */
  async function renderHomeView(route = {}) {
    const savedScroll = route.skipScrollRestore ? null : consumeHomeScrollState();
    if (savedScroll && route.forceHome) {
      if (savedScroll.course) state.selectedCourse = savedScroll.course;
      if (savedScroll.semester) state.selectedSemester = savedScroll.semester;
      if (typeof savedScroll.query === 'string') state.searchQuery = savedScroll.query;
    }
    // Clear stale ?subject=, /subject/..., or /<course>/sem-... when explicitly returning home via #/
    if (route.forceHome && (window.location.search.includes('subject=') || window.location.pathname !== '/')) {
      try {
        window.history.replaceState(null, '', '/');
      } catch (e) {}
    }
    if (route.course && route.semester && !route.forceHome) {
      const slug = courseSlug(route.course);
      updatePageSeo({
        title: `CCSU ${route.course} Semester ${route.semester} Repeating Papers & Solved Answers | CCSU Smart`,
        description: `Free CCSU Meerut ${route.course} Semester ${route.semester} previous year repeating question papers and solved answers in English & Hinglish.`,
        canonicalUrl: `${SITE_BASE_URL}/${slug}/sem-${route.semester}/`
      });
    } else {
      updatePageSeo(SEO_DEFAULTS);
    }
    trackEvent('semester_view', {
      course: state.selectedCourse || route.course || 'BALLB',
      semester: state.selectedSemester || route.semester || 9
    });
    const catalog = await loadCatalog();
    const courses = getDisplayCourses(catalog);
    const subjects = catalog.subjects || [];
    const activeCourse = courses.find((c) => c.id === state.selectedCourse) || courses[0];
    const availableSemesters = Array.isArray(activeCourse.semesters) ? activeCourse.semesters : [];

    const totalQuestions = subjects.reduce((acc, s) => acc + (Number(s.question_count) || 0), 0);
    const q = state.searchQuery.trim().toLowerCase();
    const filteredSubjects = filterSubjects(subjects, q);

    appEl.innerHTML = `
      <section class="hero">
        <div class="container">
          <div class="hero-eyebrow">🎓 ${escapeHtml(catalog.university || 'Chaudhary Charan Singh University (CCSU), Meerut')}</div>
          <h1>CCSU B.A. LL.B. Previous Year Questions, Notes &amp; Audio Reader</h1>
          <p>Study smart with section-pooled repeated questions (2+ appearances), bilingual English &amp; Hindi notes, One-Night Mode, Audio Revision, and clean A4 PDF printouts across B.A. LL.B., LL.B. &amp; B.Com. LL.B.</p>

          <div class="search-wrap">
            <span class="search-icon" aria-hidden="true">🔍</span>
            <label for="instantSearchInput" class="sr-only">Search subjects by name, code, paper code, or keyword</label>
            <input
              id="instantSearchInput"
              class="search-input"
              type="search"
              placeholder="Search code or subject (e.g., BL-9002, BNSS, Hindu Law)..."
              value="${escapeHtml(state.searchQuery)}"
              autocomplete="off"
            />
            <button
              type="button"
              id="searchClearBtn"
              class="search-clear"
              aria-label="Clear search"
              ${state.searchQuery ? '' : 'hidden'}
            >×</button>
          </div>

          <div class="hero-stats">
            <span>🔥 ${subjects.length} Combined Subjects</span>
            <span>📝 ${totalQuestions} Repeated Questions</span>
            <span>🇮🇳 Bilingual English + हिंदी</span>
            <span>📶 Works Offline After First Visit</span>
          </div>
        </div>
      </section>

      <div class="container" style="position: relative; z-index: 2;">
        <section class="filter-panel" aria-label="Course and semester filters">
          <div class="filter-group">
            <div class="filter-label">
              <span>Select Course</span>
              <span id="courseFullName">${escapeHtml(activeCourse.name || activeCourse.fullName || '')}</span>
            </div>
            <div class="course-grid" role="group" aria-label="Courses">
              ${courses
                .map(
                  (c) => `
                  <button
                    type="button"
                    class="pill-btn ${c.id === activeCourse.id ? 'active' : ''}"
                    data-course-btn="${escapeHtml(c.id)}"
                    aria-pressed="${c.id === activeCourse.id ? 'true' : 'false'}"
                  >${escapeHtml(c.label || c.id)}</button>`
                )
                .join('')}
            </div>
          </div>

          <div class="filter-group">
            <div class="filter-label">
              <span>Semester</span>
              <span>${availableSemesters.map((s) => `Sem ${s}`).join(' · ')}</span>
            </div>
            <div class="semester-scroll" id="semesterChipsRow" role="group" aria-label="Semesters">
              ${availableSemesters
                .map((sem) => {
                  const count = subjects.filter((s) => s.course === activeCourse.id && Number(s.semester) === Number(sem)).length;
                  return `
                    <button
                      type="button"
                      class="chip-btn ${Number(state.selectedSemester) === Number(sem) ? 'active' : ''}"
                      data-sem-btn="${escapeHtml(sem)}"
                      aria-pressed="${Number(state.selectedSemester) === Number(sem) ? 'true' : 'false'}"
                    >Sem ${escapeHtml(sem)} (${count})</button>`;
                })
                .join('')}
            </div>
          </div>
        </section>

        <section aria-live="polite">
          <div class="results-header">
            <div>
              <h2 id="resultsTitle">${
                q
                  ? `Search Results for “${escapeHtml(state.searchQuery.trim())}”`
                  : `${escapeHtml(activeCourse.id)} — Semester ${escapeHtml(state.selectedSemester)}`
              }</h2>
              <span class="results-meta" id="resultsMeta">${
                q
                  ? `Searching across all ${subjects.length} subjects · ${filteredSubjects.length} found`
                  : `${filteredSubjects.length} subject${filteredSubjects.length === 1 ? '' : 's'} available`
              }</span>
            </div>
            <div id="semesterShareControls">${renderSemesterShareMarkup(activeCourse.id, state.selectedSemester, filteredSubjects.length, Boolean(q))}</div>
          </div>

          <div id="subjectResultsArea">
            ${renderSubjectCardsMarkup(filteredSubjects, Boolean(q))}
          </div>
        </section>

        <!-- Clean Non-Intrusive Monetization Slot 1: Full Semester Printable PDF Pack -->
        <section class="pack-banner" aria-label="Printable PDF study pack">
          <div>
            <span class="pack-banner-badge">📄 ${escapeHtml(MONETIZATION_CONFIG.semesterPack.badge)}</span>
            <h3>${escapeHtml(MONETIZATION_CONFIG.semesterPack.title)}</h3>
            <p>${escapeHtml(MONETIZATION_CONFIG.semesterPack.description)}</p>
          </div>
          <a
            href="${escapeHtml(safeUrl(MONETIZATION_CONFIG.semesterPack.url))}"
            target="_blank"
            rel="noopener noreferrer"
            class="btn pack-cta"
            data-placeholder-link="${MONETIZATION_CONFIG.semesterPack.isPlaceholder ? 'pack' : ''}"
          >${escapeHtml(MONETIZATION_CONFIG.semesterPack.priceLabel)}</a>
        </section>
      </div>
    `;

    bindHomeEvents(courses, subjects);
    observeRevealCards(document.getElementById('subjectResultsArea'));
    syncElasticPill(document.querySelector('.course-grid'), document.querySelector('.course-grid .pill-btn.active'), { animate: false });
    syncElasticPill(document.getElementById('semesterChipsRow'), document.querySelector('#semesterChipsRow .chip-btn.active'), { animate: false });

    if (savedScroll && savedScroll.y > 0) {
      window.requestAnimationFrame(() => {
        window.requestAnimationFrame(() => {
          window.scrollTo({ top: savedScroll.y, behavior: 'auto' });
        });
      });
    }
  }

  function filterSubjects(subjects, queryLower) {
    return subjects.filter((s) => {
      if (queryLower) {
        const haystack = [
          s.title,
          s.code,
          s.display_code,
          s.paper_code,
          s.course,
          `sem ${s.semester}`,
          `semester ${s.semester}`,
          ...(Array.isArray(s.aliases) ? s.aliases : []),
          ...(Array.isArray(s.years_covered) ? s.years_covered.map(String) : [])
        ]
          .filter(Boolean)
          .join(' ')
          .toLowerCase();
        return haystack.includes(queryLower);
      }
      return (
        String(s.course).toUpperCase() === String(state.selectedCourse).toUpperCase() &&
        Number(s.semester) === Number(state.selectedSemester)
      );
    });
  }

  function renderSemesterShareMarkup(courseId, semester, count, isSearch) {
    if (isSearch || !count) return '';
    const semUrl = buildSemesterUrl(courseId, semester);
    const waUrl = buildSemesterWhatsAppUrl(courseId, semester, count);
    const label = `${courseId}-sem-${semester}`;
    return `
      <div class="results-share-row">
        <a
          href="${escapeHtml(waUrl)}"
          target="_blank"
          rel="noopener noreferrer"
          class="btn btn-whatsapp btn-sm"
          data-wa-share
          data-share-type="semester"
          data-share-label="${escapeHtml(label)}"
          aria-label="Share ${escapeHtml(courseId)} Semester ${escapeHtml(semester)} on WhatsApp"
        >${whatsAppIconSvg()} <span>Share Sem ${escapeHtml(semester)}</span></a>
        <button
          type="button"
          class="btn btn-copy-link btn-sm"
          data-copy-link="${escapeHtml(semUrl)}"
          data-share-type="semester"
          data-share-label="${escapeHtml(label)}"
          data-copy-text="Copy link"
          aria-label="Copy link to ${escapeHtml(courseId)} Semester ${escapeHtml(semester)}"
        >${copyIconSvg()} <span class="copy-label">Copy link</span></button>
      </div>
    `;
  }

  function renderSubjectCardsMarkup(filteredSubjects, isSearch) {
    if (!filteredSubjects.length) {
      const aiPrefill = `#/ai-maker?course=${encodeURIComponent(state.selectedCourse || 'BALLB')}&sem=${encodeURIComponent(state.selectedSemester || 1)}`;
      return `
        <div class="empty-state">
          <div class="empty-icon" aria-hidden="true">${isSearch ? '🔎' : '📚'}</div>
          <h3>${isSearch ? 'No matching subjects found' : `Papers for ${escapeHtml(state.selectedCourse)} — Sem ${escapeHtml(state.selectedSemester)} coming soon`}</h3>
          <p>${
            isSearch
              ? 'Try searching by code (BL-9002, BL-5003, BL-7005), paper code (NS-3564), or keyword (Constitutional, Hindu Law, BNSS, BSA, Drafting).'
              : 'Papers for this course/semester are being added soon. Need it urgently? Upload your PDFs in ✨ AI Maker to generate instantly.'
          }</p>
          <div style="display:flex; flex-wrap:wrap; gap:10px; justify-content:center;">
            ${
              isSearch
                ? `<button type="button" class="btn btn-secondary" id="clearEmptySearchBtn">Clear Search</button>`
                : ''
            }
            <a href="${escapeHtml(aiPrefill)}" class="btn btn-primary">✨ Open AI Maker</a>
          </div>
        </div>
      `;
    }

    const count = filteredSubjects.length;
    const gridClasses = ['subject-grid'];
    if (!isSearch && count >= 3) {
      if (count % 2 === 1) gridClasses.push('is-bento-t2');
      if (count >= 5 && count % 3 === 2) gridClasses.push('is-bento-d3');
    }
    const ringCircumference = 2 * Math.PI * 11;
    return `
      <div class="${gridClasses.join(' ')}" data-card-count="${count}">
        ${filteredSubjects
          .map((s) => {
            const prog = countSubjectProgress(s.code, s.question_count || 0);
            const waUrl = buildWhatsAppShareUrl(s, 'answers');
            const yrsRange = formatYearsRange(s.years_covered);
            const dashOffset = ringCircumference * (1 - Math.max(0, Math.min(100, prog.pct)) / 100);
            return `
              <article class="subject-card" data-sem-accent="${escapeHtml(s.semester)}">
                <div class="subject-card-top">
                  <div style="display:flex; flex-wrap:wrap; gap:6px; align-items:center;">
                    <span class="code-pill">${escapeHtml(s.display_code || s.code)}</span>
                    ${s.paper_code ? `<span class="paper-code-tag">${escapeHtml(s.paper_code)}</span>` : ''}
                  </div>
                  <span class="ready-badge">🔥 Repeated Bank</span>
                </div>

                <div>
                  <h3>${escapeHtml(s.title)}</h3>
                  <div class="subject-meta-row" style="margin-top:6px;">
                    <span>${escapeHtml(s.course)} · Sem ${escapeHtml(s.semester)}</span>
                    ${yrsRange ? `<span>${escapeHtml(yrsRange)}</span>` : ''}
                    <span>${escapeHtml(s.question_count || 0)} Qs</span>
                    <span class="subject-card-marks">${escapeHtml(s.max_marks || 100)} Marks</span>
                  </div>
                </div>

                <div class="card-progress-row" aria-label="Revision progress">
                  <svg class="progress-ring" viewBox="0 0 28 28" aria-hidden="true">
                    <circle class="progress-ring-track" cx="14" cy="14" r="11"></circle>
                    <circle class="progress-ring-fill" cx="14" cy="14" r="11" stroke-dasharray="${ringCircumference.toFixed(2)}" stroke-dashoffset="${dashOffset.toFixed(2)}"></circle>
                  </svg>
                  <div class="card-progress-info">
                    <div class="mini-progress-label">
                      <span>${prog.doneCount > 0 ? 'Aapki Taiyari' : 'Start Revision'}</span>
                      <span>${prog.pct}% (${prog.doneCount}/${prog.total})</span>
                    </div>
                    <div class="progress-track">
                      <div class="progress-fill" style="width:${prog.pct}%"></div>
                    </div>
                  </div>
                </div>

                <div class="card-actions">
                  <a href="/subject/${encodeURIComponent(s.code)}/?view=paper" class="btn btn-secondary">
                    📄 Repeating Paper
                  </a>
                  <a href="/subject/${encodeURIComponent(s.code)}/" class="btn btn-primary">
                    💡 Solved Answers
                  </a>
                </div>
                <div class="card-share-row">
                  <a
                    href="${escapeHtml(waUrl)}"
                    target="_blank"
                    rel="noopener noreferrer"
                    class="btn btn-whatsapp btn-share-compact"
                    data-wa-share
                    data-share-type="subject_card"
                    data-share-label="${escapeHtml(s.display_code || s.code)}"
                    aria-label="Share ${escapeHtml(s.title)} on WhatsApp"
                  >
                    ${whatsAppIconSvg()}
                    <span>Share on WhatsApp</span>
                  </a>
                  <button
                    type="button"
                    class="btn btn-copy-link btn-share-compact"
                    data-copy-link="${escapeHtml(buildDirectSubjectUrl(s.code, 'answers'))}"
                    data-share-type="subject_card"
                    data-share-label="${escapeHtml(s.display_code || s.code)}"
                    data-copy-text="Copy link"
                    aria-label="Copy link to ${escapeHtml(s.title)}"
                  >
                    ${copyIconSvg()}
                    <span class="copy-label">Copy link</span>
                  </button>
                </div>
              </article>
            `;
          })
          .join('')}
      </div>
    `;
  }

  function whatsAppIconSvg() {
    return `<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12.04 2C6.58 2 2.13 6.45 2.13 11.91c0 1.75.46 3.45 1.32 4.95L2 22l5.25-1.38a9.86 9.86 0 0 0 4.79 1.22h.01c5.46 0 9.91-4.45 9.91-9.91 0-2.65-1.03-5.14-2.9-7.01A9.82 9.82 0 0 0 12.04 2Zm0 18.15h-.01a8.2 8.2 0 0 1-4.18-1.15l-.3-.18-3.12.82.83-3.04-.2-.31a8.22 8.22 0 0 1-1.26-4.38c0-4.54 3.7-8.24 8.24-8.24 2.2 0 4.27.86 5.82 2.42a8.18 8.18 0 0 1 2.41 5.83c0-4.54-3.7 8.23-8.23 8.23Zm4.52-6.16c-.25-.12-1.47-.72-1.7-.81-.23-.08-.39-.12-.56.12-.17.25-.64.81-.79.97-.14.17-.29.19-.54.06-.25-.12-1.05-.39-2-1.23-.74-.66-1.24-1.47-1.38-1.72-.14-.25-.02-.38.11-.5.11-.11.25-.29.37-.43.12-.14.17-.25.25-.41.08-.17.04-.31-.02-.43-.06-.12-.56-1.34-.77-1.84-.2-.48-.41-.42-.56-.43h-.48c-.17 0-.43.06-.66.31-.23.25-.87.85-.87 2.07 0 1.22.89 2.4 1.01 2.57.12.17 1.75 2.67 4.23 3.74.59.26 1.05.41 1.41.52.59.19 1.13.16 1.56.1.48-.07 1.47-.6 1.68-1.18.21-.58.21-1.07.14-1.18-.06-.11-.23-.17-.48-.29Z"/></svg>`;
  }

  function updateFilteredHomeResults(courses, subjects) {
    const q = state.searchQuery.trim().toLowerCase();
    const filtered = filterSubjects(subjects, q);

    const resultsTitle = document.getElementById('resultsTitle');
    const resultsMeta = document.getElementById('resultsMeta');
    const area = document.getElementById('subjectResultsArea');
    const clearBtn = document.getElementById('searchClearBtn');

    if (clearBtn) clearBtn.hidden = !state.searchQuery;
    if (resultsTitle) {
      resultsTitle.textContent = q
        ? `Search Results for “${state.searchQuery.trim()}”`
        : `${state.selectedCourse} — Semester ${state.selectedSemester}`;
    }
    if (resultsMeta) {
      resultsMeta.textContent = q
        ? `Searching across all ${subjects.length} subjects · ${filtered.length} found`
        : `${filtered.length} subject${filtered.length === 1 ? '' : 's'} available`;
    }
    if (area) {
      area.innerHTML = renderSubjectCardsMarkup(filtered, Boolean(q));
      bindEmptyStateButtons(courses, subjects);
      observeRevealCards(area);
    }
    const semShare = document.getElementById('semesterShareControls');
    if (semShare) {
      semShare.innerHTML = renderSemesterShareMarkup(state.selectedCourse, state.selectedSemester, filtered.length, Boolean(q));
    }
  }

  function bindEmptyStateButtons(courses, subjects) {
    const clearEmptyBtn = document.getElementById('clearEmptySearchBtn');
    if (clearEmptyBtn) {
      clearEmptyBtn.addEventListener('click', () => {
        if (state.searchDebounceTimer) {
          window.clearTimeout(state.searchDebounceTimer);
          state.searchDebounceTimer = null;
        }
        state.searchQuery = '';
        const input = document.getElementById('instantSearchInput');
        if (input) {
          input.value = '';
          input.focus();
        }
        updateFilteredHomeResults(courses, subjects);
      });
    }
  }

  function bindHomeEvents(courses, subjects) {
    const searchInput = document.getElementById('instantSearchInput');
    const clearBtn = document.getElementById('searchClearBtn');

    const scheduleSearch = () => {
      if (clearBtn) clearBtn.hidden = !state.searchQuery;
      if (state.searchDebounceTimer) window.clearTimeout(state.searchDebounceTimer);
      state.searchDebounceTimer = window.setTimeout(() => {
        state.searchDebounceTimer = null;
        updateFilteredHomeResults(courses, subjects);
      }, 200);
    };

    const flushSearch = () => {
      if (state.searchDebounceTimer) {
        window.clearTimeout(state.searchDebounceTimer);
        state.searchDebounceTimer = null;
      }
      updateFilteredHomeResults(courses, subjects);
    };

    if (searchInput) {
      searchInput.addEventListener('input', (e) => {
        state.searchQuery = e.target.value;
        scheduleSearch();
      });
      searchInput.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && state.searchQuery) {
          e.preventDefault();
          state.searchQuery = '';
          searchInput.value = '';
          flushSearch();
        } else if (e.key === 'Enter') {
          e.preventDefault();
          flushSearch();
        }
      });
    }
    if (clearBtn) {
      clearBtn.addEventListener('click', () => {
        state.searchQuery = '';
        if (searchInput) {
          searchInput.value = '';
          searchInput.focus();
        }
        flushSearch();
      });
    }

    document.querySelectorAll('[data-course-btn]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (state.searchDebounceTimer) {
          window.clearTimeout(state.searchDebounceTimer);
          state.searchDebounceTimer = null;
        }
        triggerHaptic(8);
        const courseId = btn.getAttribute('data-course-btn');
        if (courseId === state.selectedCourse && !state.searchQuery) {
          syncElasticPill(btn.closest('.course-grid'), btn, { animate: true });
          btn.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
          return;
        }
        state.selectedCourse = courseId;
        state.searchQuery = '';
        if (searchInput) searchInput.value = '';
        const meta = courses.find((c) => c.id === courseId);
        const sems = meta && Array.isArray(meta.semesters) ? meta.semesters : [];
        if (courseId === 'BALLB' && sems.includes(9)) state.selectedSemester = 9;
        else if (meta && meta.defaultSem && sems.includes(meta.defaultSem)) state.selectedSemester = meta.defaultSem;
        else if (sems.length) state.selectedSemester = sems[0];
        else state.selectedSemester = 1;

        // Keep course-grid DOM intact so the elastic pill visibly stretches & glides!
        const courseGrid = btn.closest('.course-grid');
        document.querySelectorAll('[data-course-btn]').forEach((b) => {
          const active = b.getAttribute('data-course-btn') === courseId;
          b.classList.toggle('active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        syncElasticPill(courseGrid, btn, { animate: true });
        if (courseGrid && courseGrid.scrollWidth > courseGrid.clientWidth) {
          btn.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
        }

        const fullNameEl = document.getElementById('courseFullName');
        if (fullNameEl && meta) fullNameEl.textContent = meta.name || meta.fullName || '';

        const semRow = document.getElementById('semesterChipsRow');
        if (semRow) {
          const prevSemLabel = semRow.parentElement ? semRow.parentElement.querySelector('.filter-label span:last-child') : null;
          if (prevSemLabel) prevSemLabel.textContent = sems.map((s) => `Sem ${s}`).join(' · ');
          semRow.innerHTML = sems
            .map((sem) => {
              const count = subjects.filter((s) => s.course === courseId && Number(s.semester) === Number(sem)).length;
              return `
                <button
                  type="button"
                  class="chip-btn ${Number(state.selectedSemester) === Number(sem) ? 'active' : ''}"
                  data-sem-btn="${escapeHtml(sem)}"
                  aria-pressed="${Number(state.selectedSemester) === Number(sem) ? 'true' : 'false'}"
                >Sem ${escapeHtml(sem)} (${count})</button>`;
            })
            .join('');
          bindSemesterChipEvents(semRow, courses, subjects, searchInput);
          const activeSemBtn = semRow.querySelector('.chip-btn.active');
          syncElasticPill(semRow, activeSemBtn, { animate: false });
          if (activeSemBtn) {
            activeSemBtn.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
          }
        }
        updateFilteredHomeResults(courses, subjects);
      });
    });

    const semRowEl = document.getElementById('semesterChipsRow');
    if (semRowEl) bindSemesterChipEvents(semRowEl, courses, subjects, searchInput);

    document.querySelectorAll('[data-placeholder-link]').forEach((link) => {
      const kind = link.getAttribute('data-placeholder-link');
      if (kind !== 'pack') return;
      link.addEventListener('click', () => {
        showToast('Opening placeholder Razorpay pack URL (update in app.js).');
      });
    });

    bindEmptyStateButtons(courses, subjects);
  }

  function bindSemesterChipEvents(semRow, courses, subjects, searchInput) {
    semRow.querySelectorAll('[data-sem-btn]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (state.searchDebounceTimer) {
          window.clearTimeout(state.searchDebounceTimer);
          state.searchDebounceTimer = null;
        }
        triggerHaptic(8);
        state.selectedSemester = Number(btn.getAttribute('data-sem-btn'));
        state.searchQuery = '';
        if (searchInput) searchInput.value = '';
        semRow.querySelectorAll('[data-sem-btn]').forEach((b) => {
          const active = Number(b.getAttribute('data-sem-btn')) === Number(state.selectedSemester);
          b.classList.toggle('active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        syncElasticPill(semRow, btn, { animate: true });
        btn.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', inline: 'center', block: 'nearest' });
        updateFilteredHomeResults(courses, subjects);
      });
    });
  }

  /* ------------------------------------------------------------------------
     Subject Route Loader (View B & View C) — 60ms shimmer delay + morph reveal
     ------------------------------------------------------------------------ */
  async function renderSubjectRoute(code, viewType) {
    let shimmerShown = false;
    const shimmerTimer = window.setTimeout(() => {
      shimmerShown = true;
      appEl.innerHTML = `
        <div class="container shimmer-wrap" style="padding:24px 0 48px;" role="status" aria-live="polite" aria-label="Loading ${escapeHtml(code)}">
          <div class="skeleton-card" style="margin-bottom:16px;">
            <div class="skeleton-line short"></div>
            <div class="skeleton-line title"></div>
            <div class="skeleton-line" style="width:60%;"></div>
          </div>
          <div class="skeleton-card" style="margin-bottom:14px;">
            <div class="skeleton-line short"></div>
            <div class="skeleton-line title"></div>
            <div class="skeleton-line block"></div>
          </div>
          <div class="skeleton-card">
            <div class="skeleton-line short"></div>
            <div class="skeleton-line title"></div>
            <div class="skeleton-line block"></div>
          </div>
        </div>
      `;
    }, 60);

    try {
      const subject = await loadSubject(code);
      window.clearTimeout(shimmerTimer);
      state.currentSubject = subject;
      const mount = () => {
        if (viewType === 'paper') renderRepeatingPaperView(subject);
        else renderSolvedAnswersView(subject);
        applyOriginMorph(appEl);
        window.scrollTo({ top: 0, behavior: 'auto' });
      };
      if (!shimmerShown && typeof document.startViewTransition === 'function' && !prefersReducedMotion() && state.lastTapOrigin) {
        document.startViewTransition(mount);
      } else {
        mount();
      }
    } catch (err) {
      window.clearTimeout(shimmerTimer);
      appEl.innerHTML = `
        <div class="container" style="padding-top:32px;">
          <div class="empty-state">
            <div class="empty-icon">⚠️</div>
            <h3>Subject Paper Not Found</h3>
            <p>${escapeHtml(err.message || 'Could not load this subject JSON file.')}</p>
            <div style="display:flex; gap:10px; justify-content:center; flex-wrap:wrap;">
              <a href="#/" class="btn btn-secondary">← Back to Subjects</a>
              <a href="#/ai-maker" class="btn btn-primary">✨ Generate with AI Maker</a>
            </div>
          </div>
        </div>
      `;
    }
  }

  /* ------------------------------------------------------------------------
     VIEW B: Solved Answers Study View
     ------------------------------------------------------------------------ */
  function renderSolvedAnswersView(subject) {
    updatePageSeo(buildSubjectSeo(subject, false));
    trackEvent('subject_view', {
      subject_code: subject.display_code || subject.code,
      course: subject.course,
      semester: subject.semester,
      view: 'answers'
    });
    const questions = Array.isArray(subject.questions) ? subject.questions : [];
    const prog = countSubjectProgress(subject.code, questions.length, questions);
    const waUrl = buildWhatsAppShareUrl(subject, 'answers');
    const directUrl = buildDirectSubjectUrl(subject.code, 'answers');
    const orderedSections = orderSectionsCBA(groupQuestionsIntoSections(subject));

    appEl.innerHTML = `
      <div class="breadcrumb-bar no-print">
        <div class="container breadcrumb-inner">
          <div class="subject-heading-group">
            <a href="#/" class="back-link" data-back-home data-back-course="${escapeHtml(subject.course)}" data-back-sem="${escapeHtml(subject.semester)}">← All Subjects (${escapeHtml(subject.course)} Sem ${escapeHtml(subject.semester)})</a>
            <h1>${escapeHtml(subject.display_code || subject.code)}${subject.paper_code ? ` (${escapeHtml(subject.paper_code)})` : ''} — ${escapeHtml(subject.title)}</h1>
          </div>
          <div class="header-quick-actions">
            <div class="comfort-toolbar" role="group" aria-label="Reading comfort controls">
              <button type="button" class="comfort-btn" data-font-delta="-0.08" aria-label="Decrease reading font size">A−</button>
              <span class="comfort-scale-label" data-font-scale-label>${Math.round((state.readerFontScale || 1) * 100)}%</span>
              <button type="button" class="comfort-btn" data-font-delta="0.08" aria-label="Increase reading font size">A+</button>
              <button type="button" class="comfort-btn ${state.zenMode ? 'active' : ''}" data-zen-toggle aria-pressed="${state.zenMode ? 'true' : 'false'}" title="Focus / Zen reading mode">◎ Focus</button>
            </div>
            <button
              type="button"
              class="btn-hindi-toggle ${state.showHindi ? 'active' : ''}"
              data-hindi-toggle
              aria-pressed="${state.showHindi ? 'true' : 'false'}"
            >अ हिंदी: ${state.showHindi ? 'ON' : 'OFF'}</button>
            <a href="#/subject/${encodeURIComponent(subject.code)}/paper" class="btn btn-secondary btn-sm">📄 Repeating Paper</a>
            <button type="button" class="btn btn-print btn-sm" id="printAnswersTopBtn">🖨️ Print A4 PDF</button>
            <button
              type="button"
              class="btn btn-copy-link btn-sm"
              data-copy-link="${escapeHtml(directUrl)}"
              data-share-type="subject_header"
              data-share-label="${escapeHtml(subject.display_code || subject.code)}"
              data-copy-text="Copy link"
              aria-label="Copy link to ${escapeHtml(subject.title)}"
            >${copyIconSvg()} <span class="copy-label">Copy link</span></button>
            <a href="${escapeHtml(waUrl)}" target="_blank" rel="noopener noreferrer" class="btn btn-whatsapp btn-sm" data-wa-share data-share-type="subject_header" data-share-label="${escapeHtml(subject.display_code || subject.code)}" aria-label="Share on WhatsApp">
              ${whatsAppIconSvg()}
            </a>
          </div>
        </div>
      </div>

      <!-- Mobile Sticky Controls -->
      <div class="mobile-study-bar no-print">
        <div class="container">
          <div class="mobile-bar-top">
            <div class="mobile-progress-wrap">
              <div class="mobile-progress-text">
                <span>Aapki Taiyari</span>
                <span data-progress-text>${prog.pct}% (${prog.doneCount}/${prog.total})</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill" data-progress-fill style="width:${prog.pct}%"></div>
              </div>
            </div>
          </div>
          <div class="mobile-bar-bottom">
            <button
              type="button"
              class="btn-onenight ${state.oneNightMode ? 'active' : ''}"
              data-onenight-toggle
              aria-pressed="${state.oneNightMode ? 'true' : 'false'}"
            >🔥 One-Night Mode</button>
            <div class="jump-tabs" role="navigation" aria-label="Jump to section">
              ${orderedSections
                .map((sec) => `<button type="button" class="jump-tab" data-jump-section="section-${escapeHtml(sec.id)}">${escapeHtml(sec.id)}</button>`)
                .join('')}
            </div>
          </div>
        </div>
      </div>

      <div class="container study-layout">
        <!-- Print-Only Header -->
        <div class="print-doc-header">
          <h1>CCSU Smart — ${escapeHtml(subject.display_code || subject.code)}: ${escapeHtml(subject.title)}</h1>
          <p>Chaudhary Charan Singh University, Meerut · ${escapeHtml(subject.course)} Sem ${escapeHtml(subject.semester)}${subject.paper_code ? ` · ${escapeHtml(subject.paper_code)}` : ''} · Max Marks: ${escapeHtml(subject.max_marks || 100)}</p>
        </div>

        <!-- Desktop Fixed Left Sidebar -->
        <aside class="study-sidebar no-print" aria-label="Question navigator and progress">
          <div class="sidebar-card">
            <div class="sidebar-progress">
              <div class="sidebar-progress-top">
                <span>Aapki Taiyari</span>
                <span data-progress-text>${prog.pct}%</span>
              </div>
              <div class="progress-track">
                <div class="progress-fill" data-progress-fill style="width:${prog.pct}%"></div>
              </div>
              <small style="display:block; margin-top:6px; color:var(--text-muted);" data-progress-sub>
                ${prog.doneCount} of ${prog.total} questions completed
              </small>
            </div>

            <button
              type="button"
              class="btn-onenight btn-block ${state.oneNightMode ? 'active' : ''}"
              data-onenight-toggle
              aria-pressed="${state.oneNightMode ? 'true' : 'false'}"
              style="justify-content:center; min-height:40px;"
            >🔥 One-Night Mode (Sure-Shot C)</button>

            <div class="lang-toggle lang-toggle-3" style="width:100%;" role="group" aria-label="Default answer language">
              <button type="button" class="lang-btn ${state.globalLang === 'en' ? 'active' : ''}" data-global-lang="en">English</button>
              <button type="button" class="lang-btn ${state.globalLang === 'hinglish' ? 'active' : ''}" data-global-lang="hinglish">2-Min</button>
              <button type="button" class="lang-btn ${state.globalLang === 'hi-full' ? 'active' : ''}" data-global-lang="hi-full">Full Hindi</button>
            </div>

            <div class="sidebar-voice-box" data-voice-wrapper hidden>
              <label for="sidebarVoiceSelect">Indian Voice (Listen)</label>
              <select
                id="sidebarVoiceSelect"
                class="voice-select"
                data-audio-voice
                data-voice-bucket="${(state.globalLang === 'hinglish' || state.globalLang === 'hi-full') ? 'hi' : 'en'}"
                aria-label="Choose Indian text-to-speech voice"
              ></select>
            </div>

            <button type="button" class="btn btn-print btn-sm btn-block" id="printAnswersSidebarBtn">🖨️ Download / Print A4 PDF</button>

            <nav aria-label="Sections and questions">
              ${orderedSections
                .map((sec) => {
                  const qs = state.oneNightMode
                    ? sec.id === 'C'
                      ? sec.questions.filter((q) => getBadgeMeta(q).isSureShot)
                      : []
                    : sec.questions;
                  if (!qs.length) return '';
                  return `
                    <div class="sidebar-section-group">
                      <div class="sidebar-section-title">Section ${escapeHtml(sec.id)} (${escapeHtml(sec.marksPerQuestion)} Marks)</div>
                      ${qs
                        .map((q) => {
                          const done = isQuestionDone(subject.code, q.id);
                          return `
                            <button
                              type="button"
                              class="sidebar-q-link ${done ? 'done' : ''}"
                              data-sidebar-q="${escapeHtml(q.id)}"
                            >
                              <span class="sidebar-q-status" aria-hidden="true">${done ? '✅' : '○'}</span>
                              <span class="sidebar-q-text"><strong>${escapeHtml(q.id)}.</strong> ${escapeHtml(q.question_en)}</span>
                            </button>
                          `;
                        })
                        .join('')}
                    </div>
                  `;
                })
                .join('')}
            </nav>
          </div>
        </aside>

        <!-- Main Reading Pane -->
        <div class="study-content" id="studyContentPane">
          ${renderStudySectionsMarkup(subject, orderedSections)}
        </div>
      </div>
    `;

    bindStudyViewEvents(subject);
  }

  function renderStudySectionsMarkup(subject, orderedSections) {
    let anyVisible = false;
    const banner = state.oneNightMode
      ? `
        <div class="onenight-banner no-print">
          <span>🔥 <strong>One-Night Mode Active:</strong> Showing ONLY Section C Sure-Shot questions.</span>
          <button type="button" class="btn btn-secondary btn-sm" data-onenight-toggle>Show All Sections</button>
        </div>`
      : '';

    const sectionsHtml = orderedSections
      .map((sec) => {
        const qs = state.oneNightMode
          ? sec.id === 'C'
            ? sec.questions.filter((q) => getBadgeMeta(q).isSureShot)
            : []
          : sec.questions;
        if (!qs.length) return '';
        anyVisible = true;
        return `
          <section class="study-section" id="section-${escapeHtml(sec.id)}">
            <div class="study-section-header" data-sec="${escapeHtml(sec.id)}">
              <h2>${escapeHtml(sec.title)}</h2>
              <span>${escapeHtml(sec.attemptInstruction)}</span>
            </div>
            ${qs.map((q) => renderQuestionCardMarkup(subject, q)).join('')}
          </section>
        `;
      })
      .join('');

    if (!anyVisible) {
      return `
        ${banner}
        <div class="empty-state">
          <div class="empty-icon">⚡</div>
          <h3>No Section C Sure-Shot (4x+) questions in ${escapeHtml(subject.display_code || subject.code)}</h3>
          <p>This paper's top repeated Section C questions are marked <strong>⚡ High Chance</strong> (2–3x repeated). Turn off One-Night Mode to view all Section C, B, and A questions.</p>
          <button type="button" class="btn btn-primary" data-onenight-toggle>Show All Sections</button>
        </div>
      `;
    }

    return banner + sectionsHtml;
  }

  function renderQuestionCardMarkup(subject, q, isPreview = false) {
    const badge = getBadgeMeta(q);
    const done = !isPreview && isQuestionDone(subject.code, q.id);
    const langMode = getQuestionLang(q.id);
    const isSpeaking = state.speech.activeQId === q.id;
    const yearsText = Array.isArray(q.years) && q.years.length ? q.years.join(', ') : '';

    return `
      <article
        class="question-card ${done ? 'is-done' : ''} ${isSpeaking ? 'is-speaking' : ''}"
        id="q-${escapeHtml(q.id)}"
        data-question-card="${escapeHtml(q.id)}"
      >
        <div class="q-badges">
          <span class="sec-pill" data-sec="${escapeHtml(q.section)}">Sec ${escapeHtml(q.section)}</span>
          <span class="heat-badge ${badge.cls}">${badge.icon} ${escapeHtml(badge.label)}</span>
          ${yearsText ? `<span class="years-badge">Years: ${escapeHtml(yearsText)}</span>` : ''}
          <span class="marks-badge">${escapeHtml(q.marks)} Marks</span>
        </div>

        <h3 class="q-title">${escapeHtml(q.id)}. ${escapeHtml(q.question_en)}</h3>
        ${
          state.showHindi && q.question_hi
            ? `<p class="q-hi-subtitle" lang="hi">${escapeHtml(q.question_hi)}</p>`
            : '<div style="height:8px;"></div>'
        }

        <div class="q-controls no-print">
          <div class="lang-toggle lang-toggle-card" role="group" aria-label="Answer mode toggle">
            <button
              type="button"
              class="lang-btn ${langMode === 'en' ? 'active' : ''}"
              data-lang-toggle="${escapeHtml(q.id)}"
              data-lang-val="en"
              aria-pressed="${langMode === 'en' ? 'true' : 'false'}"
            >Exam-Ready English</button>
            <button
              type="button"
              class="lang-btn ${langMode === 'hinglish' ? 'active' : ''}"
              data-lang-toggle="${escapeHtml(q.id)}"
              data-lang-val="hinglish"
              aria-pressed="${langMode === 'hinglish' ? 'true' : 'false'}"
            >2-Min Quick Summary</button>
            <button
              type="button"
              class="lang-btn ${langMode === 'hi-full' ? 'active' : ''}"
              data-lang-toggle="${escapeHtml(q.id)}"
              data-lang-val="hi-full"
              aria-pressed="${langMode === 'hi-full' ? 'true' : 'false'}"
            >Full Detailed Hindi Explanation</button>
          </div>

          <div class="audio-controls" aria-label="Audio revision controls">
            <button
              type="button"
              class="audio-btn primary-audio ${isSpeaking && !state.speech.paused ? 'is-playing' : ''}"
              data-audio-action="play"
              data-q-id="${escapeHtml(q.id)}"
            >${isSpeaking && !state.speech.paused ? 'Playing…' : isSpeaking && state.speech.paused ? '▶ Resume' : '🔊 Listen / Suno'}</button>
            <button
              type="button"
              class="audio-btn"
              data-audio-action="pause"
              data-q-id="${escapeHtml(q.id)}"
              ${!isSpeaking || state.speech.paused ? 'disabled' : ''}
              aria-label="Pause audio"
            >⏸</button>
            <button
              type="button"
              class="audio-btn"
              data-audio-action="stop"
              data-q-id="${escapeHtml(q.id)}"
              ${!isSpeaking ? 'disabled' : ''}
              aria-label="Stop audio"
            >⏹</button>
            <select
              class="speed-select"
              data-audio-speed="${escapeHtml(q.id)}"
              aria-label="Playback speed"
            >
              <option value="0.75" ${state.speech.rate === 0.75 ? 'selected' : ''}>0.75x</option>
              <option value="1" ${state.speech.rate === 1 ? 'selected' : ''}>1x</option>
              <option value="1.25" ${state.speech.rate === 1.25 ? 'selected' : ''}>1.25x</option>
              <option value="1.5" ${state.speech.rate === 1.5 ? 'selected' : ''}>1.5x</option>
            </select>
            <span data-voice-wrapper hidden>
              <select
                class="voice-select"
                data-audio-voice
                data-voice-bucket="${(langMode === 'hinglish' || langMode === 'hi-full') ? 'hi' : 'en'}"
                aria-label="Indian voice selector"
              ></select>
            </span>
          </div>
        </div>

        <div class="answer-body" data-answer-body="${escapeHtml(q.id)}">
          ${renderAnswerForMode(subject, q, langMode)}
        </div>

        ${
          !isPreview
            ? `
            <div class="q-footer no-print">
              <label class="done-check ${done ? 'checked' : ''}" data-done-label="${escapeHtml(q.id)}">
                <input
                  type="checkbox"
                  data-done-checkbox="${escapeHtml(q.id)}"
                  ${done ? 'checked' : ''}
                />
                <span>${done ? '✅ Padh Liya (Done)' : '⬜ Padh Liya'}</span>
              </label>
              <span style="font-size:0.78rem; color:var(--text-muted);">Saved offline on your device</span>
            </div>`
            : ''
        }
      </article>
    `;
  }

  function renderAnswerForMode(subject, q, langMode) {
    if (langMode === 'hi-full') {
      const fullHi = q.explanation_hi_full;
      if (!hasContent(fullHi)) {
        return `
          <div class="answer-coming-soon">
            <div class="coming-soon-row">
              <span class="coming-soon-icon" aria-hidden="true">🎓</span>
              <p>Full detailed Hindi lecture explanation is being added soon for this subject. Meanwhile, read <strong>2-Min Quick Summary</strong> or <strong>Exam-Ready English</strong>.</p>
            </div>
          </div>
        `;
      }
      return `<div class="hinglish-panel hi-full-panel"><div class="answer-block-label">🎓 Full Detailed Hindi / Hinglish Explanation</div>${renderFormattedText(fullHi)}</div>`;
    }

    const val = langMode === 'hinglish' ? q.answer_hinglish : q.answer_en;
    if (!hasContent(val)) {
      return `
        <div class="answer-coming-soon">
          <div class="coming-soon-row">
            <span class="coming-soon-icon" aria-hidden="true">📝</span>
            <p>Exam-ready solved answer coming soon — use <strong>✨ AI Maker</strong> to generate instantly</p>
          </div>
          <a href="${escapeHtml(buildAiMakerPrefillUrl(subject))}" class="btn btn-secondary btn-sm no-print">✨ Generate with AI Maker</a>
        </div>
      `;
    }

    if (typeof val === 'string') {
      return langMode === 'hinglish'
        ? `<div class="hinglish-panel"><div class="answer-block-label">⚡ 2-Min Quick Summary (Hinglish)</div>${renderFormattedText(val)}</div>`
        : `<div class="answer-rich-text"><div class="answer-block-label">📘 Exam-Ready English Answer</div>${renderFormattedText(val)}</div>`;
    }

    return langMode === 'hinglish' ? renderHinglishObject(val) : renderEnglishObject(val);
  }

  function renderFormattedText(text) {
    const paragraphs = String(text)
      .split(/\n{2,}/)
      .map((p) => p.trim())
      .filter(Boolean);
    return paragraphs
      .map((p) => {
        const plainHead = p.replace(/\*/g, '').slice(0, 72).toLowerCase();
        const safe = escapeHtml(p)
          .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
          .replace(/(?<!\*)\*([^*\n]{1,140}?)\*(?!\*)/g, '<em>$1</em>')
          .replace(/\n/g, '<br />');
        if (/(statutory provision|sections?\s*\/\s*articles?|dual citation|constitutional framework|relevant sections?|key sections?)/i.test(plainHead)) {
          return `<div class="notion-callout is-statute"><p>${safe}</p></div>`;
        }
        if (/(landmark case|case laws?|decided cases?|judicial pronouncement)/i.test(plainHead)) {
          return `<div class="notion-callout is-case"><p>${safe}</p></div>`;
        }
        if (/(exam\s*(hall\s*)?tip|exam presentation|memory hook)/i.test(plainHead)) {
          return `<div class="notion-callout is-tip"><p>${safe}</p></div>`;
        }
        return `<p>${safe}</p>`;
      })
      .join('');
  }

  function renderEnglishObject(ans) {
    const headings = Array.isArray(ans.headings) ? ans.headings : [];
    const cases = Array.isArray(ans.caseLaws) ? ans.caseLaws : [];
    return `
      <div class="answer-block-label">📘 Exam-Ready English Answer (Structured Blueprint)</div>
      ${ans.introduction ? `<p class="answer-intro"><strong>Introduction:</strong> ${escapeHtml(ans.introduction)}</p>` : ''}
      ${headings
        .map(
          (h) => `
          <div class="answer-heading-block">
            <h4>${escapeHtml(h.title)}</h4>
            ${
              Array.isArray(h.points) && h.points.length
                ? `<ul>${h.points.map((pt) => `<li>${escapeHtml(pt)}</li>`).join('')}</ul>`
                : ''
            }
          </div>`
        )
        .join('')}
      ${
        cases.length
          ? `
          <div class="case-law-box">
            <h4>⚖️ Landmark Case Laws / Examples</h4>
            ${cases.map((c) => `<div class="case-law-item"><strong>${escapeHtml(c.name)}:</strong> ${escapeHtml(c.holding)}</div>`).join('')}
          </div>`
          : ''
      }
      ${ans.conclusion ? `<div class="conclusion-box"><strong>Conclusion:</strong> ${escapeHtml(ans.conclusion)}</div>` : ''}
    `;
  }

  function renderHinglishObject(h) {
    const points = Array.isArray(h.keyPoints) ? h.keyPoints : [];
    return `
      <div class="hinglish-panel">
        <div class="answer-block-label">⚡ 2-Minute Hinglish Explanation</div>
        ${h.summary ? `<p class="hinglish-summary">${escapeHtml(h.summary)}</p>` : ''}
        ${points.length ? `<ul class="hinglish-points">${points.map((pt) => `<li>${escapeHtml(pt)}</li>`).join('')}</ul>` : ''}
        ${
          h.memoryHook || h.examTip
            ? `
            <div class="hinglish-callouts">
              ${h.memoryHook ? `<div class="callout-chip"><strong>🧠 Memory Hook:</strong> ${escapeHtml(h.memoryHook)}</div>` : ''}
              ${h.examTip ? `<div class="callout-chip"><strong>🎯 Exam Tip:</strong> ${escapeHtml(h.examTip)}</div>` : ''}
            </div>`
            : ''
        }
      </div>
    `;
  }

  function refreshStudyProgressUI(subject) {
    const questions = Array.isArray(subject.questions) ? subject.questions : [];
    const prog = countSubjectProgress(subject.code, questions.length, questions);

    document.querySelectorAll('[data-progress-text]').forEach((el) => {
      el.textContent = el.closest('.sidebar-progress')
        ? `${prog.pct}%`
        : `${prog.pct}% (${prog.doneCount}/${prog.total})`;
    });
    document.querySelectorAll('[data-progress-fill]').forEach((el) => {
      el.style.width = `${prog.pct}%`;
    });
    document.querySelectorAll('[data-progress-sub]').forEach((el) => {
      el.textContent = `${prog.doneCount} of ${prog.total} questions completed`;
    });

    questions.forEach((q) => {
      const done = isQuestionDone(subject.code, q.id);
      const sideBtn = document.querySelector(`[data-sidebar-q="${CSS.escape(q.id)}"]`);
      if (sideBtn) {
        sideBtn.classList.toggle('done', done);
        const st = sideBtn.querySelector('.sidebar-q-status');
        if (st) st.textContent = done ? '✅' : '○';
      }
    });
  }

  function bindStudyCardInteractions(container, subject) {
    container.querySelectorAll('[data-lang-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const qId = btn.getAttribute('data-lang-toggle');
        const val = btn.getAttribute('data-lang-val');
        state.langModeByQ.set(qId, val);

        const qObj = findQuestionById(subject, qId);
        if (!qObj) return;
        if (state.speech.activeQId === qId) stopSpeech(true);

        const card = container.querySelector(`[data-question-card="${CSS.escape(qId)}"]`);
        if (!card) return;
        card.querySelectorAll(`[data-lang-toggle="${CSS.escape(qId)}"]`).forEach((b) => {
          const active = b.getAttribute('data-lang-val') === val;
          b.classList.toggle('active', active);
          b.setAttribute('aria-pressed', active ? 'true' : 'false');
        });
        const body = card.querySelector(`[data-answer-body="${CSS.escape(qId)}"]`);
        if (body) {
          body.innerHTML = renderAnswerForMode(subject, qObj, val);
          body.classList.remove('answer-handoff');
          void body.offsetWidth;
          body.classList.add('answer-handoff');
        }
        syncTabGlide(card.querySelector('.lang-toggle'));
        const cardVoice = card.querySelector('[data-audio-voice]');
        if (cardVoice) {
          cardVoice.setAttribute('data-voice-bucket', (val === 'hinglish' || val === 'hi-full') ? 'hi' : 'en');
          refreshVoiceSelectors();
        }
      });
    });

    // Tap-to-play on any word inside the answer container
    container.querySelectorAll('[data-answer-body]').forEach((body) => {
      body.addEventListener('click', (e) => {
        const wordEl = e.target.closest('.tts-word');
        if (!wordEl) return;
        const sel = window.getSelection ? window.getSelection().toString().trim() : '';
        if (sel) return;
        const card = body.closest('[data-question-card]');
        if (!card) return;
        const qId = card.getAttribute('data-question-card');
        const qObj = findQuestionById(subject, qId);
        if (!qObj) return;
        const idx = Number(wordEl.getAttribute('data-word-idx')) || 0;
        if (state.speech.activeQId === qId && state.speech.words.length) {
          jumpTtsToWord(idx, true);
        } else {
          playQuestionAudio(qObj, getQuestionLang(qId), idx);
        }
      });
    });

    container.querySelectorAll('[data-audio-action]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const action = btn.getAttribute('data-audio-action');
        const qId = btn.getAttribute('data-q-id');
        const qObj = findQuestionById(subject, qId);
        if (!qObj) return;

        if (action === 'play') {
          if (state.speech.activeQId === qId && state.speech.paused) resumeQuestionAudio();
          else playQuestionAudio(qObj, getQuestionLang(qId), 0);
        } else if (action === 'pause') pauseQuestionAudio(qId);
        else if (action === 'stop') stopSpeech(true);
      });
    });

    container.querySelectorAll('[data-audio-speed]').forEach((sel) => {
      sel.addEventListener('change', (e) => {
        const newRate = parseFloat(e.target.value) || 1.0;
        state.speech.rate = newRate;
        document.querySelectorAll('[data-audio-speed]').forEach((other) => {
          other.value = String(newRate);
        });
        const qId = sel.getAttribute('data-audio-speed');
        if (state.speech.activeQId === qId && state.speech.words.length && !state.speech.paused) {
          speakFromWord(state.speech.currentWordIdx);
        }
        updateMiniPlayerUI();
      });
    });

    container.querySelectorAll('[data-audio-voice]').forEach((sel) => {
      sel.addEventListener('change', () => handleVoiceSelection(sel));
    });
    refreshVoiceSelectors();
    // Pre-wrap answer words lazily on idle or right after mount for instant Tap-to-Play
    container.querySelectorAll('[data-question-card]').forEach((card) => {
      prepareTtsDom(card);
    });
    syncAllTabGlides();

    container.querySelectorAll('[data-done-checkbox]').forEach((cb) => {
      cb.addEventListener('change', (e) => {
        const qId = cb.getAttribute('data-done-checkbox');
        const checked = e.target.checked;
        setQuestionDone(subject.code, qId, checked);

        const card = container.querySelector(`[data-question-card="${CSS.escape(qId)}"]`);
        if (card) card.classList.toggle('is-done', checked);

        const label = container.querySelector(`[data-done-label="${CSS.escape(qId)}"]`);
        if (label) {
          label.classList.toggle('checked', checked);
          const span = label.querySelector('span');
          if (span) span.textContent = checked ? '✅ Padh Liya (Done)' : '⬜ Padh Liya';
          if (checked) {
            label.classList.remove('just-popped');
            void label.offsetWidth;
            label.classList.add('just-popped');
            spawnConfettiBurst(label);
          }
        }
        refreshStudyProgressUI(subject);

        showToast(checked ? `Marked ${qId} as Done ✓` : `Unmarked ${qId}`, {
          durationMs: 5000,
          actionLabel: 'Undo',
          onAction: () => {
            setQuestionDone(subject.code, qId, !checked);
            cb.checked = !checked;
            if (card) card.classList.toggle('is-done', !checked);
            if (label) {
              label.classList.toggle('checked', !checked);
              const sp = label.querySelector('span');
              if (sp) sp.textContent = !checked ? '✅ Padh Liya (Done)' : '⬜ Padh Liya';
            }
            refreshStudyProgressUI(subject);
          }
        });
      });
    });
  }

  function bindStudyViewEvents(subject) {
    const topPrint = document.getElementById('printAnswersTopBtn');
    const sidePrint = document.getElementById('printAnswersSidebarBtn');
    if (topPrint) topPrint.addEventListener('click', () => window.print());
    if (sidePrint) sidePrint.addEventListener('click', () => window.print());

    document.querySelectorAll('[data-hindi-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        saveShowHindi(!state.showHindi);
        renderSolvedAnswersView(subject);
      });
    });

    document.querySelectorAll('[data-onenight-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.oneNightMode = !state.oneNightMode;
        renderSolvedAnswersView(subject);
        showToast(
          state.oneNightMode
            ? '🔥 One-Night Mode ON — Sure-Shot Section C only!'
            : 'Showing all sections (C, B & A).'
        );
      });
    });

    document.querySelectorAll('[data-global-lang]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.globalLang = btn.getAttribute('data-global-lang');
        state.langModeByQ.clear();
        stopSpeech(false);
        renderSolvedAnswersView(subject);
      });
    });

    document.querySelectorAll('[data-jump-section]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const targetId = btn.getAttribute('data-jump-section');
        if (state.oneNightMode && targetId !== 'section-C') {
          state.oneNightMode = false;
          renderSolvedAnswersView(subject);
          window.requestAnimationFrame(() => {
            const el = document.getElementById(targetId);
            if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
          });
          return;
        }
        const el = document.getElementById(targetId);
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        document.querySelectorAll('[data-jump-section]').forEach((t) => {
          t.classList.toggle('active', t === btn);
        });
      });
    });

    document.querySelectorAll('[data-sidebar-q]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const qId = btn.getAttribute('data-sidebar-q');
        const el = document.getElementById(`q-${qId}`);
        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
      });
    });

    const sidebarVoice = document.getElementById('sidebarVoiceSelect');
    if (sidebarVoice) {
      sidebarVoice.addEventListener('change', () => handleVoiceSelection(sidebarVoice));
    }

    const contentPane = document.getElementById('studyContentPane');
    if (contentPane) {
      bindStudyCardInteractions(contentPane, subject);
      observeRevealCards(contentPane);
    }
    refreshVoiceSelectors();
    applyFontScale(state.readerFontScale);
    document.body.classList.toggle('zen-mode', Boolean(state.zenMode));

    document.querySelectorAll('[data-font-delta]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const delta = parseFloat(btn.getAttribute('data-font-delta')) || 0;
        applyFontScale((state.readerFontScale || 1) + delta);
      });
    });

    document.querySelectorAll('[data-zen-toggle]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.zenMode = !state.zenMode;
        document.body.classList.toggle('zen-mode', state.zenMode);
        document.querySelectorAll('[data-zen-toggle]').forEach((b) => {
          b.classList.toggle('active', state.zenMode);
          b.setAttribute('aria-pressed', state.zenMode ? 'true' : 'false');
        });
        showToast(state.zenMode ? 'Focus / Zen Reading Mode ON' : 'Focus Mode OFF');
      });
    });
  }

  /* ------------------------------------------------------------------------
     VIEW C: Official CCSU Repeating Paper View
     ------------------------------------------------------------------------ */
  function renderOfficialPaperMarkup(subject) {
    const maxMarks = Number(subject.max_marks) || 100;
    const years = Array.isArray(subject.years_covered) ? subject.years_covered : [];
    const yearsRange = formatYearsRange(years) || '2021–2025';
    const sections = orderSectionsABC(groupQuestionsIntoSections(subject));

    return `
      <article class="a4-paper" id="printableExamPaper">
        <div class="paper-top-strip">
          <span>Code: <strong>${escapeHtml(subject.display_code || subject.code)}</strong>${subject.paper_code ? ` · ${escapeHtml(subject.paper_code)}` : ''}</span>
          <span>Analysis: ${escapeHtml(yearsRange)}</span>
          <div class="roll-box" aria-label="Roll Number box">
            <span>Roll No.</span>
            <div class="roll-cells" aria-hidden="true">
              <span></span><span></span><span></span><span></span><span></span><span></span><span></span><span></span>
            </div>
          </div>
        </div>

        <header class="paper-header-center">
          <h2 class="paper-uni">Chaudhary Charan Singh University, Meerut</h2>
          <p class="paper-exam-label">${escapeHtml(subject.course)} — Semester ${escapeHtml(subject.semester)} Examination</p>
          <p class="paper-subject-title">${escapeHtml(subject.title)}</p>
          <p style="margin:0; font-size:0.86rem; font-family:var(--font-sans);"><em>CCSU Smart Most-Repeating Question Paper Blueprint</em></p>
          <div class="paper-meta-line">
            <span>Time: 3 Hours</span>
            <span>Paper Code: ${escapeHtml(subject.paper_code || subject.code)}</span>
            <span>Maximum Marks: ${escapeHtml(maxMarks)}</span>
          </div>
        </header>

        <p class="paper-general-note">
          <strong>Combined Repeated Question Bank:</strong> Includes every question that appeared 2 or more times across analyzed past university examinations${years.length ? ` (${escapeHtml(years.join(', '))})` : ''} with no artificial per-section cap. Frequency badges show exact appearance years.
        </p>

        ${sections
          .map(
            (sec) => `
            <section class="paper-section">
              <h3 class="paper-section-title">${escapeHtml(sec.title)}</h3>
              <p class="paper-section-note">${escapeHtml(sec.attemptInstruction)}</p>
              ${sec.questions
                .map((q) => {
                  const badge = getBadgeMeta(q);
                  const freqTag = q.repeat_count ? `${q.repeat_count}x Repeated` : badge.shortLabel;
                  const yearsList = Array.isArray(q.years) && q.years.length ? q.years.join(', ') : '';
                  return `
                    <div class="paper-q-row">
                      <div class="paper-q-num">${escapeHtml(q.id)}.</div>
                      <div>
                        <div>${escapeHtml(q.question_en)}</div>
                        ${
                          state.showHindi && q.question_hi
                            ? `<div class="paper-q-hi" lang="hi">${escapeHtml(q.question_hi)}</div>`
                            : ''
                        }
                        <div class="paper-q-freq">
                          <span class="paper-tag">${badge.icon} ${escapeHtml(badge.shortLabel)} · ${escapeHtml(freqTag)}</span>
                          ${yearsList ? `<span class="paper-tag">Years: ${escapeHtml(yearsList)}</span>` : ''}
                        </div>
                      </div>
                      <div class="paper-q-marks">[${escapeHtml(q.marks)} Marks]</div>
                    </div>
                  `;
                })
                .join('')}
            </section>`
          )
          .join('')}

        <div class="paper-end-marker">— END OF REPEATING PAPER · CCSU SMART —</div>
      </article>
    `;
  }

  function renderRepeatingPaperView(subject) {
    updatePageSeo(buildSubjectSeo(subject, true));
    trackEvent('subject_view', {
      subject_code: subject.display_code || subject.code,
      course: subject.course,
      semester: subject.semester,
      view: 'paper'
    });
    const waUrl = buildWhatsAppShareUrl(subject, 'paper');
    const directUrl = buildDirectSubjectUrl(subject.code, 'paper');

    appEl.innerHTML = `
      <div class="breadcrumb-bar no-print">
        <div class="container breadcrumb-inner">
          <div class="subject-heading-group">
            <a href="#/" class="back-link" data-back-home data-back-course="${escapeHtml(subject.course)}" data-back-sem="${escapeHtml(subject.semester)}">← All Subjects (${escapeHtml(subject.course)} Sem ${escapeHtml(subject.semester)})</a>
            <h1>${escapeHtml(subject.display_code || subject.code)} — Repeating Paper Blueprint</h1>
          </div>
          <div class="header-quick-actions">
            <div class="comfort-toolbar" role="group" aria-label="Reading comfort controls">
              <button type="button" class="comfort-btn" data-font-delta="-0.08" aria-label="Decrease reading font size">A−</button>
              <span class="comfort-scale-label" data-font-scale-label>${Math.round((state.readerFontScale || 1) * 100)}%</span>
              <button type="button" class="comfort-btn" data-font-delta="0.08" aria-label="Increase reading font size">A+</button>
              <button type="button" class="comfort-btn ${state.zenMode ? 'active' : ''}" data-zen-toggle aria-pressed="${state.zenMode ? 'true' : 'false'}" title="Focus / Zen reading mode">◎ Focus</button>
            </div>
            <button
              type="button"
              class="btn-hindi-toggle ${state.showHindi ? 'active' : ''}"
              id="paperHindiToggleBtn"
              aria-pressed="${state.showHindi ? 'true' : 'false'}"
            >अ हिंदी: ${state.showHindi ? 'ON' : 'OFF'}</button>
            <a href="#/subject/${encodeURIComponent(subject.code)}/answers" class="btn btn-secondary btn-sm">💡 Solved Answers</a>
            <button type="button" class="btn btn-print btn-sm" id="printPaperBtn">🖨️ Download / Print Clean PDF</button>
            <button
              type="button"
              class="btn btn-copy-link btn-sm"
              data-copy-link="${escapeHtml(directUrl)}"
              data-share-type="paper_header"
              data-share-label="${escapeHtml(subject.display_code || subject.code)}"
              data-copy-text="Copy link"
              aria-label="Copy link to repeating paper"
            >${copyIconSvg()} <span class="copy-label">Copy link</span></button>
            <a href="${escapeHtml(waUrl)}" target="_blank" rel="noopener noreferrer" class="btn btn-whatsapp btn-sm" data-wa-share data-share-type="paper_header" data-share-label="${escapeHtml(subject.display_code || subject.code)}" aria-label="Share paper on WhatsApp">
              ${whatsAppIconSvg()}
            </a>
          </div>
        </div>
      </div>

      <div class="container">
        <div class="paper-toolbar no-print">
          <span style="font-size:0.86rem; color:var(--text-secondary);">
            💡 Tip: In the print dialog, choose <strong>“Save as PDF”</strong> and Paper Size <strong>A4</strong> for a crisp clean sheet.
          </span>
        </div>

        ${renderOfficialPaperMarkup(subject)}
      </div>
    `;

    const printBtn = document.getElementById('printPaperBtn');
    if (printBtn) printBtn.addEventListener('click', () => window.print());

    const hiBtn = document.getElementById('paperHindiToggleBtn');
    if (hiBtn) {
      hiBtn.addEventListener('click', () => {
        saveShowHindi(!state.showHindi);
        renderRepeatingPaperView(subject);
      });
    }
  }

  /* ------------------------------------------------------------------------
     VIEW D: AI Exam Maker (Unlisted Subjects / Instant Answers Generator)
     ------------------------------------------------------------------------ */
  function renderAiMakerView(params = new URLSearchParams()) {
    updatePageSeo({
      title: 'AI Exam Maker — CCSU Smart',
      description: 'Upload past-year CCSU PDF or image question papers to generate repeating papers and English & Hinglish solved answers using Gemini 2.5 Flash.',
      canonicalUrl: `${SITE_BASE_URL}/#/ai-maker`
    });
    const preCourse = params.get('course') || 'BALLB';
    const preSem = Number(params.get('sem') || 9);
    const preCode = params.get('code') || '';
    const preTitle = params.get('title') || '';
    const courseOptions = getDisplayCourses(state.catalog);
    const semesters = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10];

    appEl.innerHTML = `
      <div class="container ai-shell">
        <div class="ai-hero-card">
          <a href="#/" style="color:#c7d2fe; font-size:0.84rem; font-weight:700; display:inline-block; margin-bottom:8px;">← Back to Subjects</a>
          <h1>✨ AI Exam Maker (Generate Solved Answers &amp; Papers)</h1>
          <p>Upload 3–5 past-year PDF or image question papers. Gemini 2.5 Flash extracts repeating English + Hindi questions, writes Exam-Ready English &amp; 2-Minute Hinglish answers, and outputs clean CCSU Smart JSON.</p>
        </div>

        <form class="ai-form-card" id="aiMakerForm" novalidate>
          <div class="form-grid">
            <div class="field">
              <label for="aiCourse">Course</label>
              <select id="aiCourse" name="course">
                ${courseOptions
                  .map(
                    (c) =>
                      `<option value="${escapeHtml(c.id)}" ${c.id === preCourse ? 'selected' : ''}>${escapeHtml(c.id)} — ${escapeHtml(c.name || c.fullName || c.id)}</option>`
                  )
                  .join('')}
              </select>
            </div>
            <div class="field">
              <label for="aiSemester">Semester</label>
              <select id="aiSemester" name="semester">
                ${semesters.map((n) => `<option value="${n}" ${n === preSem ? 'selected' : ''}>Semester ${n}</option>`).join('')}
              </select>
            </div>
            <div class="field">
              <label for="aiPaperCode">Subject Code</label>
              <input id="aiPaperCode" name="code" type="text" placeholder="e.g., BL-9002" value="${escapeHtml(preCode)}" required />
            </div>
            <div class="field">
              <label for="aiSubjectTitle">Subject Title</label>
              <input id="aiSubjectTitle" name="title" type="text" placeholder="e.g., Civil Procedure Code and Limitation Act" value="${escapeHtml(preTitle)}" required />
            </div>
          </div>

          <div class="field" style="margin-bottom:16px;">
            <label for="aiApiKey">Gemini API Key (Used directly in browser — never stored on a server)</label>
            <div class="key-input-row">
              <input
                id="aiApiKey"
                type="password"
                placeholder="AIza..."
                value="${escapeHtml(state.aiApiKey)}"
                autocomplete="off"
                spellcheck="false"
                required
              />
              <button type="button" class="btn btn-secondary btn-sm" id="toggleKeyVisBtn" style="white-space:nowrap;">Show</button>
            </div>
            <label class="remember-row">
              <input type="checkbox" id="aiRememberTab" ${state.aiRememberTab ? 'checked' : ''} />
              <span>Keep key for this browser tab only (clears automatically when tab closes)</span>
            </label>
            <p class="key-note">🔒 Sent only to Google’s official Gemini API (<code>generativelanguage.googleapis.com</code>) from your browser. Never hardcoded in code.</p>
          </div>

          <div class="field" style="margin-bottom:16px;">
            <label for="aiFileInput">Past-Year Question Papers (3–5 PDF/PNG/JPG files recommended)</label>
            <div class="dropzone" id="aiDropzone" role="button" tabindex="0" aria-label="Upload past year PDF or image files">
              <div class="dropzone-icon" aria-hidden="true">📂</div>
              <p style="margin:0 0 4px; font-weight:700;">Tap to select or drag &amp; drop PDF / image files</p>
              <p style="margin:0; font-size:0.82rem; color:var(--text-muted);">Supports .pdf, .png, .jpg, .jpeg, .webp · Max 5 files (keep total under ~18 MB for browser upload)</p>
              <input id="aiFileInput" type="file" accept=".pdf,image/png,image/jpeg,image/webp" multiple hidden />
            </div>
            <div class="file-list" id="aiFileList">
              ${renderAiFileChips()}
            </div>
          </div>

          <div style="display:flex; flex-wrap:wrap; gap:10px;">
            <button type="submit" class="btn btn-primary" id="aiGenerateBtn">
              ✨ Generate Repeating Paper &amp; Solved Answers
            </button>
            <button type="button" class="btn btn-ghost" id="aiResetBtn">Reset</button>
          </div>

          <div id="aiStatusContainer">
            ${renderAiStatusMarkup()}
          </div>
        </form>

        <div id="aiPreviewContainer">
          ${state.aiResult ? renderAiPreviewMarkup(state.aiResult) : ''}
        </div>
      </div>
    `;

    bindAiMakerEvents();
  }

  function renderAiFileChips() {
    if (!state.aiFiles.length) return '';
    return state.aiFiles
      .map(
        (file, idx) => `
        <span class="file-chip">
          <span>${file.type === 'application/pdf' ? '📄' : '🖼️'} ${escapeHtml(file.name)} (${escapeHtml(formatBytes(file.size))})</span>
          <button type="button" data-remove-file="${idx}" aria-label="Remove ${escapeHtml(file.name)}">×</button>
        </span>`
      )
      .join('');
  }

  function renderAiStatusMarkup() {
    if (!state.aiStatus) return '';
    if (state.aiStatus.type === 'loading') {
      return `
        <div class="ai-status-box ai-status-loading" role="status">
          <div class="spinner spinner-sm" aria-hidden="true"></div>
          <span>${escapeHtml(state.aiStatus.message)}</span>
        </div>`;
    }
    if (state.aiStatus.type === 'error') {
      return `<div class="ai-status-box ai-status-error" role="alert">⚠️ ${escapeHtml(state.aiStatus.message)}</div>`;
    }
    return `<div class="ai-status-box ai-status-success" role="status">✅ ${escapeHtml(state.aiStatus.message)}</div>`;
  }

  function renderAiPreviewMarkup(result) {
    const orderedSections = orderSectionsCBA(groupQuestionsIntoSections(result));
    return `
      <div class="ai-preview-wrap">
        <div class="ai-preview-tabs">
          <div class="lang-toggle">
            <button type="button" class="lang-btn ${state.aiPreviewTab === 'answers' ? 'active' : ''}" data-preview-tab="answers">💡 Solved Answers Preview</button>
            <button type="button" class="lang-btn ${state.aiPreviewTab === 'paper' ? 'active' : ''}" data-preview-tab="paper">📄 Repeating Paper Preview</button>
          </div>
          <div style="display:flex; flex-wrap:wrap; gap:8px;">
            <a href="#/subject/${encodeURIComponent(result.code)}/answers" class="btn btn-secondary btn-sm">Open Full Study View</a>
            <button type="button" class="btn btn-primary btn-sm" id="aiDownloadJsonBtn">⬇️ Download ${escapeHtml(result.code)}.json</button>
          </div>
        </div>

        <div id="aiPreviewBody">
          ${
            state.aiPreviewTab === 'paper'
              ? renderOfficialPaperMarkup(result)
              : orderedSections
                  .map(
                    (sec) => `
                    <section class="study-section">
                      <div class="study-section-header">
                        <h2>${escapeHtml(sec.title)}</h2>
                        <span>${escapeHtml(sec.marksPerQuestion)} Marks each</span>
                      </div>
                      ${sec.questions.map((q) => renderQuestionCardMarkup(result, q, true)).join('')}
                    </section>`
                  )
                  .join('')
          }
        </div>
      </div>
    `;
  }

  function bindAiMakerEvents() {
    const form = document.getElementById('aiMakerForm');
    const dropzone = document.getElementById('aiDropzone');
    const fileInput = document.getElementById('aiFileInput');
    const fileListEl = document.getElementById('aiFileList');
    const apiKeyInput = document.getElementById('aiApiKey');
    const rememberCb = document.getElementById('aiRememberTab');
    const toggleKeyBtn = document.getElementById('toggleKeyVisBtn');
    const resetBtn = document.getElementById('aiResetBtn');

    if (apiKeyInput) {
      apiKeyInput.addEventListener('input', (e) => {
        state.aiApiKey = e.target.value.trim();
        syncSessionKey();
      });
    }
    if (rememberCb) {
      rememberCb.addEventListener('change', (e) => {
        state.aiRememberTab = e.target.checked;
        syncSessionKey();
      });
    }
    if (toggleKeyBtn && apiKeyInput) {
      toggleKeyBtn.addEventListener('click', () => {
        const show = apiKeyInput.type === 'password';
        apiKeyInput.type = show ? 'text' : 'password';
        toggleKeyBtn.textContent = show ? 'Hide' : 'Show';
      });
    }

    const bindRemoveFileButtons = () => {
      if (!fileListEl) return;
      fileListEl.querySelectorAll('[data-remove-file]').forEach((btn) => {
        btn.addEventListener('click', () => {
          state.aiFiles.splice(Number(btn.getAttribute('data-remove-file')), 1);
          fileListEl.innerHTML = renderAiFileChips();
          bindRemoveFileButtons();
        });
      });
    };
    bindRemoveFileButtons();

    const addFiles = (incoming) => {
      const allowed = ['application/pdf', 'image/png', 'image/jpeg', 'image/webp'];
      for (const file of Array.from(incoming)) {
        if (state.aiFiles.length >= 5) {
          showToast('Maximum 5 files allowed per browser run.');
          break;
        }
        if (!allowed.includes(file.type) && !/\.(pdf|png|jpe?g|webp)$/i.test(file.name)) {
          showToast(`Skipped unsupported file: ${file.name}`);
          continue;
        }
        state.aiFiles.push(file);
      }
      if (fileListEl) {
        fileListEl.innerHTML = renderAiFileChips();
        bindRemoveFileButtons();
      }
    };

    if (dropzone && fileInput) {
      dropzone.addEventListener('click', () => fileInput.click());
      dropzone.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          fileInput.click();
        }
      });
      dropzone.addEventListener('dragover', (e) => {
        e.preventDefault();
        dropzone.classList.add('dragover');
      });
      dropzone.addEventListener('dragleave', () => dropzone.classList.remove('dragover'));
      dropzone.addEventListener('drop', (e) => {
        e.preventDefault();
        dropzone.classList.remove('dragover');
        if (e.dataTransfer && e.dataTransfer.files) addFiles(e.dataTransfer.files);
      });
      fileInput.addEventListener('change', (e) => {
        if (e.target.files) addFiles(e.target.files);
        e.target.value = '';
      });
    }

    if (resetBtn) {
      resetBtn.addEventListener('click', () => {
        state.aiFiles = [];
        state.aiStatus = null;
        state.aiResult = null;
        renderAiMakerView();
      });
    }

    if (form) {
      form.addEventListener('submit', async (e) => {
        e.preventDefault();
        await runAiGeneration();
      });
    }

    bindAiPreviewEvents();
  }

  function syncSessionKey() {
    try {
      if (state.aiRememberTab && state.aiApiKey) {
        sessionStorage.setItem(STORAGE_KEYS.sessionApiKey, state.aiApiKey);
      } else {
        sessionStorage.removeItem(STORAGE_KEYS.sessionApiKey);
      }
    } catch (e) {}
  }

  function bindAiPreviewEvents() {
    const previewContainer = document.getElementById('aiPreviewContainer');
    if (!previewContainer || !state.aiResult) return;

    previewContainer.querySelectorAll('[data-preview-tab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        state.aiPreviewTab = btn.getAttribute('data-preview-tab');
        previewContainer.innerHTML = renderAiPreviewMarkup(state.aiResult);
        bindAiPreviewEvents();
      });
    });

    const dlBtn = document.getElementById('aiDownloadJsonBtn');
    if (dlBtn) {
      dlBtn.addEventListener('click', () => {
        const blob = new Blob([JSON.stringify(state.aiResult, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `${state.aiResult.code || 'subject'}.json`;
        document.body.appendChild(a);
        a.click();
        a.remove();
        URL.revokeObjectURL(url);
        showToast(`Downloaded ${state.aiResult.code}.json`);
      });
    }

    if (state.aiPreviewTab === 'answers') {
      const body = document.getElementById('aiPreviewBody');
      if (body) bindStudyCardInteractions(body, state.aiResult);
    }
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const result = String(reader.result || '');
        const commaIdx = result.indexOf(',');
        resolve(commaIdx >= 0 ? result.slice(commaIdx + 1) : result);
      };
      reader.onerror = () => reject(new Error(`Failed to read ${file.name}`));
      reader.readAsDataURL(file);
    });
  }

  function buildGeminiPrompt(course, semester, code, title) {
    return `You are an expert professor preparing CCSU Meerut (Chaudhary Charan Singh University) exam study material.
Analyze ALL attached past-year exam paper PDFs/images for:
- Course: ${course}
- Semester: ${semester}
- Subject Code: ${code}
- Subject Title: ${title}

STRICT INSTRUCTIONS:
1. Ignore all scanned watermarks, website URLs, coaching stamps, and phone numbers.
2. Extract EVERY unique repeating question (count >= 2, NO per-section cap of 5/3/5) with both English ("question_en") and Hindi Devanagari ("question_hi") text, exact years repeated ("years"), "repeat_count", and "badge" ("sure-shot" for 4-5x repeated, "high-chance" for 2-3x repeated, "important" for 1x).
3. Organize questions in CCSU sections C (20 marks), B (10 marks), and A (4 marks) — or 10/5/2 for 50-mark papers.
4. For every question, write fresh, original Exam-Ready English ("answer_en") and simple 2-Minute Hinglish ("answer_hinglish") explanations as well-formatted strings using **Heading** markers and blank lines between paragraphs.
5. Return ONLY valid JSON matching this exact flat CCSU Smart schema:
{
  "course": "${course}",
  "semester": ${semester},
  "code": "${code}",
  "title": "${title}",
  "paper_code": "",
  "max_marks": 100,
  "years_covered": [2021, 2022, 2023, 2024, 2025],
  "status": "Generated via AI Maker",
  "questions": [
    {
      "id": "C1",
      "section": "C",
      "marks": 20,
      "question_en": "...",
      "question_hi": "...",
      "years": [2021, 2023, 2024, 2025],
      "repeat_count": 4,
      "badge": "sure-shot",
      "answer_en": "**Introduction**\\n...\\n\\n**1. Main Heading**\\n...",
      "answer_hinglish": "**2-Minute Breakdown**\\n..."
    }
  ]
}`;
  }

  async function runAiGeneration() {
    const course = (document.getElementById('aiCourse')?.value || 'BALLB').trim();
    const semester = Number(document.getElementById('aiSemester')?.value || 9);
    const code = (document.getElementById('aiPaperCode')?.value || '').trim().toUpperCase();
    const title = (document.getElementById('aiSubjectTitle')?.value || '').trim();
    const apiKey = (document.getElementById('aiApiKey')?.value || '').trim();

    const setStatus = (status) => {
      state.aiStatus = status;
      const box = document.getElementById('aiStatusContainer');
      if (box) box.innerHTML = renderAiStatusMarkup();
    };

    if (!code || !title) {
      setStatus({ type: 'error', message: 'Please enter both Subject Code and Subject Title.' });
      return;
    }
    if (!apiKey) {
      setStatus({ type: 'error', message: 'Please enter your Gemini API key (stays in your browser only).' });
      return;
    }
    if (!state.aiFiles.length) {
      setStatus({ type: 'error', message: 'Please upload at least 1 past-year PDF or image file (3–5 recommended).' });
      return;
    }

    const totalSize = state.aiFiles.reduce((acc, f) => acc + f.size, 0);
    if (totalSize > 18 * 1024 * 1024) {
      setStatus({
        type: 'error',
        message: 'Combined file size exceeds ~18 MB for direct browser upload. Use fewer files or run scripts/process_papers.py locally.'
      });
      return;
    }

    const genBtn = document.getElementById('aiGenerateBtn');
    if (genBtn) genBtn.disabled = true;

    try {
      setStatus({ type: 'loading', message: 'Reading uploaded exam papers…' });
      const fileParts = [];
      for (const file of state.aiFiles) {
        const b64 = await fileToBase64(file);
        const mimeType = file.type || (file.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'image/jpeg');
        fileParts.push({ inlineData: { mimeType, data: b64 } });
      }

      setStatus({ type: 'loading', message: 'Analyzing repeating questions with Gemini 2.5 Flash (may take 30–60s)…' });

      const resp = await fetch(`${GEMINI_ENDPOINT}?key=${encodeURIComponent(apiKey)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          contents: [
            {
              role: 'user',
              parts: [{ text: buildGeminiPrompt(course, semester, code, title) }, ...fileParts]
            }
          ],
          generationConfig: {
            responseMimeType: 'application/json',
            temperature: 0.35
          }
        })
      });

      if (!resp.ok) {
        let detail = `Gemini API returned HTTP ${resp.status}.`;
        if (resp.status === 400 || resp.status === 403) detail = 'Invalid or unauthorized Gemini API key, or unsupported file format.';
        if (resp.status === 429) detail = 'Rate limit reached on your Gemini API key. Wait a moment and retry.';
        throw new Error(detail);
      }

      const jsonResp = await resp.json();
      const rawText = jsonResp?.candidates?.[0]?.content?.parts?.[0]?.text || '';
      if (!rawText) throw new Error('Gemini returned an empty response. Try clearer PDF/image scans.');

      const cleaned = rawText.replace(/^```json\s*/i, '').replace(/```$/i, '').trim();
      const parsed = JSON.parse(cleaned);
      if (!parsed || !Array.isArray(parsed.questions) || !parsed.questions.length) {
        throw new Error('Generated JSON is missing a questions array. Please retry.');
      }

      parsed.code = code;
      parsed.course = course;
      parsed.semester = semester;
      parsed.title = title;

      state.aiResult = parsed;
      state.aiPreviewTab = 'answers';
      state.subjectCache.set(code, parsed);

      setStatus({
        type: 'success',
        message: `Done! Generated repeating paper & solved answers for ${code}. Preview below or click Download JSON.`
      });

      const previewContainer = document.getElementById('aiPreviewContainer');
      if (previewContainer) {
        previewContainer.innerHTML = renderAiPreviewMarkup(parsed);
        bindAiPreviewEvents();
      }
    } catch (err) {
      setStatus({ type: 'error', message: err.message || 'Generation failed. Check your API key and files.' });
    } finally {
      if (genBtn) genBtn.disabled = false;
    }
  }

  /* ------------------------------------------------------------------------
     Global Legal Modals (Privacy Policy & Disclaimer)
     ------------------------------------------------------------------------ */
  const LEGAL_DOCS = {
    privacy: {
      title: 'Privacy Policy',
      html: `
        <p><strong>CCSU Smart</strong> respects your privacy and keeps things simple:</p>
        <p><strong>No Login or Personal Data Collection:</strong> CCSU Smart does not require user accounts or login, and does not collect, sell, or store personal data on any server.</p>
        <p><strong>Local Browser Storage Only:</strong> Any saved preferences — such as Dark Mode, Hindi question toggle, revision checkboxes (<em>Padh Liya</em>), and offline cached papers — remain strictly inside your own device's browser storage (<code>localStorage</code> / Service Worker cache). If you use the optional AI Maker tool, your Gemini API key stays in your browser memory (or current tab session only if you opt in) and is sent solely to Google's Gemini API endpoint.</p>
        <p><strong>Contact:</strong> For any privacy, copyright, or content queries, please email <a href="mailto:premkumarmishra.legal@gmail.com">premkumarmishra.legal@gmail.com</a>.</p>
      `
    },
    disclaimer: {
      title: 'Disclaimer',
      html: `
        <p><strong>Independent Educational Resource:</strong> CCSU Smart is an independent educational study resource built to help students prepare more effectively. It is <strong>not officially affiliated with, endorsed by, or connected to Chaudhary Charan Singh University (CCSU), Meerut</strong>.</p>
        <p><strong>Verify Official Sources:</strong> Past-year repeat tags and solved answers (English &amp; Hinglish) are provided strictly for exam preparation and quick revision. Students should always verify current exam schedules, question paper codes, statutory amendments, and official syllabi against official university notifications, prescribed textbooks, and Bare Acts.</p>
        <p><strong>Questions or Corrections:</strong> Reach out at <a href="mailto:premkumarmishra.legal@gmail.com">premkumarmishra.legal@gmail.com</a>.</p>
      `
    }
  };

  function initLegalModals() {
    const modal = document.getElementById('legalModal');
    const titleEl = document.getElementById('legalModalTitle');
    const bodyEl = document.getElementById('legalModalBody');
    const closeBtn = document.getElementById('legalModalClose');
    if (!modal || !titleEl || !bodyEl || !closeBtn) return;

    let lastTrigger = null;

    const openModal = (kind, triggerEl) => {
      const doc = LEGAL_DOCS[kind];
      if (!doc) return;
      lastTrigger = triggerEl || null;
      titleEl.textContent = doc.title;
      bodyEl.innerHTML = doc.html;
      setModalOrigin(modal, triggerEl);
      modal.hidden = false;
      document.body.style.overflow = 'hidden';
      closeBtn.focus();
    };

    const closeModal = () => {
      if (modal.hidden) return;
      modal.hidden = true;
      document.body.style.overflow = '';
      if (lastTrigger && typeof lastTrigger.focus === 'function') lastTrigger.focus();
    };

    document.querySelectorAll('[data-legal-modal]').forEach((btn) => {
      btn.addEventListener('click', () => openModal(btn.getAttribute('data-legal-modal'), btn));
    });

    closeBtn.addEventListener('click', closeModal);
    modal.addEventListener('click', (e) => {
      if (e.target === modal) closeModal();
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !modal.hidden) closeModal();
    });
  }

  /* ------------------------------------------------------------------------
     Premium UI/UX Layer: Tab Pill Glide, Mini-Player, Command Palette,
     Keyboard Shortcuts Cheat-Sheet & Global Shortcuts
     ------------------------------------------------------------------------ */
  function getSpeechChunkLimit() {
    const isMobile =
      typeof navigator !== 'undefined' &&
      /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '');
    return isMobile ? 400 : 750;
  }

  function pickPreferredVoice(langMode) {
    const voices = syncSpeechVoices();
    if (!voices.length) return null;
    const isHi = langMode === 'hinglish';
    const bucket = isHi ? 'hi' : 'en';

    if (isHi) {
      const hiVoices = voices.filter((v) => {
        const lang = String(v.lang || '').toLowerCase().replace('_', '-');
        const name = String(v.name || '');
        return lang.startsWith('hi-in') || lang === 'hi' || /हिन्दी|hindi/i.test(name);
      });
      if (!hiVoices.length) return null;
      const savedUri = state.speech.selectedVoices.hi;
      if (savedUri) {
        const found = hiVoices.find((v) => v.voiceURI === savedUri || v.name === savedUri);
        if (found) return found;
      }
      return rankIndianVoices(hiVoices, 'hi')[0];
    }

    const savedUri = state.speech.selectedVoices.en;
    if (savedUri) {
      const found = voices.find((v) => v.voiceURI === savedUri || v.name === savedUri);
      if (found) return found;
    }
    const ranked = rankIndianVoices(voices, bucket);
    return ranked[0] || voices[0];
  }

  function syncTabGlide(group) {
    if (!group) return;
    const active = group.querySelector('.lang-btn.active');
    if (!active) return;
    let pill = group.querySelector('.tab-glide-pill');
    if (!pill) {
      pill = document.createElement('span');
      pill.className = 'tab-glide-pill';
      pill.setAttribute('aria-hidden', 'true');
      group.insertBefore(pill, group.firstChild);
      group.classList.add('has-glide');
    }
    const left = active.offsetLeft - 3;
    const top = active.offsetTop - 3;
    pill.style.width = `${active.offsetWidth}px`;
    pill.style.height = `${active.offsetHeight}px`;
    pill.style.transform = `translate3d(${left}px, ${top}px, 0)`;
  }

  function syncAllTabGlides() {
    window.requestAnimationFrame(() => {
      document.querySelectorAll('.lang-toggle').forEach((grp) => syncTabGlide(grp));
    });
  }

  function closeAllPopovers() {
    state.speech.openPopover = null;
    document.querySelectorAll('.mp-popover').forEach((p) => { p.hidden = true; });
  }

  function ensureGlobalOverlays() {
    // Optional desktop-only Quick Search / Shortcuts buttons in navbar (keeps 360px mobile spotless)
    const navActions = document.querySelector('.nav-actions');
    if (navActions && !document.getElementById('navCmdBtn')) {
      const cmdBtn = document.createElement('button');
      cmdBtn.type = 'button';
      cmdBtn.id = 'navCmdBtn';
      cmdBtn.className = 'btn-nav-icon';
      cmdBtn.setAttribute('aria-label', 'Quick search (Ctrl+K)');
      cmdBtn.innerHTML = '<span aria-hidden="true">⌘</span><span class="nav-kbd">K</span>';
      cmdBtn.addEventListener('click', () => openCommandPalette());
      navActions.insertBefore(cmdBtn, navActions.firstChild);

      const helpBtn = document.createElement('button');
      helpBtn.type = 'button';
      helpBtn.id = 'navShortcutsBtn';
      helpBtn.className = 'btn-nav-icon';
      helpBtn.setAttribute('aria-label', 'Keyboard shortcuts (?)');
      helpBtn.textContent = '?';
      helpBtn.addEventListener('click', () => openShortcutsModal());
      navActions.insertBefore(helpBtn, cmdBtn.nextSibling);
    }

    // Floating Sticky Mini-Player
    if (!document.getElementById('ttsMiniPlayer')) {
      const mp = document.createElement('aside');
      mp.id = 'ttsMiniPlayer';
      mp.className = 'mini-player no-print';
      mp.hidden = true;
      mp.setAttribute('aria-label', 'Audio reader mini-player');
      mp.innerHTML = `
        <div class="mp-progress-track" aria-hidden="true"><div class="mp-progress-fill" id="mpProgressFill"></div></div>
        <div class="mp-top">
          <div class="mp-meta">
            <span class="mp-title" id="mpTitle">CCSU Audio Reader</span>
            <span class="mp-badge" id="mpLangBadge">en-IN</span>
          </div>
          <div class="mp-top-right">
            <button type="button" class="mp-chip-btn" id="mpSpeedBtn" aria-haspopup="true" aria-expanded="false">1x</button>
            <div class="mp-popover" id="mpSpeedPopover" hidden role="menu">
              ${[0.75, 1, 1.25, 1.5]
                .map((r) => `<button type="button" class="mp-popover-item" data-mp-speed="${r}" role="menuitem">${r}x</button>`)
                .join('')}
              <div class="mp-sync-box" role="group" aria-label="Highlight sync fine-tune">
                <div class="mp-sync-label">Highlight Sync</div>
                <div class="mp-sync-controls">
                  <button type="button" class="mp-sync-btn" id="mpSyncMinus" aria-label="Slow down highlight sync">−</button>
                  <span class="mp-sync-val" id="mpSyncVal">1.00x</span>
                  <button type="button" class="mp-sync-btn" id="mpSyncPlus" aria-label="Speed up highlight sync">+</button>
                </div>
              </div>
            </div>
            <button type="button" class="mp-chip-btn" id="mpVoiceBtn" aria-haspopup="true" aria-expanded="false">Voice</button>
            <div class="mp-popover" id="mpVoicePopover" hidden role="menu"></div>
            <button type="button" class="mp-close-btn" id="mpCloseBtn" aria-label="Close audio player">×</button>
          </div>
        </div>
        <div class="mp-controls">
          <button type="button" class="mp-seek-btn" id="mpBack2L" aria-label="Back 2 lines">« 2L</button>
          <button type="button" class="mp-seek-btn" id="mpBack2W" aria-label="Back 2 words">‹ 2W</button>
          <button type="button" class="mp-play-btn" id="mpPlayPause" aria-label="Play or pause audio">⏸</button>
          <button type="button" class="mp-seek-btn" id="mpFwd2W" aria-label="Forward 2 words">2W ›</button>
          <button type="button" class="mp-seek-btn" id="mpFwd2L" aria-label="Forward 2 lines">2L »</button>
        </div>
        <div class="mp-status-row">
          <span id="mpCounter">W 0/0 · L 0/0</span>
          <button type="button" class="mp-sync-badge-btn" id="mpSyncBadge" aria-label="Open highlight sync fine-tune">Tap any word to jump</button>
          <button type="button" class="mp-restart-link" id="mpRestartBtn">↺ Restart</button>
        </div>
      `;
      document.body.appendChild(mp);

      document.getElementById('mpBack2L').addEventListener('click', () => seekTtsByLines(-2));
      document.getElementById('mpBack2W').addEventListener('click', () => seekTtsByWords(-2));
      document.getElementById('mpPlayPause').addEventListener('click', () => togglePlayPauseActive());
      document.getElementById('mpFwd2W').addEventListener('click', () => seekTtsByWords(2));
      document.getElementById('mpFwd2L').addEventListener('click', () => seekTtsByLines(2));
      document.getElementById('mpRestartBtn').addEventListener('click', () => jumpTtsToWord(0, true));
      document.getElementById('mpCloseBtn').addEventListener('click', () => stopSpeech(true));

      const speedBtn = document.getElementById('mpSpeedBtn');
      const speedPop = document.getElementById('mpSpeedPopover');
      const voiceBtn = document.getElementById('mpVoiceBtn');
      const voicePop = document.getElementById('mpVoicePopover');

      speedBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const willOpen = speedPop.hidden;
        closeAllPopovers();
        speedPop.hidden = !willOpen;
        speedBtn.setAttribute('aria-expanded', String(willOpen));
        voiceBtn.setAttribute('aria-expanded', 'false');
        speedPop.querySelectorAll('[data-mp-speed]').forEach((item) => {
          item.classList.toggle('active', parseFloat(item.getAttribute('data-mp-speed')) === state.speech.rate);
        });
        const syncValEl = document.getElementById('mpSyncVal');
        if (syncValEl) syncValEl.textContent = `${state.speech.syncScale.toFixed(2)}x`;
      });

      const applySyncDelta = (delta) => {
        const nextScale = saveSyncScale(state.speech.syncScale + delta);
        const syncValEl = document.getElementById('mpSyncVal');
        if (syncValEl) syncValEl.textContent = `${nextScale.toFixed(2)}x`;
        updateMiniPlayerUI();
        // If actively running on fallback timer, re-pace live from current word
        if (state.speech.isPlaying && !state.speech.isPaused && !state.speech.boundarySeen) {
          startFallbackWordTimer(
            state.speech.token,
            state.speech.currentWordIdx,
            state.speech.timerOnly ? state.speech.fullText.length : state.speech.chunkEndChar,
            Boolean(state.speech.timerOnly)
          );
        }
      };

      const syncMinus = document.getElementById('mpSyncMinus');
      const syncPlus = document.getElementById('mpSyncPlus');
      if (syncMinus) syncMinus.addEventListener('click', (e) => { e.stopPropagation(); applySyncDelta(-0.05); });
      if (syncPlus) syncPlus.addEventListener('click', (e) => { e.stopPropagation(); applySyncDelta(0.05); });
      const syncBadgeBtn = document.getElementById('mpSyncBadge');
      if (syncBadgeBtn) syncBadgeBtn.addEventListener('click', (e) => { e.stopPropagation(); speedBtn.click(); });

      speedPop.addEventListener('click', (e) => {
        const item = e.target.closest('[data-mp-speed]');
        if (!item) return;
        const newRate = parseFloat(item.getAttribute('data-mp-speed')) || 1.0;
        state.speech.rate = newRate;
        document.querySelectorAll('[data-audio-speed]').forEach((other) => { other.value = String(newRate); });
        closeAllPopovers();
        if (state.speech.activeQId && state.speech.words.length && !state.speech.paused) {
          speakFromWord(state.speech.currentWordIdx);
        }
        updateMiniPlayerUI();
      });

      voiceBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const willOpen = voicePop.hidden;
        closeAllPopovers();
        if (willOpen) {
          const bucket = state.speech.mode === 'hinglish' ? 'hi' : 'en';
          const list = rankIndianVoices(getAvailableIndianVoices(null, bucket), bucket);
          const savedUri = state.speech.selectedVoices[bucket] || '';
          if (!list.length) {
            voicePop.innerHTML = `<div class="mp-popover-item" style="opacity:0.75;">No ${bucket === 'hi' ? 'hi-IN' : 'en-IN'} voices found</div>`;
          } else {
            voicePop.innerHTML = [
              `<button type="button" class="mp-popover-item ${!savedUri ? 'active' : ''}" data-mp-voice="" role="menuitem">Auto: ${escapeHtml(formatVoiceOptionLabel(list[0]))}</button>`,
              ...list.map(
                (v) => `<button type="button" class="mp-popover-item ${savedUri === v.voiceURI ? 'active' : ''}" data-mp-voice="${escapeHtml(v.voiceURI)}" role="menuitem">${escapeHtml(formatVoiceOptionLabel(v))}</button>`
              )
            ].join('');
          }
        }
        voicePop.hidden = !willOpen;
        voiceBtn.setAttribute('aria-expanded', String(willOpen));
        speedBtn.setAttribute('aria-expanded', 'false');
      });

      voicePop.addEventListener('click', (e) => {
        const item = e.target.closest('[data-mp-voice]');
        if (!item) return;
        const bucket = state.speech.mode === 'hinglish' ? 'hi' : 'en';
        const chosenUri = item.getAttribute('data-mp-voice') || '';
        saveVoicePref(bucket, chosenUri);
        refreshVoiceSelectors();
        closeAllPopovers();
        showToast(chosenUri ? 'Indian voice preference saved.' : 'Using auto-selected best Indian voice.');
        if (state.speech.activeQId && state.speech.words.length && !state.speech.paused) {
          speakFromWord(state.speech.currentWordIdx);
        }
      });

      document.addEventListener('click', (e) => {
        if (!e.target.closest('.mp-top-right')) closeAllPopovers();
      });
    }

    // Command Palette Modal (Ctrl/Cmd + K or /)
    if (!document.getElementById('cmdModal')) {
      const cm = document.createElement('div');
      cm.id = 'cmdModal';
      cm.className = 'legal-modal-backdrop no-print';
      cm.hidden = true;
      cm.setAttribute('role', 'dialog');
      cm.setAttribute('aria-modal', 'true');
      cm.setAttribute('aria-label', 'Quick search command palette');
      cm.innerHTML = `
        <div class="legal-modal-card" role="document" style="width:min(94vw,560px);">
          <input type="search" id="cmdSearchInput" class="cmd-search-input" placeholder="Search subjects, codes, or jump to a question… (Esc to close)" autocomplete="off" />
          <div id="cmdResults" class="cmd-results"></div>
        </div>
      `;
      document.body.appendChild(cm);
      cm.addEventListener('click', (e) => { if (e.target === cm) closeCommandPalette(); });
    }

    // Keyboard Shortcuts Cheat-Sheet Modal (?)
    if (!document.getElementById('shortcutsModal')) {
      const sm = document.createElement('div');
      sm.id = 'shortcutsModal';
      sm.className = 'legal-modal-backdrop no-print';
      sm.hidden = true;
      sm.setAttribute('role', 'dialog');
      sm.setAttribute('aria-modal', 'true');
      sm.setAttribute('aria-labelledby', 'shortcutsTitle');
      sm.innerHTML = `
        <div class="legal-modal-card" role="document">
          <div class="legal-modal-header">
            <h2 id="shortcutsTitle">Keyboard Shortcuts</h2>
            <button type="button" class="legal-modal-close" id="shortcutsClose" aria-label="Close shortcuts dialog">×</button>
          </div>
          <div class="legal-modal-body">
            <div class="shortcut-row"><span>Play / Pause audio reader</span><span class="shortcut-keys"><kbd class="kbd-key">Space</kbd></span></div>
            <div class="shortcut-row"><span>Back / Forward 2 words</span><span class="shortcut-keys"><kbd class="kbd-key">←</kbd><kbd class="kbd-key">→</kbd></span></div>
            <div class="shortcut-row"><span>Back / Forward 2 lines</span><span class="shortcut-keys"><kbd class="kbd-key">Shift</kbd><kbd class="kbd-key">←</kbd>/<kbd class="kbd-key">→</kbd></span></div>
            <div class="shortcut-row"><span>Quick search / Command palette</span><span class="shortcut-keys"><kbd class="kbd-key">Ctrl/⌘</kbd><kbd class="kbd-key">K</kbd> or <kbd class="kbd-key">/</kbd></span></div>
            <div class="shortcut-row"><span>Show this cheat-sheet</span><span class="shortcut-keys"><kbd class="kbd-key">?</kbd></span></div>
            <div class="shortcut-row"><span>Close modals / dropdowns</span><span class="shortcut-keys"><kbd class="kbd-key">Esc</kbd></span></div>
            <div class="shortcut-row"><span>Jump audio to any word</span><span class="shortcut-keys"><small>Click / Tap word</small></span></div>
          </div>
        </div>
      `;
      document.body.appendChild(sm);
      document.getElementById('shortcutsClose').addEventListener('click', closeShortcutsModal);
      sm.addEventListener('click', (e) => { if (e.target === sm) closeShortcutsModal(); });
    }
  }

  function updateMiniPlayerUI() {
    const mp = document.getElementById('ttsMiniPlayer');
    if (!mp) return;
    const isActive = Boolean(state.speech.activeQId);
    mp.hidden = !isActive;
    document.body.classList.toggle('has-mini-player', isActive);
    if (!isActive) return;

    const totalW = state.speech.words.length;
    const totalL = state.speech.lines.length;
    const curW = totalW ? Math.min(totalW, state.speech.currentWordIdx + 1) : 0;
    const curL = totalL ? Math.min(totalL, state.speech.currentLineIdx + 1) : 0;
    const pct = totalW ? curW / totalW : 0;

    const fill = document.getElementById('mpProgressFill');
    if (fill) fill.style.transform = `scaleX(${pct.toFixed(4)})`;
    const title = document.getElementById('mpTitle');
    if (title) title.textContent = state.speech.activeTitle || state.speech.activeQId;
    const langBadge = document.getElementById('mpLangBadge');
    if (langBadge) langBadge.textContent = state.speech.langCode || 'en-IN';
    const speedBtn = document.getElementById('mpSpeedBtn');
    if (speedBtn) speedBtn.textContent = `${state.speech.rate}x`;
    const playBtn = document.getElementById('mpPlayPause');
    if (playBtn) {
      if (state.speech.loading) {
        playBtn.textContent = '…';
        playBtn.setAttribute('aria-label', 'Loading voice');
      } else if (state.speech.paused) {
        playBtn.textContent = '▶';
        playBtn.setAttribute('aria-label', 'Resume audio');
      } else {
        playBtn.textContent = '⏸';
        playBtn.setAttribute('aria-label', 'Pause audio');
      }
    }
    const counter = document.getElementById('mpCounter');
    if (counter) counter.textContent = `W ${curW}/${totalW} · L ${curL}/${totalL}`;
    const syncBadge = document.getElementById('mpSyncBadge');
    if (syncBadge) {
      const sTag = state.speech.syncScale !== 1 ? ` (${state.speech.syncScale.toFixed(2)}x)` : '';
      syncBadge.textContent = state.speech.isPaused || state.speech.paused
        ? 'Paused'
        : state.speech.readingQuestion
          ? 'Reading Question…'
          : state.speech.syncMode === 'boundary'
            ? 'Live word sync'
            : state.speech.syncMode === 'timer'
              ? `Sync${sTag || ' −/+'}`
              : 'Tap any word to jump';
    }
    const syncValEl = document.getElementById('mpSyncVal');
    if (syncValEl) syncValEl.textContent = `${state.speech.syncScale.toFixed(2)}x`;
  }

  let cmdSelectedIndex = 0;
  let cmdItemsList = [];

  async function openCommandPalette(triggerEl = null) {
    ensureGlobalOverlays();
    const modal = document.getElementById('cmdModal');
    const input = document.getElementById('cmdSearchInput');
    if (!modal || !input) return;
    closeAllPopovers();
    closeShortcutsModal();
    setModalOrigin(modal, triggerEl || document.getElementById('navCmdBtn'));
    modal.hidden = false;
    document.body.style.overflow = 'hidden';
    input.value = '';
    const catalog = await loadCatalog();
    const renderList = (queryRaw) => {
      const q = String(queryRaw || '').trim().toLowerCase();
      const resEl = document.getElementById('cmdResults');
      if (!resEl) return;
      cmdItemsList = [];
      const chunks = [];

      // Current subject questions first
      if (state.currentSubject && Array.isArray(state.currentSubject.questions)) {
        const matchedQs = state.currentSubject.questions.filter((item) => {
          if (!q) return true;
          return `${item.id} ${item.question_en || ''} ${item.question_hi || ''}`.toLowerCase().includes(q);
        }).slice(0, q ? 8 : 5);
        if (matchedQs.length) {
          chunks.push(`<div class="cmd-group-label">Questions in ${escapeHtml(state.currentSubject.display_code || state.currentSubject.code)}</div>`);
          matchedQs.forEach((item) => {
            const idx = cmdItemsList.length;
            cmdItemsList.push({ type: 'question', id: item.id });
            chunks.push(`<button type="button" class="cmd-item ${idx === 0 ? 'selected' : ''}" data-cmd-idx="${idx}"><span><strong>${escapeHtml(item.id)}.</strong> ${escapeHtml(String(item.question_en || '').slice(0, 72))}</span><small>Sec ${escapeHtml(item.section)}</small></button>`);
          });
        }
      }

      // All subjects from catalog
      const subjects = (catalog && catalog.subjects) || [];
      const matchedSubj = subjects.filter((s) => {
        if (!q) return true;
        return `${s.code} ${s.display_code || ''} ${s.paper_code || ''} ${s.title || ''} ${s.course || ''} sem ${s.semester || ''}`.toLowerCase().includes(q);
      }).slice(0, 8);
      if (matchedSubj.length) {
        chunks.push('<div class="cmd-group-label">Subjects</div>');
        matchedSubj.forEach((s) => {
          const idx = cmdItemsList.length;
          cmdItemsList.push({ type: 'subject', code: s.code });
          chunks.push(`<button type="button" class="cmd-item ${idx === 0 && !q ? '' : ''}" data-cmd-idx="${idx}"><span><strong>${escapeHtml(s.display_code || s.code)}</strong> — ${escapeHtml(String(s.title || '').slice(0, 56))}</span><small>${escapeHtml(s.course)} S${escapeHtml(s.semester)}</small></button>`);
        });
      }

      if (!chunks.length) {
        resEl.innerHTML = '<div class="empty-state" style="padding:20px; border:none;"><p style="margin:0;">No matches found. Try a code like BL-5006 or keyword like Murder.</p></div>';
      } else {
        resEl.innerHTML = chunks.join('');
      }
      cmdSelectedIndex = 0;
      const first = resEl.querySelector('[data-cmd-idx="0"]');
      if (first) first.classList.add('selected');
    };

    const runItem = (entry) => {
      if (!entry) return;
      closeCommandPalette();
      if (entry.type === 'question') {
        const el = document.getElementById(`q-${entry.id}`);
        if (el) el.scrollIntoView({ behavior: prefersReducedMotion() ? 'auto' : 'smooth', block: 'start' });
      } else if (entry.type === 'subject') {
        window.location.href = `/subject/${encodeURIComponent(entry.code)}/`;
      }
    };

    input.oninput = (e) => renderList(e.target.value);
    input.onkeydown = (e) => {
      const resEl = document.getElementById('cmdResults');
      if (e.key === 'ArrowDown' && cmdItemsList.length) {
        e.preventDefault();
        cmdSelectedIndex = (cmdSelectedIndex + 1) % cmdItemsList.length;
      } else if (e.key === 'ArrowUp' && cmdItemsList.length) {
        e.preventDefault();
        cmdSelectedIndex = (cmdSelectedIndex - 1 + cmdItemsList.length) % cmdItemsList.length;
      } else if (e.key === 'Enter' && cmdItemsList[cmdSelectedIndex]) {
        e.preventDefault();
        runItem(cmdItemsList[cmdSelectedIndex]);
        return;
      } else {
        return;
      }
      if (resEl) {
        resEl.querySelectorAll('[data-cmd-idx]').forEach((b) => {
          const on = Number(b.getAttribute('data-cmd-idx')) === cmdSelectedIndex;
          b.classList.toggle('selected', on);
          if (on) b.scrollIntoView({ block: 'nearest' });
        });
      }
    };
    const resEl = document.getElementById('cmdResults');
    resEl.onclick = (e) => {
      const btn = e.target.closest('[data-cmd-idx]');
      if (!btn) return;
      runItem(cmdItemsList[Number(btn.getAttribute('data-cmd-idx'))]);
    };

    renderList('');
    input.focus();
  }

  function closeCommandPalette() {
    const modal = document.getElementById('cmdModal');
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = '';
  }

  function openShortcutsModal(triggerEl = null) {
    ensureGlobalOverlays();
    const modal = document.getElementById('shortcutsModal');
    if (!modal) return;
    closeAllPopovers();
    closeCommandPalette();
    setModalOrigin(modal, triggerEl || document.getElementById('navShortcutsBtn'));
    modal.hidden = false;
    document.body.style.overflow = 'hidden';
    const closeBtn = document.getElementById('shortcutsClose');
    if (closeBtn) closeBtn.focus();
  }

  function closeShortcutsModal() {
    const modal = document.getElementById('shortcutsModal');
    if (!modal || modal.hidden) return;
    modal.hidden = true;
    document.body.style.overflow = '';
  }

  function initGlobalShortcuts() {
    ensureGlobalOverlays();
    window.addEventListener('resize', () => {
      syncAllTabGlides();
      syncElasticPill(document.querySelector('.course-grid'), document.querySelector('.course-grid .pill-btn.active'), { animate: false });
      syncElasticPill(document.getElementById('semesterChipsRow'), document.querySelector('#semesterChipsRow .chip-btn.active'), { animate: false });
    });
    document.addEventListener('keydown', (e) => {
      const target = e.target;
      const inField =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);

      if (e.key === 'Escape') {
        closeAllPopovers();
        closeCommandPalette();
        closeShortcutsModal();
        return;
      }

      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        const cmdBtn = document.getElementById('navCmdBtn');
        pulseControl(cmdBtn);
        openCommandPalette(cmdBtn);
        return;
      }

      if (inField) return;

      const cmdOpen = document.getElementById('cmdModal') && !document.getElementById('cmdModal').hidden;
      const scOpen = document.getElementById('shortcutsModal') && !document.getElementById('shortcutsModal').hidden;
      const legalOpen = document.getElementById('legalModal') && !document.getElementById('legalModal').hidden;
      if (cmdOpen || scOpen || legalOpen) return;

      if (e.key === '/') {
        e.preventDefault();
        const cmdBtn = document.getElementById('navCmdBtn');
        pulseControl(cmdBtn);
        openCommandPalette(cmdBtn);
        return;
      }
      if (e.key === '?') {
        e.preventDefault();
        const helpBtn = document.getElementById('navShortcutsBtn');
        pulseControl(helpBtn);
        openShortcutsModal(helpBtn);
        return;
      }
      if (e.code === 'Space' && (state.speech.activeQId || document.querySelector('[data-question-card]'))) {
        e.preventDefault();
        const mpPlay = document.getElementById('mpPlayPause');
        const targetPlay = (state.speech.activeQId && mpPlay) ? mpPlay : document.querySelector('[data-audio-action="play"]');
        pulseControl(targetPlay);
        togglePlayPauseActive();
        return;
      }
      if (state.speech.activeQId) {
        if (e.key === 'ArrowLeft') {
          e.preventDefault();
          if (e.shiftKey) seekTtsByLines(-2);
          else seekTtsByWords(-2);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          if (e.shiftKey) seekTtsByLines(2);
          else seekTtsByWords(2);
        }
      }
    });
  }

  /* ------------------------------------------------------------------------
     Visual Delight Helpers (Reading Progress, Spotlight, Reveal, Confetti)
     ------------------------------------------------------------------------ */
  let revealObserver = null;

  function observeRevealCards(rootEl) {
    if (!rootEl || prefersReducedMotion() || typeof IntersectionObserver !== 'function') return;
    const cards = Array.from(rootEl.querySelectorAll('.subject-card, .question-card'));
    if (!cards.length) return;
    if (revealObserver) revealObserver.disconnect();
    revealObserver = new IntersectionObserver(
      (entries, obs) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.remove('reveal-pending');
            entry.target.classList.add('reveal-visible');
            obs.unobserve(entry.target);
          }
        });
      },
      { rootMargin: '40px 0px', threshold: 0.04 }
    );
    const vh = window.innerHeight || 800;
    cards.forEach((card, idx) => {
      const rect = card.getBoundingClientRect();
      if (rect.top < vh * 1.05) {
        // Above-the-fold stays instantly visible (zero CLS/LCP delay)
        card.classList.add('reveal-visible');
      } else {
        card.classList.add('reveal-pending');
        card.style.transitionDelay = `${Math.min(idx % 6, 4) * 32}ms`;
        revealObserver.observe(card);
      }
    });
  }

  function spawnConfettiBurst(anchorEl) {
    if (!anchorEl || prefersReducedMotion()) return;
    const rect = anchorEl.getBoundingClientRect();
    const cx = rect.left + rect.width * 0.5;
    const cy = rect.top + rect.height * 0.5;
    const colors = ['#10b981', '#6366f1', '#f59e0b', '#0ea5e9', '#a855f7', '#ec4899'];
    for (let i = 0; i < 8; i++) {
      const dot = document.createElement('span');
      dot.className = 'confetti-dot';
      const angle = (Math.PI * 2 * i) / 8 + (Math.random() * 0.35 - 0.175);
      const dist = 28 + Math.random() * 24;
      dot.style.left = `${cx}px`;
      dot.style.top = `${cy}px`;
      dot.style.background = colors[i % colors.length];
      dot.style.setProperty('--tx', `${Math.cos(angle) * dist}px`);
      dot.style.setProperty('--ty', `${Math.sin(angle) * dist - 12}px`);
      document.body.appendChild(dot);
      window.setTimeout(() => dot.remove(), 720);
    }
  }

  function triggerHaptic(ms = 8) {
    try {
      if (typeof navigator !== 'undefined' && typeof navigator.vibrate === 'function') {
        navigator.vibrate(ms);
      }
    } catch (e) {}
  }

  function pulseControl(el) {
    if (!el || prefersReducedMotion()) return;
    el.classList.remove('kbd-pulse');
    void el.offsetWidth;
    el.classList.add('kbd-pulse');
    window.setTimeout(() => el.classList.remove('kbd-pulse'), 460);
  }

  function setModalOrigin(modalEl, triggerEl) {
    if (!modalEl) return;
    const card = modalEl.querySelector('.legal-modal-card');
    if (!card) return;
    let cx = window.innerWidth * 0.5;
    let cy = window.innerHeight * 0.25;
    if (triggerEl && typeof triggerEl.getBoundingClientRect === 'function') {
      const r = triggerEl.getBoundingClientRect();
      if (r.width || r.height) {
        cx = r.left + r.width * 0.5;
        cy = r.top + r.height * 0.5;
      }
    } else if (state.lastTapOrigin) {
      cx = state.lastTapOrigin.x;
      cy = state.lastTapOrigin.y;
    }
    const ox = Math.max(0, Math.min(100, (cx / Math.max(1, window.innerWidth)) * 100));
    const oy = Math.max(0, Math.min(100, (cy / Math.max(1, window.innerHeight)) * 100));
    card.style.setProperty('--modal-ox', `${ox.toFixed(1)}%`);
    card.style.setProperty('--modal-oy', `${oy.toFixed(1)}%`);
    card.classList.remove('modal-morph-in');
    void card.offsetWidth;
    card.classList.add('modal-morph-in');
  }

  function applyOriginMorph(targetEl) {
    if (!targetEl || prefersReducedMotion()) return;
    const o = state.lastTapOrigin;
    const ox = o ? Math.max(0, Math.min(100, (o.x / Math.max(1, window.innerWidth)) * 100)) : 50;
    const oy = o ? Math.max(0, Math.min(100, (o.y / Math.max(1, window.innerHeight)) * 100)) : 12;
    targetEl.style.setProperty('--morph-x', `${ox.toFixed(1)}%`);
    targetEl.style.setProperty('--morph-y', `${oy.toFixed(1)}%`);
    targetEl.classList.remove('origin-morph-in');
    void targetEl.offsetWidth;
    targetEl.classList.add('origin-morph-in');
    state.lastTapOrigin = null;
  }

  function syncElasticPill(group, activeBtn, opts = {}) {
    if (!group || !activeBtn) return;
    const animate = Boolean(opts.animate) && !prefersReducedMotion();
    let pill = group.querySelector('.elastic-glide-pill');
    if (!pill) {
      pill = document.createElement('span');
      pill.className = 'elastic-glide-pill';
      pill.setAttribute('aria-hidden', 'true');
      group.insertBefore(pill, group.firstChild);
      group.classList.add('has-elastic-pill');
    }

    const prev = state.pillRects.get(group) || null;
    const next = {
      left: activeBtn.offsetLeft,
      top: activeBtn.offsetTop,
      width: activeBtn.offsetWidth,
      height: activeBtn.offsetHeight
    };
    if (!next.width || !next.height) return;

    // Cancel any in-flight WAAPI animation before snapping or starting fresh
    if (typeof pill.getAnimations === 'function') {
      pill.getAnimations().forEach((a) => a.cancel());
    }

    // Subtle tactile pop on the active chip text
    if (animate) {
      activeBtn.classList.remove('chip-pop');
      void activeBtn.offsetWidth;
      activeBtn.classList.add('chip-pop');
      window.setTimeout(() => activeBtn.classList.remove('chip-pop'), 380);
    }

    const moved = prev && (Math.abs(prev.left - next.left) > 1 || Math.abs(prev.top - next.top) > 1 || Math.abs(prev.width - next.width) > 1);
    const canElastic = animate && moved && typeof pill.animate === 'function';
    if (canElastic) {
      const sameRow = Math.abs(prev.top - next.top) < 8;
      if (sameRow) {
        // Unmistakable two-phase YouTube-style liquid stretch (380ms):
        // Phase 1 (0 -> 36%): leading edge snaps past target (+6px overshoot) while trailing edge lags!
        // Phase 2 (36% -> 72%): trailing edge catches up with a slight rubber squash (-4px)!
        // Phase 3 (72% -> 100%): crisp spring settle at exact target chip rect (circular ends stay intact via width!)
        const movingRight = next.left >= prev.left;
        const prevRight = prev.left + prev.width;
        const nextRight = next.left + next.width;
        const stretchL = movingRight ? prev.left + Math.min(10, (next.left - prev.left) * 0.08) : Math.max(0, next.left - 6);
        const stretchR = movingRight ? nextRight + 6 : prevRight - Math.min(10, (prevRight - nextRight) * 0.08);
        const stretchW = Math.max(next.width, Math.min(next.width * 3.4, stretchR - stretchL));
        const p1L = movingRight ? (stretchR - stretchW) : stretchL;
        const squashW = Math.max(next.width * 0.94, next.width - 5);
        const squashL = movingRight ? nextRight - squashW : next.left;

        const anim = pill.animate(
          [
            { transform: `translate3d(${prev.left}px, ${prev.top}px, 0)`, width: `${prev.width}px` },
            { transform: `translate3d(${p1L}px, ${next.top}px, 0)`, width: `${stretchW}px`, offset: 0.36 },
            { transform: `translate3d(${squashL}px, ${next.top}px, 0)`, width: `${squashW}px`, offset: 0.72 },
            { transform: `translate3d(${next.left}px, ${next.top}px, 0)`, width: `${next.width}px` }
          ],
          { duration: 390, easing: 'cubic-bezier(0.22, 1.4, 0.36, 1)' }
        );
        anim.onfinish = () => {
          pill.style.width = `${next.width}px`;
          pill.style.height = `${next.height}px`;
          pill.style.transform = `translate3d(${next.left}px, ${next.top}px, 0)`;
        };
      } else {
        // Cross-row stretch-pop fallback (wrapped course pills on narrow phones)
        const anim = pill.animate(
          [
            { transform: `translate3d(${prev.left}px, ${prev.top}px, 0) scale(0.92)`, width: `${prev.width}px`, opacity: 0.55 },
            { transform: `translate3d(${next.left}px, ${next.top}px, 0) scale(1.06)`, width: `${next.width}px`, opacity: 1, offset: 0.65 },
            { transform: `translate3d(${next.left}px, ${next.top}px, 0) scale(1)`, width: `${next.width}px`, opacity: 1 }
          ],
          { duration: 340, easing: 'cubic-bezier(0.22, 1.4, 0.36, 1)' }
        );
        anim.onfinish = () => {
          pill.style.width = `${next.width}px`;
          pill.style.height = `${next.height}px`;
          pill.style.transform = `translate3d(${next.left}px, ${next.top}px, 0)`;
        };
      }
    }
    pill.style.width = `${next.width}px`;
    pill.style.height = `${next.height}px`;
    pill.style.transform = `translate3d(${next.left}px, ${next.top}px, 0)`;
    state.pillRects.set(group, next);
  }

  function initVisualDelight() {
    applyFontScale(state.readerFontScale);

    // Track last tap origin for container-transform / origin-aware reveals
    document.addEventListener('click', (e) => {
      const target = e.target.closest ? e.target.closest('.subject-card, #navAiBtn, #navCmdBtn, #navShortcutsBtn, [data-legal-modal], .card-actions a, .brand') : null;
      if (!target) return;
      const r = target.getBoundingClientRect();
      state.lastTapOrigin = {
        x: e.clientX || (r.left + r.width * 0.5),
        y: e.clientY || (r.top + r.height * 0.5)
      };
      if (target.matches('#navAiBtn, #navCmdBtn, #navShortcutsBtn, .card-actions a')) {
        triggerHaptic(8);
      }
    }, true);

    // Haptic feedback on theme toggle & Padh Liya checkboxes
    document.addEventListener('change', (e) => {
      if (e.target && e.target.matches && e.target.matches('[data-done-checkbox]')) {
        triggerHaptic(10);
      }
    });
    const themeBtn = document.getElementById('themeToggleBtn');
    if (themeBtn) themeBtn.addEventListener('click', () => triggerHaptic(8));

    // Reading progress hairline bar + compact frosted scroll header (> 48px, hysteresis-guarded)
    const bar = document.getElementById('readingProgressBar');
    const navbar = document.querySelector('.navbar');
    let ticking = false;
    let headerScrolled = false;
    const updateOnScroll = () => {
      ticking = false;
      const y = window.scrollY || 0;
      if (bar) {
        const max = document.documentElement.scrollHeight - window.innerHeight;
        const ratio = max > 0 ? Math.max(0, Math.min(1, y / max)) : 0;
        bar.style.transform = `scaleX(${ratio.toFixed(4)})`;
      }
      if (navbar) {
        if (!headerScrolled && y > 48) {
          headerScrolled = true;
          navbar.classList.add('is-scrolled');
        } else if (headerScrolled && y < 24) {
          headerScrolled = false;
          navbar.classList.remove('is-scrolled');
        }
      }
    };
    window.addEventListener('scroll', () => {
      if (!ticking) {
        ticking = true;
        window.requestAnimationFrame(updateOnScroll);
      }
    }, { passive: true });
    window.addEventListener('resize', updateOnScroll, { passive: true });
    updateOnScroll();

    // Desktop hover spotlight radial cursor-follow on subject cards
    if (window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
      document.addEventListener('pointermove', (e) => {
        const card = e.target.closest ? e.target.closest('.subject-card') : null;
        if (!card) return;
        const r = card.getBoundingClientRect();
        card.style.setProperty('--mouse-x', `${(e.clientX - r.left).toFixed(1)}px`);
        card.style.setProperty('--mouse-y', `${(e.clientY - r.top).toFixed(1)}px`);
      }, { passive: true });
    }
  }

  /* ------------------------------------------------------------------------
     Bootstrap
     ------------------------------------------------------------------------ */
  initTheme();
  initVisualDelight();
  initSpeechVoices();
  initOfflineAndSw();
  initLegalModals();
  initGlobalShortcuts();

  window.addEventListener('hashchange', () => {
    renderCurrentRoute();
  });

  renderCurrentRoute();
})();
