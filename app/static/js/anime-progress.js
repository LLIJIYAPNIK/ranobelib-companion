"use strict";

(() => {
  const stage = document.querySelector('[data-role="anime-player-stage"]');
  if (!stage) return;

  const STORAGE_KEY = "wn_anime_progress_v1";
  const SAVE_INTERVAL_MS = 10000;
  const WATCHED_RATIO = 0.9;
  const RESUME_MIN_SECONDS = 5;
  const RESUME_END_MARGIN = 12;

  const alias = stage.dataset.releaseAlias || "";
  const episodeId = stage.dataset.episodeId || "";
  const episodeOrdinal = stage.dataset.episodeOrdinal || "";
  const initialDuration = Number(stage.dataset.episodeDuration || "0") || 0;
  const isAuthenticated = stage.dataset.authenticated === "1";
  const explicitEpisode = stage.dataset.explicitEpisode === "1";

  if (!alias || !episodeId) return;

  const watchedBtn = document.querySelector('[data-role="anime-toggle-watched"]');
  const watchedLabel = document.querySelector('[data-role="anime-toggle-watched-label"]');
  const countEl = document.querySelector('[data-role="anime-episodes-count"]');
  const episodeItems = Array.from(document.querySelectorAll('[data-role="anime-episode-item"]'));
  const guestResumeBox = document.querySelector('[data-role="anime-guest-resume"]');
  const guestResumeText = document.querySelector('[data-role="anime-guest-resume-text"]');
  const guestResumeLink = document.querySelector('[data-role="anime-guest-resume-link"]');

  let currentWatched = stage.dataset.isWatched === "1";
  let lastSavedAt = 0;
  let lastSavedPosition = -1;

  function formatTime(sec) {
    const total = Math.max(0, Math.floor(sec));
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = String(total % 60).padStart(2, "0");
    return h > 0 ? `${h}:${String(m).padStart(2, "0")}:${s}` : `${m}:${s}`;
  }

  // --- Guest localStorage store -------------------------------------------------------
  function readStore() {
    try {
      const parsed = JSON.parse(window.localStorage.getItem(STORAGE_KEY) || "{}");
      return parsed && typeof parsed === "object" ? parsed : {};
    } catch (_err) {
      return {};
    }
  }

  function writeStore(store) {
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(store));
    } catch (_err) {
      // Ignore quota / private browsing errors.
    }
  }

  function readReleaseGuestProgress() {
    const store = readStore();
    const entry = store[alias];
    if (!entry || typeof entry !== "object") return { lastEpisodeId: null, episodes: {} };
    return {
      lastEpisodeId: entry.lastEpisodeId || null,
      episodes: entry.episodes && typeof entry.episodes === "object" ? entry.episodes : {},
    };
  }

  function saveGuestEpisode(pos, dur, watched) {
    const store = readStore();
    const rel = readReleaseGuestProgress();
    const prev = rel.episodes[episodeId] || {};
    const finalDur = Math.max(prev.duration || 0, Math.floor(dur || initialDuration || 0));
    const finalPos = Math.max(0, Math.floor(pos || 0));
    const finalWatched =
      typeof watched === "boolean"
        ? watched
        : Boolean(prev.watched) || (finalDur >= 60 && finalPos >= finalDur * WATCHED_RATIO);

    rel.lastEpisodeId = episodeId;
    rel.episodes[episodeId] = {
      ordinal: episodeOrdinal,
      position: finalPos,
      duration: finalDur,
      watched: finalWatched,
      updatedAt: Date.now(),
    };
    store[alias] = rel;
    writeStore(store);
    return {
      position: finalPos,
      duration: finalDur,
      watched: finalWatched,
      percent: finalWatched ? 100 : finalDur > 0 ? Math.min(100, Math.round((finalPos / finalDur) * 100)) : 0,
    };
  }

  // --- DOM update helpers -------------------------------------------------------------
  function updateEpisodeRowUi(epId, percent, watched) {
    const item = episodeItems.find((el) => el.dataset.episodeId === epId);
    if (!item) return;
    item.classList.toggle("is-watched", Boolean(watched));
    const check = item.querySelector('[data-role="anime-ep-check"]');
    if (check) check.hidden = !watched;
    const fill = item.querySelector('[data-role="anime-ep-bar-fill"]');
    if (fill) {
      const bar = fill.parentElement;
      const pct = watched ? 100 : Math.max(0, Math.min(100, percent || 0));
      fill.style.width = `${pct}%`;
      if (bar) bar.hidden = pct <= 0;
    }
    updateWatchedCounter();
  }

  function updateWatchedCounter() {
    if (!episodeItems.length) return;
    const watchedTotal = episodeItems.filter((el) => el.classList.contains("is-watched")).length;
    const pct = Math.round((watchedTotal / episodeItems.length) * 100);
    if (countEl) {
      countEl.textContent =
        watchedTotal > 0 ? `${watchedTotal} / ${episodeItems.length}` : String(episodeItems.length);
    }
    const relCount = document.querySelector('[data-role="anime-release-progress-count"]');
    if (relCount) {
      relCount.textContent = `Просмотрено ${watchedTotal} / ${episodeItems.length} эп.`;
    }
    document
      .querySelectorAll('[data-role="anime-release-progress-fill"], [data-role="anime-episodes-progress-fill"]')
      .forEach((fill) => {
        fill.style.width = `${pct}%`;
      });
  }

  function updateWatchedButton(watched) {
    currentWatched = Boolean(watched);
    if (!watchedBtn) return;
    watchedBtn.classList.toggle("is-watched", currentWatched);
    watchedBtn.setAttribute("aria-pressed", currentWatched ? "true" : "false");
    if (watchedLabel) {
      watchedLabel.textContent = currentWatched ? "Просмотрено" : "Отметить просмотренной";
    }
  }

  // --- Server persistence (authenticated) ---------------------------------------------
  function postProgress(pos, dur, { forceWatched = false, useBeacon = false } = {}) {
    const payload = {
      episode_id: episodeId,
      episode_ordinal: episodeOrdinal,
      position_seconds: Math.max(0, Math.floor(pos)),
      duration_seconds: Math.max(0, Math.floor(dur || initialDuration || 0)),
      is_watched: Boolean(forceWatched),
    };
    const url = `/anime/${encodeURIComponent(alias)}/progress`;
    const body = JSON.stringify(payload);

    if (useBeacon && navigator.sendBeacon) {
      navigator.sendBeacon(url, new Blob([body], { type: "application/json" }));
      return;
    }

    fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body,
      keepalive: true,
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data) return;
        updateWatchedButton(data.is_watched);
        updateEpisodeRowUi(episodeId, data.progress_percent, data.is_watched);
      })
      .catch(() => {});
  }

  // --- Save orchestration -------------------------------------------------------------
  function maybeSave({ force = false, forceWatched = false, useBeacon = false } = {}) {
    const api = stage._animePlayer;
    if (!api) return;
    const state = api.getState();
    const pos = Math.floor(state.currentTime || 0);
    const dur = Math.floor(state.duration || initialDuration || 0);
    if (!force && !forceWatched && pos < 2) return;
    const now = Date.now();
    if (!force && !forceWatched && now - lastSavedAt < SAVE_INTERVAL_MS) return;
    if (!force && !forceWatched && Math.abs(pos - lastSavedPosition) < 2) return;

    lastSavedAt = now;
    lastSavedPosition = pos;

    if (isAuthenticated) {
      const pct = dur > 0 ? Math.min(100, Math.round((pos / dur) * 100)) : 0;
      const autoWatched = forceWatched || currentWatched || (dur >= 60 && pos >= dur * WATCHED_RATIO);
      updateEpisodeRowUi(episodeId, pct, autoWatched);
      if (autoWatched) updateWatchedButton(true);
      postProgress(pos, dur, { forceWatched, useBeacon });
    } else {
      const saved = saveGuestEpisode(pos, dur, forceWatched ? true : undefined);
      updateWatchedButton(saved.watched);
      updateEpisodeRowUi(episodeId, saved.percent, saved.watched);
    }
  }

  // --- Initial restore ----------------------------------------------------------------
  function restoreSavedPosition() {
    let resumeSec = 0;
    let effectiveDur = initialDuration;

    if (isAuthenticated) {
      resumeSec = Number(stage.dataset.savedPosition || "0") || 0;
    } else {
      const rel = readReleaseGuestProgress();
      Object.entries(rel.episodes).forEach(([epId, info]) => {
        const dur = info.duration || 0;
        const pct = info.watched ? 100 : dur > 0 ? Math.round(((info.position || 0) / dur) * 100) : 0;
        updateEpisodeRowUi(epId, pct, Boolean(info.watched));
      });
      const currentSaved = rel.episodes[episodeId];
      if (currentSaved) {
        resumeSec = currentSaved.position || 0;
        effectiveDur = currentSaved.duration || initialDuration;
        updateWatchedButton(Boolean(currentSaved.watched));
      }
      if (
        !explicitEpisode &&
        rel.lastEpisodeId &&
        rel.lastEpisodeId !== episodeId &&
        guestResumeBox &&
        guestResumeText &&
        guestResumeLink
      ) {
        const savedEp = rel.episodes[rel.lastEpisodeId];
        const targetItem = episodeItems.find((el) => el.dataset.episodeId === rel.lastEpisodeId);
        if (savedEp && targetItem && targetItem.dataset.episodeHref) {
          const timeLabel = savedEp.position > 5 ? ` (${formatTime(savedEp.position)})` : "";
          guestResumeText.textContent = `Вы остановились на серии ${savedEp.ordinal || targetItem.dataset.episodeOrdinal}${timeLabel}`;
          guestResumeLink.href = targetItem.dataset.episodeHref;
          guestResumeBox.hidden = false;
        }
      }
    }

    if (
      resumeSec >= RESUME_MIN_SECONDS &&
      (effectiveDur <= 0 || resumeSec < effectiveDur - RESUME_END_MARGIN)
    ) {
      stage._animePlayer?.seekTo(resumeSec);
    }
  }

  // --- Active watch-time heartbeat (authenticated, playback-only) ---------------------
  const HEARTBEAT_STEP_SECONDS = 30;
  const HEARTBEAT_MIN_FLUSH_SECONDS = 5;
  let pendingWatchSeconds = 0;

  function sendWatchHeartbeat(seconds, { useBeacon = false } = {}) {
    if (!isAuthenticated) return;
    const clamped = Math.min(60, Math.floor(seconds));
    if (clamped <= 0) return;
    const fields = {
      slug_url: alias,
      media_kind: "anime",
      seconds: String(clamped),
    };
    if (!useBeacon && window.syncQueue?.send) {
      window.syncQueue.send("/activity/heartbeat", fields);
      return;
    }
    const body = new URLSearchParams(fields);
    if (useBeacon && navigator.sendBeacon) {
      navigator.sendBeacon("/activity/heartbeat", body);
      return;
    }
    fetch("/activity/heartbeat", {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded" },
      body: body.toString(),
      keepalive: true,
    }).catch(() => {});
  }

  function flushWatchHeartbeat({ useBeacon = false } = {}) {
    if (!isAuthenticated || pendingWatchSeconds < HEARTBEAT_MIN_FLUSH_SECONDS) return;
    const toSend = pendingWatchSeconds;
    pendingWatchSeconds = 0;
    sendWatchHeartbeat(toSend, { useBeacon });
  }

  if (isAuthenticated) {
    window.setInterval(() => {
      const api = stage._animePlayer;
      if (!api) return;
      const st = api.getState();
      const isPlaying = st && !st.paused && !st.ended;
      const isVisible = !document.hidden || Boolean(document.pictureInPictureElement);
      if (!isPlaying || !isVisible) return;
      pendingWatchSeconds += 1;
      if (pendingWatchSeconds >= HEARTBEAT_STEP_SECONDS) {
        const toSend = pendingWatchSeconds;
        pendingWatchSeconds = 0;
        sendWatchHeartbeat(toSend);
      }
    }, 1000);
  }

  // --- Event wiring -------------------------------------------------------------------
  stage.addEventListener("ap:timeupdate", () => maybeSave());
  stage.addEventListener("ap:ended", () => {
    flushWatchHeartbeat();
    maybeSave({ force: true, forceWatched: true });
  });

  const video = stage.querySelector('[data-role="ap-video"]');
  if (video) {
    video.addEventListener("pause", () => {
      flushWatchHeartbeat();
      maybeSave({ force: true });
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") {
      if (!document.pictureInPictureElement) {
        flushWatchHeartbeat({ useBeacon: true });
      }
      maybeSave({ force: true, useBeacon: true });
    }
  });
  window.addEventListener("pagehide", () => {
    flushWatchHeartbeat({ useBeacon: true });
    maybeSave({ force: true, useBeacon: true });
  });

  if (watchedBtn) {
    watchedBtn.addEventListener("click", async () => {
      const nextWatched = !currentWatched;
      const dur = Math.floor(stage._animePlayer?.getState().duration || initialDuration || 0);
      if (isAuthenticated) {
        watchedBtn.disabled = true;
        try {
          const res = await fetch(
            `/anime/${encodeURIComponent(alias)}/episodes/${encodeURIComponent(episodeId)}/watched`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({
                episode_ordinal: episodeOrdinal,
                watched: nextWatched,
                duration_seconds: dur,
              }),
            }
          );
          if (res.ok) {
            const data = await res.json();
            updateWatchedButton(data.is_watched);
            updateEpisodeRowUi(episodeId, data.progress_percent, data.is_watched);
          }
        } finally {
          watchedBtn.disabled = false;
        }
      } else {
        const saved = saveGuestEpisode(nextWatched ? dur : 0, dur, nextWatched);
        updateWatchedButton(saved.watched);
        updateEpisodeRowUi(episodeId, saved.percent, saved.watched);
      }
    });
  }

  restoreSavedPosition();
})();
