// Runs app/static/js/manga-reader.js in a node:vm sandbox with controllable fake timers,
// Image elements, IntersectionObserver and fetch, verifying recovery from stalled images,
// broken cached images, rapid page-flip preload cancellation, and stalled seamless fetches.
import { readFileSync } from "node:fs";
import vm from "node:vm";

const source = readFileSync(process.argv[2], "utf8");

function createFakeClock() {
  let now = 1000;
  let nextId = 1;
  const timers = new Map();

  function setTimeoutFn(fn, delay = 0) {
    const id = nextId++;
    timers.set(id, { id, fn, at: now + Math.max(0, Number(delay) || 0) });
    return id;
  }

  function clearTimeoutFn(id) {
    timers.delete(id);
  }

  async function advance(ms) {
    const target = now + ms;
    while (true) {
      let earliest = null;
      for (const t of timers.values()) {
        if (t.at <= target && (!earliest || t.at < earliest.at || (t.at === earliest.at && t.id < earliest.id))) {
          earliest = t;
        }
      }
      if (!earliest) break;
      timers.delete(earliest.id);
      now = earliest.at;
      earliest.fn();
      await new Promise((resolve) => setImmediate(resolve));
    }
    now = target;
    await new Promise((resolve) => setImmediate(resolve));
  }

  return {
    now: () => now,
    setTimeout: setTimeoutFn,
    clearTimeout: clearTimeoutFn,
    advance,
    pendingCount: () => timers.size,
  };
}

class FakeClassList {
  constructor() {
    this._set = new Set();
  }
  add(...names) {
    names.forEach((n) => this._set.add(n));
  }
  remove(...names) {
    names.forEach((n) => this._set.delete(n));
  }
  toggle(name, force) {
    if (force === undefined) {
      if (this._set.has(name)) {
        this._set.delete(name);
        return false;
      }
      this._set.add(name);
      return true;
    }
    if (force) this._set.add(name);
    else this._set.delete(name);
    return Boolean(force);
  }
  contains(name) {
    return this._set.has(name);
  }
}

function makeElement(tag, onImgSrc) {
  const listeners = new Map();
  const children = [];
  const attrs = new Map();
  const style = {
    setProperty(k, v) {
      this[k] = v;
    },
  };

  const el = {
    tagName: tag.toUpperCase(),
    className: "",
    classList: new FakeClassList(),
    dataset: {},
    style,
    hidden: false,
    textContent: "",
    children,
    complete: false,
    naturalWidth: 0,
    naturalHeight: 0,
    loading: "eager",
    decoding: "auto",
    draggable: true,
    clientWidth: 800,
    clientHeight: 1200,
    get innerHTML() {
      return "";
    },
    set innerHTML(val) {
      if (val === "") children.length = 0;
    },
    append(...nodes) {
      nodes.forEach((n) => children.push(n));
    },
    appendChild(node) {
      children.push(node);
      return node;
    },
    setAttribute(k, v) {
      attrs.set(k, String(v));
    },
    getAttribute(k) {
      return attrs.has(k) ? attrs.get(k) : null;
    },
    removeAttribute(k) {
      attrs.delete(k);
      if (k === "src") {
        this._src = "";
        this._aborted = true;
      }
    },
    addEventListener(type, fn, opts) {
      const list = listeners.get(type) || [];
      list.push({ fn, once: Boolean(opts && opts.once) });
      listeners.set(type, list);
    },
    removeEventListener(type, fn) {
      const list = listeners.get(type) || [];
      listeners.set(
        type,
        list.filter((item) => item.fn !== fn)
      );
    },
    dispatchEvent(event) {
      const list = (listeners.get(event.type) || []).slice();
      for (const item of list) {
        if (item.once) this.removeEventListener(event.type, item.fn);
        item.fn.call(this, event);
      }
      return true;
    },
    querySelector(sel) {
      return findOne(this, sel);
    },
    querySelectorAll(sel) {
      return findAll(this, sel);
    },
    getBoundingClientRect() {
      return { left: 0, top: 0, width: 800, height: 1200 };
    },
    scrollIntoView() {},
    closest() {
      return null;
    },
  };

  if (tag === "img") {
    el._src = "";
    Object.defineProperty(el, "src", {
      get() {
        return this._src;
      },
      set(v) {
        this._src = String(v);
        attrs.set("src", this._src);
        this._aborted = false;
        if (onImgSrc) onImgSrc(this, this._src);
      },
    });
  }
  return el;
}

function matchesSelector(el, sel) {
  if (!el) return false;
  if (sel.startsWith(".")) {
    const parts = sel.split(".").filter(Boolean);
    return parts.every(
      (cls) => el.classList.contains(cls) || (el.className || "").split(/\s+/).includes(cls)
    );
  }
  const roleMatch = sel.match(/^\[data-role="([^"]+)"\]$/);
  if (roleMatch) return el.dataset.role === roleMatch[1];
  return false;
}

function findAll(root, sel, out = []) {
  for (const child of root.children || []) {
    if (matchesSelector(child, sel)) out.push(child);
    findAll(child, sel, out);
  }
  return out;
}

function findOne(root, sel) {
  return findAll(root, sel)[0] || null;
}

function buildSandbox({ defaultMode = "paged", pages, nextDataUrl = "", onImgSrc, fetchImpl }) {
  const clock = createFakeClock();
  const docListeners = new Map();
  const winListeners = new Map();
  const preloadedImgs = [];

  const root = makeElement("div");
  root.dataset = {
    role: "manga-reader",
    slugUrl: "7965--chainsaw-man",
    volume: "1",
    number: "1",
    chapterName: "Test",
    defaultMode,
    defaultDirection: "rtl",
    initialPage: "1",
    nextUrl: "/manga/7965--chainsaw-man/chapters/1/2",
    nextLabel: "Том 1 · Глава 2",
    nextDataUrl,
    pages: JSON.stringify(pages),
  };

  const roles = {
    "mr-stage": makeElement("main"),
    "mr-webtoon": makeElement("div"),
    "mr-paged": makeElement("div"),
    "mr-viewport": makeElement("div"),
    "mr-frame": makeElement("div"),
    "mr-end-card": makeElement("section"),
    "mr-seamless-status": makeElement("div"),
    "mr-scrubber": makeElement("input"),
    "mr-counter": makeElement("span"),
    "mr-mobile-sub": makeElement("span"),
    "mr-chapter-label": makeElement("span"),
  };
  roles["mr-end-card"].hidden = true;
  roles["mr-seamless-status"].hidden = true;
  const endNextLink = makeElement("a");
  endNextLink.dataset.role = "mr-end-next";
  endNextLink.href = "/manga/7965--chainsaw-man/chapters/1/2";
  roles["mr-end-card"].appendChild(endNextLink);

  Object.entries(roles).forEach(([role, el]) => {
    el.dataset.role = role;
    root.appendChild(el);
  });

  const documentObj = {
    visibilityState: "visible",
    documentElement: { scrollHeight: 2000 },
    querySelector(sel) {
      if (sel === '[data-role="manga-reader"]') return root;
      return root.querySelector(sel);
    },
    createElement(tag) {
      return makeElement(tag, onImgSrc);
    },
    addEventListener(type, fn) {
      const list = docListeners.get(type) || [];
      list.push(fn);
      docListeners.set(type, list);
    },
    dispatchVisibility(state) {
      this.visibilityState = state;
      (docListeners.get("visibilitychange") || []).forEach((fn) => fn());
    },
  };

  class FakeImage {
    constructor() {
      const img = makeElement("img", (el, src) => {
        if (onImgSrc) onImgSrc(el, src, { isPreload: true });
      });
      preloadedImgs.push(img);
      return img;
    }
  }

  class FakeIntersectionObserver {
    constructor(cb, opts) {
      this.cb = cb;
      this.opts = opts;
      this.observed = new Set();
    }
    observe(el) {
      this.observed.add(el);
    }
    unobserve(el) {
      this.observed.delete(el);
    }
    disconnect() {
      this.observed.clear();
    }
  }

  const windowObj = {
    scrollY: 1000,
    innerHeight: 900,
    innerWidth: 1024,
    location: { pathname: "/manga/7965--chainsaw-man/chapters/1/1", search: "" },
    history: { replaceState() {} },
    localStorage: {
      getItem: () => null,
      setItem: () => {},
    },
    matchMedia: () => ({ matches: false, addEventListener() {} }),
    setTimeout: clock.setTimeout,
    clearTimeout: clock.clearTimeout,
    requestAnimationFrame: (fn) => clock.setTimeout(() => fn(clock.now()), 16),
    cancelAnimationFrame: clock.clearTimeout,
    addEventListener(type, fn) {
      const list = winListeners.get(type) || [];
      list.push(fn);
      winListeners.set(type, list);
    },
    dispatchScroll() {
      (winListeners.get("scroll") || []).forEach((fn) => fn());
    },
  };

  const FakeDate = class extends Date {
    static now() {
      return clock.now();
    }
  };

  const sandbox = {
    window: windowObj,
    document: documentObj,
    Image: FakeImage,
    IntersectionObserver: FakeIntersectionObserver,
    CustomEvent: class {
      constructor(type, init = {}) {
        this.type = type;
        this.detail = init.detail;
      }
    },
    HTMLElement: class {},
    AbortController,
    Date: FakeDate,
    Number,
    Math,
    Set,
    Map,
    Array,
    Boolean,
    String,
    JSON,
    Promise,
    Error,
    fetch: fetchImpl || (() => Promise.reject(new Error("no fetch"))),
  };

  vm.runInNewContext(source, sandbox);
  return { root, roles, clock, documentObj, windowObj, preloadedImgs };
}

const samplePages = [
  { number: 1, url: "/manga/7965--chainsaw-man/chapters/1/1/pages/1", width: 800, height: 1200, is_spread: false },
  { number: 2, url: "/manga/7965--chainsaw-man/chapters/1/1/pages/2", width: 800, height: 1200, is_spread: false },
  { number: 3, url: "/manga/7965--chainsaw-man/chapters/1/1/pages/3", width: 800, height: 1200, is_spread: false },
  { number: 4, url: "/manga/7965--chainsaw-man/chapters/1/1/pages/4", width: 800, height: 1200, is_spread: false },
];

async function runScenarios() {
  // 1. Stalled image recovers automatically via watchdog -> ?retry=1
  const stalledSrcs = [];
  const s1 = buildSandbox({
    pages: samplePages,
    onImgSrc(img, src, meta) {
      if (meta?.isPreload) return;
      stalledSrcs.push(src);
      if (src.includes("retry=1")) {
        img.complete = true;
        img.naturalWidth = 800;
        img.naturalHeight = 1200;
        img.dispatchEvent({ type: "load" });
      }
    },
  });
  const slot1 = s1.roles["mr-frame"].children[0];
  const loadingBeforeTimeout = slot1.classList.contains("is-loading");
  await s1.clock.advance(22500);
  const loadingAfterRetry = slot1.classList.contains("is-loading");
  const errorAfterRetry = slot1.classList.contains("is-error");

  // 2. Permanently failing image -> shows error card (never infinite spinner) -> manual retry succeeds
  const failSrcs = [];
  const s2 = buildSandbox({
    pages: samplePages,
    onImgSrc(img, src, meta) {
      if (meta?.isPreload) return;
      failSrcs.push(src);
      if (src.includes("retry=3")) {
        img.complete = true;
        img.naturalWidth = 800;
        img.naturalHeight = 1200;
        img.dispatchEvent({ type: "load" });
      } else {
        img.dispatchEvent({ type: "error" });
      }
    },
  });
  const slot2 = s2.roles["mr-frame"].children[0];
  await s2.clock.advance(3000);
  const errorShownAfterAutoRetries = slot2.classList.contains("is-error") && !slot2.classList.contains("is-loading");
  const retryBtn = slot2.children[1].children[1];
  retryBtn.dispatchEvent({ type: "click", stopPropagation() {} });
  const recoveredOnManualRetry = !slot2.classList.contains("is-loading") && !slot2.classList.contains("is-error");

  // 3. Broken cached image (complete=true, naturalWidth=0) auto-retries instead of spinning forever
  const brokenSrcs = [];
  const s3 = buildSandbox({
    pages: samplePages,
    onImgSrc(img, src, meta) {
      if (meta?.isPreload) return;
      brokenSrcs.push(src);
      if (!src.includes("retry=")) {
        img.complete = true;
        img.naturalWidth = 0;
        img.naturalHeight = 0;
      } else {
        img.complete = true;
        img.naturalWidth = 800;
        img.naturalHeight = 1200;
        img.dispatchEvent({ type: "load" });
      }
    },
  });
  const slot3 = s3.roles["mr-frame"].children[0];
  await s3.clock.advance(1000);
  const brokenRecovered = !slot3.classList.contains("is-loading") && !slot3.classList.contains("is-error");

  // 4. Rapid page flips cancel stale in-flight preloads
  const s4 = buildSandbox({
    pages: samplePages,
    onImgSrc() {},
  });
  // Let initial preload fire for pages 2 & 3
  await s4.clock.advance(300);
  const initialPreloads = s4.preloadedImgs.length;
  // Jump to page 4 -> page 2 & 3 preloads are no longer in keepUrls/upcoming window and get aborted
  s4.root._mangaReader.goToPage(4);
  await s4.clock.advance(300);
  const abortedStalePreloads = s4.preloadedImgs.filter((im) => im._aborted).length;

  // 5. Seamless next-chapter fetch hangs once (times out at 18s), retries once, and appends chapter cleanly
  let fetchCalls = 0;
  const s5 = buildSandbox({
    defaultMode: "webtoon",
    pages: samplePages.slice(0, 2),
    nextDataUrl: "/manga/7965--chainsaw-man/chapters/1/2/data",
    fetchImpl(_url, opts) {
      fetchCalls += 1;
      if (fetchCalls === 1) {
        return new Promise((_resolve, reject) => {
          opts.signal.addEventListener("abort", () => reject(new Error("aborted")));
        });
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({
          slug_url: "7965--chainsaw-man",
          volume: "1",
          number: "2",
          name: "Ch 2",
          chapter_url: "/manga/7965--chainsaw-man/chapters/1/2",
          next_url: "",
          next_label: "",
          next_data_url: "",
          pages: [
            { number: 1, url: "/manga/7965--chainsaw-man/chapters/1/2/pages/1", width: 800, height: 1200 },
          ],
        }),
      });
    },
  });
  s5.windowObj.dispatchScroll();
  const seamlessSpinnerShown = s5.roles["mr-seamless-status"].hidden === false;
  await s5.clock.advance(20000);
  const seamlessSpinnerCleared = s5.roles["mr-seamless-status"].hidden === true;
  const webtoonChildrenAfterSeamless = s5.roles["mr-webtoon"].children.length;

  console.log(
    JSON.stringify({
      stalled: { stalledSrcs, loadingBeforeTimeout, loadingAfterRetry, errorAfterRetry },
      failAndManualRetry: { failSrcs, errorShownAfterAutoRetries, recoveredOnManualRetry },
      brokenCache: { brokenSrcs, brokenRecovered },
      preloadAbort: { initialPreloads, abortedStalePreloads },
      seamlessRecovery: {
        fetchCalls,
        seamlessSpinnerShown,
        seamlessSpinnerCleared,
        webtoonChildrenAfterSeamless,
      },
    })
  );
}

runScenarios();
