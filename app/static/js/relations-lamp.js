"use strict";

// Hover Lamp popover for «Связанные релизы» (_title_relations.html) on manga and ranobe
// title pages: pointing at a related title card on desktop shows the same Lamp preview as
// the catalog (/manga/{slug}/lamp or /titles/{slug}/lamp — cover, status, chapters, genres,
// description, open CTA, library toggle), or a matching card built from the relation's own
// metadata for external links (e.g. anilib.me).
(() => {
  const wide = window.matchMedia("(min-width: 1024px)");
  const OPEN_DELAY_MS = 140;
  const CLOSE_DELAY_MS = 220;
  const MARGIN = 16;
  const GAP = 12;

  const cache = new Map();
  let pop = null;
  let popArt = null;
  let popInner = null;
  let activeCard = null;
  let activeKey = null;
  let openTimer = 0;
  let closeTimer = 0;
  let pointerInPop = false;

  const escapeHtml = (s) =>
    String(s || "").replace(
      /[&<>"]/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]
    );

  function ensurePopover() {
    if (pop) return pop;
    pop = document.createElement("aside");
    pop.className = "cg-lamp rel-lamp-pop";
    pop.dataset.role = "relations-lamp";
    pop.setAttribute("aria-label", "О связанном релизе");
    pop.setAttribute("aria-live", "polite");
    pop.hidden = true;

    popArt = document.createElement("img");
    popArt.className = "cg-lamp__art";
    popArt.alt = "";
    popArt.setAttribute("aria-hidden", "true");
    popArt.dataset.role = "relations-lamp-art";

    popInner = document.createElement("div");
    popInner.className = "cg-lamp__in";
    popInner.dataset.role = "relations-lamp-in";

    pop.append(popArt, popInner);
    document.body.append(pop);

    pop.addEventListener("pointerenter", () => {
      pointerInPop = true;
      window.clearTimeout(closeTimer);
    });
    pop.addEventListener("pointerleave", (event) => {
      pointerInPop = false;
      const related = event.relatedTarget;
      if (related && activeCard && activeCard.contains(related)) return;
      scheduleClose();
    });

    // Support «В библиотеку» directly inside the hover Lamp (ranobe + manga).
    pop.addEventListener("click", handleLibraryToggle);
    return pop;
  }

  async function handleLibraryToggle(event) {
    const btn = event.target.closest(
      '[data-role="catalog-library-toggle"], [data-role="manga-card-library-toggle"]'
    );
    if (!btn || btn.disabled || btn.getAttribute("aria-busy") === "true") return;
    event.preventDefault();
    event.stopPropagation();

    const role = btn.dataset.role;
    const slug = btn.dataset.slugUrl;
    if (!slug) return;
    const wasOn = btn.getAttribute("aria-pressed") === "true";
    const nextOn = !wasOn;

    const applyState = (on) => {
      const titleName = btn.dataset.titleName || "";
      btn.setAttribute("aria-pressed", on ? "true" : "false");
      if (titleName) {
        btn.setAttribute(
          "aria-label",
          on ? `«${titleName}» в библиотеке — убрать` : `Добавить «${titleName}» в библиотеку`
        );
      }
      const label = btn.querySelector(
        '[data-role="catalog-library-label"], [data-role="manga-card-library-label"]'
      );
      if (label) label.textContent = on ? "В библиотеке" : "В библиотеку";
    };

    btn.setAttribute("aria-busy", "true");
    applyState(nextOn);
    try {
      const isManga = role === "manga-card-library-toggle";
      const url = isManga
        ? `/manga/${encodeURIComponent(slug)}/library`
        : `/library/${encodeURIComponent(slug)}/${wasOn ? "remove" : "add"}`;
      const method = isManga ? (wasOn ? "DELETE" : "POST") : "POST";
      const resp = await fetch(url, {
        method,
        headers: { Accept: "application/json" },
      });
      const isJson = (resp.headers.get("content-type") || "").includes("application/json");
      if (resp.status === 401 || (resp.ok && !isJson)) {
        window.location.assign("/login");
        return;
      }
      if (!resp.ok) throw new Error(String(resp.status));
      if (activeKey) cache.delete(activeKey);
    } catch {
      applyState(wasOn);
    } finally {
      btn.removeAttribute("aria-busy");
    }
  }

  function fetchLamp(url) {
    if (!cache.has(url)) {
      const req = fetch(url, { headers: { Accept: "text/html" } }).then((r) =>
        r.ok ? r.text() : Promise.reject(new Error(String(r.status)))
      );
      req.catch(() => cache.delete(url));
      cache.set(url, req);
    }
    return cache.get(url);
  }

  function buildMetaCard(card, { loading = false } = {}) {
    const name = card.dataset.relName || card.querySelector(".tp-rel__name")?.textContent?.trim() || "";
    const kind = card.dataset.relKind || "";
    const status = card.dataset.relStatus || "";
    const site = card.dataset.relSite || "";
    const cover = card.dataset.relCover || card.querySelector("img")?.getAttribute("src") || "";
    const href = card.dataset.relHref || card.getAttribute("href") || "";
    const external = card.dataset.relExternal === "1";

    const facts = [kind, status, site].filter(Boolean).join(" · ");
    const coverHtml = cover ? `<img src="${escapeHtml(cover)}" alt="">` : "";
    const summaryHtml = loading
      ? '<div class="rel-lamp-pop__skel" aria-busy="true">' +
        '<span class="ui-skeleton ui-skeleton--line"></span>' +
        '<span class="ui-skeleton ui-skeleton--line" style="width: 78%"></span>' +
        "</div>"
      : site
        ? `<p class="cg-lamp__summary">Внешний релиз на ${escapeHtml(site)}.</p>`
        : "";
    const ctaLabel = external && site ? `Открыть на ${site}` : "Открыть тайтл";
    const targetAttrs = external ? ' target="_blank" rel="noopener noreferrer"' : "";
    const actionHtml = href
      ? `<div class="cg-lamp__actions"><a class="hm-go" href="${escapeHtml(href)}"${targetAttrs}>` +
        `<span class="hm-go__label">${escapeHtml(ctaLabel)}</span>` +
        '<svg class="hm-go__arrow" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>' +
        "</a></div>"
      : "";

    return (
      '<div class="cg-lamp__body">' +
      '<div class="cg-lamp__top">' +
      `<div class="hm-cover cg-lamp__cover" aria-hidden="true">${coverHtml}</div>` +
      `<div class="cg-lamp__side"><p class="cg-lamp__facts">${escapeHtml(facts)}</p></div>` +
      "</div>" +
      `<h3 class="cg-lamp__name">${escapeHtml(name)}</h3>` +
      summaryHtml +
      actionHtml +
      "</div>"
    );
  }

  function positionPopover(card) {
    if (!pop || pop.hidden || !card) return;
    const rect = card.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const popW = pop.offsetWidth || 356;
    const popH = Math.min(pop.offsetHeight || 380, vh - MARGIN * 2);

    let left = Math.round(rect.left + rect.width / 2 - popW / 2);
    left = Math.max(MARGIN, Math.min(vw - popW - MARGIN, left));

    let top;
    if (rect.bottom + GAP + popH <= vh - MARGIN) {
      top = Math.round(rect.bottom + GAP);
    } else if (rect.top - GAP - popH >= MARGIN) {
      top = Math.round(rect.top - GAP - popH);
    } else if (rect.right + GAP + popW <= vw - MARGIN) {
      left = Math.round(rect.right + GAP);
      top = Math.max(MARGIN, Math.min(vh - popH - MARGIN, Math.round(rect.top)));
    } else if (rect.left - GAP - popW >= MARGIN) {
      left = Math.round(rect.left - GAP - popW);
      top = Math.max(MARGIN, Math.min(vh - popH - MARGIN, Math.round(rect.top)));
    } else {
      top = Math.max(MARGIN, Math.min(vh - popH - MARGIN, Math.round(rect.bottom + GAP)));
    }

    pop.style.left = `${left}px`;
    pop.style.top = `${top}px`;
  }

  function setArt(src) {
    if (!popArt) return;
    if (src) {
      popArt.src = src;
      popArt.classList.remove("is-hidden");
    } else {
      popArt.removeAttribute("src");
      popArt.classList.add("is-hidden");
    }
  }

  function hideNow() {
    window.clearTimeout(openTimer);
    window.clearTimeout(closeTimer);
    if (activeCard) activeCard.classList.remove("is-lamp-active");
    activeCard = null;
    activeKey = null;
    pointerInPop = false;
    if (pop) pop.hidden = true;
  }

  function scheduleClose() {
    window.clearTimeout(openTimer);
    window.clearTimeout(closeTimer);
    closeTimer = window.setTimeout(() => {
      if (!pointerInPop) hideNow();
    }, CLOSE_DELAY_MS);
  }

  async function showFor(card) {
    if (!wide.matches || !card || !document.body.contains(card)) return;
    const strip = card.closest('[data-role="relations-strip"]');
    if (strip?.classList.contains("is-dragging")) return;

    ensurePopover();
    window.clearTimeout(closeTimer);

    const lampUrl = card.dataset.lampUrl || "";
    const key = lampUrl || card.dataset.relHref || card.dataset.relName || "";
    const sameCard = activeCard === card && !pop.hidden;
    if (activeCard && activeCard !== card) {
      activeCard.classList.remove("is-lamp-active");
    }
    activeCard = card;
    activeCard.classList.add("is-lamp-active");

    if (sameCard && activeKey === key) {
      positionPopover(card);
      return;
    }
    activeKey = key;

    const cover = card.dataset.relCover || card.querySelector("img")?.getAttribute("src") || "";
    setArt(cover);

    if (!lampUrl) {
      popInner.innerHTML = buildMetaCard(card, { loading: false });
      pop.hidden = false;
      positionPopover(card);
      return;
    }

    popInner.innerHTML = buildMetaCard(card, { loading: true });
    pop.hidden = false;
    positionPopover(card);

    try {
      const html = await fetchLamp(lampUrl);
      if (activeKey !== key || pop.hidden) return;
      popInner.innerHTML = html;
      const loadedCover = popInner.querySelector("[data-cover]")?.dataset.cover;
      if (loadedCover) setArt(loadedCover);
      positionPopover(card);
    } catch {
      if (activeKey !== key || pop.hidden) return;
      popInner.innerHTML = buildMetaCard(card, { loading: false });
      positionPopover(card);
    }
  }

  document.addEventListener("pointerover", (event) => {
    if (event.pointerType !== "mouse" || event.buttons > 0 || !wide.matches) return;
    const card = event.target.closest?.('[data-role="relation-card"]');
    if (!card) return;
    const strip = card.closest('[data-role="relations-strip"]');
    if (strip?.classList.contains("is-dragging")) return;

    window.clearTimeout(closeTimer);
    window.clearTimeout(openTimer);
    if (activeCard === card && pop && !pop.hidden) return;
    openTimer = window.setTimeout(() => showFor(card), OPEN_DELAY_MS);
  });

  document.addEventListener("pointerout", (event) => {
    if (event.pointerType !== "mouse") return;
    const card = event.target.closest?.('[data-role="relation-card"]');
    if (!card) return;
    const next = event.relatedTarget;
    if (next && (card.contains(next) || (pop && pop.contains(next)))) return;
    if (next && next.closest?.('[data-role="relation-card"]')) return;
    scheduleClose();
  });

  document.addEventListener("pointerdown", (event) => {
    if (!pop || pop.hidden) return;
    if (pop.contains(event.target)) return;
    hideNow();
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && pop && !pop.hidden) hideNow();
  });

  window.addEventListener(
    "scroll",
    () => {
      if (!pop || pop.hidden || pointerInPop) return;
      hideNow();
    },
    { passive: true }
  );
  window.addEventListener("resize", () => {
    if (!wide.matches) hideNow();
    else if (activeCard && pop && !pop.hidden) positionPopover(activeCard);
  });
})();
