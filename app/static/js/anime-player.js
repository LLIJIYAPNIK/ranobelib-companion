"use strict";

(() => {
  const stage = document.querySelector('[data-role="anime-player-stage"]');
  if (!stage) return;

  const video = stage.querySelector('[data-role="ap-video"]');
  if (!video) return;

  const PREFS_KEY = "wn_anime_player_prefs_v1";
  const RATES = [0.5, 0.75, 1, 1.25, 1.5, 1.75, 2];
  const SKIP_VISIBLE_MS = 5000;
  const HUD_IDLE_MS = 4200;
  const HOLD_SPEED_MS = 360;
  const DOUBLE_TAP_MS = 300;
  const SEEK_STREAK_RESET_MS = 750;
  const AUTONEXT_SECONDS = 5;

  const sources = (() => {
    try {
      const parsed = JSON.parse(stage.dataset.hlsSources || "[]");
      return Array.isArray(parsed) ? parsed : [];
    } catch (_err) {
      return [];
    }
  })();

  if (!sources.length) return;

  const masterUrl = stage.dataset.masterUrl || "";
  const openingStart = parseOptionalNum(stage.dataset.openingStart);
  const openingStop = parseOptionalNum(stage.dataset.openingStop);
  const endingStart = parseOptionalNum(stage.dataset.endingStart);
  const endingStop = parseOptionalNum(stage.dataset.endingStop);
  const nextEpisodeHref = stage.dataset.nextEpisodeHref || "";
  const prevEpisodeHref = stage.dataset.prevEpisodeHref || "";
  const stageSection = stage.closest(".an-stage");

  // UI elements
  const spinner = stage.querySelector('[data-role="ap-spinner"]');
  const centerPlay = stage.querySelector('[data-role="ap-center-play"]');
  const flashLeft = stage.querySelector('[data-role="ap-flash-left"]');
  const flashRight = stage.querySelector('[data-role="ap-flash-right"]');
  const speedPill = stage.querySelector('[data-role="ap-speed-pill"]');
  const toastEl = stage.querySelector('[data-role="ap-toast"]');
  const skipBtn = stage.querySelector('[data-role="ap-skip"]');
  const skipLabel = stage.querySelector('[data-role="ap-skip-label"]');
  const skipBar = stage.querySelector('[data-role="ap-skip-bar"]');
  const autoNextBox = stage.querySelector('[data-role="ap-autonext"]');
  const autoNextCount = stage.querySelector('[data-role="ap-autonext-count"]');
  const autoNextCancel = stage.querySelector('[data-role="ap-autonext-cancel"]');
  const errorBox = stage.querySelector('[data-role="ap-error"]');
  const errorText = stage.querySelector('[data-role="ap-error-text"]');
  const retryBtn = stage.querySelector('[data-role="ap-retry"]');
  const errorProxyBtn = stage.querySelector('[data-role="ap-error-proxy"]');
  const playBtn = stage.querySelector('[data-role="ap-play"]');
  const muteBtn = stage.querySelector('[data-role="ap-mute"]');
  const volRange = stage.querySelector('[data-role="ap-volume"]');
  const timeEl = stage.querySelector('[data-role="ap-time"]');
  const qualityBadge = stage.querySelector('[data-role="ap-quality-badge"]');
  const settingsBtn = stage.querySelector('[data-role="ap-settings-btn"]');
  const settingsTopBtn = stage.querySelector('[data-role="ap-settings-btn-top"]');
  const settingsBtns = [settingsBtn, settingsTopBtn].filter(Boolean);
  const settingsTag = stage.querySelector('[data-role="ap-settings-tag"]');
  const popover = stage.querySelector('[data-role="ap-popover"]');
  const settingsContent = stage.querySelector('[data-role="ap-settings-content"]');
  const qualityValEl = stage.querySelector('[data-role="ap-quality-val"]');
  const rateValEl = stage.querySelector('[data-role="ap-rate-val"]');
  const openQualityBtn = stage.querySelector('[data-role="ap-open-quality"]');
  const openRateBtn = stage.querySelector('[data-role="ap-open-rate"]');
  const menuBackBtns = Array.from(stage.querySelectorAll('[data-role="ap-menu-back"]'));
  const menuPanes = Array.from(stage.querySelectorAll("[data-ap-pane]"));
  const qualityList = stage.querySelector('[data-role="ap-quality-list"]');
  const rateList = stage.querySelector('[data-role="ap-rate-list"]');
  const autoSkipInput = stage.querySelector('[data-role="ap-autoskip"]');
  const autoNextInput = stage.querySelector('[data-role="ap-autonext-toggle"]');
  const proxyInput = stage.querySelector('[data-role="ap-proxy-toggle"]');
  const pipBtn = stage.querySelector('[data-role="ap-pip"]');
  const theaterBtn = stage.querySelector('[data-role="ap-theater"]');
  const fsBtn = stage.querySelector('[data-role="ap-fullscreen"]');
  const progressBar = stage.querySelector('[data-role="ap-progress"]');
  const bufferedBar = stage.querySelector('[data-role="ap-buffered"]');
  const playedBar = stage.querySelector('[data-role="ap-played"]');
  const thumbEl = stage.querySelector('[data-role="ap-thumb"]');
  const tooltipEl = stage.querySelector('[data-role="ap-tooltip"]');
  const segOpEl = stage.querySelector('[data-role="ap-seg-op"]');
  const segEdEl = stage.querySelector('[data-role="ap-seg-ed"]');

  const mobileQuery = window.matchMedia("(max-width: 767px)");
  const coarseQuery = window.matchMedia("(pointer: coarse)");
  const isTouchLike = () => mobileQuery.matches || coarseQuery.matches;

  function parseOptionalNum(raw) {
    if (raw === undefined || raw === "") return null;
    const n = Number(raw);
    return Number.isFinite(n) ? n : null;
  }

  function loadPrefs() {
    const defaults = {
      quality: sources.length > 1 && masterUrl ? "auto" : sources[0].label,
      rate: 1,
      volume: 1,
      muted: false,
      autoSkip: false,
      autoNext: true,
      theater: false,
      proxy: false,
    };
    try {
      const saved = JSON.parse(window.localStorage.getItem(PREFS_KEY) || "{}");
      if (!saved || typeof saved !== "object") return defaults;
      const allowedQualities = new Set(sources.map((s) => s.label));
      if (masterUrl && sources.length > 1) allowedQualities.add("auto");
      const quality = allowedQualities.has(saved.quality) ? saved.quality : defaults.quality;
      const rate = RATES.includes(Number(saved.rate)) ? Number(saved.rate) : defaults.rate;
      const volume =
        typeof saved.volume === "number" && saved.volume >= 0 && saved.volume <= 1
          ? saved.volume
          : defaults.volume;
      return {
        quality,
        rate,
        volume,
        muted: Boolean(saved.muted),
        autoSkip: Boolean(saved.autoSkip),
        autoNext: saved.autoNext === undefined ? true : Boolean(saved.autoNext),
        theater: Boolean(saved.theater),
        proxy: Boolean(saved.proxy && masterUrl),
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
      // Storage unavailable (private mode / quota).
    }
  }

  function formatTime(sec) {
    if (!Number.isFinite(sec) || sec < 0) return "0:00";
    const total = Math.floor(sec);
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const ss = String(s).padStart(2, "0");
    if (h > 0) return `${h}:${String(m).padStart(2, "0")}:${ss}`;
    return `${m}:${ss}`;
  }

  // --- Toast & flash helpers ----------------------------------------------------------
  let toastTimer = null;
  function showToast(text) {
    if (!toastEl) return;
    toastEl.textContent = text;
    toastEl.hidden = false;
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toastEl.hidden = true;
    }, 1700);
  }

  let flashTimers = { left: null, right: null };
  function flashSeek(el, text) {
    if (!el) return;
    if (text) el.textContent = text;
    const key = el === flashLeft ? "left" : "right";
    window.clearTimeout(flashTimers[key]);
    el.hidden = false;
    el.classList.remove("is-flash");
    void el.offsetWidth;
    el.classList.add("is-flash");
    flashTimers[key] = window.setTimeout(() => {
      el.hidden = true;
      el.classList.remove("is-flash");
    }, 620);
  }

  // --- HUD visibility -----------------------------------------------------------------
  let hudTimer = null;
  let scrubbing = false;
  let popoverOpen = false;

  function hideHudNow() {
    window.clearTimeout(hudTimer);
    if (!video.paused && !scrubbing && !popoverOpen) {
      stage.classList.add("an-player--hud-hidden");
    }
  }

  function showHud() {
    stage.classList.remove("an-player--hud-hidden");
    window.clearTimeout(hudTimer);
    if (!video.paused && !scrubbing && !popoverOpen) {
      hudTimer = window.setTimeout(() => {
        if (!video.paused && !scrubbing && !popoverOpen) {
          stage.classList.add("an-player--hud-hidden");
        }
      }, HUD_IDLE_MS);
    }
  }

  // Desktop mouse movement reveals HUD; touch interactions manage HUD explicitly via tap
  // so the first tap never reveals and immediately hides the controls 240ms later.
  stage.addEventListener("pointermove", (event) => {
    if (event.pointerType === "mouse") showHud();
  });
  stage.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "touch") {
      if (!stage.classList.contains("an-player--hud-hidden")) {
        showHud();
      }
      return;
    }
    showHud();
  });
  stage.addEventListener("mouseleave", () => {
    if (!isTouchLike()) hideHudNow();
  });

  // --- HLS engine ---------------------------------------------------------------------
  const proxyMasterUrl = masterUrl
    ? `${masterUrl}${masterUrl.includes("?") ? "&" : "?"}proxy=1`
    : "";
  const DIRECT_NETWORK_ERROR_DETAILS = new Set([
    "manifestLoadError",
    "manifestLoadTimeOut",
    "levelLoadError",
    "levelLoadTimeOut",
    "fragLoadError",
    "fragLoadTimeOut",
    "keyLoadError",
    "keyLoadTimeOut",
  ]);

  let hls = null;
  let loadedMode = null; // "master" | quality label
  let currentAutoLabel = "";
  let networkRecovered = false;
  let mediaErrorRecoveries = 0;
  let directLoadFailures = 0;
  let autoSwitchedToProxy = false;
  let pendingSeekTime = null;
  let userWantsPlay = false;

  function updateProxyControls() {
    if (proxyInput) proxyInput.checked = Boolean(prefs.proxy);
    if (errorProxyBtn) {
      errorProxyBtn.hidden = !proxyMasterUrl;
      errorProxyBtn.textContent = prefs.proxy ? "Попробовать прямой поток" : "Через прокси сервера";
    }
  }

  function updateQualityLabels() {
    const baseLabel =
      prefs.quality === "auto"
        ? currentAutoLabel
          ? `Авто (${currentAutoLabel})`
          : "Авто"
        : prefs.quality;
    const label = prefs.proxy ? `${baseLabel} · прокси` : baseLabel;
    if (qualityBadge) qualityBadge.textContent = label;
    if (settingsTag) settingsTag.textContent = prefs.quality === "auto" ? "Авто" : prefs.quality;
    if (qualityValEl) qualityValEl.textContent = baseLabel;
    if (qualityList) {
      qualityList.querySelectorAll("button").forEach((btn) => {
        const active = btn.dataset.quality === prefs.quality;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-checked", active ? "true" : "false");
        if (btn.dataset.quality === "auto") {
          const textEl = btn.querySelector('[data-role="ap-opt-label"]');
          if (textEl) {
            textEl.textContent = currentAutoLabel ? `Авто (${currentAutoLabel})` : "Авто";
          }
        }
      });
    }
    updateProxyControls();
  }

  function levelLabelFor(level) {
    if (!level) return "";
    if (level.name) return level.name;
    if (level.height) return `${level.height}p`;
    return "";
  }

  function destroyHls() {
    if (hls) {
      hls.destroy();
      hls = null;
    }
  }

  function showError(msg) {
    if (spinner) spinner.hidden = true;
    if (errorText) errorText.textContent = msg;
    updateProxyControls();
    if (errorBox) errorBox.hidden = false;
  }

  function clearError() {
    if (errorBox) errorBox.hidden = true;
  }

  function findSourceUrl(quality) {
    const found = sources.find((s) => s.label === quality);
    return found ? found.url : sources[0].url;
  }

  function attemptPlay() {
    if (video.readyState < 3 && spinner) spinner.hidden = false;
    const p = video.play();
    if (p && typeof p.catch === "function") {
      p.catch((err) => {
        if (spinner) spinner.hidden = true;
        if (err && (err.name === "AbortError" || err.name === "NotAllowedError")) return;
        console.warn("[anime-player] video.play() rejected:", err);
      });
    }
  }

  function switchToProxyFallback(reason) {
    if (!proxyMasterUrl || prefs.proxy || autoSwitchedToProxy) return false;
    autoSwitchedToProxy = true;
    prefs.proxy = true;
    savePrefs();
    console.warn("[anime-player] Direct HLS failed, switching to server proxy:", reason);
    showToast("Прямой поток недоступен — включён прокси сервера");
    loadStream({
      resumeTime: video.currentTime > 0 ? video.currentTime : pendingSeekTime,
      autoPlay: userWantsPlay || !video.paused,
    });
    return true;
  }

  function setProxyMode(enabled) {
    const next = Boolean(enabled && proxyMasterUrl);
    if (prefs.proxy === next) return;
    prefs.proxy = next;
    savePrefs();
    updateProxyControls();
    showToast(next ? "Включён прокси сервера" : "Включён прямой поток");
    loadStream({
      resumeTime: video.currentTime > 0 ? video.currentTime : pendingSeekTime,
      autoPlay: userWantsPlay || !video.paused,
    });
  }

  function loadStream({ resumeTime = null, autoPlay = false } = {}) {
    clearError();
    networkRecovered = false;
    mediaErrorRecoveries = 0;
    directLoadFailures = 0;

    const usingProxy = Boolean(prefs.proxy && proxyMasterUrl);
    const useMaster = Boolean(masterUrl && (usingProxy || sources.length > 1));
    const activeMasterUrl = usingProxy ? proxyMasterUrl : masterUrl;
    const targetUrl =
      usingProxy && activeMasterUrl
        ? activeMasterUrl
        : prefs.quality === "auto" && useMaster
          ? activeMasterUrl
          : useMaster && window.Hls && window.Hls.isSupported()
            ? activeMasterUrl
            : findSourceUrl(prefs.quality);

    if (window.Hls && window.Hls.isSupported()) {
      destroyHls();
      loadedMode = useMaster ? "master" : prefs.quality;
      const hlsConfig = usingProxy
        ? {
            enableWorker: true,
            startLevel: -1,
            capLevelToPlayerSize: false,
            manifestLoadingTimeOut: 12000,
            levelLoadingTimeOut: 12000,
            fragLoadingTimeOut: 18000,
            fragLoadingMaxRetry: 2,
          }
        : {
            enableWorker: true,
            startLevel: -1,
            capLevelToPlayerSize: false,
            manifestLoadingTimeOut: 8000,
            levelLoadingTimeOut: 8000,
            fragLoadingTimeOut: 9000,
            manifestLoadingMaxRetry: 1,
            levelLoadingMaxRetry: 1,
            fragLoadingMaxRetry: 1,
          };

      const instance = new window.Hls(hlsConfig);
      hls = instance;

      instance.on(window.Hls.Events.MEDIA_ATTACHED, () => {
        if (hls !== instance) return;
        instance.loadSource(targetUrl);
      });

      instance.on(window.Hls.Events.MANIFEST_PARSED, (_evt, data) => {
        if (hls !== instance) return;
        if (useMaster && prefs.quality !== "auto" && Array.isArray(data.levels)) {
          const idx = data.levels.findIndex((lv) => levelLabelFor(lv) === prefs.quality);
          if (idx >= 0) instance.currentLevel = idx;
        }
        const target = resumeTime ?? pendingSeekTime;
        if (target !== null && target > 0) {
          video.currentTime = target;
          pendingSeekTime = null;
        }
        video.playbackRate = prefs.rate;
        if (autoPlay || userWantsPlay) {
          attemptPlay();
        }
      });

      instance.on(window.Hls.Events.FRAG_LOADED, () => {
        directLoadFailures = 0;
      });

      instance.on(window.Hls.Events.LEVEL_SWITCHED, (_evt, data) => {
        if (hls !== instance) return;
        const level = instance.levels?.[data.level];
        currentAutoLabel = levelLabelFor(level);
        updateQualityLabels();
      });

      instance.on(window.Hls.Events.ERROR, (_evt, data) => {
        if (hls !== instance) return;
        const isNetErr = data.type === window.Hls.ErrorTypes.NETWORK_ERROR;

        if (!usingProxy && isNetErr && DIRECT_NETWORK_ERROR_DETAILS.has(data.details)) {
          directLoadFailures += 1;
          if (data.fatal || directLoadFailures >= 2) {
            if (switchToProxyFallback(data.details)) return;
          }
        }

        if (!data.fatal) return;

        console.warn("[anime-player] Fatal HLS error:", data.type, data.details, data.response);

        if (isNetErr) {
          if (!usingProxy && switchToProxyFallback(data.details)) return;
          if (!networkRecovered) {
            networkRecovered = true;
            instance.startLoad();
            return;
          }
        }

        if (data.type === window.Hls.ErrorTypes.MEDIA_ERROR && mediaErrorRecoveries < 2) {
          mediaErrorRecoveries += 1;
          instance.recoverMediaError();
          return;
        }

        showError("Не удалось загрузить HLS-поток. Проверьте соединение и попробуйте снова.");
      });

      instance.attachMedia(video);
    } else if (video.canPlayType("application/vnd.apple.mpegurl")) {
      loadedMode = usingProxy ? "master" : prefs.quality;
      const url = usingProxy
        ? proxyMasterUrl
        : prefs.quality === "auto" && masterUrl
          ? masterUrl
          : findSourceUrl(prefs.quality);
      video.src = url;
      const onLoaded = () => {
        const target = resumeTime ?? pendingSeekTime;
        if (target !== null && target > 0) {
          video.currentTime = target;
          pendingSeekTime = null;
        }
        video.playbackRate = prefs.rate;
        if (autoPlay || userWantsPlay) attemptPlay();
      };
      video.addEventListener("loadedmetadata", onLoaded, { once: true });
    } else {
      showError("Этот браузер не поддерживает воспроизведение HLS (.m3u8).");
    }
    updateQualityLabels();
  }

  function setQuality(quality) {
    if (prefs.quality === quality) return;
    prefs.quality = quality;
    savePrefs();

    if (hls && loadedMode === "master") {
      if (quality === "auto") {
        hls.currentLevel = -1;
        showToast("Качество: Авто");
      } else {
        const idx = hls.levels.findIndex((lv) => levelLabelFor(lv) === quality);
        if (idx >= 0) {
          hls.currentLevel = idx;
          showToast(`Качество: ${quality}`);
        } else {
          loadStream({ resumeTime: video.currentTime, autoPlay: !video.paused });
          showToast(`Качество: ${quality}`);
        }
      }
      updateQualityLabels();
      return;
    }

    loadStream({ resumeTime: video.currentTime, autoPlay: !video.paused });
    showToast(quality === "auto" ? "Качество: Авто" : `Качество: ${quality}`);
  }

  if (retryBtn) {
    retryBtn.addEventListener("click", () => {
      userWantsPlay = true;
      loadStream({ resumeTime: video.currentTime || 0, autoPlay: true });
    });
  }

  if (errorProxyBtn) {
    errorProxyBtn.addEventListener("click", () => {
      userWantsPlay = true;
      setProxyMode(!prefs.proxy);
    });
  }

  video.addEventListener("error", () => {
    if (!hls && !prefs.proxy && proxyMasterUrl) {
      if (switchToProxyFallback("native-video-error")) return;
    }
    if (!hls) {
      showError("Не удалось воспроизвести видеопоток.");
    }
  });

  // --- Playback controls --------------------------------------------------------------
  function togglePlay() {
    cancelAutoNext();
    if (video.paused || video.ended) {
      userWantsPlay = true;
      attemptPlay();
    } else {
      userWantsPlay = false;
      video.pause();
    }
  }

  function seekBy(delta) {
    const dur = Number.isFinite(video.duration) ? video.duration : 0;
    const next = Math.max(0, Math.min(dur || Infinity, video.currentTime + delta));
    video.currentTime = next;
    showHud();
  }

  function syncPlayState() {
    const paused = video.paused || video.ended;
    stage.classList.toggle("an-player--paused", paused);
    const label = paused ? "Воспроизвести (Пробел)" : "Пауза (Пробел)";
    if (playBtn) playBtn.setAttribute("aria-label", label);
    if (centerPlay) centerPlay.setAttribute("aria-label", label);
    if (paused) {
      stage.classList.remove("an-player--hud-hidden");
      window.clearTimeout(hudTimer);
    } else {
      showHud();
    }
  }

  if (playBtn) playBtn.addEventListener("click", togglePlay);
  if (centerPlay) centerPlay.addEventListener("click", togglePlay);

  video.addEventListener("play", syncPlayState);
  video.addEventListener("pause", syncPlayState);
  video.addEventListener("waiting", () => {
    if (spinner) spinner.hidden = false;
  });
  video.addEventListener("playing", () => {
    if (spinner) spinner.hidden = true;
    clearError();
    syncPlayState();
  });
  video.addEventListener("canplay", () => {
    if (spinner) spinner.hidden = true;
  });

  // --- Volume -------------------------------------------------------------------------
  function applyVolume() {
    video.volume = prefs.volume;
    video.muted = prefs.muted || prefs.volume === 0;
    stage.classList.toggle("an-player--muted", video.muted);
    if (volRange) volRange.value = video.muted ? "0" : String(prefs.volume);
    if (muteBtn) {
      muteBtn.setAttribute("aria-label", video.muted ? "Включить звук (M)" : "Выключить звук (M)");
    }
  }

  if (muteBtn) {
    muteBtn.addEventListener("click", () => {
      if (video.muted && prefs.volume === 0) {
        prefs.volume = 0.7;
        prefs.muted = false;
      } else {
        prefs.muted = !video.muted;
      }
      savePrefs();
      applyVolume();
    });
  }

  if (volRange) {
    volRange.addEventListener("input", () => {
      const val = Number(volRange.value);
      prefs.volume = Math.max(0, Math.min(1, val));
      prefs.muted = prefs.volume === 0;
      savePrefs();
      applyVolume();
    });
  }

  // --- Timeline & OP/ED markers -------------------------------------------------------
  function positionMarkers() {
    const dur = video.duration;
    if (!Number.isFinite(dur) || dur <= 0) return;
    if (segOpEl && openingStart !== null && openingStop !== null && openingStop > openingStart) {
      segOpEl.style.left = `${(openingStart / dur) * 100}%`;
      segOpEl.style.width = `${((openingStop - openingStart) / dur) * 100}%`;
      segOpEl.hidden = false;
    }
    if (segEdEl && endingStart !== null && endingStop !== null && endingStop > endingStart) {
      segEdEl.style.left = `${(endingStart / dur) * 100}%`;
      segEdEl.style.width = `${((endingStop - endingStart) / dur) * 100}%`;
      segEdEl.hidden = false;
    }
  }

  function updateTimeline() {
    const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : 0;
    const cur = video.currentTime || 0;
    const pct = dur ? Math.min(100, Math.max(0, (cur / dur) * 100)) : 0;
    if (playedBar) playedBar.style.width = `${pct}%`;
    if (thumbEl) thumbEl.style.left = `${pct}%`;
    if (timeEl) timeEl.textContent = `${formatTime(cur)} / ${formatTime(dur)}`;
    if (progressBar) {
      progressBar.setAttribute("aria-valuemax", String(Math.floor(dur)));
      progressBar.setAttribute("aria-valuenow", String(Math.floor(cur)));
    }
  }

  function updateBuffered() {
    const dur = video.duration;
    if (!bufferedBar || !Number.isFinite(dur) || dur <= 0 || !video.buffered.length) return;
    const end = video.buffered.end(video.buffered.length - 1);
    bufferedBar.style.width = `${Math.min(100, (end / dur) * 100)}%`;
  }

  video.addEventListener("loadedmetadata", () => {
    positionMarkers();
    updateTimeline();
    stage.dispatchEvent(new CustomEvent("ap:ready", { detail: { duration: video.duration } }));
  });
  video.addEventListener("progress", updateBuffered);

  if (progressBar) {
    const ratioFromEvent = (event) => {
      const rect = progressBar.getBoundingClientRect();
      if (!rect.width) return 0;
      return Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width));
    };

    const segmentLabelAt = (sec) => {
      if (openingStart !== null && openingStop !== null && sec >= openingStart && sec <= openingStop) {
        return "Опенинг";
      }
      if (endingStart !== null && endingStop !== null && sec >= endingStart && sec <= endingStop) {
        return "Эндинг";
      }
      return "";
    };

    const previewAt = (event) => {
      if (!tooltipEl || !Number.isFinite(video.duration) || video.duration <= 0) return;
      const ratio = ratioFromEvent(event);
      const sec = ratio * video.duration;
      const segLabel = segmentLabelAt(sec);
      tooltipEl.textContent = segLabel ? `${formatTime(sec)} · ${segLabel}` : formatTime(sec);
      tooltipEl.style.left = `${Math.max(8, Math.min(92, ratio * 100))}%`;
      tooltipEl.hidden = false;
    };

    const seekFromEvent = (event) => {
      if (!Number.isFinite(video.duration) || video.duration <= 0) return;
      const ratio = ratioFromEvent(event);
      video.currentTime = ratio * video.duration;
      updateTimeline();
      previewAt(event);
    };

    progressBar.addEventListener("pointermove", (event) => {
      if (scrubbing) {
        seekFromEvent(event);
      } else {
        previewAt(event);
      }
    });
    progressBar.addEventListener("pointerleave", () => {
      if (!scrubbing && tooltipEl) tooltipEl.hidden = true;
    });
    progressBar.addEventListener("pointerdown", (event) => {
      scrubbing = true;
      progressBar.setPointerCapture(event.pointerId);
      seekFromEvent(event);
    });
    progressBar.addEventListener("pointerup", (event) => {
      if (!scrubbing) return;
      scrubbing = false;
      progressBar.releasePointerCapture(event.pointerId);
      if (tooltipEl) tooltipEl.hidden = true;
      showHud();
    });
    progressBar.addEventListener("keydown", (event) => {
      if (event.key === "ArrowLeft") {
        event.preventDefault();
        seekBy(-5);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        seekBy(5);
      }
    });
  }

  // --- Opening / Ending skip (5-second prompt + optional auto-skip) -------------------
  const skipSegments = [
    {
      key: "op",
      start: openingStart,
      stop: openingStop,
      buttonLabel: "Пропустить опенинг",
      toastLabel: "Опенинг пропущен",
      shown: false,
      dismissed: false,
    },
    {
      key: "ed",
      start: endingStart,
      stop: endingStop,
      buttonLabel: "Пропустить эндинг",
      toastLabel: "Эндинг пропущен",
      shown: false,
      dismissed: false,
    },
  ];
  let activeSkipSeg = null;
  let skipHideTimer = null;

  function hideSkipButton() {
    window.clearTimeout(skipHideTimer);
    skipHideTimer = null;
    activeSkipSeg = null;
    if (skipBtn) skipBtn.hidden = true;
  }

  function showSkipButton(seg) {
    if (!skipBtn || !skipLabel) return;
    activeSkipSeg = seg;
    seg.shown = true;
    skipLabel.textContent = seg.buttonLabel;
    skipBtn.hidden = false;
    if (skipBar) {
      skipBar.classList.remove("is-running");
      void skipBar.offsetWidth;
      skipBar.classList.add("is-running");
    }
    window.clearTimeout(skipHideTimer);
    skipHideTimer = window.setTimeout(() => {
      seg.dismissed = true;
      hideSkipButton();
    }, SKIP_VISIBLE_MS);
  }

  function triggerActiveSkip() {
    if (!activeSkipSeg || activeSkipSeg.stop === null) return false;
    const seg = activeSkipSeg;
    seg.dismissed = true;
    hideSkipButton();
    video.currentTime = seg.stop;
    showToast(seg.toastLabel);
    return true;
  }

  if (skipBtn) {
    skipBtn.addEventListener("click", () => {
      triggerActiveSkip();
    });
  }

  function checkSkipSegments(cur) {
    for (const seg of skipSegments) {
      if (seg.start === null || seg.stop === null || seg.stop <= seg.start) continue;
      if (cur < seg.start - 1 || cur >= seg.stop) {
        seg.shown = false;
        seg.dismissed = false;
        if (activeSkipSeg === seg) hideSkipButton();
        continue;
      }
      if (cur >= seg.start && cur < seg.stop - 1) {
        if (prefs.autoSkip && !seg.dismissed) {
          seg.dismissed = true;
          hideSkipButton();
          video.currentTime = seg.stop;
          showToast(seg.toastLabel);
          return;
        }
        if (!seg.shown && !seg.dismissed) {
          showSkipButton(seg);
        }
      }
    }
  }

  video.addEventListener("timeupdate", () => {
    updateTimeline();
    checkSkipSegments(video.currentTime);
    stage.dispatchEvent(
      new CustomEvent("ap:timeupdate", {
        detail: { currentTime: video.currentTime, duration: video.duration },
      })
    );
  });

  // --- Auto-next episode countdown ----------------------------------------------------
  let autoNextInterval = null;

  function cancelAutoNext() {
    if (autoNextInterval) {
      window.clearInterval(autoNextInterval);
      autoNextInterval = null;
    }
    if (autoNextBox) autoNextBox.hidden = true;
  }

  function startAutoNext() {
    if (!nextEpisodeHref || !prefs.autoNext || !autoNextBox) return;
    cancelAutoNext();
    let remaining = AUTONEXT_SECONDS;
    if (autoNextCount) autoNextCount.textContent = `Через ${remaining} сек.`;
    autoNextBox.hidden = false;
    autoNextInterval = window.setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        cancelAutoNext();
        window.location.href = nextEpisodeHref;
      } else if (autoNextCount) {
        autoNextCount.textContent = `Через ${remaining} сек.`;
      }
    }, 1000);
  }

  if (autoNextCancel) {
    autoNextCancel.addEventListener("click", cancelAutoNext);
  }

  video.addEventListener("ended", () => {
    syncPlayState();
    stage.dispatchEvent(new CustomEvent("ap:ended"));
    startAutoNext();
  });

  function formatRateLabel(rate) {
    return rate === 1 ? "Обычная" : `${rate}×`;
  }

  function applyPlaybackRate(rate, { announce = false } = {}) {
    prefs.rate = rate;
    video.playbackRate = rate;
    savePrefs();
    if (rateValEl) {
      rateValEl.textContent = formatRateLabel(rate);
    }
    if (rateList) {
      rateList.querySelectorAll("button").forEach((b) => {
        const active = Number(b.dataset.rate) === rate;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-checked", active ? "true" : "false");
      });
    }
    if (announce) {
      showToast(rate === 1 ? "Скорость: обычная" : `Скорость: ${rate}×`);
    }
  }

  // --- Settings menu (YouTube-style submenus: popover on desktop/fullscreen, bottomSheet on mobile) ---
  function setMenuView(view) {
    const target = view || "root";
    if (settingsContent) settingsContent.dataset.menuView = target;
    menuPanes.forEach((pane) => {
      pane.hidden = pane.dataset.apPane !== target;
    });
  }

  function buildCheckmarkSvg() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2.4");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("class", "an-player__menu-check");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", "m5 12.5 4.5 4.5L19 7.5");
    svg.appendChild(path);
    return svg;
  }

  function dismissSettings() {
    if (popoverOpen) closePopover();
    if (window.bottomSheet?.isOpen() && settingsContent?.closest('[data-role="bottom-sheet"]')) {
      window.bottomSheet.close();
    }
  }

  function renderSettingsControls() {
    if (qualityList) {
      qualityList.innerHTML = "";
      const options = [];
      if (masterUrl && sources.length > 1) {
        options.push({
          value: "auto",
          label: currentAutoLabel ? `Авто (${currentAutoLabel})` : "Авто",
        });
      }
      sources.forEach((s) => options.push({ value: s.label, label: s.label }));
      options.forEach((opt) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "an-player__menu-opt hm-num";
        btn.setAttribute("role", "menuitemradio");
        btn.dataset.quality = opt.value;
        const labelSpan = document.createElement("span");
        labelSpan.dataset.role = "ap-opt-label";
        labelSpan.textContent = opt.label;
        btn.append(buildCheckmarkSvg(), labelSpan);
        btn.addEventListener("click", () => {
          setQuality(opt.value);
          dismissSettings();
        });
        qualityList.appendChild(btn);
      });
    }

    if (rateList) {
      rateList.innerHTML = "";
      RATES.forEach((rate) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "an-player__menu-opt hm-num";
        btn.setAttribute("role", "menuitemradio");
        btn.dataset.rate = String(rate);
        const labelSpan = document.createElement("span");
        labelSpan.textContent = formatRateLabel(rate);
        btn.append(buildCheckmarkSvg(), labelSpan);
        btn.classList.toggle("is-active", prefs.rate === rate);
        btn.setAttribute("aria-checked", prefs.rate === rate ? "true" : "false");
        btn.addEventListener("click", () => {
          applyPlaybackRate(rate, { announce: true });
          dismissSettings();
        });
        rateList.appendChild(btn);
      });
    }
    applyPlaybackRate(prefs.rate, { announce: false });

    if (openQualityBtn) {
      openQualityBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setMenuView("quality");
      });
    }
    if (openRateBtn) {
      openRateBtn.addEventListener("click", (e) => {
        e.stopPropagation();
        setMenuView("rate");
      });
    }
    menuBackBtns.forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        setMenuView("root");
      });
    });

    if (autoSkipInput) {
      autoSkipInput.checked = prefs.autoSkip;
      autoSkipInput.addEventListener("change", () => {
        prefs.autoSkip = autoSkipInput.checked;
        savePrefs();
      });
    }

    if (autoNextInput) {
      autoNextInput.checked = prefs.autoNext;
      autoNextInput.addEventListener("change", () => {
        prefs.autoNext = autoNextInput.checked;
        savePrefs();
      });
    }

    if (proxyInput) {
      proxyInput.checked = Boolean(prefs.proxy);
      proxyInput.disabled = !proxyMasterUrl;
      proxyInput.addEventListener("change", () => {
        setProxyMode(proxyInput.checked);
      });
    }
    setMenuView("root");
    updateQualityLabels();
  }

  function closePopover() {
    if (!popoverOpen) return;
    popoverOpen = false;
    if (popover) popover.hidden = true;
    settingsBtns.forEach((btn) => btn.setAttribute("aria-expanded", "false"));
    setMenuView("root");
    showHud();
  }

  if (settingsBtns.length && popover && settingsContent) {
    settingsBtns.forEach((btn) => {
      btn.addEventListener("click", (event) => {
        event.stopPropagation();
        setMenuView("root");
        if (mobileQuery.matches && !document.fullscreenElement && window.bottomSheet) {
          window.bottomSheet.open({
            title: "Настройки плеера",
            content: settingsContent,
            opener: btn,
            onClose: () => setMenuView("root"),
          });
          return;
        }
        popoverOpen = !popoverOpen;
        popover.hidden = !popoverOpen;
        settingsBtns.forEach((b) => b.setAttribute("aria-expanded", popoverOpen ? "true" : "false"));
        if (popoverOpen) {
          stage.classList.remove("an-player--hud-hidden");
          window.clearTimeout(hudTimer);
        } else {
          showHud();
        }
      });
    });

    document.addEventListener("click", (event) => {
      const hitSettings = settingsBtns.some((b) => b.contains(event.target));
      if (popoverOpen && !popover.contains(event.target) && !hitSettings) {
        closePopover();
      }
    });
  }

  // --- PiP, Theater, Fullscreen -------------------------------------------------------
  if (pipBtn && document.pictureInPictureEnabled && !video.disablePictureInPicture) {
    pipBtn.hidden = false;
    pipBtn.addEventListener("click", () => {
      if (document.pictureInPictureElement) {
        document.exitPictureInPicture().catch(() => {});
      } else {
        video.requestPictureInPicture().catch(() => {});
      }
    });
  }

  function applyTheater() {
    if (!stageSection) return;
    stageSection.classList.toggle("an-stage--theater", prefs.theater);
    if (theaterBtn) {
      theaterBtn.setAttribute("aria-pressed", prefs.theater ? "true" : "false");
    }
  }

  if (theaterBtn) {
    theaterBtn.addEventListener("click", () => {
      prefs.theater = !prefs.theater;
      savePrefs();
      applyTheater();
    });
  }

  function toggleFullscreen() {
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    } else if (stage.requestFullscreen) {
      stage.requestFullscreen().catch(() => {});
    } else if (video.webkitEnterFullscreen) {
      video.webkitEnterFullscreen();
    }
  }

  if (fsBtn) {
    fsBtn.addEventListener("click", toggleFullscreen);
  }

  document.addEventListener("fullscreenchange", () => {
    const active = document.fullscreenElement === stage;
    stage.classList.toggle("an-player--fullscreen", active);
    if (fsBtn) {
      fsBtn.setAttribute("aria-label", active ? "Выйти из полного экрана (F)" : "На весь экран (F)");
    }
  });

  // --- Click, hold-for-2x, & cumulative mobile double-tap gestures --------------------
  let lastTapTime = 0;
  let lastTapSide = "";
  let singleTapTimer = null;
  let seekStreakSide = "";
  let seekStreakTotal = 0;
  let seekStreakTimer = null;
  let holdTimer = null;
  let holdBoostActive = false;
  let suppressNextClick = false;

  function stopHoldBoost() {
    window.clearTimeout(holdTimer);
    holdTimer = null;
    if (!holdBoostActive) return;
    holdBoostActive = false;
    video.playbackRate = prefs.rate;
    if (speedPill) speedPill.hidden = true;
    stage.classList.remove("an-player--boosting");
  }

  video.addEventListener("pointerdown", (event) => {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    if (popoverOpen || video.paused || video.ended) return;
    window.clearTimeout(holdTimer);
    holdTimer = window.setTimeout(() => {
      holdTimer = null;
      if (video.paused || video.ended) return;
      holdBoostActive = true;
      suppressNextClick = true;
      video.playbackRate = 2;
      if (speedPill) speedPill.hidden = false;
      stage.classList.add("an-player--boosting");
    }, HOLD_SPEED_MS);
  });

  ["pointerup", "pointercancel", "pointerleave"].forEach((evtName) => {
    video.addEventListener(evtName, stopHoldBoost);
  });

  function triggerCumulativeSeek(side) {
    const delta = side === "left" ? -10 : 10;
    if (seekStreakSide === side) {
      seekStreakTotal += 10;
    } else {
      seekStreakSide = side;
      seekStreakTotal = 10;
    }
    window.clearTimeout(seekStreakTimer);
    seekStreakTimer = window.setTimeout(() => {
      seekStreakSide = "";
      seekStreakTotal = 0;
    }, SEEK_STREAK_RESET_MS);
    seekBy(delta);
    const label = side === "left" ? `−${seekStreakTotal}с` : `+${seekStreakTotal}с`;
    flashSeek(side === "left" ? flashLeft : flashRight, label);
  }

  video.addEventListener("click", (event) => {
    if (suppressNextClick) {
      suppressNextClick = false;
      return;
    }
    if (popoverOpen) {
      closePopover();
      return;
    }
    const rect = video.getBoundingClientRect();
    const relX = (event.clientX - rect.left) / (rect.width || 1);
    const side = relX < 0.34 ? "left" : relX > 0.66 ? "right" : "center";
    const now = Date.now();

    if (isTouchLike()) {
      if (side !== "center" && side === lastTapSide && now - lastTapTime < DOUBLE_TAP_MS) {
        window.clearTimeout(singleTapTimer);
        lastTapTime = now;
        triggerCumulativeSeek(side);
        return;
      }
      lastTapTime = now;
      lastTapSide = side;
      window.clearTimeout(singleTapTimer);
      singleTapTimer = window.setTimeout(() => {
        if (stage.classList.contains("an-player--hud-hidden")) {
          showHud();
        } else if (!video.paused) {
          hideHudNow();
        } else {
          togglePlay();
        }
      }, DOUBLE_TAP_MS);
      return;
    }

    togglePlay();
  });

  video.addEventListener("dblclick", () => {
    if (!isTouchLike()) toggleFullscreen();
  });

  // --- Keyboard shortcuts (desktop) ---------------------------------------------------
  document.addEventListener("keydown", (event) => {
    const target = event.target;
    if (
      target instanceof HTMLElement &&
      (target.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
    ) {
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;

    const key = event.key.toLowerCase();
    if (key === " " || key === "k") {
      if (key === " " && target instanceof HTMLButtonElement) return;
      event.preventDefault();
      togglePlay();
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      seekBy(-5);
      flashSeek(flashLeft);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      seekBy(5);
      flashSeek(flashRight);
    } else if (key === "j") {
      event.preventDefault();
      seekBy(-10);
      flashSeek(flashLeft);
    } else if (key === "l") {
      event.preventDefault();
      seekBy(10);
      flashSeek(flashRight);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      prefs.volume = Math.min(1, Math.round((prefs.volume + 0.1) * 100) / 100);
      prefs.muted = false;
      savePrefs();
      applyVolume();
      showToast(`Громкость: ${Math.round(prefs.volume * 100)}%`);
    } else if (event.key === "ArrowDown") {
      event.preventDefault();
      prefs.volume = Math.max(0, Math.round((prefs.volume - 0.1) * 100) / 100);
      prefs.muted = prefs.volume === 0;
      savePrefs();
      applyVolume();
      showToast(`Громкость: ${Math.round(prefs.volume * 100)}%`);
    } else if (key === "m") {
      event.preventDefault();
      muteBtn?.click();
    } else if (key === "f") {
      event.preventDefault();
      toggleFullscreen();
    } else if (key === "t") {
      event.preventDefault();
      theaterBtn?.click();
    } else if (key === "s") {
      if (triggerActiveSkip()) event.preventDefault();
    } else if (event.shiftKey && key === "n" && nextEpisodeHref) {
      event.preventDefault();
      window.location.href = nextEpisodeHref;
    } else if (event.shiftKey && key === "p" && prevEpisodeHref) {
      event.preventDefault();
      window.location.href = prevEpisodeHref;
    } else if (event.key === "Escape" && popoverOpen) {
      closePopover();
    }
  });

  // Expose minimal API for PR 375 watch-progress sync & clickable comment timestamps
  stage._animePlayer = {
    seekTo(seconds, { play = false, announce = false } = {}) {
      if (!Number.isFinite(seconds) || seconds < 0) return;
      const dur = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : null;
      const clamped = dur !== null ? Math.min(seconds, Math.max(0, dur - 0.5)) : seconds;
      if (video.readyState >= 1) {
        video.currentTime = clamped;
      } else {
        pendingSeekTime = clamped;
      }
      if (announce) {
        showToast(`Переход к ${formatTime(clamped)}`);
      }
      if (play) {
        cancelAutoNext();
        userWantsPlay = true;
        attemptPlay();
      }
      showHud();
    },
    getState() {
      return {
        currentTime: video.currentTime || 0,
        duration: Number.isFinite(video.duration) ? video.duration : 0,
        paused: video.paused,
        ended: video.ended,
      };
    },
  };

  // Boot
  applyVolume();
  applyTheater();
  renderSettingsControls();
  syncPlayState();
  loadStream();
})();
