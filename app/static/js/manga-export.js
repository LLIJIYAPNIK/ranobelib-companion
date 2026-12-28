"use strict";

(() => {
  const panel = document.querySelector('[data-role="manga-export-panel"]');
  if (!panel) return;

  const slug = panel.dataset.slug || "";
  const fmtSelect = panel.querySelector('[data-role="manga-export-format"]');
  const dlAllBtn = panel.querySelector('[data-role="manga-download-all"]');
  const estBtn = panel.querySelector('[data-role="manga-estimate-size"]');
  const statusEl = panel.querySelector('[data-role="manga-export-status"]');
  const volLinks = Array.from(document.querySelectorAll('[data-role="manga-volume-export"]'));

  function setStatus(text, isError = false) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.classList.toggle("is-error", isError);
    statusEl.hidden = !text;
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

  function syncVolumeLinks() {
    if (!fmtSelect) return;
    const fmt = fmtSelect.value || "cbz";
    volLinks.forEach((a) => {
      const vol = a.dataset.volume;
      a.href = `/manga/${encodeURIComponent(slug)}/volumes/${encodeURIComponent(vol)}/export?fmt=${encodeURIComponent(fmt)}`;
      a.textContent = `↓ ${fmt.toUpperCase()}`;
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
    dlAllBtn.addEventListener("click", async () => {
      if (polling) return;
      polling = true;
      dlAllBtn.disabled = true;
      const fmt = fmtSelect ? fmtSelect.value : "cbz";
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
          setStatus(formatStatusMessage(startData, fmt));
          triggerFileDownload(fileUrl);
          return;
        }
        if (startData.status === "queued") {
          setStatus(formatStatusMessage(startData, fmt));
        }

        while (true) {
          await new Promise((r) => window.setTimeout(r, 1500));
          const stRes = await fetch(statusUrl, { headers: { Accept: "application/json" } });
          if (!stRes.ok) throw new Error(`HTTP ${stRes.status}`);
          const st = await stRes.json();
          if (st.status === "queued" || st.status === "downloading" || st.status === "exporting") {
            setStatus(formatStatusMessage(st, fmt));
          } else if (st.status === "done") {
            setStatus(formatStatusMessage(st, fmt));
            triggerFileDownload(st.file_url || fileUrl);
            break;
          } else if (st.status === "error") {
            throw new Error(st.error || "Ошибка сборки файла");
          }
        }
      } catch (err) {
        setStatus(err.message || "Не удалось скачать тайтл", true);
      } finally {
        polling = false;
        dlAllBtn.disabled = false;
      }
    });
  }
})();
