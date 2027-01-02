"use strict";

// Global horizontal mouse drag-to-scroll with gentle inertia across every overflow-x
// scrollable container in the app (shelves, rails, genre chips, volume spines, related
// strips, tables, etc.), including dynamically injected fragments.
// Touch devices keep their native swipe/momentum; interactive form controls, sliders,
// and media players are excluded.
(() => {
  if (window.__wnDragScrollActive) return;
  window.__wnDragScrollActive = true;

  const DRAG_THRESHOLD_PX = 5;
  const MIN_INERTIA_VELOCITY = 0.12; // px/ms
  const MAX_INERTIA_VELOCITY = 1.6; // px/ms (gentle, controlled glide)
  const STOP_VELOCITY = 0.04; // px/ms
  const FRICTION_PER_16MS = 0.9;
  const RECENT_MOVE_MAX_MS = 85;

  const EXCLUDE_SELECTOR =
    'input, textarea, select, option, [contenteditable="true"], [contenteditable=""], ' +
    '[role="slider"], [data-no-drag-scroll], [data-role="strip-bar"], ' +
    ".an-player, .image-lightbox, .bottom-sheet__head";

  const reducedMotion = () =>
    Boolean(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  function findScrollContainer(target) {
    let el = target && target.nodeType === 1 ? target : target?.parentElement;
    if (!el || el.closest(EXCLUDE_SELECTOR)) return null;

    while (el && el !== document.body && el !== document.documentElement) {
      if (el.hasAttribute("data-no-drag-scroll")) return null;
      if (el.scrollWidth > el.clientWidth + 2) {
        const ox = window.getComputedStyle(el).overflowX;
        if (ox === "auto" || ox === "scroll" || ox === "overlay") {
          return el;
        }
      }
      el = el.parentElement;
    }
    return null;
  }

  let drag = null;
  let momentum = null;
  let swallowClick = false;

  function restoreScrollStyles(el, prevSnap, prevBehavior) {
    if (!el) return;
    if (prevSnap) el.style.scrollSnapType = prevSnap;
    else el.style.removeProperty("scroll-snap-type");
    if (prevBehavior) el.style.scrollBehavior = prevBehavior;
    else el.style.removeProperty("scroll-behavior");
  }

  function cancelMomentum() {
    if (!momentum) return;
    window.cancelAnimationFrame(momentum.raf);
    restoreScrollStyles(momentum.el, momentum.prevSnap, momentum.prevBehavior);
    momentum = null;
  }

  function startMomentum(el, initialVelocity, prevSnap, prevBehavior) {
    cancelMomentum();
    const clamped = Math.max(
      -MAX_INERTIA_VELOCITY,
      Math.min(MAX_INERTIA_VELOCITY, initialVelocity)
    );
    if (reducedMotion() || Math.abs(clamped) < MIN_INERTIA_VELOCITY) {
      restoreScrollStyles(el, prevSnap, prevBehavior);
      return;
    }

    let v = clamped;
    let lastTs = performance.now();

    const step = (ts) => {
      if (!momentum) return;
      const dt = Math.min(34, Math.max(1, ts - lastTs));
      lastTs = ts;

      const before = el.scrollLeft;
      el.scrollLeft = before + v * dt;
      const hitEdge = Math.abs(el.scrollLeft - before) < 0.25 && Math.abs(v * dt) >= 0.5;
      v *= Math.pow(FRICTION_PER_16MS, dt / 16);

      if (hitEdge || Math.abs(v) < STOP_VELOCITY) {
        cancelMomentum();
        return;
      }
      momentum.raf = window.requestAnimationFrame(step);
    };

    momentum = {
      el,
      prevSnap,
      prevBehavior,
      raf: window.requestAnimationFrame(step),
    };
  }

  // Mark hovered horizontally scrollable containers so CSS can hint cursor: grab.
  document.addEventListener(
    "pointerover",
    (event) => {
      if (event.pointerType !== "mouse" || drag) return;
      const container = findScrollContainer(event.target);
      if (container) container.classList.add("wn-drag-scroll");
    },
    { passive: true }
  );

  document.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "mouse" || event.button !== 0) return;
    cancelMomentum();

    const el = findScrollContainer(event.target);
    if (!el) return;

    drag = {
      el,
      pointerId: event.pointerId,
      startX: event.clientX,
      startY: event.clientY,
      startLeft: el.scrollLeft,
      lastX: event.clientX,
      lastT: performance.now(),
      velocity: 0,
      moved: false,
      prevSnap: "",
      prevBehavior: "",
    };
  });

  window.addEventListener(
    "pointermove",
    (event) => {
      if (!drag || event.pointerId !== drag.pointerId) return;
      const dx = event.clientX - drag.startX;
      const dy = event.clientY - drag.startY;

      if (!drag.moved) {
        if (Math.abs(dx) < DRAG_THRESHOLD_PX) return;
        if (Math.abs(dy) > Math.abs(dx) * 1.4) {
          drag = null;
          return;
        }
        drag.moved = true;
        drag.prevSnap = drag.el.style.scrollSnapType;
        drag.prevBehavior = drag.el.style.scrollBehavior;
        drag.el.style.scrollSnapType = "none";
        drag.el.style.scrollBehavior = "auto";
        drag.el.classList.add("is-dragging");
        document.documentElement.classList.add("wn-drag-scrolling");
        drag.lastX = event.clientX;
        drag.lastT = performance.now();
      }

      const now = performance.now();
      const dt = now - drag.lastT;
      if (dt > 0) {
        const instantV = -(event.clientX - drag.lastX) / dt;
        drag.velocity = drag.velocity * 0.65 + instantV * 0.35;
        drag.lastX = event.clientX;
        drag.lastT = now;
      }

      drag.el.scrollLeft = drag.startLeft - dx;
      event.preventDefault();
    },
    { passive: false }
  );

  function finishDrag(cancelled) {
    if (!drag) return;
    const current = drag;
    drag = null;

    current.el.classList.remove("is-dragging");
    document.documentElement.classList.remove("wn-drag-scrolling");

    if (!current.moved) return;

    swallowClick = true;
    window.setTimeout(() => {
      swallowClick = false;
    }, 0);

    const idleMs = performance.now() - current.lastT;
    if (!cancelled && idleMs <= RECENT_MOVE_MAX_MS) {
      startMomentum(current.el, current.velocity, current.prevSnap, current.prevBehavior);
    } else {
      restoreScrollStyles(current.el, current.prevSnap, current.prevBehavior);
    }
  }

  window.addEventListener("pointerup", (event) => {
    if (drag && event.pointerId === drag.pointerId) finishDrag(false);
  });
  window.addEventListener("pointercancel", (event) => {
    if (drag && event.pointerId === drag.pointerId) finishDrag(true);
  });
  window.addEventListener("blur", () => finishDrag(true));
  window.addEventListener("wheel", cancelMomentum, { passive: true });

  // Prevent the click at the end of a drag from navigating a link or toggling a button.
  window.addEventListener(
    "click",
    (event) => {
      if (!swallowClick) return;
      swallowClick = false;
      event.preventDefault();
      event.stopPropagation();
    },
    true
  );

  // Stop native link/image ghost-dragging inside horizontally scrollable strips.
  document.addEventListener("dragstart", (event) => {
    if (drag?.moved || findScrollContainer(event.target)) {
      event.preventDefault();
    }
  });
})();
