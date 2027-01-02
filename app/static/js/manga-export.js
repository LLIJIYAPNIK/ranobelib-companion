"use strict";

(() => {
  const panel = document.querySelector('[data-role="manga-export-panel"]');
  if (!panel) return;

  const slug = panel.dataset.slug || "";
  const fmtSelect = panel.querySelector('[data-role="manga-export-format"]');
  const trSelect = document.querySelector('[data-role="manga-export-translation"]');
  const trPromptEl = document.querySelector('[data-role="manga-translation-prompt"]');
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

  function parseTranslationValue(raw) {
    if (!raw) return {};
    if (raw.startsWith("branch:")) {
      const id = Number.parseInt(raw.slice(7), 10);
      return Number.isFinite(id) && id > 0 ? { branch_id: id } : {};
    }
    if (raw.startsWith("index:")) {
      const idx = Number.parseInt(raw.slice(6), 10);
      return Number.isFinite(idx) && idx >= 0 ? { translation_index: idx } : {};
    }
    return {};
  }

  function clearTranslationPrompt() {
    if (!trPromptEl) return;
    trPromptEl.replaceChildren();
    trPromptEl.hidden = true;
  }

  function formatStatusMessage(st, fmt) {
    if (typeof st.retry_in_seconds === "number" && st.retry_in_seconds > 0) {
      if (st.pause_reason === "page_error") {
        return `Пауза перед повтором загрузки страниц · продолжим через ~${formatEta(st.retry_in_seconds)}`;
      }
      return `Пауза из-за ограничений источника · продолжим через ~${formatEta(st.retry_in_seconds)}`;
    }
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
    if (st.status === "needs_translation") {
      return "Нужен выбор перевода для скачивания";
    }
    if (st.status === "done") {
      return st.cached
        ? "Готово (из кэша) — скачивание началось!"
        : "Готово — скачивание началось!";
    }
    return "";
  }

  function buttonLabelForStatus(st) {
    if (typeof st.retry_in_seconds === "number" && st.retry_in_seconds > 0) {
      return "Пауза…";
    }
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

    function renderTranslationPrompt(st, statusUrl, fileUrl, fmt) {
      if (!trPromptEl || !st.retry_url) {
        setStatus("У части глав несколько переводов — выберите перевод и попробуйте снова.", true);
        return;
      }
      const tr = st.translations || {};
      trPromptEl.replaceChildren();

      const note = document.createElement("p");
      note.className = "mg-export-tr-prompt__text";
      note.textContent = tr.ambiguous_count
        ? `У ${tr.ambiguous_count} глав несколько переводов — выберите один для скачивания:`
        : "Выберите перевод для скачивания:";

      const selectWrap = document.createElement("span");
      selectWrap.className = "ui-select ui-select--sm tp-dl-tr__select";
      const sel = document.createElement("select");
      sel.className = "toc__export-format";
      sel.setAttribute("aria-label", "Перевод для скачивания");

      if (tr.has_complete && Array.isArray(tr.options)) {
        for (const opt of tr.options) {
          const el = document.createElement("option");
          if (opt.covers_all) {
            el.value = `branch:${opt.branch_id}`;
            el.textContent = `${opt.label} · все ${opt.total_ambiguous} гл.`;
          } else {
            el.value = "";
            el.disabled = true;
            el.textContent = `${opt.label} · ${opt.ambiguous_chapters} из ${opt.total_ambiguous} гл. (неполный)`;
          }
          sel.appendChild(el);
        }
      } else if (Array.isArray(tr.fallback_variants)) {
        for (const v of tr.fallback_variants) {
          const el = document.createElement("option");
          el.value = `index:${v.index}`;
          el.textContent = v.who ? `Вариант ${v.index + 1} — ${v.who}` : `Вариант ${v.index + 1}`;
          sel.appendChild(el);
        }
      }
      selectWrap.appendChild(sel);

      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ui-btn ui-btn--primary ui-btn--sm";
      btn.textContent = "Продолжить с этим переводом";
      btn.addEventListener("click", async () => {
        const chosen = parseTranslationValue(sel.value);
        if (chosen.branch_id == null && chosen.translation_index == null) {
          setStatus("Выберите перевод из списка", true);
          sel.focus();
          return;
        }
        btn.disabled = true;
        try {
          const res = await fetch(st.retry_url, {
            method: "POST",
            headers: { "Content-Type": "application/json", Accept: "application/json" },
            body: JSON.stringify(chosen),
          });
          if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || `HTTP ${res.status}`);
          }
          const retryData = await res.json();
          clearTranslationPrompt();
          if (retryData.status === "done" && retryData.ready) {
            clearActiveJob();
            const href = retryData.file_url || fileUrl;
            setStatus(formatStatusMessage(retryData, fmt), false, {
              href,
              label: `Скачать ${fmt.toUpperCase()}`,
            });
            triggerFileDownload(href);
            return;
          }
          saveActiveJob({ statusUrl, fileUrl, fmt });
          await pollJob(statusUrl, fileUrl, fmt);
        } catch (err) {
          btn.disabled = false;
          setStatus(err.message || "Не удалось продолжить скачивание", true);
        }
      });

      trPromptEl.append(note, selectWrap, btn);
      trPromptEl.hidden = false;
      setStatus("");
    }

    async function pollJob(statusUrl, fileUrl, fmt, { silentNotFound = false } = {}) {
      if (polling) return;
      polling = true;
      clearTranslationPrompt();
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
          } else if (st.status === "needs_translation") {
            clearActiveJob();
            renderTranslationPrompt(st, statusUrl, fileUrl, fmt);
            return;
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
          } else if (st.status === "cancelled") {
            clearActiveJob();
            setStatus("Загрузка отменена");
            return;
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
      const translationPayload = trSelect ? parseTranslationValue(trSelect.value) : {};
      if (
        trSelect &&
        translationPayload.branch_id == null &&
        translationPayload.translation_index == null
      ) {
        setStatus("Выберите перевод перед скачиванием", true);
        trSelect.focus();
        return;
      }
      clearTranslationPrompt();
      setButtonBusy(true, "Запуск…");
      setStatus("Запускаем сборку…");
      try {
        const startRes = await fetch(`/manga/${encodeURIComponent(slug)}/download`, {
          method: "POST",
          headers: { "Content-Type": "application/json", Accept: "application/json" },
          body: JSON.stringify({ fmt, ...translationPayload }),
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
