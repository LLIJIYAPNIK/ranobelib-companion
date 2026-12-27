"use strict";

(() => {
  // --- Chapter filter -----------------------------------------------------------------
  const filterInput = document.querySelector('[data-role="manga-chapter-filter"]');
  const volumesWrap = document.querySelector('[data-role="manga-volumes"]');

  if (filterInput && volumesWrap) {
    const volumes = Array.from(volumesWrap.querySelectorAll('[data-role="manga-volume"]'));
    filterInput.addEventListener("input", () => {
      const needle = filterInput.value.trim().toLowerCase();
      volumes.forEach((vol) => {
        const items = Array.from(vol.querySelectorAll('[data-role="manga-chapter-item"]'));
        let visible = 0;
        items.forEach((item) => {
          const hay = (item.dataset.chapterSearch || "").toLowerCase();
          const match = !needle || hay.includes(needle);
          item.hidden = !match;
          if (match) visible += 1;
        });
        vol.hidden = visible === 0;
        if (needle && visible > 0) vol.open = true;
      });
    });
  }

  // --- Reverse volume & chapter order toggle ------------------------------------------
  const orderBtn = document.querySelector('[data-role="manga-toc-order"]');
  if (orderBtn && volumesWrap) {
    orderBtn.addEventListener("click", () => {
      const nextDesc = orderBtn.dataset.order !== "desc";
      orderBtn.dataset.order = nextDesc ? "desc" : "asc";
      orderBtn.setAttribute("aria-pressed", nextDesc ? "true" : "false");
      orderBtn.textContent = nextDesc ? "С первой главы" : "Сначала новые";

      const volumes = Array.from(volumesWrap.querySelectorAll('[data-role="manga-volume"]'));
      volumes.reverse().forEach((vol) => {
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

  // --- Related releases tabs (same markup as _title_relations.html) -------------------
  const relRoot = document.querySelector('[data-role="manga-relations"] [data-role="title-relations"]');
  if (relRoot) {
    const tabsWrap = relRoot.querySelector('[data-role="relations-tabs"]');
    const tabs = Array.from(relRoot.querySelectorAll('[data-role="relations-tab"]'));
    const panels = Array.from(relRoot.querySelectorAll('[data-role="relations-panel"]'));
    if (tabsWrap && tabs.length > 1) {
      tabsWrap.hidden = false;
      const activate = (group) => {
        tabs.forEach((tab) => {
          const on = tab.dataset.group === group;
          tab.classList.toggle("is-active", on);
          tab.setAttribute("aria-selected", on ? "true" : "false");
        });
        panels.forEach((panel) => {
          panel.hidden = panel.dataset.group !== group;
        });
      };
      tabs.forEach((tab) => {
        tab.addEventListener("click", () => activate(tab.dataset.group));
      });
      activate(tabs[0].dataset.group);
    }
  }
})();
