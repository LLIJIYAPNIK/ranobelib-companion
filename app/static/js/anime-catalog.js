"use strict";

(() => {
  // --- Schedule tabs (only present on /anime/schedule) --------------------------------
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

  // --- Anime catalog page (1-to-1 parity with Ranobe & Manga catalogs) ----------------
  const page = document.querySelector('[data-role="anime-catalog-page"]');
  if (!page) return;

  const wide = window.matchMedia("(min-width: 1024px)");
  const mobile = window.matchMedia("(max-width: 767px)");
  const HOVER_INTENT_MS = 90;
  const FADE_MS = 120;

  // --- Ambient & cover crossfade ------------------------------------------------------
  function crossfade(img) {
    if (!img) return () => {};
    const layers = [img, img.cloneNode()];
    layers[1].classList.add("is-hidden");
    img.after(layers[1]);
    let shown = 0;
    return (src) => {
      if (!src || layers[shown].getAttribute("src") === src) return;
      const next = layers[1 - shown];
      next.onload = () => {
        next.onload = null;
        if (next.getAttribute("src") !== src) return;
        next.classList.remove("is-hidden");
        layers[shown].classList.add("is-hidden");
        shown = 1 - shown;
      };
      next.src = src;
    };
  }

  const glow = crossfade(page.querySelector('[data-role="anime-ambient"]'));
  const coverOf = (el) => el?.querySelector("img")?.getAttribute("src") || "";
  const nameOf = (card) => card?.querySelector(".catalog-card__title")?.textContent.trim() || "";

  const escapeHtml = (s) =>
    String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // --- Lamp data cache (GET /anime/{alias}/lamp) --------------------------------------
  const kept = new Map();
  function fetchLamp(alias) {
    if (!kept.has(alias)) {
      const req = fetch(`/anime/${encodeURIComponent(alias)}/lamp`, {
        headers: { Accept: "text/html" },
      }).then((r) => (r.ok ? r.text() : Promise.reject(new Error(String(r.status)))));
      req.catch(() => kept.delete(alias));
      kept.set(alias, req);
    }
    return kept.get(alias);
  }

  const lampFallback = (alias, name) =>
    `<div class="cg-lamp__body cg-lamp__body--missing"><h3 class="cg-lamp__name">${escapeHtml(name)}</h3>` +
    '<p class="cg-lamp__summary">Не удалось загрузить описание.</p>' +
    `<div class="cg-lamp__actions"><a class="hm-go" href="/anime/${encodeURIComponent(alias)}"><span class="hm-go__label">Смотреть аниме</span></a></div></div>`;

  // --- Desktop Lamp (1024px+) ---------------------------------------------------------
  const grid = page.querySelector('[data-role="anime-grid"]');
  const lamp = page.querySelector('[data-role="anime-lamp"]');
  const lampInner = lamp?.querySelector('[data-role="anime-lamp-in"]');
  const lampArt = crossfade(lamp?.querySelector('[data-role="anime-lamp-art"]'));
  let litAlias = null;
  let litCard = null;
  let hoverTimer = 0;

  async function lightCard(card) {
    if (!lamp || !lampInner || !card) return;
    litCard?.classList.remove("is-lit");
    card.classList.add("is-lit");
    litCard = card;
    const alias = card.dataset.alias;
    if (!alias || alias === litAlias) return;
    litAlias = alias;
    const cover = coverOf(card);
    glow(cover);
    lampArt(cover);

    const started = performance.now();
    lampInner.classList.add("is-out");
    let html;
    try {
      html = await fetchLamp(alias);
    } catch {
      html = lampFallback(alias, nameOf(card));
    }
    const wait = Math.max(0, FADE_MS - (performance.now() - started));
    window.setTimeout(() => {
      if (litAlias !== alias) return;
      lampInner.innerHTML = html;
      lampInner.classList.remove("is-out");
    }, wait);
  }

  function placeLamp() {
    if (!lamp) return;
    lamp.hidden = !wide.matches;
    if (wide.matches && !litAlias) {
      lightCard(grid?.querySelector('[data-role="anime-card"]'));
    }
  }

  if (grid && lamp) {
    grid.addEventListener("pointerover", (event) => {
      const card = event.target.closest('[data-role="anime-card"]');
      if (!card || event.pointerType !== "mouse" || !wide.matches) return;
      grid.classList.add("is-pointing");
      window.clearTimeout(hoverTimer);
      hoverTimer = window.setTimeout(() => lightCard(card), HOVER_INTENT_MS);
    });
    grid.addEventListener("pointerleave", () => {
      window.clearTimeout(hoverTimer);
      grid.classList.remove("is-pointing");
    });
    grid.addEventListener("focusin", (event) => {
      const card = event.target.closest('[data-role="anime-card"]');
      if (card && wide.matches) lightCard(card);
    });
    wide.addEventListener("change", placeLamp);
    placeLamp();
  }

  // --- Mobile quick-view bottom sheet (reuses /anime/{alias}/lamp) --------------------
  const quickSheet = document.createElement("div");
  quickSheet.className = "cg-sheet";
  quickSheet.hidden = true;
  page.append(quickSheet);
  let quickSheetFor = null;

  async function openQuickSheet(alias, name, opener) {
    if (!window.bottomSheet) return false;
    quickSheetFor = alias;
    quickSheet.innerHTML =
      '<div class="cg-lamp__body" aria-busy="true"><div class="cg-lamp__top">' +
      '<span class="ui-skeleton ui-skeleton--cover cg-lamp__cover"></span>' +
      '<div class="cg-lamp__side"><span class="ui-skeleton ui-skeleton--line"></span>' +
      '<span class="ui-skeleton ui-skeleton--line" style="width: 60%"></span></div></div></div>';
    window.bottomSheet.open({ title: "Об аниме", content: quickSheet, opener });
    let html;
    try {
      html = await fetchLamp(alias);
    } catch {
      html = lampFallback(alias, name);
    }
    if (quickSheetFor === alias) quickSheet.innerHTML = html;
    return true;
  }

  page.addEventListener("click", (event) => {
    if (wide.matches || event.defaultPrevented) return;
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const link = event.target.closest(".catalog-card__link");
    const card = link?.closest('[data-role="anime-card"]');
    if (!card || !window.bottomSheet) return;
    event.preventDefault();
    const alias = card.dataset.alias;
    if (alias) openQuickSheet(alias, nameOf(card), link);
  });

  // --- Mobile hero carousel strip (.cg-stage) -----------------------------------------
  const stage = page.querySelector('[data-role="anime-stage"]');
  if (stage) {
    const row = stage.querySelector('[data-role="anime-stage-row"]');
    const books = [...row.querySelectorAll('[data-role="anime-stage-book"]')];
    const nameEl = stage.querySelector('[data-role="anime-stage-name"]');
    const factsEl = stage.querySelector('[data-role="anime-stage-facts"]');
    const posEl = stage.querySelector('[data-role="anime-stage-pos"]');
    const stageArt = crossfade(stage.querySelector('[data-role="anime-stage-art"]'));
    let mid = 0;
    let raf = 0;

    function choose(i) {
      if (i === mid || !books[i]) return;
      mid = i;
      books.forEach((b, j) => b.classList.toggle("is-mid", j === i));
      const book = books[i];
      if (nameEl) nameEl.textContent = book.dataset.name || "";
      if (factsEl) factsEl.textContent = book.dataset.facts || "";
      if (posEl) posEl.textContent = `${i + 1} / ${books.length}`;
      stageArt(coverOf(book));
      glow(coverOf(book));
    }

    function detectMiddle() {
      const centre = row.scrollLeft + row.clientWidth / 2;
      let best = 0;
      let bestDist = Infinity;
      books.forEach((b, i) => {
        const d = Math.abs(b.offsetLeft + b.offsetWidth / 2 - centre);
        if (d < bestDist) {
          bestDist = d;
          best = i;
        }
      });
      choose(best);
    }

    row.addEventListener(
      "scroll",
      () => {
        if (!raf) {
          raf = window.requestAnimationFrame(() => {
            raf = 0;
            detectMiddle();
          });
        }
      },
      { passive: true }
    );

    row.addEventListener("click", (event) => {
      const book = event.target.closest('[data-role="anime-stage-book"]');
      if (!book || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      const i = books.indexOf(book);
      if (i === mid) {
        openQuickSheet(book.dataset.alias, book.dataset.name, book);
        return;
      }
      row.scrollTo({
        left: book.offsetLeft + book.offsetWidth / 2 - row.clientWidth / 2,
        behavior: "smooth",
      });
    });
  }

  // --- Live '+ / ✓' library toggle (syncs all cards & Lamp) ---------------------------
  function syncAliasButtons(alias, inLib) {
    document
      .querySelectorAll(`[data-role="anime-card-library-toggle"][data-alias="${CSS.escape(alias)}"]`)
      .forEach((btn) => {
        btn.setAttribute("aria-pressed", inLib ? "true" : "false");
        const titleName = btn.dataset.titleName || alias;
        btn.setAttribute(
          "aria-label",
          inLib ? `«${titleName}» в библиотеке — убрать` : `Добавить «${titleName}» в библиотеку`
        );
        if (btn.hasAttribute("title")) {
          btn.setAttribute("title", inLib ? "В библиотеке — убрать" : "Добавить в библиотеку");
        }
        const lbl = btn.querySelector('[data-role="anime-card-library-label"]');
        if (lbl) lbl.textContent = inLib ? "В библиотеке" : "В библиотеку";
      });
  }

  document.addEventListener("click", async (event) => {
    const btn = event.target.closest('[data-role="anime-card-library-toggle"]');
    if (!btn || btn.disabled) return;
    event.preventDefault();
    event.stopPropagation();
    const alias = btn.dataset.alias;
    if (!alias) return;

    const wasOn = btn.getAttribute("aria-pressed") === "true";
    const nextOn = !wasOn;
    btn.disabled = true;
    syncAliasButtons(alias, nextOn);
    try {
      const resp = await fetch(`/anime/${encodeURIComponent(alias)}/library`, {
        method: nextOn ? "POST" : "DELETE",
        headers: { Accept: "application/json" },
      });
      if (resp.status === 401) {
        window.location.href = "/login";
        return;
      }
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      syncAliasButtons(alias, Boolean(data.in_library));
      kept.delete(alias);
    } catch (_err) {
      syncAliasButtons(alias, wasOn);
    } finally {
      btn.disabled = false;
    }
  });

  // --- Genre bar horizontal drag-scroll -----------------------------------------------
  const genreRow = page.querySelector('[data-role="anime-genre-bar-row"]');
  if (genreRow) {
    const syncEnds = () => {
      genreRow.classList.toggle("at-start", genreRow.scrollLeft < 4);
      genreRow.classList.toggle(
        "at-end",
        genreRow.scrollLeft + genreRow.clientWidth > genreRow.scrollWidth - 4
      );
    };
    genreRow.addEventListener("scroll", syncEnds, { passive: true });
    if (typeof ResizeObserver === "function") new ResizeObserver(syncEnds).observe(genreRow);
    genreRow.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest", inline: "center" });
    syncEnds();

    let drag = null;
    const swallow = (e) => {
      e.preventDefault();
      e.stopPropagation();
    };
    genreRow.addEventListener("pointerdown", (event) => {
      if (window.__wnDragScrollActive) return;
      if (event.pointerType !== "mouse" || event.button !== 0) return;
      drag = { x: event.clientX, left: genreRow.scrollLeft, moved: false, id: event.pointerId };
    });
    genreRow.addEventListener("pointermove", (event) => {
      if (!drag) return;
      const dx = event.clientX - drag.x;
      if (!drag.moved && Math.abs(dx) < 5) return;
      if (!drag.moved) {
        drag.moved = true;
        genreRow.setPointerCapture(drag.id);
        genreRow.classList.add("is-dragging");
      }
      genreRow.scrollLeft = drag.left - dx;
    });
    const endDrag = () => {
      if (drag?.moved) {
        genreRow.classList.remove("is-dragging");
        genreRow.addEventListener("click", swallow, { capture: true, once: true });
        window.setTimeout(() => genreRow.removeEventListener("click", swallow, { capture: true }), 0);
      }
      drag = null;
    };
    genreRow.addEventListener("pointerup", endDrag);
    genreRow.addEventListener("pointercancel", endDrag);
  }

  // --- Desktop filter popover & Mobile filter bottom sheet ----------------------------
  const toggleBtn = page.querySelector('[data-role="anime-filters-toggle"]');
  const drawer = page.querySelector('[data-role="anime-filters"]');
  const scrim = page.querySelector('[data-role="anime-filters-scrim"]');
  const closeBtn = page.querySelector('[data-role="anime-filters-close"]');
  const sheetEl = page.querySelector('[data-role="anime-filters-sheet"]');
  const sheetForm = page.querySelector('[data-role="anime-sheet-form"]');
  const sheetReset = page.querySelector('[data-role="anime-sheet-reset"]');
  const sheetQuery = sheetForm?.querySelector('[data-role="anime-sheet-query"]');
  const sheetOpenBtns = [...page.querySelectorAll('[data-role="anime-sheet-open"]')];
  let sheetApplying = false;

  function openMobileFilterSheet(opener) {
    if (!window.bottomSheet || !sheetEl) return false;
    window.bottomSheet.open({
      title: "Фильтры аниме",
      content: sheetEl,
      opener,
      onClose: () => {
        if (!sheetApplying && sheetForm) sheetForm.reset();
      },
    });
    return true;
  }

  const toolbarEl = page.querySelector('[data-role="catalog-scroll-header"]');
  if (toolbarEl) toolbarEl.classList.add("catalog-toolbar--autosubmit");

  function syncMobileToolbarButtons() {
    const useSheet = mobile.matches && Boolean(document.querySelector('[data-role="bottom-sheet"]') && sheetEl);
    page.classList.toggle("wn-catalog--sheet", useSheet);
    sheetOpenBtns.forEach((btn) => {
      btn.hidden = !useSheet;
    });
  }
  mobile.addEventListener("change", syncMobileToolbarButtons);
  syncMobileToolbarButtons();

  sheetOpenBtns.forEach((btn) => {
    btn.addEventListener("click", () => openMobileFilterSheet(btn));
  });

  if (sheetReset && sheetForm) {
    sheetReset.addEventListener("click", () => {
      sheetForm.querySelectorAll('input[type="checkbox"]').forEach((cb) => {
        cb.checked = false;
      });
      sheetForm.querySelectorAll("select").forEach((sel) => {
        sel.value = "";
      });
      const defSort = sheetForm.dataset.defaultSorting || "";
      const sortRadio = defSort
        ? sheetForm.querySelector(`input[name="sorting"][value="${CSS.escape(defSort)}"]`)
        : sheetForm.querySelector('input[name="sorting"]');
      if (sortRadio) sortRadio.checked = true;
    });
  }

  if (sheetForm) {
    sheetForm.addEventListener("submit", () => {
      sheetApplying = true;
      const searchEl = page.querySelector('[data-role="anime-search-input"]');
      if (sheetQuery && searchEl) sheetQuery.value = searchEl.value.trim();
    });
    window.addEventListener("pageshow", (event) => {
      if (!event.persisted || !window.bottomSheet?.isOpen()) return;
      sheetApplying = false;
      window.bottomSheet.close();
    });
  }

  if (toggleBtn && drawer) {
    const CLOSE_TRANSITION_MS = 140;
    const desktopQuery = window.matchMedia("(min-width: 768px)");
    const backToTop = document.querySelector('[data-role="catalog-back-to-top"]');

    function placeDrawer() {
      if (!desktopQuery.matches || drawer.hidden) {
        drawer.style.removeProperty("top");
        drawer.style.removeProperty("right");
        drawer.style.removeProperty("max-height");
        return;
      }
      const rect = toggleBtn.getBoundingClientRect();
      const top = Math.round(rect.bottom + 8);
      drawer.style.top = `${top}px`;
      drawer.style.right = `${Math.max(16, Math.round(window.innerWidth - rect.right))}px`;
      drawer.style.maxHeight = `${Math.max(240, window.innerHeight - top - 16)}px`;
    }

    const isDrawerOpen = () => !drawer.hidden;

    const openDrawer = () => {
      drawer.hidden = false;
      placeDrawer();
      drawer.classList.remove("catalog-filters--closing");
      toggleBtn.setAttribute("aria-expanded", "true");
      backToTop?.classList.add("back-to-top--filters-open");
      if (scrim) scrim.hidden = false;
      document.body.classList.add("catalog-filters-open");
    };

    const closeDrawer = ({ restoreFocus = false } = {}) => {
      if (drawer.hidden) return;
      drawer.classList.add("catalog-filters--closing");
      toggleBtn.setAttribute("aria-expanded", "false");
      backToTop?.classList.remove("back-to-top--filters-open");
      document.body.classList.remove("catalog-filters-open");
      window.setTimeout(() => {
        drawer.hidden = true;
        drawer.classList.remove("catalog-filters--closing");
        if (scrim) scrim.hidden = true;
      }, CLOSE_TRANSITION_MS);
      if (restoreFocus) toggleBtn.focus();
    };

    drawer.hidden = true;
    drawer.classList.add("catalog-filters--enhanced");

    toggleBtn.addEventListener("click", () => {
      if (mobile.matches && openMobileFilterSheet(toggleBtn)) return;
      if (isDrawerOpen()) closeDrawer();
      else openDrawer();
    });
    closeBtn?.addEventListener("click", () => closeDrawer({ restoreFocus: true }));
    scrim?.addEventListener("click", () => closeDrawer());
    document.addEventListener("click", (event) => {
      if (!isDrawerOpen()) return;
      if (
        drawer.contains(event.target) ||
        toggleBtn.contains(event.target) ||
        event.target.closest?.('[data-role="anime-genre-bar-all"]')
      ) {
        return;
      }
      closeDrawer();
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && isDrawerOpen()) {
        event.preventDefault();
        closeDrawer({ restoreFocus: true });
      }
    });
    window.addEventListener("scroll", placeDrawer, { passive: true });
    window.addEventListener("resize", placeDrawer);
    desktopQuery.addEventListener("change", placeDrawer);
    toolbarEl?.addEventListener("transitionend", placeDrawer);
  }

  page.querySelector('[data-role="anime-genre-bar-all"]')?.addEventListener("click", (e) => {
    if (mobile.matches && openMobileFilterSheet(e.currentTarget)) return;
    toggleBtn?.click();
  });

  // --- Search input, "/" shortcut, clear button, sort auto-submit ---------------------
  const searchInput = page.querySelector('[data-role="anime-search-input"]');
  const clearBtn = page.querySelector('[data-role="anime-search-clear"]');
  const searchForm = document.getElementById("anime-search-form");

  if (searchInput && clearBtn) {
    const hadQuery = searchInput.value.trim().length > 0;
    searchInput.addEventListener("input", () => {
      clearBtn.hidden = searchInput.value.trim().length === 0;
    });
    clearBtn.addEventListener("click", () => {
      searchInput.value = "";
      clearBtn.hidden = true;
      if (hadQuery && searchForm) searchForm.requestSubmit();
      else searchInput.focus();
    });
  }

  document.addEventListener("keydown", (event) => {
    if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
    const tag = event.target?.tagName;
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || event.target?.isContentEditable) return;
    if (searchInput) {
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    }
  });

  const sortSelect = page.querySelector('[data-role="anime-sort"]');
  if (sortSelect && searchForm) {
    sortSelect.addEventListener("change", () => searchForm.requestSubmit());
  }

  // --- Infinite scroll (/anime/cards? — 1-to-1 parity with catalog-scroll.js) ---------
  const sentinel = page.querySelector('[data-role="catalog-sentinel"]');
  const statusEl = page.querySelector('[data-role="catalog-loading"]');
  const errorBox = page.querySelector('[data-role="catalog-load-error"]');
  const endEl = page.querySelector('[data-role="catalog-end"]');

  if (grid && sentinel) {
    let nextPage = grid.dataset.nextPage ? Number(grid.dataset.nextPage) : null;
    let loading = false;
    let failed = false;

    const skeleton = (i) =>
      `<div class="catalog-card catalog-grid__skeleton" style="--i: ${i}" aria-hidden="true">` +
      '<span class="catalog-skeleton__cover"></span>' +
      '<span class="catalog-skeleton__line catalog-skeleton__line--title"></span>' +
      '<span class="catalog-skeleton__line catalog-skeleton__line--meta"></span></div>';

    function showLoading() {
      grid.insertAdjacentHTML("beforeend", [0, 1, 2, 3, 4, 5].map(skeleton).join(""));
      grid.setAttribute("aria-busy", "true");
      if (statusEl) statusEl.textContent = "Загружаем ещё…";
    }

    function hideLoading() {
      grid.querySelectorAll(".catalog-grid__skeleton").forEach((el) => el.remove());
      grid.removeAttribute("aria-busy");
      if (statusEl) statusEl.textContent = "";
    }

    function showError() {
      failed = true;
      if (!errorBox) return;
      errorBox.innerHTML =
        '<div class="catalog-feed-error">' +
        '<svg class="catalog-feed-error__icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 8v5M12 16.5v.5"/></svg>' +
        '<span class="catalog-feed-error__copy">' +
        '<span class="catalog-feed-error__text">Не удалось загрузить ещё</span>' +
        '<span class="catalog-feed-error__hint">Уже загруженные тайтлы останутся на месте</span>' +
        "</span>" +
        '<button type="button" class="catalog-feed-error__retry" data-role="catalog-retry">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 11a8 8 0 1 0-2.3 5.7M20 5v6h-6"/></svg>' +
        "Повторить</button>" +
        "</div>";
    }

    function clearError() {
      failed = false;
      if (errorBox) errorBox.innerHTML = "";
    }

    const observer = new IntersectionObserver(
      (entries) => {
        if (!failed && entries.some((entry) => entry.isIntersecting)) loadNextPage();
      },
      { rootMargin: "800px 0px" }
    );

    function rearm() {
      observer.unobserve(sentinel);
      observer.observe(sentinel);
    }

    async function loadNextPage() {
      if (loading || !nextPage) return;
      loading = true;
      showLoading();
      let html = null;
      let following = "";
      try {
        const params = new URLSearchParams(grid.dataset.query || "");
        params.set("page", String(nextPage));
        const resp = await fetch(`/anime/cards?${params.toString()}`, {
          headers: { Accept: "text/html" },
        });
        if (resp.ok) {
          html = await resp.text();
          following = resp.headers.get("X-Next-Page") || "";
        }
      } catch {
        html = null;
      }
      hideLoading();
      loading = false;

      if (html === null) {
        showError();
        return;
      }

      if (html.trim()) grid.insertAdjacentHTML("beforeend", html);
      grid.dataset.nextPage = following;
      nextPage = following ? Number(following) : null;
      if (!nextPage) {
        observer.unobserve(sentinel);
        if (endEl) endEl.hidden = false;
        return;
      }
      rearm();
    }

    if (errorBox) {
      errorBox.addEventListener("click", (event) => {
        if (!event.target.closest('[data-role="catalog-retry"]')) return;
        clearError();
        loadNextPage();
      });
    }

    if (nextPage) {
      window.addEventListener("resize", rearm);
      observer.observe(sentinel);
    }
  }
})();
