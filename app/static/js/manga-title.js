"use strict";

(() => {
  const page = document.querySelector('[data-role="manga-title-page"]');
  if (!page) return;

  // --- Summary expand/collapse --------------------------------------------------------
  const summary = page.querySelector('[data-role="manga-summary"]');
  const summaryToggle = page.querySelector('[data-role="manga-summary-toggle"]');
  if (summary && summaryToggle) {
    if (summary.scrollHeight > summary.clientHeight + 6) {
      summaryToggle.hidden = false;
      summaryToggle.addEventListener("click", () => {
        const open = summary.classList.toggle("is-open");
        summaryToggle.setAttribute("aria-expanded", open ? "true" : "false");
        summaryToggle.textContent = open ? "Свернуть" : "Читать полностью";
      });
    }
  }

  // --- Volume Spine Shelf tabs (matching Webnovells ranobe title-page-ui.js) ----------
  const volumesWrap = page.querySelector('[data-role="manga-volumes"]');
  const shelf = page.querySelector('[data-role="manga-shelf"]');
  const spines = shelf ? Array.from(shelf.querySelectorAll('[data-role="manga-shelf-spine"]')) : [];
  const volumeEls = volumesWrap
    ? Array.from(volumesWrap.querySelectorAll('[data-role="manga-volume"]'))
    : [];
  const showAllBtn = page.querySelector('[data-role="manga-show-all-vols"]');

  let selectedVolume =
    volumeEls.find((el) => el.hasAttribute("data-start"))?.dataset.volume ||
    volumeEls[0]?.dataset.volume ||
    null;
  let showAllVolumes = false;

  function applyVolumeVisibility() {
    if (volumeEls.length <= 1) return;
    volumeEls.forEach((vol) => {
      vol.hidden = !showAllVolumes && vol.dataset.volume !== selectedVolume;
    });
    spines.forEach((sp) => {
      const on = !showAllVolumes && sp.dataset.volume === selectedVolume;
      sp.setAttribute("aria-selected", on ? "true" : "false");
    });
    if (showAllBtn) {
      showAllBtn.setAttribute("aria-pressed", showAllVolumes ? "true" : "false");
      showAllBtn.textContent = showAllVolumes ? "По томам" : "Все тома";
    }
  }

  if (spines.length && volumeEls.length > 1) {
    spines.forEach((sp) => {
      sp.addEventListener("click", (event) => {
        event.preventDefault();
        selectedVolume = sp.dataset.volume;
        showAllVolumes = false;
        applyVolumeVisibility();
      });
    });

    if (showAllBtn) {
      showAllBtn.addEventListener("click", () => {
        showAllVolumes = !showAllVolumes;
        applyVolumeVisibility();
      });
    }

    // Shelf scroll buttons & track
    const prevBtn = page.querySelector('[data-role="shelf-prev"]');
    const nextBtn = page.querySelector('[data-role="shelf-next"]');
    const track = page.querySelector('[data-role="shelf-track"]');
    const syncTrack = () => {
      if (!shelf) return;
      const max = Math.max(0, shelf.scrollWidth - shelf.clientWidth);
      if (prevBtn) prevBtn.disabled = shelf.scrollLeft <= 2;
      if (nextBtn) nextBtn.disabled = shelf.scrollLeft >= max - 2;
      if (track && max > 0) {
        const ratio = shelf.clientWidth / shelf.scrollWidth;
        const pct = (shelf.scrollLeft / max) * (1 - ratio) * 100;
        track.style.width = `${Math.max(12, ratio * 100)}%`;
        track.style.transform = `translateX(${pct / ratio}%)`;
      }
    };
    prevBtn?.addEventListener("click", () => shelf.scrollBy({ left: -240, behavior: "smooth" }));
    nextBtn?.addEventListener("click", () => shelf.scrollBy({ left: 240, behavior: "smooth" }));
    shelf.addEventListener("scroll", syncTrack, { passive: true });
    if (typeof ResizeObserver === "function") new ResizeObserver(syncTrack).observe(shelf);
    syncTrack();
    applyVolumeVisibility();
  }

  // --- Chapter filter (searches across all volumes when non-empty) --------------------
  const filterInput = page.querySelector('[data-role="manga-chapter-filter"]');
  if (filterInput && volumesWrap) {
    filterInput.addEventListener("input", () => {
      const needle = filterInput.value.trim().toLowerCase();
      if (!needle) {
        volumeEls.forEach((vol) => {
          vol.querySelectorAll('[data-role="manga-chapter-item"]').forEach((item) => {
            item.hidden = false;
          });
        });
        applyVolumeVisibility();
        return;
      }
      volumeEls.forEach((vol) => {
        const items = Array.from(vol.querySelectorAll('[data-role="manga-chapter-item"]'));
        let visible = 0;
        items.forEach((item) => {
          const hay = (item.dataset.chapterSearch || "").toLowerCase();
          const match = hay.includes(needle);
          item.hidden = !match;
          if (match) visible += 1;
        });
        vol.hidden = visible === 0;
      });
    });
  }

  // --- Reverse volume & chapter order toggle ------------------------------------------
  const orderBtn = page.querySelector('[data-role="manga-toc-order"]');
  if (orderBtn && volumesWrap) {
    orderBtn.addEventListener("click", () => {
      const nextDesc = orderBtn.dataset.order !== "desc";
      orderBtn.dataset.order = nextDesc ? "desc" : "asc";
      orderBtn.setAttribute("aria-pressed", nextDesc ? "true" : "false");
      orderBtn.textContent = nextDesc ? "С первой главы" : "Сначала новые";

      const currentVols = Array.from(volumesWrap.querySelectorAll('[data-role="manga-volume"]'));
      currentVols.reverse().forEach((vol) => {
        const list = vol.querySelector('[data-role="manga-chapter-list"]');
        if (list) {
          Array.from(list.children)
            .reverse()
            .forEach((li) => list.appendChild(li));
        }
        volumesWrap.appendChild(vol);
      });
    });
  }

  // --- Mobile sticky «Продолжить» dock ------------------------------------------------
  const dock = page.querySelector('[data-role="manga-dock"]');
  const primaryCta = page.querySelector('[data-role="manga-start-reading"]');
  if (dock && primaryCta && typeof IntersectionObserver === "function") {
    const io = new IntersectionObserver(
      (entries) => {
        const visible = entries[0]?.isIntersecting;
        dock.classList.toggle("is-on", !visible);
        dock.setAttribute("aria-hidden", visible ? "true" : "false");
        dock.tabIndex = visible ? -1 : 0;
      },
      { threshold: 0.05 }
    );
    io.observe(primaryCta);
  }

  // --- Related releases tabs & arrows (same markup as _title_relations.html) ----------
  const relRoot = page.querySelector('[data-role="manga-relations"] [data-role="title-relations"]');
  if (relRoot) {
    const tabsWrap = relRoot.querySelector('[data-role="relations-tabs"]');
    const tabs = Array.from(relRoot.querySelectorAll('[data-role="relations-tab"]'));
    const panels = Array.from(relRoot.querySelectorAll('[data-role="relations-panel"]'));
    const prevRel = relRoot.querySelector('[data-role="relations-prev"]');
    const nextRel = relRoot.querySelector('[data-role="relations-next"]');
    let activeStrip = panels[0]?.querySelector('[data-role="relations-strip"]') || null;

    const syncRelOverflow = () => {
      if (!activeStrip) return;
      const over = activeStrip.scrollWidth > activeStrip.clientWidth + 2;
      relRoot.classList.toggle("tp-rel--overflow", over);
      if (prevRel) prevRel.disabled = activeStrip.scrollLeft <= 2;
      if (nextRel) {
        nextRel.disabled = activeStrip.scrollLeft + activeStrip.clientWidth >= activeStrip.scrollWidth - 2;
      }
    };

    if (tabsWrap && tabs.length > 1) {
      tabsWrap.hidden = false;
      relRoot.classList.add("tp-rel--tabbed");
      const activate = (group) => {
        tabs.forEach((tab) => {
          const on = tab.dataset.group === group;
          tab.classList.toggle("is-active", on);
          tab.setAttribute("aria-selected", on ? "true" : "false");
        });
        panels.forEach((panel) => {
          const visible = panel.dataset.group === group;
          panel.hidden = !visible;
          if (visible) activeStrip = panel.querySelector('[data-role="relations-strip"]');
        });
        syncRelOverflow();
      };
      tabs.forEach((tab) => tab.addEventListener("click", () => activate(tab.dataset.group)));
      activate(tabs[0].dataset.group);
    }

    prevRel?.addEventListener("click", () => {
      activeStrip?.scrollBy({ left: -(activeStrip.clientWidth * 0.8), behavior: "smooth" });
    });
    nextRel?.addEventListener("click", () => {
      activeStrip?.scrollBy({ left: activeStrip.clientWidth * 0.8, behavior: "smooth" });
    });
    panels.forEach((panel) => {
      const strip = panel.querySelector('[data-role="relations-strip"]');
      strip?.addEventListener("scroll", syncRelOverflow, { passive: true });
    });
    window.addEventListener("resize", syncRelOverflow);
    syncRelOverflow();
  }
})();
