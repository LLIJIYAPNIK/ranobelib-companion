"use strict";

(() => {
  const panel = document.querySelector('[data-role="manga-export-panel"]');
  if (!panel) return;

  const slug = panel.dataset.slug || "";
  const fmtSelect = panel.querySelector('[data-role="manga-export-format"]');
  const dlAllBtn = panel.querySelector('[data-role="manga-download-all"]');
  const dlWordEl = dlAllBtn ? dlAllBtn.querySelector(".tp-dl__word") : null;
  const defaultBtnLabel = dlWordEl ? dlWordEl.textContent : "Скачать";
  // Estimate button and live status sit in the sibling .mg-tp-export-meta block outside panel.
  const estBtn =
    panel.querySelector('[data-role="manga-estimate-size"]') ||
    document.querySelector('[data-role="manga-estimate-size"]');
  const statusEl =
    panel.querySelector('[data-role="manga-export-status"]') ||
    document.querySelector('[data-role="manga-export-status"]');
  const volLinks = Array.from(document.querySelectorAll('[data-role="manga-volume-export"]'));

  const storageKey = slug ? `wn:manga-export:${slug}` : "";

  function saveActiveJob(data) {
    if (!storageKey) return;
    try {
      window.sessionStorage.setItem(storageKey, JSON.stringify(data));
    } catch (_err) {
      // sessionStorage may be unavailable in strict privacy modes.
    }
  }

  function loadActiveJob() {
    if (!storageKey) return null;
    try {
      const raw = window.sessionStorage.getItem(storageKey);
      return raw ? JSON.parse(raw) : null;
    } catch (_err) {
      return null;
    }
  }

  function clearActiveJob() {
    if (!storageKey) return;
    try {
      window.sessionStorage.removeItem(storageKey);
    } catch (_err) {
      // Ignore storage errors.
    }
  }

  function setButtonBusy(busy, label) {
    if (!dlAllBtn) return;
    dlAllBtn.disabled = busy;
    dlAllBtn.setAttribute("aria-busy", busy ? "true" : "false");
    if (dlWordEl) {
      dlWordEl.textContent = busy ? label || "Сборка…" : defaultBtnLabel;
    }
  }

  function setStatus(text, isError = false, downloadLink = null) {
    if (!statusEl) return;
    statusEl.replaceChildren();
    statusEl.classList.toggle("is-error", isError);
    if (!text && !downloadLink) {
      statusEl.hidden = true;
      return;
    }
    if (text) {
      statusEl.appendChild(document.createTextNode(text));
    }
    if (downloadLink && downloadLink.href) {
      if (text) statusEl.appendChild(document.createTextNode(" "));
      const a = document.createElement("a");
      a.href = downloadLink.href;
      a.className = "hm-link";
      a.setAttribute("download", "");
      a.rel = "noopener";
      a.textContent = downloadLink.label || "Скачать файл";
      statusEl.appendChild(a);
    }
    statusEl.hidden = false;
  }

  function triggerFileDownload(url) {
    const link = document.createElement("a");
    link.href = url;
    link.setAttribute("download", "");
    link.rel = "noopener";
    link.hidden = true;
    document.body.appendChild(link);
    link.click();
    link.remove();
  }

  function formatEta(seconds) {
    const total = Math.max(1, Math.round(seconds));
    if (total < 60) return `${total} с`;
    const mins = Math.round(total / 60);
    if (mins < 60) return `${mins} мин`;
    const hours = Math.floor(mins / 60);
    const remMins = mins % 60;
    return remMins ? `${hours} ч ${remMins} мин` : `${hours} ч`;
  }

  function formatStatusMessage(st, fmt) {
    const etaSuffix =
      typeof st.eta_seconds === "number" && st.eta_seconds > 0
        ? ` · ≈ ${formatEta(st.eta_seconds)}`
        : "";
    if (st.status === "queued") {
      return st.queue_position > 0
        ? `В очереди (позиция ${st.queue_position})…`
        : "В очереди на сборку…";
    }
    if (st.status === "downloading") {
      return st.total
        ? `Загрузка глав: ${st.completed} из ${st.total}${etaSuffix}`
        : "Загрузка списка глав…";
    }
    if (st.status === "exporting") {
      return st.total
        ? `Сборка ${fmt.toUpperCase()} (страницы): глава ${st.completed} из ${st.total}${etaSuffix}`
        : `Сборка ${fmt.toUpperCase()}…`;
    }
    if (st.status === "done") {
      return st.cached
        ? "Готово (из кэша) — скачивание началось!"
        : "Готово — скачивание началось!";
    }
    return "";
  }

  function buttonLabelForStatus(st) {
    if (st.status === "queued") return "В очереди…";
    if (st.status === "downloading") {
      return st.total ? `${st.completed}/${st.total}` : "Загрузка…";
    }
    if (st.status === "exporting") {
      return st.total ? `${st.completed}/${st.total}` : "Сборка…";
    }
    return "Сборка…";
  }

  function syncVolumeLinks() {
    if (!fmtSelect) return;
    const fmt = fmtSelect.value || "cbz";
    volLinks.forEach((a) => {
      const vol = a.dataset.volume;
      a.href = `/manga/${encodeURIComponent(slug)}/volumes/${encodeURIComponent(vol)}/export?fmt=${encodeURIComponent(fmt)}`;
      const span = a.querySelector("span");
      if (span) span.textContent = fmt.toUpperCase();
      else a.textContent = fmt.toUpperCase();
    });
  }

  if (fmtSelect) {
    fmtSelect.addEventListener("change", syncVolumeLinks);
    syncVolumeLinks();
  }

  if (estBtn) {
    estBtn.addEventListener("click", async () => {
      estBtn.disabled = true;
      setStatus("Оцениваем вес…");
      try {
        const res = await fetch(`/manga/${encodeURIComponent(slug)}/estimate-size`, {
          headers: { Accept: "application/json" },
        });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        setStatus(`Примерный вес: ~${data.formatted}`);
      } catch (_err) {
        setStatus("Не удалось оценить вес", true);
      } finally {
        estBtn.disabled = false;
      }
    });
  }

  if (dlAllBtn) {
    let polling = false;

    async function pollJob(statusUrl, fileUrl, fmt, { silentNotFound = false } = {}) {
      if (polling) return;
      polling = true;
      setButtonBusy(true, "Сборка…");
      try {
        while (true) {
          const stRes = await fetch(statusUrl, { headers: { Accept: "application/json" } });
          if (stRes.status === 404 && silentNotFound) {
            clearActiveJob();
            setStatus("");
            return;
          }
          if (!stRes.ok) throw new Error(`HTTP ${stRes.status}`);
          const st = await stRes.json();
          if (st.status === "queued" || st.status === "downloading" || st.status === "exporting") {
            setButtonBusy(true, buttonLabelForStatus(st));
            setStatus(formatStatusMessage(st, fmt));
          } else if (st.status === "done") {
            clearActiveJob();
            const href = st.file_url || fileUrl;
            setStatus(formatStatusMessage(st, fmt), false, {
              href,
              label: `Скачать ${fmt.toUpperCase()}`,
            });
            triggerFileDownload(href);
            return;
          } else if (st.status === "error") {
            clearActiveJob();
            throw new Error(st.error || "Ошибка сборки файла");
          }
          await new Promise((r) => window.setTimeout(r, 1500));
        }
      } catch (err) {
        clearActiveJob();
        setStatus(err.message || "Не удалось скачать тайтл", true);
      } finally {
        polling = false;
        setButtonBusy(false);
      }
    }

    dlAllBtn.addEventListener("click", async () => {
      if (polling) return;
      const fmt = fmtSelect ? fmtSelect.value : "cbz";
      setButtonBusy(true, "Запуск…");
      setStatus("Запускаем сборку…");
      try {
        const startRes = await fetch(`/manga/${encodeURIComponent(slug)}/download`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ fmt }),
        });
        if (!startRes.ok) {
          const err = await startRes.json().catch(() => ({}));
          throw new Error(err.detail || `HTTP ${startRes.status}`);
        }
        const startData = await startRes.json();
        const { status_url: statusUrl, file_url: fileUrl } = startData;

        if (startData.status === "done" && startData.ready) {
          clearActiveJob();
          setStatus(formatStatusMessage(startData, fmt), false, {
            href: fileUrl,
            label: `Скачать ${fmt.toUpperCase()}`,
          });
          triggerFileDownload(fileUrl);
          setButtonBusy(false);
          return;
        }
        if (startData.status === "queued") {
          setStatus(formatStatusMessage(startData, fmt));
        }
        saveActiveJob({ statusUrl, fileUrl, fmt });
        await pollJob(statusUrl, fileUrl, fmt);
      } catch (err) {
        setStatus(err.message || "Не удалось скачать тайтл", true);
        setButtonBusy(false);
      }
    });

    // Resume an in-flight export if the visitor refreshed or returned to the title page.
    const saved = loadActiveJob();
    if (saved && saved.statusUrl && saved.fileUrl) {
      pollJob(saved.statusUrl, saved.fileUrl, saved.fmt || "cbz", { silentNotFound: true });
    }
  }
})();
