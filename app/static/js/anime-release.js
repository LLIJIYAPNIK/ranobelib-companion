"use strict";

(() => {
  const pageRoot = document.querySelector('[data-role="anime-release-page"]');
  const releaseAlias = pageRoot?.dataset.releaseAlias || "";

  // 1. Scroll the active episode into view within the vertical episode rail.
  const list = document.querySelector('[data-role="anime-episodes-list"]');
  if (list) {
    const active = list.querySelector(".an-ep-item.is-current");
    if (active) {
      const targetTop = active.offsetTop - list.clientHeight / 3;
      if (targetTop > 0) {
        list.scrollTop = targetTop;
      }
    }
  }

  // 2. Instant client-side filter for long episode lists.
  const filterInput = document.querySelector('[data-role="anime-episode-filter"]');
  if (filterInput && list) {
    const items = Array.from(list.querySelectorAll('[data-role="anime-episode-item"]'));
    filterInput.addEventListener("input", () => {
      const query = filterInput.value.trim().toLowerCase();
      items.forEach((item) => {
        const hay = (item.dataset.episodeSearch || "").toLowerCase();
        item.hidden = Boolean(query) && !hay.includes(query);
      });
    });
  }

  // 3. Episode order flip (1 -> N / N -> 1).
  const sortBtn = document.querySelector('[data-role="anime-episode-sort"]');
  const sortLabel = document.querySelector('[data-role="anime-episode-sort-label"]');
  if (sortBtn && list) {
    const totalCount = list.querySelectorAll('[data-role="anime-episode-item"]').length;
    sortBtn.addEventListener("click", () => {
      const nextOrder = sortBtn.dataset.order === "desc" ? "asc" : "desc";
      sortBtn.dataset.order = nextOrder;
      sortBtn.setAttribute("aria-pressed", nextOrder === "desc" ? "true" : "false");
      if (sortLabel) {
        sortLabel.textContent = nextOrder === "desc" ? `${totalCount}–1` : `1–${totalCount}`;
      }
      const children = Array.from(list.children);
      children.reverse().forEach((el) => list.appendChild(el));
    });
  }

  // 4. YouTube-style collapsible description & structured metadata specification box.
  const descBox = document.querySelector('[data-role="anime-desc-box"]');
  const descToggle = document.querySelector('[data-role="anime-desc-toggle"]');
  const descInlineToggle = document.querySelector('[data-role="anime-desc-toggle-inline"]');
  if (descBox) {
    let expanded = false;
    const syncDesc = () => {
      descBox.classList.toggle("an-desc-box--collapsed", !expanded);
      if (descToggle) {
        descToggle.hidden = false;
        descToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
        descToggle.textContent = expanded ? "Свернуть" : "Развернуть описание и детали";
      }
      if (descInlineToggle) {
        descInlineToggle.setAttribute("aria-expanded", expanded ? "true" : "false");
        descInlineToggle.textContent = expanded ? "свернуть" : "ещё";
      }
    };
    syncDesc();

    const toggleExpanded = (event) => {
      event.stopPropagation();
      expanded = !expanded;
      syncDesc();
    };

    if (descToggle) descToggle.addEventListener("click", toggleExpanded);
    if (descInlineToggle) descInlineToggle.addEventListener("click", toggleExpanded);

    descBox.addEventListener("click", (event) => {
      if (expanded) return;
      if (event.target instanceof Element && event.target.closest("a, button")) return;
      expanded = true;
      syncDesc();
    });
  }

  // 5. Library toggle on the Anime watch page (POST/DELETE /anime/{alias}/library).
  const libBtns = Array.from(document.querySelectorAll('[data-role="anime-release-library-toggle"]'));
  if (libBtns.length) {
    const syncButtons = (inLib) => {
      libBtns.forEach((btn) => {
        btn.setAttribute("aria-pressed", inLib ? "true" : "false");
        btn.classList.toggle("is-active", inLib);
        const svg = btn.querySelector("svg");
        if (svg) svg.setAttribute("fill", inLib ? "currentColor" : "none");
        const label = btn.querySelector('[data-role="anime-release-library-label"]');
        if (label) label.textContent = inLib ? "В библиотеке" : "В библиотеку";
      });
    };

    libBtns.forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (btn.disabled) return;
        const alias = btn.dataset.alias;
        if (!alias) return;
        const wasOn = btn.getAttribute("aria-pressed") === "true";
        const nextOn = !wasOn;
        libBtns.forEach((b) => {
          b.disabled = true;
        });
        syncButtons(nextOn);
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
          syncButtons(Boolean(data.in_library));
        } catch (_err) {
          syncButtons(wasOn);
        } finally {
          libBtns.forEach((b) => {
            b.disabled = false;
          });
        }
      });
    });
  }

  // 6. Async related Manga & Ranobe loader (/anime/{alias}/relations).
  const quickSlot = document.querySelector('[data-role="anime-relations-quick"]');
  const railSlot = document.querySelector('[data-role="anime-relations-rail"]');
  const railList = document.querySelector('[data-role="anime-relations-rail-list"]');
  const railCount = document.querySelector('[data-role="anime-relations-count"]');

  function buildQuickCard(item) {
    const el = document.createElement(item.href ? "a" : "span");
    const isRanobe = item.kind === "ranobe";
    el.className = `an-act-btn an-rel-chip an-rel-chip--${isRanobe ? "ranobe" : "manga"}`;
    if (item.href) {
      el.href = item.href;
      if (item.external) {
        el.target = "_blank";
        el.rel = "noopener noreferrer";
      }
    }
    el.title = item.name;

    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "15");
    svg.setAttribute("height", "15");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.9");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute(
      "d",
      isRanobe
        ? "M4 19.5A2.5 2.5 0 0 1 6.5 17H20M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z"
        : "M2 4h7a4 4 0 0 1 3 1.4A4 4 0 0 1 15 4h7v15h-7a3 3 0 0 0-3 2 3 3 0 0 0-3-2H2z"
    );
    svg.appendChild(path);

    const label = document.createElement("span");
    label.textContent = isRanobe ? "Ранобэ" : "Манга";
    el.append(svg, label);

    return el;
  }

  function buildRailItem(item) {
    const li = document.createElement("li");
    const card = document.createElement(item.href ? "a" : "div");
    card.className = "an-rel-card";
    if (item.href) {
      card.href = item.href;
      if (item.external) {
        card.target = "_blank";
        card.rel = "noopener noreferrer";
      }
    }

    const cover = document.createElement("span");
    cover.className = "an-rel-card__cover";
    if (item.cover_url) {
      const img = document.createElement("img");
      img.src = item.cover_url;
      img.alt = "";
      img.loading = "lazy";
      cover.appendChild(img);
    }
    card.appendChild(cover);

    const body = document.createElement("span");
    body.className = "an-rel-card__body";

    const badge = document.createElement("span");
    badge.className = `an-rel-card__badge an-rel-card__badge--${item.kind === "ranobe" ? "ranobe" : "manga"}`;
    badge.textContent = item.kind_label || (item.kind === "ranobe" ? "Ранобэ" : "Манга");
    body.appendChild(badge);

    const name = document.createElement("span");
    name.className = "an-rel-card__name";
    name.textContent = item.name;
    name.title = item.name;
    body.appendChild(name);

    const metaParts = [item.relation, item.status, item.site].filter(Boolean);
    if (metaParts.length) {
      const meta = document.createElement("span");
      meta.className = "an-rel-card__meta";
      meta.textContent = metaParts.join(" · ");
      body.appendChild(meta);
    }

    card.appendChild(body);
    li.appendChild(card);
    return li;
  }

  if (releaseAlias && (quickSlot || railSlot)) {
    fetch(`/anime/${encodeURIComponent(releaseAlias)}/relations`, {
      headers: { Accept: "application/json" },
    })
      .then((res) => (res.ok ? res.json() : null))
      .then((data) => {
        if (!data || typeof data !== "object") return;
        const manga = Array.isArray(data.manga) ? data.manga : [];
        const novels = Array.isArray(data.novels) ? data.novels : [];
        const allItems = [...manga, ...novels];
        if (!allItems.length) return;

        // Instant quick bar directly under player: lead manga + lead ranobe.
        if (quickSlot) {
          quickSlot.replaceChildren();
          const featured = [];
          if (manga[0]) featured.push(manga[0]);
          if (novels[0]) featured.push(novels[0]);
          featured.forEach((item) => quickSlot.appendChild(buildQuickCard(item)));
          if (featured.length) quickSlot.hidden = false;
        }

        // Full vertical list in the right rail below episodes.
        if (railSlot && railList) {
          railList.replaceChildren();
          allItems.forEach((item) => railList.appendChild(buildRailItem(item)));
          if (railCount) railCount.textContent = String(allItems.length);
          railSlot.hidden = false;
        }
      })
      .catch(() => {
        // Silent graceful degradation: relations are optional enrichment.
      });
  }
})();
