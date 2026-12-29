"use strict";

(() => {
  const STORAGE_KEY = "wn_manga_progress_v1";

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
      // Storage unavailable.
    }
  }

  function saveGuestProgress({ slugUrl, volume, number, page, totalPages }) {
    if (!slugUrl || !volume || !number) return;
    const store = readStore();
    const entry = store[slugUrl] && typeof store[slugUrl] === "object" ? store[slugUrl] : { read: {} };
    if (!entry.read || typeof entry.read !== "object") entry.read = {};
    entry.lastVolume = String(volume);
    entry.lastNumber = String(number);
    entry.lastPage = Math.max(1, Number(page) || 1);
    entry.lastPageTotal = Math.max(0, Number(totalPages) || 0);
    entry.updatedAt = Date.now();
    if (entry.lastPageTotal > 0 && entry.lastPage >= Math.max(1, entry.lastPageTotal - 1)) {
      entry.read[`${volume}:${number}`] = true;
    }
    store[slugUrl] = entry;
    writeStore(store);
  }

  // --- 1. Reader page progress sync ---------------------------------------------------
  const readerRoot = document.querySelector('[data-role="manga-reader"]');
  if (readerRoot) {
    const isAuthenticated = readerRoot.dataset.authenticated === "1";
    const explicitPage = readerRoot.dataset.explicitPage === "1";
    let saveTimer = null;
    let lastSentKey = "";

    function sendProgress(detail, { useBeacon = false } = {}) {
      if (!detail || !detail.slugUrl || !detail.volume || !detail.number) return;
      const key = `${detail.slugUrl}:${detail.volume}:${detail.number}:${detail.page}`;
      if (!useBeacon && key === lastSentKey) return;
      lastSentKey = key;

      if (!isAuthenticated) {
        saveGuestProgress(detail);
        return;
      }

      const url = `/manga/${encodeURIComponent(detail.slugUrl)}/progress`;
      const body = JSON.stringify({
        volume: String(detail.volume),
        number: String(detail.number),
        page: Math.max(1, Number(detail.page) || 1),
        total_pages: Math.max(0, Number(detail.totalPages) || 0),
      });

      if (useBeacon && navigator.sendBeacon) {
        navigator.sendBeacon(url, new Blob([body], { type: "application/json" }));
        return;
      }

      fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body,
        keepalive: true,
      }).catch(() => {});
    }

    readerRoot.addEventListener("mg:pagechange", (event) => {
      const detail = event.detail;
      window.clearTimeout(saveTimer);
      saveTimer = window.setTimeout(() => sendProgress(detail), 1200);
    });

    const flush = () => {
      window.clearTimeout(saveTimer);
      const state = readerRoot._mangaReader?.getState();
      if (state) sendProgress(state, { useBeacon: true });
    };
    document.addEventListener("visibilitychange", () => {
      if (document.visibilityState === "hidden") flush();
    });
    window.addEventListener("pagehide", flush);

    // Active reading-time heartbeat for signed-in manga readers (30s while visible).
    if (isAuthenticated) {
      const HEARTBEAT_MS = 30000;
      const sendMangaHeartbeat = () => {
        if (document.hidden) return;
        const state = readerRoot._mangaReader?.getState();
        const slugUrl = (state && state.slugUrl) || readerRoot.dataset.slugUrl || "";
        if (!slugUrl) return;
        const fields = {
          slug_url: slugUrl,
          media_kind: "manga",
          seconds: String(HEARTBEAT_MS / 1000),
        };
        if (window.syncQueue?.send) {
          window.syncQueue.send("/activity/heartbeat", fields);
        } else {
          const form = new FormData();
          Object.entries(fields).forEach(([k, v]) => form.append(k, v));
          fetch("/activity/heartbeat", { method: "POST", body: form, keepalive: true }).catch(() => {});
        }
      };
      window.setInterval(sendMangaHeartbeat, HEARTBEAT_MS);
    }

    // Guest restore saved page if opened without explicit ?page=
    if (!isAuthenticated && !explicitPage) {
      const slug = readerRoot.dataset.slugUrl || "";
      const vol = readerRoot.dataset.volume || "";
      const num = readerRoot.dataset.number || "";
      const saved = readStore()[slug];
      if (
        saved &&
        saved.lastVolume === vol &&
        saved.lastNumber === num &&
        saved.lastPage > 1
      ) {
        readerRoot._mangaReader?.goToPage(saved.lastPage);
      }
    }
  }

  // --- 2. Title page: library toggle + guest resume/read markers ----------------------
  const titlePage = document.querySelector('[data-role="manga-title-page"]');
  if (titlePage) {
    const slug = titlePage.dataset.slug || "";
    const isAuthenticated = titlePage.dataset.authenticated === "1";
    const libBtn = titlePage.querySelector('[data-role="manga-library-toggle"]');
    const libLabel = titlePage.querySelector('[data-role="manga-library-label"]');

    if (libBtn && slug) {
      libBtn.addEventListener("click", async () => {
        libBtn.disabled = true;
        try {
          const res = await fetch(`/manga/${encodeURIComponent(slug)}/library/toggle`, {
            method: "POST",
            headers: { Accept: "application/json" },
          });
          if (!res.ok) return;
          const data = await res.json();
          const saved = Boolean(data.in_library);
          libBtn.classList.toggle("is-watched", saved);
          libBtn.classList.toggle("tp-btn--on", saved);
          libBtn.setAttribute("aria-pressed", saved ? "true" : "false");
          const icon = libBtn.querySelector("svg");
          if (icon) icon.setAttribute("fill", saved ? "currentColor" : "none");
          if (libLabel) libLabel.textContent = saved ? "В библиотеке" : "В библиотеку";
        } finally {
          libBtn.disabled = false;
        }
      });
    }

    if (!isAuthenticated && slug) {
      const saved = readStore()[slug];
      if (saved && saved.lastVolume && saved.lastNumber) {
        const cta = titlePage.querySelector('[data-role="manga-start-reading"]');
        if (cta) {
          const href = `/manga/${encodeURIComponent(slug)}/chapters/${encodeURIComponent(saved.lastVolume)}/${encodeURIComponent(saved.lastNumber)}?page=${saved.lastPage || 1}`;
          cta.href = href;
          const pageHint = saved.lastPage > 1 ? ` · стр. ${saved.lastPage}` : "";
          cta.textContent = `Продолжить · Глава ${saved.lastNumber}${pageHint}`;
        }
        const readMap = saved.read || {};
        titlePage.querySelectorAll('[data-role="manga-chapter-item"]').forEach((li) => {
          const key = `${li.dataset.volume}:${li.dataset.number}`;
          if (readMap[key]) {
            li.classList.add("is-read");
            const check = li.querySelector('[data-role="manga-ch-read-check"]');
            if (check) check.hidden = false;
          }
        });
      }
    }
  }
})();
