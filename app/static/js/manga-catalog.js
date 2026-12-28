"use strict";

(() => {
  const page = document.querySelector('[data-role="manga-catalog-page"]');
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

  const glow = crossfade(page.querySelector('[data-role="manga-ambient"]'));
  const coverOf = (el) => el?.querySelector("img")?.getAttribute("src") || "";
  const nameOf = (card) => card?.querySelector(".catalog-card__title")?.textContent.trim() || "";

  const escapeHtml = (s) =>
    String(s).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // --- Lamp data cache (GET /manga/{slug}/lamp) ---------------------------------------
  const kept = new Map();
  function fetchLamp(slug) {
    if (!kept.has(slug)) {
      const req = fetch(`/manga/${encodeURIComponent(slug)}/lamp`).then((r) =>
        r.ok ? r.text() : Promise.reject(new Error(String(r.status)))
      );
      req.catch(() => kept.delete(slug));
      kept.set(slug, req);
    }
    return kept.get(slug);
  }

  const lampFallback = (slug, name) =>
    `<div class="cg-lamp__body cg-lamp__body--missing"><h3 class="cg-lamp__name">${escapeHtml(name)}</h3>` +
    '<p class="cg-lamp__summary">Не удалось загрузить описание.</p>' +
    `<div class="cg-lamp__actions"><a class="hm-go" href="/manga/${encodeURIComponent(slug)}"><span class="hm-go__label">Открыть мангу</span></a></div></div>`;

  // --- Desktop Lamp (1024px+) ---------------------------------------------------------
  const grid = page.querySelector('[data-role="manga-grid"]');
  const lamp = page.querySelector('[data-role="manga-lamp"]');
  const lampInner = lamp?.querySelector('[data-role="manga-lamp-in"]');
  const lampArt = crossfade(lamp?.querySelector('[data-role="manga-lamp-art"]'));
  let litSlug = null;
  let litCard = null;
  let hoverTimer = 0;

  async function lightCard(card) {
    if (!lamp || !lampInner || !card) return;
    litCard?.classList.remove("is-lit");
    card.classList.add("is-lit");
    litCard = card;
    const slug = card.dataset.slugUrl || card.dataset.slug;
    if (!slug || slug === litSlug) return;
    litSlug = slug;
    const cover = coverOf(card);
    glow(cover);
    lampArt(cover);

    const started = performance.now();
    lampInner.classList.add("is-out");
    let html;
    try {
      html = await fetchLamp(slug);
    } catch {
      html = lampFallback(slug, nameOf(card));
    }
    const wait = Math.max(0, FADE_MS - (performance.now() - started));
    window.setTimeout(() => {
      if (litSlug !== slug) return;
      lampInner.innerHTML = html;
      lampInner.classList.remove("is-out");
    }, wait);
  }

  function placeLamp() {
    if (!lamp) return;
    lamp.hidden = !wide.matches;
    if (wide.matches && !litSlug) {
      lightCard(grid?.querySelector('[data-role="manga-card"]'));
    }
  }

  if (grid && lamp) {
    grid.addEventListener("pointerover", (event) => {
      const card = event.target.closest('[data-role="manga-card"]');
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
      const card = event.target.closest('[data-role="manga-card"]');
      if (card && wide.matches) lightCard(card);
    });
    wide.addEventListener("change", placeLamp);
    placeLamp();
  }

  // --- Mobile quick-view bottom sheet (reuses /manga/{slug}/lamp) ---------------------
  const quickSheet = document.createElement("div");
  quickSheet.className = "cg-sheet";
  quickSheet.hidden = true;
  page.append(quickSheet);
  let quickSheetFor = null;

  async function openQuickSheet(slug, name, opener) {
    if (!window.bottomSheet) return false;
    quickSheetFor = slug;
    quickSheet.innerHTML =
      '<div class="cg-lamp__body" aria-busy="true"><div class="cg-lamp__top">' +
      '<span class="ui-skeleton ui-skeleton--cover cg-lamp__cover"></span>' +
      '<div class="cg-lamp__side"><span class="ui-skeleton ui-skeleton--line"></span>' +
      '<span class="ui-skeleton ui-skeleton--line" style="width: 60%"></span></div></div></div>';
    window.bottomSheet.open({ title: "О манге", content: quickSheet, opener });
    let html;
    try {
      html = await fetchLamp(slug);
    } catch {
      html = lampFallback(slug, name);
    }
    if (quickSheetFor === slug) quickSheet.innerHTML = html;
    return true;
  }

  page.addEventListener("click", (event) => {
    if (wide.matches || event.defaultPrevented) return;
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
    const link = event.target.closest(".catalog-card__link");
    const card = link?.closest('[data-role="manga-card"]');
    if (!card || !window.bottomSheet) return;
    event.preventDefault();
    const slug = card.dataset.slugUrl || card.dataset.slug;
    if (slug) openQuickSheet(slug, nameOf(card), link);
  });

  // --- Mobile hero carousel strip (.cg-stage) -----------------------------------------
  const stage = page.querySelector('[data-role="manga-stage"]');
  if (stage) {
    const row = stage.querySelector('[data-role="manga-stage-row"]');
    const books = [...row.querySelectorAll('[data-role="manga-stage-book"]')];
    const nameEl = stage.querySelector('[data-role="manga-stage-name"]');
    const factsEl = stage.querySelector('[data-role="manga-stage-facts"]');
    const posEl = stage.querySelector('[data-role="manga-stage-pos"]');
    const stageArt = crossfade(stage.querySelector('[data-role="manga-stage-art"]'));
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
      const book = event.target.closest('[data-role="manga-stage-book"]');
      if (!book || event.metaKey || event.ctrlKey) return;
      event.preventDefault();
      const i = books.indexOf(book);
      if (i === mid) {
        openQuickSheet(book.dataset.slugUrl, book.dataset.name, book);
        return;
      }
      row.scrollTo({
        left: book.offsetLeft + book.offsetWidth / 2 - row.clientWidth / 2,
        behavior: "smooth",
      });
    });
  }

  // --- Card & Lamp library toggle (POST /manga/{slug}/library/toggle) -----------------
  document.addEventListener("click", async (event) => {
    const btn = event.target.closest('[data-role="manga-card-library-toggle"]');
    if (!btn || btn.disabled) return;
    event.preventDefault();
    event.stopPropagation();
    const slug = btn.dataset.slugUrl;
    if (!slug) return;
    btn.disabled = true;
    try {
      const res = await fetch(`/manga/${encodeURIComponent(slug)}/library/toggle`, {
        method: "POST",
        headers: { Accept: "application/json" },
      });
      if (!res.ok) return;
      const data = await res.json();
      const saved = Boolean(data.in_library);
      kept.delete(slug);
      document
        .querySelectorAll(`[data-role="manga-card-library-toggle"][data-slug-url="${CSS.escape(slug)}"]`)
        .forEach((el) => {
          el.setAttribute("aria-pressed", saved ? "true" : "false");
          const lbl = el.querySelector('[data-role="manga-card-library-label"]');
          if (lbl) lbl.textContent = saved ? "В библиотеке" : "В библиотеку";
        });
    } finally {
      btn.disabled = false;
    }
  });

  // --- Genre bar horizontal drag-scroll -----------------------------------------------
  const genreRow = page.querySelector('[data-role="manga-genre-bar-row"]');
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
  const toggleBtn = page.querySelector('[data-role="manga-filters-toggle"]');
  const drawer = page.querySelector('[data-role="manga-filters"]');
  const scrim = page.querySelector('[data-role="manga-filters-scrim"]');
  const closeBtn = page.querySelector('[data-role="manga-filters-close"]');
  const sheetEl = page.querySelector('[data-role="manga-filters-sheet"]');
  const sheetForm = page.querySelector('[data-role="manga-sheet-form"]');
  const sheetReset = page.querySelector('[data-role="manga-sheet-reset"]');
  const sheetOpenBtns = [...page.querySelectorAll('[data-role="manga-sheet-open"]')];

  function openMobileFilterSheet(opener) {
    if (!window.bottomSheet || !sheetEl) return false;
    window.bottomSheet.open({
      title: "Фильтры манги",
      content: sheetEl,
      opener,
    });
    return true;
  }

  const toolbarEl = page.querySelector('[data-role="manga-toolbar"]');
  if (toolbarEl) toolbarEl.classList.add("catalog-toolbar--autosubmit");

  function syncMobileToolbarButtons() {
    const useSheet = mobile.matches && Boolean(window.bottomSheet && sheetEl);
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
      const defSort = sheetForm.dataset.defaultSort || "last_chapter_at";
      const sortRadio = sheetForm.querySelector(`input[name="sort"][value="${CSS.escape(defSort)}"]`);
      if (sortRadio) sortRadio.checked = true;
      const anyCh = sheetForm.querySelector('input[name="min_chapters"][value=""]');
      if (anyCh) anyCh.checked = true;
    });
  }

  if (toggleBtn && drawer && scrim) {
    const openDrawer = () => {
      drawer.classList.add("catalog-filters--open");
      scrim.hidden = false;
      toggleBtn.setAttribute("aria-expanded", "true");
      closeBtn?.focus();
    };
    const closeDrawer = ({ restoreFocus = true } = {}) => {
      if (!drawer.classList.contains("catalog-filters--open")) return;
      drawer.classList.remove("catalog-filters--open");
      scrim.hidden = true;
      toggleBtn.setAttribute("aria-expanded", "false");
      if (restoreFocus) toggleBtn.focus();
    };

    toggleBtn.addEventListener("click", () => {
      if (mobile.matches && openMobileFilterSheet(toggleBtn)) return;
      if (drawer.classList.contains("catalog-filters--open")) closeDrawer();
      else openDrawer();
    });
    closeBtn?.addEventListener("click", () => closeDrawer());
    scrim.addEventListener("click", () => closeDrawer());
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && drawer.classList.contains("catalog-filters--open")) {
        event.preventDefault();
        closeDrawer();
      }
    });
  }

  page.querySelector('[data-role="manga-genre-bar-all"]')?.addEventListener("click", (e) => {
    if (mobile.matches && openMobileFilterSheet(e.currentTarget)) return;
    toggleBtn?.click();
  });

  // --- Search input, "/" shortcut, clear button, sort auto-submit ---------------------
  const searchInput = page.querySelector('[data-role="manga-search-input"]');
  const clearBtn = page.querySelector('[data-role="manga-search-clear"]');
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

  const sortSelect = page.querySelector('[data-role="manga-sort"]');
  if (sortSelect && searchForm) {
    sortSelect.addEventListener("change", () => searchForm.requestSubmit());
  }

  // --- Load more (/manga/cards?) ------------------------------------------------------
  const moreWrap = page.querySelector('[data-role="manga-more"]');
  const loadMoreBtn = page.querySelector('[data-role="manga-load-more"]');
  const loadError = page.querySelector('[data-role="manga-load-error"]');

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
        const params = new URLSearchParams(grid.dataset.query || "");
        params.set("page", nextPage);
        const resp = await fetch(`/manga/cards?${params.toString()}`, {
          headers: { Accept: "text/html" },
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const html = await resp.text();
        if (html.trim()) grid.insertAdjacentHTML("beforeend", html);
        const following = resp.headers.get("X-Next-Page") || "";
        grid.dataset.nextPage = following;
        if (!following) moreWrap.hidden = true;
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
