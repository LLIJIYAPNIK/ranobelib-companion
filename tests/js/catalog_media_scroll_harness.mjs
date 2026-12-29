// Runs app/static/js/manga-catalog.js or anime-catalog.js in a node:vm sandbox with a
// fake catalog grid, IntersectionObserver and scripted fetch, reporting infinite-scroll
// behavior as JSON for tests/test_catalog_parity_and_mobile.py.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const scriptPath = process.argv[2];
const kind = process.argv[3]; // "manga" | "anime"
const source = readFileSync(scriptPath, "utf8");
const flush = () => new Promise((resolve) => setImmediate(resolve));

function makeElement(extra = {}) {
  const classes = new Set();
  const listeners = new Map();
  return {
    hidden: false,
    dataset: {},
    attrs: {},
    innerHTML: "",
    textContent: "",
    classList: {
      add: (...names) => names.forEach((n) => classes.add(n)),
      remove: (...names) => names.forEach((n) => classes.delete(n)),
      toggle: (n, force) => (force === undefined ? (classes.has(n) ? classes.delete(n) : classes.add(n)) : force ? classes.add(n) : classes.delete(n)),
      contains: (n) => classes.has(n),
    },
    addEventListener(name, fn) {
      if (!listeners.has(name)) listeners.set(name, []);
      listeners.get(name).push(fn);
    },
    _listeners: listeners,
    setAttribute(k, v) {
      this.attrs[k] = v;
    },
    removeAttribute(k) {
      delete this.attrs[k];
    },
    querySelector: () => null,
    querySelectorAll: () => [],
    append() {},
    after() {},
    cloneNode() {
      return makeElement();
    },
    ...extra,
  };
}

async function run(responses, steps, query = "sort=views") {
  const fetched = [];
  const appended = [];
  let observerCallback = null;
  const observed = new Set();

  const grid = makeElement({
    dataset: { nextPage: "2", query },
    skeletons: 0,
    insertAdjacentHTML(_where, html) {
      const count = (html.match(/catalog-grid__skeleton/g) || []).length;
      if (count) this.skeletons += count;
      else appended.push(html);
    },
    querySelectorAll(sel) {
      if (sel === ".catalog-grid__skeleton") {
        const n = this.skeletons;
        this.skeletons = 0;
        return Array.from({ length: n }, () => ({ remove() {} }));
      }
      return [];
    },
  });
  const sentinel = makeElement();
  const status = makeElement();
  const errorBox = makeElement();
  const end = makeElement({ hidden: true });

  const byRole = {
    [`[data-role="${kind}-grid"]`]: grid,
    '[data-role="catalog-sentinel"]': sentinel,
    '[data-role="catalog-loading"]': status,
    '[data-role="catalog-load-error"]': errorBox,
    '[data-role="catalog-end"]': end,
  };
  const page = makeElement({
    querySelector: (sel) => byRole[sel] ?? null,
    querySelectorAll: (sel) => (byRole[sel] ? [byRole[sel]] : []),
  });

  const loadingSeen = [];
  class FakeObserver {
    constructor(callback, options) {
      observerCallback = callback;
      this.options = options;
      FakeObserver.last = this;
    }
    observe(el) {
      observed.add(el);
    }
    unobserve(el) {
      observed.delete(el);
    }
  }

  let call = 0;
  const fakeMatchMedia = () => ({ matches: false, addEventListener() {} });
  const sandbox = {
    document: {
      querySelector: (sel) => (sel === `[data-role="${kind}-catalog-page"]` ? page : null),
      querySelectorAll: () => [],
      getElementById: () => null,
      createElement: () => makeElement(),
      addEventListener() {},
    },
    window: {
      matchMedia: fakeMatchMedia,
      addEventListener() {},
      setTimeout: (fn) => fn(),
      clearTimeout() {},
      requestAnimationFrame: (fn) => fn(),
    },
    performance: { now: () => 0 },
    CSS: { escape: (s) => s },
    IntersectionObserver: FakeObserver,
    URLSearchParams,
    Number,
    fetch: (url) => {
      fetched.push(url);
      loadingSeen.push(status.textContent);
      const r = responses[call++];
      if (r === "network") return Promise.reject(new Error("offline"));
      return Promise.resolve({
        ok: r.ok,
        text: () => Promise.resolve(r.html ?? ""),
        headers: { get: (name) => (r.headers || {})[name] ?? null },
      });
    },
  };
  vm.runInNewContext(source, sandbox);

  const log = [];
  for (const step of steps) {
    if (step === "scroll" && observerCallback) {
      observerCallback([{ isIntersecting: true }]);
    }
    if (step === "retry") {
      const target = { closest: (sel) => (sel === '[data-role="catalog-retry"]' ? {} : null) };
      (errorBox._listeners.get("click") || []).forEach((fn) => fn({ target }));
    }
    await flush();
    await flush();
    log.push({
      error: errorBox.innerHTML.includes("Не удалось загрузить ещё"),
      retry: errorBox.innerHTML.includes("Повторить"),
      status: status.textContent,
      busy: grid.attrs["aria-busy"] ?? null,
    });
  }
  return {
    rootMargin: FakeObserver.last?.options?.rootMargin ?? null,
    fetched,
    loadingSeen,
    appended: appended.length,
    nextPage: grid.dataset.nextPage,
    observing: observed.has(sentinel),
    endShown: end.hidden === false,
    log,
  };
}

const ok = (html, nextPage) => ({
  ok: true,
  html,
  headers: nextPage ? { "X-Next-Page": String(nextPage) } : {},
});

console.log(
  JSON.stringify({
    success: await run([ok("<a>p2</a>", 3), ok("<a>p3</a>", null)], ["scroll", "scroll"]),
    networkFailureThenRetry: await run(["network", ok("<a>p2</a>", 3)], [
      "scroll",
      "scroll",
      "retry",
    ]),
    serverError: await run([{ ok: false }], ["scroll"]),
    queryPreserved: await run([ok("<a>p2</a>", null)], ["scroll"], "section=ongoing&genres=5"),
  })
);
