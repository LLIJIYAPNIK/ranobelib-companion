"use strict";

(() => {
  // --- Filters drawer (catalog) -------------------------------------------------------
  const toggleBtn = document.querySelector('[data-role="anime-filters-toggle"]');
  const drawer = document.querySelector('[data-role="anime-filters"]');
  const scrim = document.querySelector('[data-role="anime-filters-scrim"]');
  const closeBtn = document.querySelector('[data-role="anime-filters-close"]');

  if (toggleBtn && drawer && scrim) {
    const openFilters = () => {
      drawer.hidden = false;
      scrim.hidden = false;
      toggleBtn.setAttribute("aria-expanded", "true");
      document.documentElement.classList.add("an-filters-open");
      if (closeBtn) closeBtn.focus();
    };

    const closeFilters = ({ restoreFocus = true } = {}) => {
      if (drawer.hidden) return;
      drawer.hidden = true;
      scrim.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
      document.documentElement.classList.remove("an-filters-open");
      if (restoreFocus) toggleBtn.focus();
    };

    toggleBtn.addEventListener("click", () => {
      if (drawer.hidden) {
        openFilters();
      } else {
        closeFilters();
      }
    });

    if (closeBtn) {
      closeBtn.addEventListener("click", () => closeFilters());
    }
    scrim.addEventListener("click", () => closeFilters());
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !drawer.hidden) {
        event.preventDefault();
        closeFilters();
      }
    });
  }

  // --- Search clear button & auto-submit sort -----------------------------------------
  const searchInput = document.querySelector('[data-role="anime-search-input"]');
  const clearBtn = document.querySelector('[data-role="anime-search-clear"]');
  const searchForm = document.getElementById("anime-search-form");

  if (searchInput && clearBtn) {
    searchInput.addEventListener("input", () => {
      clearBtn.hidden = searchInput.value.trim().length === 0;
    });
    clearBtn.addEventListener("click", () => {
      searchInput.value = "";
      clearBtn.hidden = true;
      searchInput.focus();
    });
  }

  const sortSelect = document.querySelector('[data-role="anime-sort"]');
  if (sortSelect && searchForm) {
    sortSelect.addEventListener("change", () => {
      searchForm.requestSubmit();
    });
  }

  // --- Load more cards (AJAX pagination) ----------------------------------------------
  const grid = document.querySelector('[data-role="anime-grid"]');
  const moreWrap = document.querySelector('[data-role="anime-more"]');
  const loadMoreBtn = document.querySelector('[data-role="anime-load-more"]');
  const loadError = document.querySelector('[data-role="anime-load-error"]');

  if (grid && moreWrap && loadMoreBtn) {
    let loading = false;
    loadMoreBtn.addEventListener("click", async () => {
      const nextPage = grid.dataset.nextPage;
      if (!nextPage || loading) return;
      loading = true;
      loadMoreBtn.disabled = true;
      const originalText = loadMoreBtn.textContent;
      loadMoreBtn.textContent = "Загружаем…";
      if (loadError) {
        loadError.hidden = true;
        loadError.textContent = "";
      }

      try {
        const baseQuery = grid.dataset.query || "";
        const params = new URLSearchParams(baseQuery);
        params.set("page", nextPage);
        const resp = await fetch(`/anime/cards?${params.toString()}`, {
          headers: { Accept: "text/html" },
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const html = await resp.text();
        if (html.trim()) {
          grid.insertAdjacentHTML("beforeend", html);
        }
        const following = resp.headers.get("X-Next-Page") || "";
        grid.dataset.nextPage = following;
        if (!following) {
          moreWrap.hidden = true;
        }
      } catch (_err) {
        if (loadError) {
          loadError.textContent = "Не удалось загрузить следующую страницу. Попробуйте ещё раз.";
          loadError.hidden = false;
        }
      } finally {
        loading = false;
        loadMoreBtn.disabled = false;
        loadMoreBtn.textContent = originalText;
      }
    });
  }

  // --- Schedule: Yesterday / Today / Tomorrow tabs ------------------------------------
  const nowTabs = Array.from(document.querySelectorAll('[data-role="anime-now-tab"]'));
  const nowPanels = Array.from(document.querySelectorAll('[data-role="anime-now-panel"]'));
  if (nowTabs.length && nowPanels.length) {
    nowTabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.nowKey;
        nowTabs.forEach((btn) => {
          const active = btn.dataset.nowKey === target;
          btn.classList.toggle("is-active", active);
          btn.setAttribute("aria-selected", active ? "true" : "false");
        });
        nowPanels.forEach((panel) => {
          panel.hidden = panel.dataset.nowKey !== target;
        });
      });
    });
  }

  // --- Schedule: Weekday filter tabs --------------------------------------------------
  const dayTabs = Array.from(document.querySelectorAll('[data-role="anime-day-tab"]'));
  const dayGroups = Array.from(document.querySelectorAll('[data-role="anime-day-group"]'));
  if (dayTabs.length && dayGroups.length) {
    dayTabs.forEach((tab) => {
      tab.addEventListener("click", () => {
        const target = tab.dataset.day;
        dayTabs.forEach((btn) => {
          const active = btn.dataset.day === target;
          btn.classList.toggle("is-active", active);
          btn.setAttribute("aria-selected", active ? "true" : "false");
        });
        dayGroups.forEach((group) => {
          group.hidden = target !== "all" && group.dataset.day !== target;
        });
      });
    });
  }
})();
