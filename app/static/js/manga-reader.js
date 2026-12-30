"use strict";

(() => {
  const root = document.querySelector('[data-role="manga-reader"]');
  if (!root) return;

  const PREFS_KEY = "wn_manga_reader_prefs_v1";
  const mobileQuery = window.matchMedia("(max-width: 767px)");
  const wideQuery = window.matchMedia("(min-width: 900px), (orientation: landscape) and (min-width: 700px)");
  const desktopMinimapQuery = window.matchMedia("(min-width: 1024px)");
  const hasAiPanelsChapter = root.dataset.hasAiPanels === "1";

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
  const mobileSubEl = root.querySelector('[data-role="mr-mobile-sub"]');
  const toastEl = root.querySelector('[data-role="mr-toast"]');
  const guidedBarEl = root.querySelector('[data-role="mr-guided-bar"]');
  const zonePillEl = root.querySelector('[data-role="mr-zone-pill"]');
  const overviewQuickBtn = root.querySelector('[data-role="mr-overview-quick"]');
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
  const minimapQuickBtn = root.querySelector('[data-role="mr-minimap-quick"]');
  const autoScrollQuickBtn = root.querySelector('[data-role="mr-autoscroll-quick"]');
  const panelDotsEl = root.querySelector('[data-role="mr-panel-dots"]');
  const minimapEl = root.querySelector('[data-role="mr-minimap"]');
  const minimapImg = root.querySelector('[data-role="mr-minimap-img"]');
  const minimapSvg = root.querySelector('[data-role="mr-minimap-svg"]');
  const minimapChips = root.querySelector('[data-role="mr-minimap-chips"]');
  const minimapCount = root.querySelector('[data-role="mr-minimap-count"]');
  const overviewBtn = root.querySelector('[data-role="mr-overview-btn"]');

  const modeChips = root.querySelector('[data-role="mr-mode-chips"]');
  const dirGroup = root.querySelector('[data-role="mr-dir-group"]');
  const dirChips = root.querySelector('[data-role="mr-dir-chips"]');
  const fitChips = root.querySelector('[data-role="mr-fit-chips"]');
  const brightnessRange = root.querySelector('[data-role="mr-brightness"]');
  const brightValEl = root.querySelector('[data-role="mr-bright-val"]');
  const dimWrap = root.querySelector('[data-role="mr-guided-dim-wrap"]');
  const dimRange = root.querySelector('[data-role="mr-spotlight-dim"]');
  const dimValEl = root.querySelector('[data-role="mr-dim-val"]');
  const speedWrap = root.querySelector('[data-role="mr-autoscroll-speed-wrap"]');
  const speedRange = root.querySelector('[data-role="mr-autoscroll-speed"]');
  const speedValEl = root.querySelector('[data-role="mr-speed-val"]');
  const tapPanToggle = root.querySelector('[data-role="mr-tappan-toggle"]');
  const spotlightToggle = root.querySelector('[data-role="mr-spotlight-toggle"]');
  const overviewFirstToggle = root.querySelector('[data-role="mr-overview-first-toggle"]');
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
      spotlight: true,
      spotlightDim: 38,
      overviewFirst: true,
      minimap: true,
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
      const spotlightDim =
        typeof saved.spotlightDim === "number" &&
        saved.spotlightDim >= 0 &&
        saved.spotlightDim <= 80
          ? saved.spotlightDim
          : defaults.spotlightDim;
      return {
        mode,
        direction,
        fit,
        tapPan: Boolean(saved.tapPan),
        spotlight: saved.spotlight === undefined ? true : Boolean(saved.spotlight),
        spotlightDim,
        overviewFirst: saved.overviewFirst === undefined ? true : Boolean(saved.overviewFirst),
        minimap: saved.minimap === undefined ? true : Boolean(saved.minimap),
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
  let autoZoomTimer = null;
  let pageGhostTimer = null;

  // User zoom / pan (works both in normal paged mode and on top of Guided View frames)
  let zoomScale = 1;
  let panX = 0;
  let panY = 0;

  const AUTO_OVERVIEW_MIN_PANELS = 3;
  const AUTO_OVERVIEW_DELAY_MS = 420;

  function cancelAutoOverview() {
    if (autoZoomTimer !== null) {
      window.clearTimeout(autoZoomTimer);
      autoZoomTimer = null;
    }
  }

  // Seamless webtoon chapters
  const loadedChapters = new Set([`${activeChapter.volume}:${activeChapter.number}`]);
  let seamlessLoading = false;
  let seamlessNextDataUrl = activeChapter.nextDataUrl;
  let seamlessAbortController = null;
  let webtoonObserver = null;
  let lazyWatchdogObserver = null;
  let activeSheetCleanups = [];
  let webtoonCleanups = [];
  let preloadTimer = null;

  const PAGE_LOAD_TIMEOUT_MS = 22000;
  const MAX_AUTO_RETRIES = 2;
  const PRELOAD_AHEAD = 2;
  const PRELOAD_DELAY_MS = 220;
  const SEAMLESS_FETCH_TIMEOUT_MS = 18000;
  const MAX_SEAMLESS_RETRIES = 1;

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
  const preloaded = new Map();
  const MAX_PRELOAD_REFS = 12;

  function abortPreloadImage(img) {
    if (img && !img.complete) {
      img.removeAttribute("src");
    }
  }

  function cancelPendingPreloadTimer() {
    if (preloadTimer !== null) {
      window.clearTimeout(preloadTimer);
      preloadTimer = null;
    }
  }

  function preloadPages(pages, fromIndex, count = PRELOAD_AHEAD, keepUrls = null) {
    const desired = new Set(keepUrls || []);
    for (let i = fromIndex; i < Math.min(pages.length, fromIndex + count); i += 1) {
      const url = pages[i]?.url;
      if (url) desired.add(url);
    }

    // Abort stale in-flight preloads from previous sheets so they don't starve
    // the browser's connection pool or the server's image host pacer.
    for (const [url, img] of preloaded.entries()) {
      if (!desired.has(url) && !img.complete) {
        abortPreloadImage(img);
        preloaded.delete(url);
      }
    }

    for (let i = fromIndex; i < Math.min(pages.length, fromIndex + count); i += 1) {
      const url = pages[i]?.url;
      if (!url || preloaded.has(url)) continue;
      const img = new Image();
      img.decoding = "async";
      img.addEventListener(
        "error",
        () => {
          if (preloaded.get(url) === img) preloaded.delete(url);
        },
        { once: true }
      );
      img.src = url;
      preloaded.set(url, img);
      if (preloaded.size > MAX_PRELOAD_REFS) {
        const oldestKey = preloaded.keys().next().value;
        if (oldestKey !== undefined) {
          abortPreloadImage(preloaded.get(oldestKey));
          preloaded.delete(oldestKey);
        }
      }
    }
  }

  function runSlotCleanups(list) {
    while (list.length) {
      const fn = list.pop();
      try {
        fn();
      } catch (_err) {
        // Ignore cleanup errors.
      }
    }
  }

  function buildPageSlot(
    page,
    { eager = false, chapterMeta = null, onLoad = null, onError = null } = {}
  ) {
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
    let autoRetries = 0;
    let attemptId = 0;
    let loaded = false;
    let disposed = false;
    let watchdogArmed = eager;
    let watchdogTimer = null;
    let retryTimer = null;
    let loadStartedAt = 0;

    const clearTimers = () => {
      if (watchdogTimer !== null) {
        window.clearTimeout(watchdogTimer);
        watchdogTimer = null;
      }
      if (retryTimer !== null) {
        window.clearTimeout(retryTimer);
        retryTimer = null;
      }
    };

    const urlForAttempt = (num) => {
      if (num <= 0) return page.url;
      const sep = page.url.includes("?") ? "&" : "?";
      return `${page.url}${sep}retry=${num}`;
    };

    const markLoaded = () => {
      if (disposed || loaded) return;
      loaded = true;
      clearTimers();
      figure.classList.remove("is-loading", "is-error");
      retryWrap.hidden = true;
      if (!page.width && img.naturalWidth && img.naturalHeight) {
        figure.style.aspectRatio = `${img.naturalWidth} / ${img.naturalHeight}`;
      }
      if (typeof onLoad === "function") onLoad(img, figure);
    };

    const markErrored = () => {
      if (disposed || loaded) return;
      clearTimers();
      figure.classList.remove("is-loading");
      figure.classList.add("is-error");
      retryWrap.hidden = false;
      if (typeof onError === "function") onError(img, figure);
    };

    const armWatchdog = () => {
      if (disposed || loaded) return;
      if (!watchdogArmed) {
        loadStartedAt = Date.now();
      }
      watchdogArmed = true;
      if (watchdogTimer !== null) window.clearTimeout(watchdogTimer);
      const myAttempt = attemptId;
      watchdogTimer = window.setTimeout(() => {
        if (disposed || loaded || myAttempt !== attemptId) return;
        if (img.complete && img.naturalWidth > 0) {
          markLoaded();
          return;
        }
        handleFailure("timeout");
      }, PAGE_LOAD_TIMEOUT_MS);
    };

    const startLoad = ({ isRetry = false } = {}) => {
      if (disposed) return;
      clearTimers();
      loaded = false;
      attemptId += 1;
      const myAttempt = attemptId;
      loadStartedAt = Date.now();
      retryWrap.hidden = true;
      figure.classList.remove("is-error");
      figure.classList.add("is-loading");

      if (isRetry) {
        img.loading = "eager";
        img.removeAttribute("src");
        img.src = urlForAttempt(retryCount);
      } else {
        img.src = page.url;
      }

      if (watchdogArmed) {
        armWatchdog();
      }

      if (img.complete && img.naturalWidth > 0) {
        markLoaded();
      } else if (img.complete && img.naturalWidth === 0 && (eager || isRetry)) {
        window.setTimeout(() => {
          if (!disposed && !loaded && myAttempt === attemptId && img.complete && img.naturalWidth === 0) {
            handleFailure("broken");
          }
        }, 0);
      }
    };

    const handleFailure = (reason) => {
      if (disposed || loaded) return;
      clearTimers();
      if (autoRetries < MAX_AUTO_RETRIES) {
        autoRetries += 1;
        retryCount += 1;
        watchdogArmed = true;
        const delay = reason === "timeout" ? 200 : 500 * autoRetries;
        const myAttempt = attemptId;
        retryTimer = window.setTimeout(() => {
          if (disposed || loaded || myAttempt !== attemptId) return;
          startLoad({ isRetry: true });
        }, delay);
        return;
      }
      markErrored();
    };

    retryBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      autoRetries = 0;
      retryCount += 1;
      watchdogArmed = true;
      startLoad({ isRetry: true });
    });
    retryWrap.append(retryText, retryBtn);

    // Attach listeners BEFORE setting img.src so cached images never miss load/error.
    img.addEventListener("load", () => {
      if (!img.getAttribute("src")) return;
      if (img.naturalWidth > 0) markLoaded();
      else handleFailure("empty");
    });
    img.addEventListener("error", () => {
      if (!img.getAttribute("src")) return;
      handleFailure("error");
    });

    figure.append(img, retryWrap);
    startLoad({ isRetry: false });

    figure._mgArmWatchdog = armWatchdog;
    figure._mgRecoverIfStalled = () => {
      if (disposed || loaded) return;
      if (img.complete && img.naturalWidth > 0) {
        markLoaded();
        return;
      }
      if (watchdogArmed && Date.now() - loadStartedAt > 3000) {
        retryCount += 1;
        startLoad({ isRetry: true });
      }
    };
    figure._mgCleanup = () => {
      disposed = true;
      clearTimers();
      if (!loaded && !img.complete) {
        img.removeAttribute("src");
      }
    };
    return figure;
  }

  // --- Progress & event broadcasting (for PR 385) -------------------------------------
  function currentPanelMeta() {
    const sheet = sheets[currentSheetIdx];
    if (!isAiGuidedActive(sheet)) {
      return { panelIndex: null, panelCount: 0, panelBbox: null, pageUrl: sheet?.[0]?.url || "" };
    }
    const page = sheet[0];
    const panels = Array.isArray(page?.panels) ? page.panels : [];
    const idx = panStep >= 0 && panStep < panels.length ? panStep : null;
    return {
      panelIndex: idx,
      panelCount: panels.length,
      panelBbox: idx !== null ? panels[idx] : null,
      pageUrl: page?.url || "",
    };
  }

  function dispatchPanelChange() {
    const meta = currentPanelMeta();
    root.dispatchEvent(
      new CustomEvent("mg:panelchange", {
        detail: {
          slugUrl: activeChapter.slugUrl,
          volume: activeChapter.volume,
          number: activeChapter.number,
          page: currentPageNum,
          totalPages: activeChapter.pages.length,
          ...meta,
        },
      })
    );
  }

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
    if (mobileSubEl) {
      mobileSubEl.textContent = `Стр. ${clamped} из ${safeTotal}`;
    }
    const meta = currentPanelMeta();
    root.dispatchEvent(
      new CustomEvent("mg:pagechange", {
        detail: {
          slugUrl: activeChapter.slugUrl,
          volume: activeChapter.volume,
          number: activeChapter.number,
          page: clamped,
          totalPages: safeTotal,
          ...meta,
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

  function hasAiPanels(sheet) {
    return (
      Array.isArray(sheet) &&
      sheet.length === 1 &&
      Array.isArray(sheet[0]?.panels) &&
      sheet[0].panels.length > 0
    );
  }

  function isAiGuidedActive(sheet = sheets[currentSheetIdx]) {
    return effectiveMode() !== "webtoon" && prefs.tapPan && hasAiPanels(sheet);
  }

  function ensureSpotlightOverlay(slot) {
    let svg = slot.querySelector(".mg-spotlight-svg");
    if (svg) return svg;
    const ns = "http://www.w3.org/2000/svg";
    svg = document.createElementNS(ns, "svg");
    svg.setAttribute("class", "mg-spotlight-svg");
    svg.setAttribute("viewBox", "0 0 1000 1000");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.innerHTML =
      '<defs><mask id="mgSpotMask"><rect x="0" y="0" width="1000" height="1000" fill="white"/>' +
      '<rect data-role="mg-spot-hole" x="0" y="0" width="1000" height="1000" rx="8" fill="black"/>' +
      "</mask></defs>" +
      '<rect class="mg-spotlight-svg__shade" data-role="mg-spot-shade" x="0" y="0" width="1000" height="1000" fill="#08090e" mask="url(#mgSpotMask)"/>';
    slot.appendChild(svg);
    return svg;
  }

  function syncGuidedDotsAndMinimap(page) {
    const panels = Array.isArray(page?.panels) ? page.panels : [];
    const active = isAiGuidedActive();

    if (panelDotsEl) {
      panelDotsEl.hidden = !active || panels.length <= 1;
      if (!panelDotsEl.hidden) {
        panelDotsEl.innerHTML = "";
        panels.forEach((_, idx) => {
          const dot = document.createElement("button");
          dot.type = "button";
          dot.className =
            "mg-panel-dot" +
            (idx === panStep ? " is-active" : panStep >= 0 && idx < panStep ? " is-done" : "");
          dot.title = `Кадр ${idx + 1}`;
          dot.addEventListener("click", (e) => {
            e.stopPropagation();
            panStep = idx;
            applyFrameTransform();
          });
          panelDotsEl.appendChild(dot);
        });
      }
    }

    const showMinimapBtn = active && desktopMinimapQuery.matches;
    if (minimapQuickBtn) {
      minimapQuickBtn.hidden = !showMinimapBtn;
      minimapQuickBtn.classList.toggle("is-active", prefs.minimap);
      minimapQuickBtn.setAttribute("aria-pressed", prefs.minimap ? "true" : "false");
    }
    const minimapOpen = showMinimapBtn && prefs.minimap;
    if (minimapEl) {
      minimapEl.hidden = !minimapOpen;
    }
    if (minimapImg) {
      if (minimapOpen && page?.url) {
        if (minimapImg.getAttribute("src") !== page.url) {
          minimapImg.src = page.url;
        }
      } else {
        minimapImg.removeAttribute("src");
      }
    }
    root.classList.toggle("mg-reader--minimap-open", Boolean(minimapOpen));
    if (minimapSvg) {
      minimapSvg.querySelectorAll("rect").forEach((r, idx) => {
        r.classList.toggle("is-active", idx === panStep);
      });
    }
    if (minimapChips) {
      minimapChips.querySelectorAll("button").forEach((btn, idx) => {
        btn.classList.toggle("is-active", idx === panStep);
      });
    }
  }

  function rebuildMinimapForPage(page) {
    if (!minimapEl || !minimapSvg || !minimapChips || !minimapImg) return;
    const panels = Array.isArray(page?.panels) ? page.panels : [];
    if (!panels.length) {
      minimapImg.removeAttribute("src");
      minimapSvg.innerHTML = "";
      minimapChips.innerHTML = "";
      return;
    }
    if (desktopMinimapQuery.matches && prefs.minimap) {
      minimapImg.src = page.url;
    } else {
      minimapImg.removeAttribute("src");
    }
    if (minimapCount) minimapCount.textContent = `${panels.length} кадр.`;
    minimapSvg.innerHTML = "";
    minimapChips.innerHTML = "";
    const ns = "http://www.w3.org/2000/svg";
    panels.forEach(([x, y, w, h], idx) => {
      const rect = document.createElementNS(ns, "rect");
      rect.setAttribute("class", "mg-minimap__rect");
      rect.setAttribute("x", (x * 1000).toFixed(1));
      rect.setAttribute("y", (y * 1000).toFixed(1));
      rect.setAttribute("width", (w * 1000).toFixed(1));
      rect.setAttribute("height", (h * 1000).toFixed(1));
      rect.addEventListener("click", (e) => {
        e.stopPropagation();
        panStep = idx;
        applyFrameTransform();
      });
      minimapSvg.appendChild(rect);

      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "mg-minimap__chip hm-num";
      chip.textContent = String(idx + 1);
      chip.addEventListener("click", (e) => {
        e.stopPropagation();
        panStep = idx;
        applyFrameTransform();
      });
      minimapChips.appendChild(chip);
    });
  }

  // Expand panel framing with a safety bleed and protect against tiny mis-detected boxes
  // so protruding speech bubbles and edge lettering are never clipped off.
  function computeSafePanelRect(rawPanel) {
    const [rx, ry, rw, rh] = rawPanel;
    const cx = rx + rw * 0.5;
    const cy = ry + rh * 0.5;

    // Guard against tiny false-positive boxes (SFX, corner captions, mis-split bubbles)
    let effW = rw;
    let effH = rh;
    if (rw < 0.24 && rh < 0.18) {
      effW = Math.max(rw, 0.42);
      effH = Math.max(rh, 0.28);
    } else if (rw < 0.2 || rh < 0.14) {
      effW = Math.max(rw, 0.34);
      effH = Math.max(rh, 0.22);
    }

    const padX = Math.max(0.028, effW * 0.075);
    const padY = Math.max(0.024, effH * 0.075);
    const x0 = Math.max(0, cx - effW * 0.5 - padX);
    const y0 = Math.max(0, cy - effH * 0.5 - padY);
    const x1 = Math.min(1, cx + effW * 0.5 + padX);
    const y1 = Math.min(1, cy + effH * 0.5 + padY);
    return [x0, y0, Math.max(0.05, x1 - x0), Math.max(0.05, y1 - y0)];
  }

  function applyFrameTransform({ instant = false } = {}) {
    if (!frameEl) return;
    const mode = effectiveMode();
    const sheet = sheets[currentSheetIdx];

    if (mode !== "webtoon" && prefs.tapPan && hasAiPanels(sheet)) {
      const page = sheet[0];
      const slot = frameEl.querySelector(".mg-page-slot");
      const img = slot?.querySelector(".mg-page-img");
      frameEl.classList.remove("is-tappan-anim");
      frameEl.classList.toggle("no-anim", instant);

      syncGuidedDotsAndMinimap(page);

      if (!viewportEl || !img || !img.naturalWidth || !img.naturalHeight) {
        // Keep the loading spinner or error card centered instead of collapsing to (0,0).
        frameEl.classList.remove("is-guided-ai");
        frameEl.classList.toggle("is-guided-pending", !slot?.classList.contains("is-error"));
        frameEl.style.width = "";
        frameEl.style.height = "";
        frameEl.style.transform = "";
        dispatchPanelChange();
        return;
      }
      frameEl.classList.remove("is-guided-pending");
      frameEl.classList.add("is-guided-ai");
      const vRect = viewportEl.getBoundingClientRect();
      const vw = vRect.width || viewportEl.clientWidth || window.innerWidth;
      const vh = vRect.height || viewportEl.clientHeight || window.innerHeight;
      const iw = img.naturalWidth;
      const ih = img.naturalHeight;
      const isDesktop = vw >= 900;

      // Clear aspect-ratio from slot so native pixel dimensions match the transform space 1:1.
      frameEl.style.width = `${iw}px`;
      frameEl.style.height = `${ih}px`;
      slot.style.aspectRatio = "";
      slot.style.width = `${iw}px`;
      slot.style.height = `${ih}px`;
      img.style.width = `${iw}px`;
      img.style.height = `${ih}px`;

      const panels = page.panels;
      const isOverview = panStep < 0 || !panels.length;
      let rx = 0, ry = 0, rw = 1, rh = 1;
      let fx = 0, fy = 0, fw = 1, fh = 1;
      if (!isOverview) {
        const raw = panels[Math.min(panStep, panels.length - 1)];
        [rx, ry, rw, rh] = raw;
        [fx, fy, fw, fh] = computeSafePanelRect(raw);
      }

      const boxW = Math.max(1, fw * iw);
      const boxH = Math.max(1, fh * ih);
      const cx = (fx + fw * 0.5) * iw;
      const cy = (fy + fh * 0.5) * ih;
      let baseScale;
      let baseTx;
      let baseTy;

      if (isDesktop) {
        const topSafe = 68;
        const bottomSafe = 112;
        const availW = Math.max(120, vw);
        const availH = Math.max(120, vh - topSafe - bottomSafe);
        if (isOverview) {
          baseScale = Math.min((availW * 0.96) / iw, (availH * 0.96) / ih, 1.5);
        } else {
          const targetW = Math.min(availW * 0.86, 980);
          const targetH = Math.min(availH * 0.92, 760);
          baseScale = Math.min(targetW / boxW, targetH / boxH, 1.48);
        }
        const centerY = topSafe + availH * 0.5;
        baseTx = vw * 0.5 - cx * baseScale;
        baseTy = centerY - cy * baseScale;
      } else {
        // Mobile / tablet: fill 100% of viewport with edge clamping, safe panel bleed,
        // and a comfortable zoom ceiling relative to fit-width so speech bubbles never clip.
        const availW = Math.max(120, vw);
        const availH = Math.max(120, vh);
        const fitWidthScale = availW / iw;
        const fitPageScale = Math.min(availW / iw, availH / ih);
        if (isOverview) {
          baseScale = Math.min(fitPageScale, 2.0);
        } else {
          const maxPanelScale = Math.min(2.35, Math.max(fitWidthScale * 1.95, fitPageScale * 2.15));
          baseScale = Math.min((availW * 0.98) / boxW, (availH * 0.96) / boxH, maxPanelScale);
          // Never zoom out smaller than the full page itself.
          baseScale = Math.max(baseScale, fitPageScale);
        }
        const scaledW = iw * baseScale;
        const scaledH = ih * baseScale;
        baseTx =
          scaledW > availW
            ? Math.min(0, Math.max(availW - scaledW, availW * 0.5 - cx * baseScale))
            : (availW - scaledW) * 0.5;
        baseTy =
          scaledH > availH
            ? Math.min(0, Math.max(availH - scaledH, availH * 0.5 - cy * baseScale))
            : (availH - scaledH) * 0.5;
      }

      // Apply optional user zoom/pan layer on top of the current frame.
      let finalScale = baseScale;
      let finalTx = baseTx;
      let finalTy = baseTy;
      if (zoomScale > 1.01) {
        finalScale = baseScale * zoomScale;
        finalTx = vw * 0.5 + (baseTx - vw * 0.5) * zoomScale + panX;
        finalTy = vh * 0.5 + (baseTy - vh * 0.5) * zoomScale + panY;
        const scaledW = iw * finalScale;
        const scaledH = ih * finalScale;
        const minTx = Math.min(0, vw - scaledW);
        const maxTx = scaledW > vw ? 0 : (vw - scaledW) * 0.5;
        const minTy = Math.min(0, vh - scaledH);
        const maxTy = scaledH > vh ? 0 : (vh - scaledH) * 0.5;
        if (scaledW > vw) finalTx = Math.min(maxTx, Math.max(minTx, finalTx));
        if (scaledH > vh) finalTy = Math.min(maxTy, Math.max(minTy, finalTy));
      } else {
        zoomScale = 1;
        panX = 0;
        panY = 0;
      }
      frameEl.style.transform = `translate3d(${finalTx}px, ${finalTy}px, 0) scale(${finalScale})`;

      const svg = ensureSpotlightOverlay(slot);
      const hole = svg.querySelector('[data-role="mg-spot-hole"]');
      const shade = svg.querySelector('[data-role="mg-spot-shade"]');
      const dimAlpha = prefs.spotlight ? Math.max(0, Math.min(0.8, prefs.spotlightDim / 100)) : 0;
      if (isOverview || dimAlpha <= 0) {
        if (shade) shade.style.opacity = "0";
      } else {
        if (shade) shade.style.opacity = String(dimAlpha);
        if (hole) {
          // Slightly generous spotlight cutout so protruding speech bubbles stay bright.
          const bleed = 0.014;
          const hx0 = Math.max(0, rx - bleed);
          const hy0 = Math.max(0, ry - bleed);
          const hx1 = Math.min(1, rx + rw + bleed);
          const hy1 = Math.min(1, ry + rh + bleed);
          hole.setAttribute("x", (hx0 * 1000).toFixed(1));
          hole.setAttribute("y", (hy0 * 1000).toFixed(1));
          hole.setAttribute("width", ((hx1 - hx0) * 1000).toFixed(1));
          hole.setAttribute("height", ((hy1 - hy0) * 1000).toFixed(1));
        }
      }

      if (guidedBarEl) guidedBarEl.hidden = false;
      if (overviewQuickBtn) {
        overviewQuickBtn.hidden = false;
        overviewQuickBtn.classList.toggle("is-active", isOverview);
        overviewQuickBtn.setAttribute("aria-pressed", isOverview ? "true" : "false");
      }
      if (zonePillEl) {
        zonePillEl.textContent = isOverview
          ? "Вся стр."
          : `${panStep + 1} / ${panels.length}`;
        zonePillEl.hidden = false;
      }
      dispatchPanelChange();
      return;
    }

    // Leave AI Guided View styling cleanly when off or when page has no AI panels.
    frameEl.classList.remove("is-guided-ai", "is-guided-pending", "no-anim", "is-fading");
    frameEl.style.width = "";
    frameEl.style.height = "";
    frameEl.querySelectorAll(".mg-page-slot, .mg-page-img").forEach((el) => {
      el.style.width = "";
      el.style.height = "";
    });
    frameEl.querySelectorAll(".mg-spotlight-svg").forEach((el) => el.remove());
    if (panelDotsEl) panelDotsEl.hidden = true;
    if (overviewQuickBtn) overviewQuickBtn.hidden = true;
    if (minimapEl) minimapEl.hidden = true;
    root.classList.remove("mg-reader--minimap-open");
    if (minimapQuickBtn) minimapQuickBtn.hidden = true;

    if (mode !== "webtoon" && prefs.tapPan && sheet) {
      const zones = tapPanZonesFor(sheet);
      const zone = zones[Math.min(Math.max(0, panStep), zones.length - 1)];
      frameEl.classList.add("is-tappan-anim");
      frameEl.style.transform = `scale(${zone.scale}) translate3d(${zone.x}%, ${zone.y}%, 0)`;
      if (guidedBarEl) guidedBarEl.hidden = false;
      if (zonePillEl) {
        zonePillEl.textContent = `Tap-Pan · ${zone.label}`;
        zonePillEl.hidden = false;
      }
      return;
    }
    if (guidedBarEl) guidedBarEl.hidden = true;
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
    if (mode !== "double" || (prefs.tapPan && hasAiPanelsChapter)) {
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

  function spawnPageTurnGhost(dir) {
    if (!viewportEl || !frameEl || !dir) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const prevImg = frameEl.querySelector(".mg-page-img");
    if (!prevImg || !prevImg.complete || !prevImg.naturalWidth) return;

    viewportEl.querySelectorAll(".mg-page-ghost").forEach((el) => el.remove());
    if (pageGhostTimer !== null) {
      window.clearTimeout(pageGhostTimer);
      pageGhostTimer = null;
    }

    const ghost = document.createElement("div");
    ghost.className = "mg-page-ghost";
    const clone = frameEl.cloneNode(true);
    clone.removeAttribute("data-role");
    clone.classList.add("no-anim");
    ghost.appendChild(clone);
    viewportEl.appendChild(ghost);

    // Reading-direction slide: forward slides left in LTR and right in RTL.
    const visualSign = prefs.direction === "rtl" ? dir : -dir;
    void ghost.offsetWidth;
    ghost.style.transform = `translate3d(${visualSign * 32}px, 0, 0) scale(0.985)`;
    ghost.style.opacity = "0";

    pageGhostTimer = window.setTimeout(() => {
      pageGhostTimer = null;
      ghost.remove();
    }, 260);
  }

  function renderCurrentSheet({ step = 0, dir = 0 } = {}) {
    if (!frameEl || !sheets.length) return;
    cancelAutoOverview();
    currentSheetIdx = Math.max(0, Math.min(sheets.length - 1, currentSheetIdx));
    const sheet = sheets[currentSheetIdx];
    const aiGuided = isAiGuidedActive(sheet);
    let shouldAutoZoomToFirst = false;

    if (aiGuided) {
      const panelCount = sheet[0].panels.length;
      if (step === "auto") {
        if (prefs.overviewFirst && panelCount >= AUTO_OVERVIEW_MIN_PANELS) {
          panStep = -1;
          shouldAutoZoomToFirst = true;
        } else {
          panStep = 0;
        }
      } else if (step < 0) {
        panStep = Math.max(0, panelCount - 1);
      } else {
        panStep = Math.min(step, Math.max(0, panelCount - 1));
      }
    } else {
      const zones = tapPanZonesFor(sheet);
      panStep =
        step < 0
          ? zones.length - 1
          : Math.min(typeof step === "number" ? step : 0, zones.length - 1);
    }
    zoomScale = 1;
    panX = 0;
    panY = 0;

    if (dir !== 0) {
      spawnPageTurnGhost(dir);
    }

    cancelPendingPreloadTimer();
    runSlotCleanups(activeSheetCleanups);
    frameEl.innerHTML = "";
    frameEl.classList.toggle("is-double", sheet.length > 1);
    frameEl.classList.toggle("is-spread", sheet.length === 1 && Boolean(sheet[0].is_spread));
    frameEl.classList.toggle("is-rtl", prefs.direction === "rtl");

    const scheduleAutoOverviewZoom = () => {
      if (!shouldAutoZoomToFirst) return;
      cancelAutoOverview();
      const targetSheet = currentSheetIdx;
      autoZoomTimer = window.setTimeout(() => {
        autoZoomTimer = null;
        if (currentSheetIdx !== targetSheet || panStep !== -1 || !isAiGuidedActive()) return;
        panStep = 0;
        applyFrameTransform();
      }, AUTO_OVERVIEW_DELAY_MS);
    };

    if (aiGuided || dir !== 0) {
      frameEl.classList.add("is-fading");
    } else {
      frameEl.classList.remove("is-fading", "is-guided-pending");
    }
    if (aiGuided) {
      rebuildMinimapForPage(sheet[0]);
    }

    sheet.forEach((page) => {
      const slot = buildPageSlot(page, {
        eager: true,
        onLoad: () => {
          if (aiGuided) {
            applyFrameTransform({ instant: true });
            window.requestAnimationFrame(() => {
              frameEl.classList.remove("is-fading");
              scheduleAutoOverviewZoom();
            });
          } else {
            window.requestAnimationFrame(() => frameEl.classList.remove("is-fading"));
          }
        },
        onError: aiGuided
          ? () => {
              cancelAutoOverview();
              frameEl.classList.remove("is-guided-ai", "is-guided-pending", "is-fading");
              frameEl.style.width = "";
              frameEl.style.height = "";
              frameEl.style.transform = "";
            }
          : () => {
              frameEl.classList.remove("is-fading");
            },
      });
      if (typeof slot._mgCleanup === "function") {
        activeSheetCleanups.push(slot._mgCleanup);
      }
      frameEl.appendChild(slot);
    });

    if (endCardEl) endCardEl.hidden = true;
    applyFrameTransform({ instant: aiGuided || dir !== 0 });
    const img = frameEl.querySelector(".mg-page-img");
    if (img && img.complete && img.naturalWidth) {
      window.requestAnimationFrame(() => {
        frameEl.classList.remove("is-fading", "is-guided-pending");
        scheduleAutoOverviewZoom();
      });
    }

    const firstPage = sheet[0];
    updateCounterUi(firstPage.number, activeChapter.pages.length);

    const flatIdx = activeChapter.pages.findIndex((p) => p.number === firstPage.number);
    const keepUrls = sheet.map((p) => p.url).filter(Boolean);
    if (flatIdx >= 0) {
      const preloadCount = Math.max(PRELOAD_AHEAD, sheet.length);
      preloadTimer = window.setTimeout(() => {
        preloadTimer = null;
        preloadPages(activeChapter.pages, flatIdx + sheet.length, preloadCount, keepUrls);
      }, PRELOAD_DELAY_MS);
    }
  }

  function stepForward() {
    if (effectiveMode() === "webtoon") return;
    cancelAutoOverview();
    // Next navigation action while zoomed resets zoom to standard and moves to next frame.
    if (zoomScale > 1.01) {
      zoomScale = 1;
      panX = 0;
      panY = 0;
    }
    const sheet = sheets[currentSheetIdx];
    if (isAiGuidedActive(sheet)) {
      const panels = sheet[0].panels;
      if (panStep < panels.length - 1) {
        panStep += 1;
        applyFrameTransform();
        return;
      }
      if (currentSheetIdx < sheets.length - 1) {
        currentSheetIdx += 1;
        renderCurrentSheet({ step: "auto", dir: 1 });
        return;
      }
    } else if (prefs.tapPan && sheet) {
      const zones = tapPanZonesFor(sheet);
      if (panStep < zones.length - 1) {
        panStep += 1;
        applyFrameTransform();
        return;
      }
    }
    if (currentSheetIdx < sheets.length - 1) {
      currentSheetIdx += 1;
      renderCurrentSheet({ step: 0, dir: 1 });
    } else if (endCardEl) {
      // Show end-of-chapter card cleanly without accidental redirect on a stray tap
      setHudVisible(true);
      endCardEl.hidden = false;
      endCardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }

  function stepBackward() {
    if (effectiveMode() === "webtoon") return;
    cancelAutoOverview();
    if (zoomScale > 1.01) {
      zoomScale = 1;
      panX = 0;
      panY = 0;
    }
    if (endCardEl && !endCardEl.hidden) {
      endCardEl.hidden = true;
      return;
    }
    const sheet = sheets[currentSheetIdx];
    if (isAiGuidedActive(sheet)) {
      if (panStep > 0) {
        panStep -= 1;
        applyFrameTransform();
        return;
      }
      if (currentSheetIdx > 0) {
        currentSheetIdx -= 1;
        renderCurrentSheet({ step: -1, dir: -1 });
        return;
      }
    } else if (prefs.tapPan && sheet && panStep > 0) {
      panStep -= 1;
      applyFrameTransform();
      return;
    }
    if (currentSheetIdx > 0) {
      currentSheetIdx -= 1;
      renderCurrentSheet({ step: prefs.tapPan ? -1 : 0, dir: -1 });
    } else if (root.dataset.prevUrl) {
      showToast("Это первая страница главы");
    }
  }

  // --- Webtoon mode + seamless next-chapter loading -----------------------------------
  function abortSeamlessFetch() {
    if (seamlessAbortController) {
      seamlessAbortController.abort();
      seamlessAbortController = null;
    }
    seamlessLoading = false;
    if (seamlessStatusEl) seamlessStatusEl.hidden = true;
  }

  function updateEndCardForChapter(chData) {
    if (!endCardEl || !chData) return;
    const kicker = endCardEl.querySelector(".reader-end__kicker");
    if (kicker && chData.number) {
      kicker.textContent = `Глава ${chData.number} завершена`;
    }
    const nextBtn = endCardEl.querySelector('[data-role="mr-end-next"]');
    const titleEl = endCardEl.querySelector(".reader-end__title");
    if (chData.next_url) {
      if (nextBtn) nextBtn.href = chData.next_url;
      if (titleEl && chData.next_label) titleEl.textContent = `Далее — ${chData.next_label}`;
    }
  }

  function appendWebtoonChapter(chData, { isInitial = false } = {}) {
    if (!webtoonEl) return;
    if (!isInitial) {
      const divider = document.createElement("div");
      divider.className = "mg-ch-divider";
      divider.textContent = `Том ${chData.volume} · Глава ${chData.number}${chData.name ? ` — ${chData.name}` : ""}`;
      webtoonEl.appendChild(divider);
    }
    chData.pages.forEach((page, idx) => {
      const eager = idx < 3;
      const slot = buildPageSlot(page, {
        eager,
        chapterMeta: chData,
      });
      if (typeof slot._mgCleanup === "function") {
        webtoonCleanups.push(slot._mgCleanup);
      }
      webtoonEl.appendChild(slot);
      if (webtoonObserver) webtoonObserver.observe(slot);
      if (!eager && lazyWatchdogObserver) lazyWatchdogObserver.observe(slot);
    });
  }

  async function fetchJsonWithTimeout(url, { timeoutMs, signal }) {
    const controller = new AbortController();
    const onParentAbort = () => controller.abort();
    if (signal) {
      if (signal.aborted) {
        controller.abort();
      } else {
        signal.addEventListener("abort", onParentAbort, { once: true });
      }
    }
    const timer = window.setTimeout(() => controller.abort(), timeoutMs);
    try {
      return await fetch(url, {
        headers: { Accept: "application/json" },
        signal: controller.signal,
      });
    } finally {
      window.clearTimeout(timer);
      if (signal) signal.removeEventListener("abort", onParentAbort);
    }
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

    const targetUrl = seamlessNextDataUrl;
    const controller = new AbortController();
    seamlessAbortController = controller;
    seamlessLoading = true;
    if (seamlessStatusEl) seamlessStatusEl.hidden = false;

    try {
      let res = null;
      let lastError = null;
      for (let attempt = 0; attempt <= MAX_SEAMLESS_RETRIES; attempt += 1) {
        if (controller.signal.aborted) return;
        try {
          res = await fetchJsonWithTimeout(targetUrl, {
            timeoutMs: SEAMLESS_FETCH_TIMEOUT_MS,
            signal: controller.signal,
          });
          if (res.ok || (res.status < 500 && res.status !== 429)) {
            break;
          }
          lastError = new Error(`HTTP ${res.status}`);
        } catch (err) {
          if (controller.signal.aborted) return;
          lastError = err;
          res = null;
        }
        if (attempt < MAX_SEAMLESS_RETRIES) {
          await new Promise((resolve) => window.setTimeout(resolve, 700));
        }
      }

      if (controller.signal.aborted) return;
      if (!res || !res.ok) {
        // 409 (multiple translations) or unrecoverable error: fall back to end card
        void lastError;
        seamlessNextDataUrl = "";
        if (endCardEl) endCardEl.hidden = false;
        return;
      }
      const data = await res.json();
      if (controller.signal.aborted) return;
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
      updateEndCardForChapter(data);
      seamlessNextDataUrl = data.next_data_url || "";
      if (!seamlessNextDataUrl && endCardEl) {
        endCardEl.hidden = false;
      }
    } catch (_err) {
      if (controller.signal.aborted) return;
      seamlessNextDataUrl = "";
      if (endCardEl) endCardEl.hidden = false;
    } finally {
      if (seamlessAbortController === controller) {
        seamlessAbortController = null;
        seamlessLoading = false;
        if (seamlessStatusEl) seamlessStatusEl.hidden = true;
      }
    }
  }

  function renderWebtoon() {
    if (!webtoonEl) return;
    abortSeamlessFetch();
    if (webtoonObserver) webtoonObserver.disconnect();
    if (lazyWatchdogObserver) lazyWatchdogObserver.disconnect();
    runSlotCleanups(webtoonCleanups);
    webtoonEl.innerHTML = "";
    loadedChapters.clear();
    loadedChapters.add(`${activeChapter.volume}:${activeChapter.number}`);
    seamlessNextDataUrl = activeChapter.nextDataUrl;

    if (typeof IntersectionObserver === "function") {
      lazyWatchdogObserver = new IntersectionObserver(
        (entries) => {
          for (const entry of entries) {
            if (!entry.isIntersecting) continue;
            const el = entry.target;
            if (typeof el._mgArmWatchdog === "function") el._mgArmWatchdog();
            lazyWatchdogObserver?.unobserve(el);
          }
        },
        { rootMargin: "800px 0px" }
      );
    }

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
    const effectiveDim = prefs.spotlight ? prefs.spotlightDim : 0;
    if (dimWrap) dimWrap.hidden = mode === "webtoon" || !hasAiPanelsChapter;
    if (dimRange) dimRange.value = String(effectiveDim);
    if (dimValEl) dimValEl.textContent = `${effectiveDim}%`;
    if (speedRange) speedRange.value = String(prefs.autoScrollSpeed);
    if (speedValEl) speedValEl.textContent = `${prefs.autoScrollSpeed}×`;
    if (tapPanToggle) tapPanToggle.checked = prefs.tapPan;
    if (spotlightToggle) spotlightToggle.checked = prefs.spotlight;
    if (overviewFirstToggle) overviewFirstToggle.checked = prefs.overviewFirst;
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
    abortSeamlessFetch();
    cancelPendingPreloadTimer();
    const mode = effectiveMode();
    root.dataset.activeMode = mode;
    applyVisualFilters();
    syncSettingsUi();

    if (mode === "webtoon") {
      runSlotCleanups(activeSheetCleanups);
      if (pagedEl) pagedEl.hidden = true;
      if (webtoonEl) webtoonEl.hidden = false;
      if (guidedBarEl) guidedBarEl.hidden = true;
      if (zonePillEl) zonePillEl.hidden = true;
      renderWebtoon();
    } else {
      if (webtoonObserver) webtoonObserver.disconnect();
      if (lazyWatchdogObserver) lazyWatchdogObserver.disconnect();
      runSlotCleanups(webtoonCleanups);
      if (webtoonEl) webtoonEl.hidden = true;
      if (pagedEl) pagedEl.hidden = false;
      sheets = buildSheets(activeChapter.pages, mode);
      currentSheetIdx = sheetIndexForPage(currentPageNum);
      renderCurrentSheet({ step: isAiGuidedActive(sheets[currentSheetIdx]) ? "auto" : 0 });
    }
  }

  // Recover images that stalled silently when a mobile tab was suspended/backgrounded.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState !== "visible") return;
    root.querySelectorAll(".mg-page-slot.is-loading").forEach((slot) => {
      if (typeof slot._mgRecoverIfStalled === "function") {
        slot._mgRecoverIfStalled();
      }
    });
  });

  function goToPage(pageNum, { panelIndex = null } = {}) {
    const safe = Math.max(1, Math.min(activeChapter.pages.length || 1, Number(pageNum) || 1));
    currentPageNum = safe;
    if (panelIndex !== null && Number.isInteger(panelIndex) && panelIndex >= 0 && hasAiPanelsChapter) {
      if (effectiveMode() === "webtoon" || !prefs.tapPan) {
        prefs.mode = "paged";
        prefs.tapPan = true;
        savePrefs();
        root.dataset.activeMode = "paged";
        applyVisualFilters();
        syncSettingsUi();
        if (webtoonEl) webtoonEl.hidden = true;
        if (pagedEl) pagedEl.hidden = false;
        sheets = buildSheets(activeChapter.pages, "paged");
      }
      currentSheetIdx = sheetIndexForPage(safe);
      renderCurrentSheet({ step: panelIndex });
      return;
    }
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
    let panDidMove = false;
    let dragOriginX = 0;
    let dragOriginY = 0;
    let lastSwipeTs = 0;
    let lastCenterTapTs = 0;
    let centerTapTimer = null;

    const dist = (t1, t2) => Math.hypot(t1.clientX - t2.clientX, t1.clientY - t2.clientY);

    viewportEl.addEventListener("touchstart", (event) => {
      if (event.touches.length === 2) {
        cancelAutoOverview();
        window.clearTimeout(centerTapTimer);
        pinchStartDist = dist(event.touches[0], event.touches[1]);
        pinchStartScale = zoomScale;
        return;
      }
      if (event.touches.length === 1) {
        const t = event.touches[0];
        touchStartX = t.clientX;
        touchStartY = t.clientY;
        touchStartTime = Date.now();
        panDidMove = false;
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
          zoomScale = 1;
          panX = 0;
          panY = 0;
        }
        applyFrameTransform({ instant: true });
        return;
      }
      if (event.touches.length === 1 && isDraggingPan && zoomScale > 1.01) {
        const t = event.touches[0];
        if (Math.hypot(t.clientX - touchStartX, t.clientY - touchStartY) > 6) {
          panDidMove = true;
          event.preventDefault();
          panX = t.clientX - dragOriginX;
          panY = t.clientY - dragOriginY;
          applyFrameTransform({ instant: true });
        }
      }
    }, { passive: false });

    viewportEl.addEventListener("touchend", (event) => {
      if (event.touches.length < 2) pinchStartDist = 0;
      if (isDraggingPan) {
        isDraggingPan = false;
        if (panDidMove) {
          lastSwipeTs = Date.now();
        }
        return;
      }
      if (event.changedTouches.length !== 1 || zoomScale > 1.01) return;
      const t = event.changedTouches[0];
      const dx = t.clientX - touchStartX;
      const dy = t.clientY - touchStartY;
      const dt = Date.now() - touchStartTime;
      if (dt < 500 && Math.abs(dx) > 48 && Math.abs(dx) > Math.abs(dy) * 1.2) {
        lastSwipeTs = Date.now();
        const swipeForward = prefs.direction === "rtl" ? dx > 0 : dx < 0;
        if (swipeForward) stepForward();
        else stepBackward();
      }
    }, { passive: true });

    // Desktop Ctrl+Wheel zoom on frames & paged view
    viewportEl.addEventListener(
      "wheel",
      (event) => {
        if (!event.ctrlKey) return;
        event.preventDefault();
        cancelAutoOverview();
        const delta = event.deltaY < 0 ? 0.2 : -0.2;
        zoomScale = Math.max(1, Math.min(3.2, Math.round((zoomScale + delta) * 100) / 100));
        if (zoomScale <= 1.02) {
          zoomScale = 1;
          panX = 0;
          panY = 0;
        }
        applyFrameTransform({ instant: true });
      },
      { passive: false }
    );

    viewportEl.addEventListener("click", (event) => {
      if (event.target.closest("button, a")) return;
      if (Date.now() - lastSwipeTs < 380) return;
      if (popoverOpen) {
        closePopover();
        return;
      }

      const rect = viewportEl.getBoundingClientRect();
      const relX = (event.clientX - rect.left) / (rect.width || 1);

      // Left (< 28%) and Right (> 72%) zones ALWAYS step immediately — even when the user
      // zoomed into a frame, resetting zoom back to standard as we advance to the next frame.
      if (relX < 0.28 || relX > 0.72) {
        window.clearTimeout(centerTapTimer);
        lastCenterTapTs = 0;
        const clickedLeft = relX < 0.28;
        const goForward = prefs.direction === "rtl" ? clickedLeft : !clickedLeft;
        if (goForward) stepForward();
        else stepBackward();
        return;
      }

      // Center zone (28%..72%): double-tap zooms into frame / resets zoom; single tap toggles HUD.
      const now = Date.now();
      if (now - lastCenterTapTs < 280) {
        window.clearTimeout(centerTapTimer);
        lastCenterTapTs = 0;
        cancelAutoOverview();
        if (zoomScale > 1.05) {
          resetManualZoom();
          return;
        }
        if (isAiGuidedActive() && panStep < 0) {
          panStep = 0;
          applyFrameTransform();
          return;
        }
        zoomScale = isAiGuidedActive() ? 1.8 : 2.1;
        panX = (rect.left + rect.width / 2 - event.clientX) * 0.65;
        panY = (rect.top + rect.height / 2 - event.clientY) * 0.65;
        applyFrameTransform();
        return;
      }
      lastCenterTapTs = now;
      window.clearTimeout(centerTapTimer);
      centerTapTimer = window.setTimeout(() => {
        toggleHud();
      }, 210);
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
        const chosenMode = btn.dataset.mode;
        prefs.mode = chosenMode;
        if (chosenMode === "double" && prefs.tapPan) {
          prefs.tapPan = false;
          showToast("Режим «Разворот» — плавный обход выключен");
        } else if (chosenMode === "double" && !wideQuery.matches) {
          showToast("Разворот доступен на широком экране или в альбомной ориентации");
        }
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

  if (dimRange) {
    dimRange.addEventListener("input", () => {
      const val = Number(dimRange.value);
      prefs.spotlightDim = val;
      prefs.spotlight = val > 0;
      savePrefs();
      syncSettingsUi();
      applyFrameTransform();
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
      showToast(
        hasAiPanelsChapter
          ? "Плавная манга включена"
          : "Tap-Pan включён — тапайте по краям для обхода кадров"
      );
      return;
    }
    savePrefs();
    syncSettingsUi();
    if (effectiveMode() !== "webtoon") {
      sheets = buildSheets(activeChapter.pages, effectiveMode());
      currentSheetIdx = sheetIndexForPage(currentPageNum);
      renderCurrentSheet({ step: isAiGuidedActive(sheets[currentSheetIdx]) ? "auto" : 0 });
    }
    showToast(
      prefs.tapPan
        ? hasAiPanelsChapter
          ? "Плавная манга: обход реальных кадров"
          : "Tap-Pan: тапайте для обхода кадров"
        : "Плавный обход выключен"
    );
  }

  if (tapPanToggle) tapPanToggle.addEventListener("change", () => setTapPan(tapPanToggle.checked));
  if (tapPanQuickBtn) tapPanQuickBtn.addEventListener("click", () => setTapPan(!prefs.tapPan));

  if (spotlightToggle) {
    spotlightToggle.addEventListener("change", () => {
      prefs.spotlight = spotlightToggle.checked;
      if (prefs.spotlight && prefs.spotlightDim === 0) {
        prefs.spotlightDim = 38;
      }
      savePrefs();
      syncSettingsUi();
      applyFrameTransform();
    });
  }

  if (overviewFirstToggle) {
    overviewFirstToggle.addEventListener("change", () => {
      prefs.overviewFirst = overviewFirstToggle.checked;
      savePrefs();
    });
  }

  function toggleMinimap() {
    prefs.minimap = !prefs.minimap;
    savePrefs();
    applyFrameTransform();
  }

  function toggleOverview() {
    if (!isAiGuidedActive()) return;
    panStep = panStep < 0 ? 0 : -1;
    applyFrameTransform();
  }

  if (minimapQuickBtn) minimapQuickBtn.addEventListener("click", toggleMinimap);
  if (overviewBtn) {
    overviewBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleOverview();
    });
  }
  if (overviewQuickBtn) {
    overviewQuickBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      toggleOverview();
    });
  }

  const onViewportResize = () => {
    if (isAiGuidedActive()) applyFrameTransform({ instant: true });
  };
  window.addEventListener("resize", onViewportResize);
  window.addEventListener("orientationchange", onViewportResize);
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", onViewportResize);
  }
  if (typeof ResizeObserver === "function" && viewportEl) {
    new ResizeObserver(onViewportResize).observe(viewportEl);
  }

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
    } else if (key === "o" && isAiGuidedActive()) {
      event.preventDefault();
      panStep = panStep < 0 ? 0 : -1;
      applyFrameTransform();
    } else if (key === "m" && isAiGuidedActive() && desktopMinimapQuery.matches) {
      event.preventDefault();
      toggleMinimap();
    } else if (key === "Escape") {
      if (popoverOpen) closePopover();
      else if (zoomScale > 1.05) resetManualZoom();
      else setHudVisible(!hudVisible);
    }
  });

  // Expose minimal API for watch/reading progress sync & frame-level comment jumps
  root._mangaReader = {
    goToPage,
    jumpToPanel(pageNum, panelIndex) {
      goToPage(pageNum, { panelIndex });
    },
    getState() {
      const meta = currentPanelMeta();
      return {
        slugUrl: activeChapter.slugUrl,
        volume: activeChapter.volume,
        number: activeChapter.number,
        page: currentPageNum,
        totalPages: activeChapter.pages.length,
        ...meta,
      };
    },
    getPageInfo(pageNum) {
      return activeChapter.pages.find((p) => p.number === Number(pageNum)) || null;
    },
  };

  // Keep references to HUD bars so linters/audits see both wired
  void hudTop;
  void hudBottom;

  mountMode();
})();
