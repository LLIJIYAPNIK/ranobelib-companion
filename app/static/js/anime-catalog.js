"use strict";

(() => {
  const page = document.querySelector('[data-role="anime-catalog-page"]');
  const mobileMq = window.matchMedia("(max-width: 767px)");
  const desktopLampMq = window.matchMedia("(min-width: 1120px) and (hover: hover)");

  // --- Mobile sheet mode & toolbar toggles --------------------------------------------
  const sheetOpenBtns = Array.from(document.querySelectorAll('[data-role="anime-sheet-open"]'));
  const toolbar = document.querySelector('[data-role="anime-toolbar"]');
  const syncMobileMode = () => {
    const mobile = mobileMq.matches;
    if (page) page.classList.toggle("wn-catalog--sheet", mobile);
    if (toolbar) toolbar.classList.add("catalog-toolbar--autosubmit");
    sheetOpenBtns.forEach((btn) => {
      btn.hidden = !mobile;
    });
  };
  syncMobileMode();
  mobileMq.addEventListener("change", syncMobileMode);

  // --- Filters drawer (desktop popover/drawer & mobile sheet) -------------------------
  const toggleBtn = document.querySelector('[data-role="anime-filters-toggle"]');
  const drawer = document.querySelector('[data-role="anime-filters"]');
  const scrim = document.querySelector('[data-role="anime-filters-scrim"]');
  const closeBtn = document.querySelector('[data-role="anime-filters-close"]');
  const allGenresBtn = document.querySelector('[data-role="anime-genre-bar-all"]');

  if (drawer && scrim) {
    const openFilters = (opener) => {
      drawer.hidden = false;
      scrim.hidden = false;
      if (toggleBtn) toggleBtn.setAttribute("aria-expanded", "true");
      document.documentElement.classList.add("an-filters-open");
      drawer._opener = opener || toggleBtn;
      if (closeBtn) closeBtn.focus();
    };

    const closeFilters = ({ restoreFocus = true } = {}) => {
      if (drawer.hidden) return;
      drawer.hidden = true;
      scrim.hidden = true;
      if (toggleBtn) toggleBtn.setAttribute("aria-expanded", "false");
      document.documentElement.classList.remove("an-filters-open");
      if (restoreFocus && drawer._opener) drawer._opener.focus();
    };

    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        if (drawer.hidden) openFilters(toggleBtn);
        else closeFilters();
      });
    }
    sheetOpenBtns.forEach((btn) => {
      btn.addEventListener("click", () => openFilters(btn));
    });
    if (allGenresBtn) {
      allGenresBtn.addEventListener("click", () => openFilters(allGenresBtn));
    }
    if (closeBtn) closeBtn.addEventListener("click", () => closeFilters());
    scrim.addEventListener("click", () => closeFilters());
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape" && !drawer.hidden) {
        event.preventDefault();
        closeFilters();
      }
    });
  }

  // --- Search clear, '/' shortcut, and auto-submit sort -------------------------------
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

  if (searchInput) {
    document.addEventListener("keydown", (event) => {
      if (event.key !== "/" || event.ctrlKey || event.metaKey || event.altKey) return;
      const t = event.target;
      if (
        t instanceof HTMLElement &&
        (t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName))
      ) {
        return;
      }
      event.preventDefault();
      searchInput.focus();
      searchInput.select();
    });
  }

  const sortSelect = document.querySelector('[data-role="anime-sort"]');
  if (sortSelect && searchForm) {
    sortSelect.addEventListener("change", () => {
      // Keep radio sorting inputs synced so mobile radios don't override desktop select
      document
        .querySelectorAll('input[type="radio"][name="sorting"]')
        .forEach((r) => {
          r.checked = r.value === sortSelect.value;
        });
      searchForm.requestSubmit();
    });
  }

  // Keep desktop select synced when mobile radio sorting changes
  document.querySelectorAll('input[type="radio"][name="sorting"]').forEach((radio) => {
    radio.addEventListener("change", () => {
      if (sortSelect && radio.checked) sortSelect.value = radio.value;
    });
  });

  // --- Drag-scroll genre bar ----------------------------------------------------------
  const genreRow = document.querySelector('[data-role="anime-genre-bar-row"]');
  if (genreRow) {
    let dragging = false;
    let moved = false;
    let startX = 0;
    let startScroll = 0;
    genreRow.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 || e.pointerType === "touch") return;
      dragging = true;
      moved = false;
      startX = e.clientX;
      startScroll = genreRow.scrollLeft;
    });
    window.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const dx = e.clientX - startX;
      if (Math.abs(dx) > 4) moved = true;
      genreRow.scrollLeft = startScroll - dx;
    });
    window.addEventListener("pointerup", () => {
      dragging = false;
    });
    genreRow.addEventListener(
      "click",
      (e) => {
        if (moved) {
          e.preventDefault();
          moved = false;
        }
      },
      true
    );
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
      lampCache.delete(alias);
    } catch (_err) {
      syncAliasButtons(alias, wasOn);
    } finally {
      btn.disabled = false;
    }
  });

  // --- Desktop sticky Lamp & mobile quick-view sheet (/anime/{alias}/lamp) ------------
  const grid = document.querySelector('[data-role="anime-grid"]');
  const lamp = document.querySelector('[data-role="anime-lamp"]');
  const lampSlot = document.querySelector('[data-role="anime-lamp-slot"]');
  const lampSkel = document.querySelector('[data-role="anime-lamp-skel"]');
  const ambientImg = document.querySelector('[data-role="anime-ambient"]');
  const lampCache = new Map();
  let activeAlias = "";
  let lampReqId = 0;

  async function fetchLampHtml(alias) {
    if (lampCache.has(alias)) return lampCache.get(alias);
    const resp = await fetch(`/anime/${encodeURIComponent(alias)}/lamp`, {
      headers: { Accept: "text/html" },
    });
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const html = await resp.text();
    lampCache.set(alias, html);
    if (lampCache.size > 40) {
      const oldest = lampCache.keys().next().value;
      if (oldest !== undefined) lampCache.delete(oldest);
    }
    return html;
  }

  function updateAmbient(coverUrl) {
    if (ambientImg && coverUrl) ambientImg.src = coverUrl;
  }

  async function showLamp(alias, cardEl) {
    if (!lamp || !lampSlot || !alias || alias === activeAlias) return;
    activeAlias = alias;
    lamp.hidden = false;
    if (grid) {
      grid.classList.add("is-lit");
      grid.querySelectorAll('[data-role="anime-card"].is-lit').forEach((el) => el.classList.remove("is-lit"));
      if (cardEl) cardEl.classList.add("is-lit");
    }
    const cardImg = cardEl?.querySelector("img");
    if (cardImg?.src) updateAmbient(cardImg.src);

    const myId = ++lampReqId;
    if (lampCache.has(alias)) {
      if (lampSkel) lampSkel.hidden = true;
      lampSlot.innerHTML = lampCache.get(alias);
      return;
    }
    if (lampSkel) lampSkel.hidden = false;
    lampSlot.innerHTML = "";
    try {
      const html = await fetchLampHtml(alias);
      if (myId !== lampReqId) return;
      if (lampSkel) lampSkel.hidden = true;
      lampSlot.innerHTML = html;
      const body = lampSlot.querySelector('[data-role="anime-lamp-body"]');
      if (body?.dataset.cover) updateAmbient(body.dataset.cover);
    } catch (_err) {
      if (myId === lampReqId && lampSkel) lampSkel.hidden = true;
    }
  }

  if (grid && lamp) {
    let hoverTimer = null;
    const initDesktopLamp = () => {
      if (!desktopLampMq.matches) {
        lamp.hidden = true;
        grid.classList.remove("is-lit");
        activeAlias = "";
        return;
      }
      const firstCard = grid.querySelector('[data-role="anime-card"]');
      if (firstCard?.dataset.alias && !activeAlias) {
        showLamp(firstCard.dataset.alias, firstCard);
      }
    };
    initDesktopLamp();
    desktopLampMq.addEventListener("change", initDesktopLamp);

    grid.addEventListener("pointerover", (event) => {
      if (!desktopLampMq.matches || event.pointerType === "touch") return;
      const card = event.target.closest('[data-role="anime-card"]');
      if (!card || !card.dataset.alias) return;
      window.clearTimeout(hoverTimer);
      hoverTimer = window.setTimeout(() => showLamp(card.dataset.alias, card), 90);
    });

    grid.addEventListener("focusin", (event) => {
      if (!desktopLampMq.matches) return;
      const card = event.target.closest('[data-role="anime-card"]');
      if (card?.dataset.alias) showLamp(card.dataset.alias, card);
    });
  }

  // --- Mobile hero cover carousel (.cg-stage) -----------------------------------------
  const stageRow = document.querySelector('[data-role="anime-stage-row"]');
  const stageBooks = Array.from(document.querySelectorAll('[data-role="anime-stage-book"]'));
  const stageArt = document.querySelector('[data-role="anime-stage-art"]');
  const stageName = document.querySelector('[data-role="anime-stage-name"]');
  const stagePos = document.querySelector('[data-role="anime-stage-pos"]');
  const stageFacts = document.querySelector('[data-role="anime-stage-facts"]');

  if (stageRow && stageBooks.length) {
    let rafId = 0;
    const syncStage = () => {
      rafId = 0;
      const mid = stageRow.scrollLeft + stageRow.clientWidth / 2;
      let bestIdx = 0;
      let bestDist = Infinity;
      stageBooks.forEach((book, idx) => {
        const center = book.offsetLeft + book.offsetWidth / 2;
        const d = Math.abs(center - mid);
        if (d < bestDist) {
          bestDist = d;
          bestIdx = idx;
        }
      });
      stageBooks.forEach((book, idx) => book.classList.toggle("is-mid", idx === bestIdx));
      const active = stageBooks[bestIdx];
      if (active) {
        if (stageName) stageName.textContent = active.dataset.name || "";
        if (stagePos) stagePos.textContent = `${bestIdx + 1} / ${stageBooks.length}`;
        if (stageFacts) stageFacts.textContent = active.dataset.facts || "";
        const img = active.querySelector("img");
        if (stageArt && img?.src) stageArt.src = img.src;
      }
    };
    stageRow.addEventListener(
      "scroll",
      () => {
        if (!rafId) rafId = window.requestAnimationFrame(syncStage);
      },
      { passive: true }
    );
  }

  // --- Load more cards (AJAX pagination + optional intersection observer) -------------
  const moreWrap = document.querySelector('[data-role="anime-more"]');
  const loadMoreBtn = document.querySelector('[data-role="anime-load-more"]');
  const loadError = document.querySelector('[data-role="anime-load-error"]');

  if (grid && moreWrap && loadMoreBtn) {
    let loading = false;
    const loadNextPage = async () => {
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
    };

    loadMoreBtn.addEventListener("click", loadNextPage);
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
