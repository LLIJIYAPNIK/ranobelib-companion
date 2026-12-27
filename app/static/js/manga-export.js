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
        const { status_url: statusUrl, file_url: fileUrl } = await startRes.json();

        while (true) {
          await new Promise((r) => window.setTimeout(r, 1200));
          const stRes = await fetch(statusUrl, { headers: { Accept: "application/json" } });
          if (!stRes.ok) throw new Error(`HTTP ${stRes.status}`);
          const st = await stRes.json();
          if (st.status === "downloading") {
            setStatus(
              st.total ? `Загрузка: глава ${st.completed} из ${st.total}` : "Загрузка глав…"
            );
          } else if (st.status === "exporting") {
            setStatus(
              st.total
                ? `Сборка ${fmt.toUpperCase()}: глава ${st.completed} из ${st.total}`
                : `Сборка ${fmt.toUpperCase()}…`
            );
          } else if (st.status === "done") {
            setStatus("Готово — скачивание началось!");
            window.location.href = st.file_url || fileUrl;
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
