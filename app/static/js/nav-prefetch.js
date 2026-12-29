// Wave 4: lightweight hover/touch navigation prefetch for sidebar and section tabs.
// Same-origin script (no CSP relaxation needed), works in Chromium, Firefox, and Safari,
// respects Save-Data / 2G connections, and never prefetches mutating or heavy export routes.
(() => {
  const conn = navigator.connection;
  if (conn && (conn.saveData || /(?:^|-)2g$/.test(conn.effectiveType || ""))) return;

  const SELECTOR =
    ".sidebar__link, .cg-kinds a, .lb-tabs a, .pf-tabs a, .ac-tabs a, .st-nav a";
  const SKIP_RE = /\/(?:logout|admin|export|download|file)(?:\/|$)/;
  const MAX_PREFETCHES = 20;
  const DWELL_MS = 65;

  const prefetched = new Set();
  const timers = new WeakMap();

  function eligibleUrl(link) {
    if (!link || prefetched.size >= MAX_PREFETCHES) return null;
    const raw = link.getAttribute("href");
    if (!raw || raw.startsWith("#") || link.hasAttribute("download")) return null;
    let parsed;
    try {
      parsed = new URL(raw, window.location.origin);
    } catch {
      return null;
    }
    if (parsed.origin !== window.location.origin) return null;
    if (parsed.pathname === window.location.pathname && parsed.search === window.location.search) {
      return null;
    }
    if (SKIP_RE.test(parsed.pathname)) return null;
    return parsed.href;
  }

  function prefetch(link) {
    const href = eligibleUrl(link);
    if (!href || prefetched.has(href)) return;
    prefetched.add(href);
    const el = document.createElement("link");
    el.rel = "prefetch";
    el.as = "document";
    el.href = href;
    document.head.appendChild(el);
  }

  document.addEventListener(
    "pointerenter",
    (event) => {
      if (event.pointerType === "touch") return;
      const link = event.target?.closest?.(SELECTOR);
      if (!link || !eligibleUrl(link)) return;
      const timer = setTimeout(() => {
        timers.delete(link);
        prefetch(link);
      }, DWELL_MS);
      timers.set(link, timer);
    },
    true,
  );

  document.addEventListener(
    "pointerleave",
    (event) => {
      const link = event.target?.closest?.(SELECTOR);
      if (!link) return;
      const timer = timers.get(link);
      if (timer !== undefined) {
        clearTimeout(timer);
        timers.delete(link);
      }
    },
    true,
  );

  document.addEventListener(
    "touchstart",
    (event) => {
      const link = event.target?.closest?.(SELECTOR);
      if (link) prefetch(link);
    },
    { passive: true },
  );
})();
