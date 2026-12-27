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
})();
