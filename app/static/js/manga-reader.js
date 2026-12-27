"use strict";

(() => {
  const root = document.querySelector('[data-role="manga-reader"]');
  if (!root) return;

  const PREFS_KEY = "wn_manga_reader_prefs_v1";
  const mobileQuery = window.matchMedia("(max-width: 767px)");
  const wideQuery = window.matchMedia("(min-width: 900px)");

  const initialPages = (() => {
    try {
      const parsed = JSON.parse(root.dataset.pages || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (_err) {
      return [];
    }
  })();

  const defaultMode = root.dataset.defaultMode === "webtoon" ? "webtoon" : "paged";
  const defaultDirection = root.dataset.defaultDirection === "ltr" ? "ltr" : "rtl";
  const initialPageNum = Math.max(1, Number(root.dataset.initialPage || "1") || 1);

  // Elements
  const hudTop = root.querySelector('[data-role="mr-hud-top"]');
  const hudBottom = root.querySelector('[data-role="mr-hud-bottom"]');
  const chapterLabelEl = root.querySelector('[data-role="mr-chapter-label"]');
  const toastEl = root.querySelector('[data-role="mr-toast"]');
  const zonePillEl = root.querySelector('[data-role="mr-zone-pill"]');
  const stageEl = root.querySelector('[data-role="mr-stage"]');
  const webtoonEl = root.querySelector('[data-role="mr-webtoon"]');
  const pagedEl = root.querySelector('[data-role="mr-paged"]');
  const viewportEl = root.querySelector('[data-role="mr-viewport"]');
  const frameEl = root.querySelector('[data-role="mr-frame"]');
  const endCardEl = root.querySelector('[data-role="mr-end-card"]');
  const seamlessStatusEl = root.querySelector('[data-role="mr-seamless-status"]');
  const scrubber = root.querySelector('[data-role="mr-scrubber"]');
  const counterEl = root.querySelector('[data-role="mr-counter"]');
  const scrubPreview = root.querySelector('[data-role="mr-scrub-preview"]');
  const scrubImg = root.querySelector('[data-role="mr-scrub-img"]');
  const scrubNum = root.querySelector('[data-role="mr-scrub-num"]');
  const settingsBtn = root.querySelector('[data-role="mr-settings-btn"]');
  const popover = root.querySelector('[data-role="mr-popover"]');
  const settingsContent = root.querySelector('[data-role="mr-settings-content"]');
  const tocBtn = root.querySelector('[data-role="mr-toc-btn"]');
  const tocContent = root.querySelector('[data-role="mr-toc-content"]');
  const tapPanQuickBtn = root.querySelector('[data-role="mr-tappan-quick"]');
  const autoScrollQuickBtn = root.querySelector('[data-role="mr-autoscroll-quick"]');

  const modeChips = root.querySelector('[data-role="mr-mode-chips"]');
  const dirGroup = root.querySelector('[data-role="mr-dir-group"]');
  const dirChips = root.querySelector('[data-role="mr-dir-chips"]');
  const fitChips = root.querySelector('[data-role="mr-fit-chips"]');
  const brightnessRange = root.querySelector('[data-role="mr-brightness"]');
  const brightValEl = root.querySelector('[data-role="mr-bright-val"]');
  const speedWrap = root.querySelector('[data-role="mr-autoscroll-speed-wrap"]');
  const speedRange = root.querySelector('[data-role="mr-autoscroll-speed"]');
  const speedValEl = root.querySelector('[data-role="mr-speed-val"]');
  const tapPanToggle = root.querySelector('[data-role="mr-tappan-toggle"]');
  const warmToggle = root.querySelector('[data-role="mr-warm-toggle"]');
  const seamlessToggle = root.querySelector('[data-role="mr-seamless-toggle"]');
  const gapToggle = root.querySelector('[data-role="mr-gap-toggle"]');

  // --- Preferences --------------------------------------------------------------------
  function loadPrefs() {
    const defaults = {
      mode: "auto",
      direction: defaultDirection,
      fit: "width",
      tapPan: false,
      brightness: 100,
      warm: false,
      autoScrollSpeed: 2,
      seamless: true,
      gap: false,
    };
    try {
      const saved = JSON.parse(window.localStorage.getItem(PREFS_KEY) || "{}");
      if (!saved || typeof saved !== "object") return defaults;
      const mode = ["auto", "webtoon", "paged", "double"].includes(saved.mode)
        ? saved.mode
        : defaults.mode;
      const direction = ["rtl", "ltr"].includes(saved.direction)
        ? saved.direction
        : defaults.direction;
      const fit = ["width", "height", "medium"].includes(saved.fit) ? saved.fit : defaults.fit;
      const brightness =
        typeof saved.brightness === "number" && saved.brightness >= 45 && saved.brightness <= 100
          ? saved.brightness
          : defaults.brightness;
      const autoScrollSpeed =
        typeof saved.autoScrollSpeed === "number" &&
        saved.autoScrollSpeed >= 1 &&
        saved.autoScrollSpeed <= 5
          ? saved.autoScrollSpeed
          : defaults.autoScrollSpeed;
      return {
        mode,
        direction,
        fit,
        tapPan: Boolean(saved.tapPan),
        brightness,
        warm: Boolean(saved.warm),
        autoScrollSpeed,
        seamless: saved.seamless === undefined ? true : Boolean(saved.seamless),
        gap: Boolean(saved.gap),
      };
    } catch (_err) {
      return defaults;
    }
  }

  const prefs = loadPrefs();

  function savePrefs() {
    try {
      window.localStorage.setItem(PREFS_KEY, JSON.stringify(prefs));
    } catch (_err) {
      // Storage unavailable.
    }
  }

  function effectiveMode() {
    const chosen = prefs.mode === "auto" ? defaultMode : prefs.mode;
    if (chosen === "double" && !wideQuery.matches) return "paged";
    return chosen;
  }

  // --- State --------------------------------------------------------------------------
  let activeChapter = {
    slugUrl: root.dataset.slugUrl || "",
    volume: root.dataset.volume || "",
    number: root.dataset.number || "",
    name: root.dataset.chapterName || "",
    pages: initialPages,
    nextUrl: root.dataset.nextUrl || "",
    nextLabel: root.dataset.nextLabel || "",
    nextDataUrl: root.dataset.nextDataUrl || "",
  };
  let currentPageNum = Math.min(initialPageNum, Math.max(1, initialPages.length));
  let sheets = [];
  let currentSheetIdx = 0;
  let panStep = 0;
  let hudVisible = true;
  let popoverOpen = false;

  // Manual zoom / pan (paged/double when Tap-Pan is off)
  let zoomScale = 1;
  let panX = 0;
  let panY = 0;

  // Seamless webtoon chapters
  const loadedChapters = new Set([`${activeChapter.volume}:${activeChapter.number}`]);
  let seamlessLoading = false;
  let seamlessNextDataUrl = activeChapter.nextDataUrl;
  let webtoonObserver = null;

  // Autoscroll
  let autoScrollActive = false;
  let autoScrollRaf = null;
  let autoScrollLastTs = 0;

  // --- Toast & HUD --------------------------------------------------------------------
  let toastTimer = null;
  function showToast(msg) {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toastEl.hidden = true;
    }, 1800);
  }

  function setHudVisible(visible) {
    hudVisible = Boolean(visible);
    root.classList.toggle("mg-reader--hud-hidden", !hudVisible);
    if (!hudVisible) closePopover();
  }

  function toggleHud() {
    setHudVisible(!hudVisible);
  }

  function closePopover() {
    if (!popoverOpen) return;
    popoverOpen = false;
    if (popover) popover.hidden = true;
    if (settingsBtn) settingsBtn.setAttribute("aria-expanded", "false");
  }

  // --- Visual filter (Night dim + Warm paper) -----------------------------------------
  function applyVisualFilters() {
    const parts = [];
    if (prefs.brightness < 100) parts.push(`brightness(${prefs.brightness}%)`);
    if (prefs.warm) parts.push("sepia(22%) contrast(96%)");
    if (stageEl) stageEl.style.setProperty("--mg-page-filter", parts.join(" ") || "none");
    root.dataset.fit = prefs.fit;
    root.classList.toggle("mg-reader--gap", prefs.gap);
  }

  // --- Page preloading & resilient <img> factory --------------------------------------
  const preloaded = new Set();
  function preloadPages(pages, fromIndex, count = 4) {
    for (let i = fromIndex; i < Math.min(pages.length, fromIndex + count); i += 1) {
      const url = pages[i]?.url;
      if (!url || preloaded.has(url)) continue;
      preloaded.add(url);
      const img = new Image();
      img.decoding = "async";
      img.src = url;
    }
  }

  function buildPageSlot(page, { eager = false, chapterMeta = null } = {}) {
    const figure = document.createElement("figure");
    figure.className = "mg-page-slot";
    figure.dataset.pageNumber = String(page.number);
    if (chapterMeta) {
      figure.dataset.chVolume = chapterMeta.volume;
      figure.dataset.chNumber = chapterMeta.number;
      figure.dataset.chName = chapterMeta.name || "";
      figure.dataset.chTotal = String(chapterMeta.pages.length);
      figure.dataset.chUrl = chapterMeta.chapterUrl || "";
    }
    if (page.width > 0 && page.height > 0) {
      figure.style.aspectRatio = `${page.width} / ${page.height}`;
    }

    const img = document.createElement("img");
    img.className = "mg-page-img";
    img.alt = `Страница ${page.number}`;
    img.decoding = "async";
    img.loading = eager ? "eager" : "lazy";
    img.draggable = false;
    img.src = page.url;

    const retryWrap = document.createElement("div");
    retryWrap.className = "mg-page-retry";
    retryWrap.hidden = true;
    const retryText = document.createElement("span");
    retryText.textContent = `Страница ${page.number} не загрузилась`;
    const retryBtn = document.createElement("button");
    retryBtn.type = "button";
    retryBtn.className = "wn-btn wn-btn--secondary";
    retryBtn.textContent = "Повторить";
    let retryCount = 0;
    retryBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      retryCount += 1;
      retryWrap.hidden = true;
      figure.classList.add("is-loading");
      const sep = page.url.includes("?") ? "&" : "?";
      img.src = `${page.url}${sep}retry=${retryCount}`;
    });
    retryWrap.append(retryText, retryBtn);

    figure.classList.add("is-loading");
    img.addEventListener("load", () => {
      figure.classList.remove("is-loading");
      retryWrap.hidden = true;
      if (!page.width && img.naturalWidth && img.naturalHeight) {
        figure.style.aspectRatio = `${img.naturalWidth} / ${img.naturalHeight}`;
      }
    });
    img.addEventListener("error", () => {
      figure.classList.remove("is-loading");
      retryWrap.hidden = false;
    });

    figure.append(img, retryWrap);
    return figure;
  }

  // --- Progress & event broadcasting (for PR 385) -------------------------------------
  function updateCounterUi(pageNum, total) {
    const safeTotal = Math.max(1, total);
    const clamped = Math.max(1, Math.min(safeTotal, pageNum));
    currentPageNum = clamped;
    if (scrubber) {
      scrubber.max = String(safeTotal);
      scrubber.value = String(clamped);
    }
    if (counterEl) {
      counterEl.textContent = `${clamped} / ${safeTotal}`;
    }
    root.dispatchEvent(
      new CustomEvent("mg:pagechange", {
        detail: {
          slugUrl: activeChapter.slugUrl,
          volume: activeChapter.volume,
          number: activeChapter.number,
          page: clamped,
          totalPages: safeTotal,
        },
      })
    );
  }

  // --- Guided Tap-Pan zones -----------------------------------------------------------
  function tapPanZonesFor(sheet) {
    const isSpread = sheet.length === 1 && sheet[0].is_spread;
    if (isSpread) {
      if (prefs.direction === "rtl") {
        return [
          { x: -24, y: 0, scale: 1.9, label: "1/2 · Правая половина" },
          { x: 24, y: 0, scale: 1.9, label: "2/2 · Левая половина" },
        ];
      }
      return [
        { x: 24, y: 0, scale: 1.9, label: "1/2 · Левая половина" },
        { x: -24, y: 0, scale: 1.9, label: "2/2 · Правая половина" },
      ];
    }
    if (prefs.direction === "rtl") {
      return [
        { x: -20, y: 20, scale: 1.72, label: "1/4 · Верх-право" },
        { x: 20, y: 20, scale: 1.72, label: "2/4 · Верх-лево" },
        { x: -20, y: -20, scale: 1.72, label: "3/4 · Низ-право" },
        { x: 20, y: -20, scale: 1.72, label: "4/4 · Низ-лево" },
      ];
    }
    return [
      { x: 20, y: 20, scale: 1.72, label: "1/4 · Верх-лево" },
      { x: -20, y: 20, scale: 1.72, label: "2/4 · Верх-право" },
      { x: 20, y: -20, scale: 1.72, label: "3/4 · Низ-лево" },
      { x: -20, y: -20, scale: 1.72, label: "4/4 · Низ-право" },
    ];
  }

  function applyFrameTransform() {
    if (!frameEl) return;
    const mode = effectiveMode();
    if (mode !== "webtoon" && prefs.tapPan && sheets[currentSheetIdx]) {
      const zones = tapPanZonesFor(sheets[currentSheetIdx]);
      const zone = zones[Math.min(panStep, zones.length - 1)];
      frameEl.classList.add("is-tappan-anim");
      frameEl.style.transform = `scale(${zone.scale}) translate3d(${zone.x}%, ${zone.y}%, 0)`;
      if (zonePillEl) {
        zonePillEl.textContent = `Tap-Pan · ${zone.label}`;
        zonePillEl.hidden = false;
      }
      return;
    }
    if (zonePillEl) zonePillEl.hidden = true;
    frameEl.classList.remove("is-tappan-anim");
    if (zoomScale > 1.01) {
      frameEl.style.transform = `translate3d(${panX}px, ${panY}px, 0) scale(${zoomScale})`;
    } else {
      zoomScale = 1;
      panX = 0;
      panY = 0;
      frameEl.style.transform = "";
    }
  }

  function resetManualZoom() {
    zoomScale = 1;
    panX = 0;
    panY = 0;
    applyFrameTransform();
  }

  // --- Paged & Double-page engine -----------------------------------------------------
  function buildSheets(pages, mode) {
    if (mode !== "double") {
      return pages.map((p) => [p]);
    }
    const result = [];
    let i = 0;
    while (i < pages.length) {
      const cur = pages[i];
      if (cur.is_spread || i === 0 || i + 1 >= pages.length || pages[i + 1].is_spread) {
        result.push([cur]);
        i += 1;
      } else {
        result.push([cur, pages[i + 1]]);
        i += 2;
      }
    }
    return result;
  }

  function sheetIndexForPage(pageNum) {
    const idx = sheets.findIndex((sh) => sh.some((p) => p.number === pageNum));
    return idx >= 0 ? idx : 0;
  }

  function renderCurrentSheet({ step = 0 } = {}) {
    if (!frameEl || !sheets.length) return;
    currentSheetIdx = Math.max(0, Math.min(sheets.length - 1, currentSheetIdx));
    const sheet = sheets[currentSheetIdx];
    const zones = tapPanZonesFor(sheet);
    panStep = step < 0 ? zones.length - 1 : Math.min(step, zones.length - 1);
    zoomScale = 1;
    panX = 0;
    panY = 0;

    frameEl.innerHTML = "";
    frameEl.classList.toggle("is-double", sheet.length > 1);
    frameEl.classList.toggle("is-rtl", prefs.direction === "rtl");

    sheet.forEach((page) => {
      const slot = buildPageSlot(page, { eager: true });
      frameEl.appendChild(slot);
    });

    if (endCardEl) endCardEl.hidden = true;
    applyFrameTransform();

    const firstPage = sheet[0];
    updateCounterUi(firstPage.number, activeChapter.pages.length);

    const flatIdx = activeChapter.pages.findIndex((p) => p.number === firstPage.number);
    if (flatIdx >= 0) preloadPages(activeChapter.pages, flatIdx + sheet.length, 4);
  }

  function stepForward() {
    if (effectiveMode() === "webtoon") return;
    if (prefs.tapPan && sheets[currentSheetIdx]) {
      const zones = tapPanZonesFor(sheets[currentSheetIdx]);
      if (panStep < zones.length - 1) {
        panStep += 1;
        applyFrameTransform();
        return;
      }
    }
    if (currentSheetIdx < sheets.length - 1) {
      currentSheetIdx += 1;
      renderCurrentSheet({ step: 0 });
    } else if (endCardEl) {
      // Show end-of-chapter card cleanly without accidental redirect on a stray tap
      setHudVisible(true);
      endCardEl.hidden = false;
      endCardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  function stepBackward() {
    if (effectiveMode() === "webtoon") return;
    if (endCardEl && !endCardEl.hidden) {
      endCardEl.hidden = true;
      return;
    }
    if (prefs.tapPan && sheets[currentSheetIdx] && panStep > 0) {
      panStep -= 1;
      applyFrameTransform();
      return;
    }
    if (currentSheetIdx > 0) {
      currentSheetIdx -= 1;
      renderCurrentSheet({ step: prefs.tapPan ? -1 : 0 });
    } else if (root.dataset.prevUrl) {
      showToast("Это первая страница главы");
    }
  }

  // --- Webtoon mode + seamless next-chapter loading -----------------------------------
  function appendWebtoonChapter(chData, { isInitial = false } = {}) {
    if (!webtoonEl) return;
    if (!isInitial) {
      const divider = document.createElement("div");
      divider.className = "mg-ch-divider";
      divider.textContent = `Том ${chData.volume} · Глава ${chData.number}${chData.name ? ` — ${chData.name}` : ""}`;
      webtoonEl.appendChild(divider);
    }
    chData.pages.forEach((page, idx) => {
      const slot = buildPageSlot(page, {
        eager: isInitial && idx < 3,
        chapterMeta: chData,
      });
      webtoonEl.appendChild(slot);
      if (webtoonObserver) webtoonObserver.observe(slot);
    });
  }

  async function maybeLoadNextChapterSeamlessly() {
    if (
      effectiveMode() !== "webtoon" ||
      !prefs.seamless ||
      seamlessLoading ||
      !seamlessNextDataUrl
    ) {
      return;
    }
    const nearBottom =
      window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 1400;
    if (!nearBottom) return;

    seamlessLoading = true;
    if (seamlessStatusEl) seamlessStatusEl.hidden = false;
    try {
      const res = await fetch(seamlessNextDataUrl, { headers: { Accept: "application/json" } });
      if (!res.ok) {
        // 409 (multiple translations) or error: fall back to end card
        seamlessNextDataUrl = "";
        if (endCardEl) endCardEl.hidden = false;
        return;
      }
      const data = await res.json();
      const key = `${data.volume}:${data.number}`;
      if (loadedChapters.has(key) || !Array.isArray(data.pages) || !data.pages.length) {
        seamlessNextDataUrl = "";
        if (endCardEl) endCardEl.hidden = false;
        return;
      }
      loadedChapters.add(key);
      const chMeta = {
        slugUrl: data.slug_url,
        volume: data.volume,
        number: data.number,
        name: data.name || "",
        chapterUrl: data.chapter_url,
        pages: data.pages,
      };
      appendWebtoonChapter(chMeta, { isInitial: false });
      seamlessNextDataUrl = data.next_data_url || "";
      if (!seamlessNextDataUrl && endCardEl) {
        endCardEl.hidden = false;
      }
    } catch (_err) {
      seamlessNextDataUrl = "";
      if (endCardEl) endCardEl.hidden = false;
    } finally {
      seamlessLoading = false;
      if (seamlessStatusEl) seamlessStatusEl.hidden = true;
    }
  }

  function renderWebtoon() {
    if (!webtoonEl) return;
    if (webtoonObserver) webtoonObserver.disconnect();
    webtoonEl.innerHTML = "";
    loadedChapters.clear();
    loadedChapters.add(`${activeChapter.volume}:${activeChapter.number}`);
    seamlessNextDataUrl = activeChapter.nextDataUrl;

    webtoonObserver = new IntersectionObserver(
      (entries) => {
        let best = null;
        for (const entry of entries) {
          if (entry.isIntersecting && (!best || entry.intersectionRatio > best.intersectionRatio)) {
            best = entry;
          }
        }
        if (!best) return;
        const el = best.target;
        const pNum = Number(el.dataset.pageNumber || "1");
        const total = Number(el.dataset.chTotal || activeChapter.pages.length);
        const chVol = el.dataset.chVolume;
        const chNum = el.dataset.chNumber;
        if (chVol && chNum && (chVol !== activeChapter.volume || chNum !== activeChapter.number)) {
          activeChapter.volume = chVol;
          activeChapter.number = chNum;
          activeChapter.name = el.dataset.chName || "";
          if (chapterLabelEl) {
            chapterLabelEl.textContent = `Том ${chVol} · Глава ${chNum}${activeChapter.name ? ` — ${activeChapter.name}` : ""}`;
          }
          if (el.dataset.chUrl) {
            window.history.replaceState(null, "", el.dataset.chUrl);
          }
        }
        updateCounterUi(pNum, total);
      },
      { threshold: [0.15, 0.5] }
    );

    appendWebtoonChapter(
      {
        slugUrl: activeChapter.slugUrl,
        volume: activeChapter.volume,
        number: activeChapter.number,
        name: activeChapter.name,
        chapterUrl: window.location.pathname + window.location.search,
        pages: activeChapter.pages,
      },
      { isInitial: true }
    );

    if (endCardEl) {
      endCardEl.hidden = Boolean(prefs.seamless && seamlessNextDataUrl);
    }
    updateCounterUi(currentPageNum, activeChapter.pages.length);

    if (currentPageNum > 1) {
      const target = webtoonEl.querySelector(`[data-page-number="${currentPageNum}"]`);
      if (target) {
        window.requestAnimationFrame(() => target.scrollIntoView({ block: "start" }));
      }
    }
  }

  // --- Autoscroll (Webtoon) -----------------------------------------------------------
  function stopAutoScroll({ silent = false } = {}) {
    if (!autoScrollActive) return;
    autoScrollActive = false;
    if (autoScrollRaf) window.cancelAnimationFrame(autoScrollRaf);
    autoScrollRaf = null;
    if (autoScrollQuickBtn) {
      autoScrollQuickBtn.classList.remove("is-active");
      autoScrollQuickBtn.setAttribute("aria-pressed", "false");
    }
    if (!silent) showToast("Автоскролл на паузе");
  }

  function startAutoScroll() {
    if (effectiveMode() !== "webtoon") return;
    autoScrollActive = true;
    autoScrollLastTs = 0;
    if (autoScrollQuickBtn) {
      autoScrollQuickBtn.classList.add("is-active");
      autoScrollQuickBtn.setAttribute("aria-pressed", "true");
    }
    setHudVisible(false);
    const step = (ts) => {
      if (!autoScrollActive) return;
      if (!autoScrollLastTs) autoScrollLastTs = ts;
      const dt = Math.min(0.1, (ts - autoScrollLastTs) / 1000);
      autoScrollLastTs = ts;
      const pxPerSec = prefs.autoScrollSpeed * 44;
      window.scrollBy(0, pxPerSec * dt);
      maybeLoadNextChapterSeamlessly();
      const atBottom =
        window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 2;
      if (atBottom && !seamlessLoading && !seamlessNextDataUrl) {
        stopAutoScroll({ silent: true });
        setHudVisible(true);
        return;
      }
      autoScrollRaf = window.requestAnimationFrame(step);
    };
    autoScrollRaf = window.requestAnimationFrame(step);
  }

  if (autoScrollQuickBtn) {
    autoScrollQuickBtn.addEventListener("click", () => {
      if (autoScrollActive) stopAutoScroll();
      else startAutoScroll();
    });
  }

  // Pause autoscroll immediately on user scroll/touch interaction
  window.addEventListener("wheel", () => {
    if (autoScrollActive) stopAutoScroll();
  }, { passive: true });

  window.addEventListener("scroll", () => {
    if (effectiveMode() === "webtoon") {
      maybeLoadNextChapterSeamlessly();
    }
  }, { passive: true });

  // --- Mode mount / switch ------------------------------------------------------------
  function syncSettingsUi() {
    const mode = effectiveMode();
    if (modeChips) {
      modeChips.querySelectorAll("button").forEach((btn) => {
        const on = btn.dataset.mode === prefs.mode;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    if (dirChips) {
      dirChips.querySelectorAll("button").forEach((btn) => {
        const on = btn.dataset.dir === prefs.direction;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    if (fitChips) {
      fitChips.querySelectorAll("button").forEach((btn) => {
        const on = btn.dataset.fit === prefs.fit;
        btn.classList.toggle("is-active", on);
        btn.setAttribute("aria-pressed", on ? "true" : "false");
      });
    }
    if (dirGroup) dirGroup.hidden = mode === "webtoon";
    if (speedWrap) speedWrap.hidden = mode !== "webtoon";
    if (brightnessRange) brightnessRange.value = String(prefs.brightness);
    if (brightValEl) brightValEl.textContent = `${prefs.brightness}%`;
    if (speedRange) speedRange.value = String(prefs.autoScrollSpeed);
    if (speedValEl) speedValEl.textContent = `${prefs.autoScrollSpeed}×`;
    if (tapPanToggle) tapPanToggle.checked = prefs.tapPan;
    if (warmToggle) warmToggle.checked = prefs.warm;
    if (seamlessToggle) seamlessToggle.checked = prefs.seamless;
    if (gapToggle) gapToggle.checked = prefs.gap;

    if (tapPanQuickBtn) {
      tapPanQuickBtn.hidden = mode === "webtoon";
      tapPanQuickBtn.classList.toggle("is-active", prefs.tapPan);
      tapPanQuickBtn.setAttribute("aria-pressed", prefs.tapPan ? "true" : "false");
    }
    if (autoScrollQuickBtn) {
      autoScrollQuickBtn.hidden = mode !== "webtoon";
    }
  }

  function mountMode() {
    stopAutoScroll({ silent: true });
    const mode = effectiveMode();
    root.dataset.activeMode = mode;
    applyVisualFilters();
    syncSettingsUi();

    if (mode === "webtoon") {
      if (pagedEl) pagedEl.hidden = true;
      if (webtoonEl) webtoonEl.hidden = false;
      if (zonePillEl) zonePillEl.hidden = true;
      renderWebtoon();
    } else {
      if (webtoonEl) webtoonEl.hidden = true;
      if (pagedEl) pagedEl.hidden = false;
      sheets = buildSheets(activeChapter.pages, mode);
      currentSheetIdx = sheetIndexForPage(currentPageNum);
      renderCurrentSheet({ step: 0 });
    }
  }

  function goToPage(pageNum) {
    const safe = Math.max(1, Math.min(activeChapter.pages.length || 1, Number(pageNum) || 1));
    currentPageNum = safe;
    if (effectiveMode() === "webtoon") {
      const target = webtoonEl?.querySelector(`[data-page-number="${safe}"]`);
      if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
      updateCounterUi(safe, activeChapter.pages.length);
    } else {
      currentSheetIdx = sheetIndexForPage(safe);
      renderCurrentSheet({ step: 0 });
    }
  }

  // --- Tap, swipe, pinch-to-zoom, double-tap gestures ---------------------------------
  if (webtoonEl) {
    webtoonEl.addEventListener("click", (event) => {
      if (event.target.closest("button, a")) return;
      if (autoScrollActive) {
        stopAutoScroll();
        return;
      }
      if (popoverOpen) {
        closePopover();
        return;
      }
      toggleHud();
    });
  }

  if (viewportEl) {
    let touchStartX = 0;
    let touchStartY = 0;
    let touchStartTime = 0;
    let pinchStartDist = 0;
    let pinchStartScale = 1;
    let isDraggingPan = false;
    let dragOriginX = 0;
    let dragOriginY = 0;
    let lastTapTs = 0;
    let tapTimer = null;

    const dist = (t1, t2) => Math.hypot(t1.clientX - t2.clientX, t1.clientY - t2.clientY);

    viewportEl.addEventListener("touchstart", (event) => {
      if (event.touches.length === 2) {
        window.clearTimeout(tapTimer);
        pinchStartDist = dist(event.touches[0], event.touches[1]);
        pinchStartScale = zoomScale;
        return;
      }
      if (event.touches.length === 1) {
        const t = event.touches[0];
        touchStartX = t.clientX;
        touchStartY = t.clientY;
        touchStartTime = Date.now();
        if (zoomScale > 1.01) {
          isDraggingPan = true;
          dragOriginX = t.clientX - panX;
          dragOriginY = t.clientY - panY;
        }
      }
    }, { passive: true });

    viewportEl.addEventListener("touchmove", (event) => {
      if (event.touches.length === 2 && pinchStartDist > 0) {
        event.preventDefault();
        const scale = (dist(event.touches[0], event.touches[1]) / pinchStartDist) * pinchStartScale;
        zoomScale = Math.max(1, Math.min(3.2, scale));
        if (zoomScale <= 1.02) {
          panX = 0;
          panY = 0;
        }
        applyFrameTransform();
        return;
      }
      if (event.touches.length === 1 && isDraggingPan && zoomScale > 1.01) {
        event.preventDefault();
        const t = event.touches[0];
        panX = t.clientX - dragOriginX;
        panY = t.clientY - dragOriginY;
        applyFrameTransform();
      }
    }, { passive: false });

    viewportEl.addEventListener("touchend", (event) => {
      if (event.touches.length < 2) pinchStartDist = 0;
      if (isDraggingPan) {
        isDraggingPan = false;
        return;
      }
      if (event.changedTouches.length !== 1 || zoomScale > 1.01) return;
      const t = event.changedTouches[0];
      const dx = t.clientX - touchStartX;
      const dy = t.clientY - touchStartY;
      const dt = Date.now() - touchStartTime;
      if (dt < 450 && Math.abs(dx) > 55 && Math.abs(dx) > Math.abs(dy) * 1.3) {
        // Horizontal swipe
        const swipeForward = prefs.direction === "rtl" ? dx > 0 : dx < 0;
        if (swipeForward) stepForward();
        else stepBackward();
      }
    }, { passive: true });

    viewportEl.addEventListener("click", (event) => {
      if (event.target.closest("button, a")) return;
      if (popoverOpen) {
        closePopover();
        return;
      }
      const now = Date.now();
      if (!prefs.tapPan && now - lastTapTs < 280) {
        window.clearTimeout(tapTimer);
        lastTapTs = 0;
        if (zoomScale > 1.05) {
          resetManualZoom();
        } else {
          zoomScale = 2.1;
          const rect = viewportEl.getBoundingClientRect();
          panX = (rect.left + rect.width / 2 - event.clientX) * 0.7;
          panY = (rect.top + rect.height / 2 - event.clientY) * 0.7;
          applyFrameTransform();
        }
        return;
      }
      lastTapTs = now;

      const handleSingleTap = () => {
        if (zoomScale > 1.05) return;
        const rect = viewportEl.getBoundingClientRect();
        const relX = (event.clientX - rect.left) / (rect.width || 1);
        if (relX >= 0.3 && relX <= 0.7) {
          toggleHud();
          return;
        }
        const clickedLeft = relX < 0.3;
        const goForward = prefs.direction === "rtl" ? clickedLeft : !clickedLeft;
        if (goForward) stepForward();
        else stepBackward();
      };

      if (prefs.tapPan) {
        handleSingleTap();
      } else {
        window.clearTimeout(tapTimer);
        tapTimer = window.setTimeout(handleSingleTap, 220);
      }
    });
  }

  // --- Scrubber with debounced crop preview -------------------------------------------
  let scrubPreviewTimer = null;
  if (scrubber) {
    scrubber.addEventListener("input", () => {
      const targetNum = Number(scrubber.value);
      if (counterEl) counterEl.textContent = `${targetNum} / ${activeChapter.pages.length}`;
      const pageObj = activeChapter.pages.find((p) => p.number === targetNum);
      if (scrubPreview && scrubNum && pageObj) {
        scrubNum.textContent = `Стр. ${targetNum}`;
        scrubPreview.hidden = false;
        window.clearTimeout(scrubPreviewTimer);
        scrubPreviewTimer = window.setTimeout(() => {
          if (scrubImg && pageObj.thumb_url) {
            scrubImg.src = pageObj.thumb_url;
          }
        }, 120);
      }
    });
    const commitScrub = () => {
      window.clearTimeout(scrubPreviewTimer);
      if (scrubPreview) scrubPreview.hidden = true;
      goToPage(Number(scrubber.value));
    };
    scrubber.addEventListener("change", commitScrub);
    scrubber.addEventListener("pointerup", () => {
      if (scrubPreview) scrubPreview.hidden = true;
    });
  }

  // --- Settings popover / mobile bottom sheet & quick TOC -----------------------------
  if (settingsBtn && popover && settingsContent) {
    settingsBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      stopAutoScroll({ silent: true });
      if (mobileQuery.matches && window.bottomSheet) {
        window.bottomSheet.open({
          title: "Настройки читалки",
          content: settingsContent,
          opener: settingsBtn,
        });
        return;
      }
      popoverOpen = !popoverOpen;
      popover.hidden = !popoverOpen;
      settingsBtn.setAttribute("aria-expanded", popoverOpen ? "true" : "false");
    });

    document.addEventListener("click", (event) => {
      if (popoverOpen && !popover.contains(event.target) && !settingsBtn.contains(event.target)) {
        closePopover();
      }
    });
  }

  if (tocBtn && tocContent) {
    tocBtn.addEventListener("click", () => {
      stopAutoScroll({ silent: true });
      closePopover();
      if (window.bottomSheet) {
        window.bottomSheet.open({
          title: "Оглавление",
          content: tocContent,
          opener: tocBtn,
        });
      } else {
        window.location.href = root.dataset.titleHref || "/manga";
      }
    });
  }

  // Wire settings controls
  if (modeChips) {
    modeChips.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        prefs.mode = btn.dataset.mode;
        savePrefs();
        mountMode();
      });
    });
  }

  if (dirChips) {
    dirChips.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        prefs.direction = btn.dataset.dir;
        savePrefs();
        syncSettingsUi();
        if (effectiveMode() !== "webtoon") renderCurrentSheet({ step: 0 });
      });
    });
  }

  if (fitChips) {
    fitChips.querySelectorAll("button").forEach((btn) => {
      btn.addEventListener("click", () => {
        prefs.fit = btn.dataset.fit;
        savePrefs();
        applyVisualFilters();
        syncSettingsUi();
      });
    });
  }

  if (brightnessRange) {
    brightnessRange.addEventListener("input", () => {
      prefs.brightness = Number(brightnessRange.value);
      savePrefs();
      applyVisualFilters();
      syncSettingsUi();
    });
  }

  if (speedRange) {
    speedRange.addEventListener("input", () => {
      prefs.autoScrollSpeed = Number(speedRange.value);
      savePrefs();
      syncSettingsUi();
    });
  }

  function setTapPan(enabled) {
    prefs.tapPan = Boolean(enabled);
    if (prefs.tapPan && effectiveMode() === "webtoon") {
      prefs.mode = "paged";
      savePrefs();
      mountMode();
      showToast("Tap-Pan включён — тапайте по краям для обхода кадров");
      return;
    }
    savePrefs();
    syncSettingsUi();
    if (effectiveMode() !== "webtoon") {
      panStep = 0;
      applyFrameTransform();
    }
    showToast(prefs.tapPan ? "Tap-Pan: тапайте для обхода кадров" : "Tap-Pan выключен");
  }

  if (tapPanToggle) tapPanToggle.addEventListener("change", () => setTapPan(tapPanToggle.checked));
  if (tapPanQuickBtn) tapPanQuickBtn.addEventListener("click", () => setTapPan(!prefs.tapPan));

  if (warmToggle) {
    warmToggle.addEventListener("change", () => {
      prefs.warm = warmToggle.checked;
      savePrefs();
      applyVisualFilters();
    });
  }

  if (seamlessToggle) {
    seamlessToggle.addEventListener("change", () => {
      prefs.seamless = seamlessToggle.checked;
      savePrefs();
      if (effectiveMode() === "webtoon" && endCardEl) {
        endCardEl.hidden = Boolean(prefs.seamless && seamlessNextDataUrl);
      }
    });
  }

  if (gapToggle) {
    gapToggle.addEventListener("change", () => {
      prefs.gap = gapToggle.checked;
      savePrefs();
      applyVisualFilters();
    });
  }

  wideQuery.addEventListener("change", () => {
    if (prefs.mode === "double") mountMode();
  });

  // --- Desktop keyboard shortcuts -----------------------------------------------------
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    if (
      target instanceof HTMLElement &&
      (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
    ) {
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;

    const key = event.key.toLowerCase();
    if (event.key === "ArrowLeft") {
      if (effectiveMode() !== "webtoon") {
        event.preventDefault();
        if (prefs.direction === "rtl") stepForward();
        else stepBackward();
      }
    } else if (event.key === "ArrowRight") {
      if (effectiveMode() !== "webtoon") {
        event.preventDefault();
        if (prefs.direction === "rtl") stepBackward();
        else stepForward();
      }
    } else if (key === " ") {
      event.preventDefault();
      if (effectiveMode() === "webtoon") {
        if (autoScrollActive) stopAutoScroll();
        else startAutoScroll();
      } else {
        stepForward();
      }
    } else if (key === "s") {
      event.preventDefault();
      settingsBtn?.click();
    } else if (key === "z") {
      event.preventDefault();
      setTapPan(!prefs.tapPan);
    } else if (key === "Escape") {
      if (popoverOpen) closePopover();
      else if (zoomScale > 1.05) resetManualZoom();
      else setHudVisible(!hudVisible);
    }
  });

  // Expose minimal API for PR 385 watch/reading progress sync
  root._mangaReader = {
    goToPage,
    getState() {
      return {
        slugUrl: activeChapter.slugUrl,
        volume: activeChapter.volume,
        number: activeChapter.number,
        page: currentPageNum,
        totalPages: activeChapter.pages.length,
      };
    },
  };

  // Keep references to HUD bars so linters/audits see both wired
  void hudTop;
  void hudBottom;

  mountMode();
})();
