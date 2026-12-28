"use strict";

(() => {
  // Scroll the active episode into view within the episode list panel (without scrolling the whole page).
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

  // Instant client-side filter for long episode lists.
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

  // Library toggle on the Anime release page (POST/DELETE /anime/{alias}/library).
  const libBtns = Array.from(document.querySelectorAll('[data-role="anime-release-library-toggle"]'));
  if (libBtns.length) {
    const syncButtons = (inLib) => {
      libBtns.forEach((btn) => {
        btn.setAttribute("aria-pressed", inLib ? "true" : "false");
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
})();
