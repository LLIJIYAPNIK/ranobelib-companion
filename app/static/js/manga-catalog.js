"use strict";

(() => {
  const toggleBtn = document.querySelector('[data-role="manga-filters-toggle"]');
  const drawer = document.querySelector('[data-role="manga-filters"]');
  const scrim = document.querySelector('[data-role="manga-filters-scrim"]');
  const closeBtn = document.querySelector('[data-role="manga-filters-close"]');
  const filtersContent = document.querySelector('[data-role="manga-filters-content"]');
  const sheetActions = document.querySelector('[data-role="manga-sheet-actions"]');
  const mobileQuery = window.matchMedia("(max-width: 767px)");

  if (toggleBtn && drawer && scrim) {
    const openDrawer = () => {
      drawer.hidden = false;
      scrim.hidden = false;
      toggleBtn.setAttribute("aria-expanded", "true");
      document.documentElement.classList.add("an-filters-open");
      if (closeBtn) closeBtn.focus();
    };

    const closeDrawer = ({ restoreFocus = true } = {}) => {
      if (drawer.hidden) return;
      drawer.hidden = true;
      scrim.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
      document.documentElement.classList.remove("an-filters-open");
      if (restoreFocus) toggleBtn.focus();
    };

    toggleBtn.addEventListener("click", () => {
      if (mobileQuery.matches && window.bottomSheet && filtersContent) {
        if (sheetActions) sheetActions.hidden = false;
        window.bottomSheet.open({
          title: "Фильтры манги",
          content: filtersContent,
          opener: toggleBtn,
          onClose: () => {
            if (sheetActions) sheetActions.hidden = true;
          },
        });
        return;
      }
      if (drawer.hidden) {
        openDrawer();
      } else {
        closeDrawer();
      }
    });

    if (closeBtn) closeBtn.addEventListener("click", () => closeDrawer());
    scrim.addEventListener("click", () => closeDrawer());
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !drawer.hidden) {
        event.preventDefault();
        closeDrawer();
      }
    });
  }

  const searchInput = document.querySelector('[data-role="manga-search-input"]');
  const clearBtn = document.querySelector('[data-role="manga-search-clear"]');
  const searchForm = document.getElementById("manga-search-form");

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

  const sortSelect = document.querySelector('[data-role="manga-sort"]');
  if (sortSelect && searchForm) {
    sortSelect.addEventListener("change", () => {
      searchForm.requestSubmit();
    });
  }

  const grid = document.querySelector('[data-role="manga-grid"]');
  const moreWrap = document.querySelector('[data-role="manga-more"]');
  const loadMoreBtn = document.querySelector('[data-role="manga-load-more"]');
  const loadError = document.querySelector('[data-role="manga-load-error"]');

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
        const resp = await fetch(`/manga/cards?${params.toString()}`, {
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
})();
