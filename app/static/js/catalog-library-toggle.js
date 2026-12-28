// PR 298 (CatalogCard.dc.html / FeaturedCard.dc.html / Catalog handoff.md): the one
// action on a catalog card and a featured insert - «В библиотеку» / «В библиотеке».
// Not a favorite: a click adds the title to the library or, pressed again, takes it out
// again without asking - a title picked in the catalog has no progress yet, so there's
// nothing to lose (the library page's own removal always asks).
//
// The button flips at once (aria-pressed, its label, the «Библиотека» switch count) -
// with every other toggle of the same title on the page (the card's + and the lamp's
// «В библиотеку»), and a catalog:library event tells the lamp its copy is stale -
// then POST /library/{slug}/add|remove with Accept: application/json. A non-JSON answer
// means the session ended and the request landed on /login - go there; a failure puts
// the button back as it was.
(() => {
  let toast = null;

  function showToast(message) {
    if (!toast) {
      toast = document.createElement("div");
      toast.className = "wn-toast";
      toast.setAttribute("role", "status");
      toast.setAttribute("aria-live", "polite");
      document.body.append(toast);
    }
    const text = document.createElement("span");
    text.className = "wn-toast__text";
    text.textContent = message;
    toast.replaceChildren(text);
    toast.hidden = false;
    clearTimeout(toast.hideTimer);
    toast.hideTimer = setTimeout(() => {
      toast.hidden = true;
    }, 2600);
  }

  function setState(button, on) {
    const name = button.dataset.titleName || "";
    button.setAttribute("aria-pressed", on ? "true" : "false");
    button.setAttribute(
      "aria-label",
      on ? `«${name}» в библиотеке — убрать` : `Добавить «${name}» в библиотеку`
    );
    if (button.hasAttribute("title")) {
      button.title = on ? "В библиотеке — убрать" : "Добавить в библиотеку";
    }
    const label = button.querySelector(
      '[data-role="catalog-library-label"], [data-role="manga-card-library-label"], [data-role="anime-card-library-label"]'
    );
    if (label) label.textContent = on ? "В библиотеке" : "В библиотеку";
  }

  // Every toggle of the title, and the lamp's cache (catalog-spotlight.js).
  function setAll(slug, on) {
    const raw = slug.includes(":") ? slug.slice(slug.indexOf(":") + 1) : slug;
    const keySet = new Set([slug, raw].filter(Boolean));
    document
      .querySelectorAll(
        '[data-role="catalog-library-toggle"], [data-role="manga-card-library-toggle"], [data-role="anime-card-library-toggle"]'
      )
      .forEach((b) => {
        const id = b.dataset.slugUrl || b.dataset.alias || "";
        if (keySet.has(id) || keySet.has(`manga:${id}`) || keySet.has(`anime:${id}`)) {
          setState(b, on);
        }
      });
    document.dispatchEvent(new CustomEvent("catalog:library", { detail: { slug, on } }));
  }

  function bumpCount(delta) {
    const count = document.querySelector('[data-role="library-switch-count"]');
    if (count) count.textContent = String(Math.max(0, Number(count.textContent) + delta));
  }

  document.addEventListener("click", async (event) => {
    const button = event.target.closest(
      '[data-role="catalog-library-toggle"], [data-role="manga-card-library-toggle"], [data-role="anime-card-library-toggle"]'
    );
    if (!button || button.getAttribute("aria-busy") === "true") return;
    // Let dedicated manga/anime catalog pages handle their own buttons when not on /catalog.
    const role = button.dataset.role;
    if (
      role !== "catalog-library-toggle" &&
      !document.querySelector('[data-role="catalog-page"]')
    ) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();

    const wasOn = button.getAttribute("aria-pressed") === "true";
    let url;
    let method;
    let key;
    if (role === "manga-card-library-toggle") {
      const slug = button.dataset.slugUrl;
      url = `/manga/${encodeURIComponent(slug)}/library`;
      method = wasOn ? "DELETE" : "POST";
      key = `manga:${slug}`;
    } else if (role === "anime-card-library-toggle") {
      const alias = button.dataset.alias;
      url = `/anime/${encodeURIComponent(alias)}/library`;
      method = wasOn ? "DELETE" : "POST";
      key = `anime:${alias}`;
    } else {
      const slug = button.dataset.slugUrl;
      url = wasOn
        ? button.dataset.removeUrl || `/library/${encodeURIComponent(slug)}/remove`
        : button.dataset.addUrl || `/library/${encodeURIComponent(slug)}/add`;
      method = wasOn
        ? button.dataset.removeMethod || "POST"
        : button.dataset.addMethod || "POST";
      key = slug;
    }

    setAll(key, !wasOn);
    bumpCount(wasOn ? -1 : 1);
    button.setAttribute("aria-busy", "true");
    try {
      const response = await fetch(url, { method, headers: { Accept: "application/json" } });
      const json = (response.headers.get("content-type") || "").includes("application/json");
      if (response.ok && json) return;
      setAll(key, wasOn);
      bumpCount(wasOn ? 1 : -1);
      if (response.status === 401 || (response.ok && !json)) {
        window.location.assign("/login");
        return;
      }
      showToast("Не удалось обновить библиотеку");
    } catch {
      setAll(key, wasOn);
      bumpCount(wasOn ? 1 : -1);
      showToast("Не удалось обновить библиотеку");
    } finally {
      button.removeAttribute("aria-busy");
    }
  });
})();
