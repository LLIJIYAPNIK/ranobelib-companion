// Polls the current user's active downloads (GET /downloads/status) - loaded on every
// page (base.html, like download-ready.js) so the sidebar badge (PR 56) stays live
// everywhere, and additionally updates the in-page list when [data-role="active-downloads"]
// is on the current page (the "Загрузки"/"Активность" sections, PR 17/18), same idea as
// download-status.js but for a whole list at once. There's deliberately one poll loop for
// both jobs, not two - a second one hitting the same endpoint would be redundant.
// Once nothing is active any more *and* the in-page list is showing, reloads the page once
// so the freshly finished job(s) show up under "История" (written server-side by
// app/jobs/download.py).
(() => {
  const badge = document.querySelector('[data-role="downloads-badge"]');
  const section = document.querySelector('[data-role="active-downloads"]');
  if (!badge && !section) return;

  // [data-role="active-downloads"] itself renders unconditionally for any logged-in
  // visitor (downloads.html shows it either way, with a "nothing right
  // now" hint when there's nothing active) - only the job *list* inside it depends on
  // there actually being one. Bug: reloading whenever a poll simply finds zero jobs,
  // with no memory of whether there ever were any, meant every visit to either page
  // with nothing currently downloading (the overwhelming majority of visits) reloaded
  // in an infinite loop, since the freshly reloaded page still has zero jobs and
  // reloads again immediately. Tracking "were there ever jobs during this page view"
  // and only reloading on the transition to zero is what the comment above already
  // described - this just actually implements it.
  let sawActiveJobs = Boolean(section && section.querySelector("[data-job-id]"));

  // PR 226: cancelling a job removes its row immediately rather than waiting for the next
  // poll tick or a full reload - the row's own data-job-id, once removed from the DOM,
  // means the poll loop below simply finds no matching row for that job_id any more (its
  // querySelector lookup returns null) and skips it, so a poll response that was already
  // in flight when the row was removed can't "resurrect" stale progress into it.
  if (section) {
    section.addEventListener("click", async (event) => {
      const button = event.target.closest('[data-role="cancel-job"]');
      if (!button) return;
      const row = button.closest("[data-job-id]");
      const link = row && row.querySelector(".downloads-list__link");
      const cancelUrl =
        (row && row.dataset.cancelUrl) ||
        (link ? `${link.getAttribute("href")}/cancel` : "");
      if (!row || !cancelUrl) return;

      button.disabled = true;
      try {
        const response = await fetch(cancelUrl, {
          method: "POST",
        });
        if (response.ok) {
          row.remove();
        } else {
          button.disabled = false;
        }
      } catch {
        button.disabled = false;
      }
    });
  }

  const STATUS_LABELS = {
    queued: (job) =>
      job.queue_position > 0 ? `В очереди (позиция ${job.queue_position})…` : "В очереди…",
    running: (job) =>
      job.total
        ? `Скачивание · ${job.completed} из ${job.total} глав`
        : "Начинаем скачивание…",
    downloading: (job) =>
      job.total
        ? `Загрузка глав · ${job.completed} из ${job.total}`
        : "Загрузка списка глав…",
    exporting: (job) =>
      job.total
        ? `Сборка ${(job.fmt || "").toUpperCase()} · глава ${job.completed} из ${job.total}`
        : "Сборка файла…",
    needs_translation: () => "Нужен выбор перевода",
  };

  function formatEta(seconds) {
    const total = Math.round(seconds);
    if (total < 60) return `${total} с`;
    return `${Math.round(total / 60)} мин`;
  }

  let timerId = null;
  let inFlight = false;

  function schedule(delay) {
    if (timerId !== null) {
      clearTimeout(timerId);
      timerId = null;
    }
    if (document.hidden) return;
    timerId = setTimeout(poll, delay);
  }

  async function poll() {
    if (document.hidden || inFlight) return;
    inFlight = true;
    let jobs;
    try {
      const response = await fetch("/downloads/status");
      if (!response.ok) throw new Error(`status ${response.status}`);
      jobs = await response.json();
      // An error body ({"detail": ...}) has no .length - it showed the badge as «0».
      if (!Array.isArray(jobs)) throw new Error("unexpected body");
    } catch {
      inFlight = false;
      schedule(section ? 2000 : 10000);
      return;
    }

    if (badge) {
      badge.hidden = jobs.length === 0;
      if (jobs.length > 0) badge.textContent = jobs.length > 9 ? "9+" : String(jobs.length);
    }

    if (section) {
      if (jobs.length === 0) {
        if (sawActiveJobs) {
          window.location.reload();
          return;
        }
      } else {
        sawActiveJobs = true;
      }

      for (const job of jobs) {
        const row = section.querySelector(`[data-job-id="${job.job_id}"]`);
        if (!row) continue;

        // «Загрузки» answers a translation choice right in the job's card - the server
        // renders that form, so a job that has just come to need one reloads the page.
        if (row.dataset.status && row.dataset.status !== job.status && job.status === "needs_translation") {
          window.location.reload();
          return;
        }
        if (row.dataset.status) row.dataset.status = job.status;

        if (job.total) {
          const pct = Math.min(100, Math.floor((job.completed / job.total) * 100));
          const bar = row.querySelector('[data-role="bar-fill"]');
          if (bar) bar.style.width = `${pct}%`;
          // PR 256: the percent next to the bar on the Aurora Ink job card.
          const pctText = row.querySelector('[data-role="bar-pct"]');
          if (pctText) pctText.textContent = `${pct}%`;
        }

        const text = row.querySelector('[data-role="status-text"]');
        const isPaused = typeof job.retry_in_seconds === "number" && job.retry_in_seconds > 0;
        const label = STATUS_LABELS[job.status];
        if (text) {
          if (isPaused) {
            text.textContent =
              job.pause_reason === "page_error"
                ? `Пауза перед повтором загрузки страниц · ~${formatEta(job.retry_in_seconds)}`
                : `Пауза из-за ограничений источника · продолжим через ~${formatEta(job.retry_in_seconds)}`;
          } else if (label) {
            text.textContent = label(job);
          }
        }

        const etaText = row.querySelector('[data-role="eta-text"]');
        if (etaText) {
          const showEta =
            !isPaused &&
            (job.status === "running" ||
              job.status === "downloading" ||
              job.status === "exporting");
          etaText.textContent =
            showEta && job.eta_seconds != null ? `≈ ${formatEta(job.eta_seconds)}` : "";
        }
      }
    }

    inFlight = false;
    const nextDelay = section
      ? jobs.length > 0
        ? 1500
        : 5000
      : jobs.length > 0
        ? 5000
        : 30000;
    schedule(nextDelay);
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      if (timerId !== null) {
        clearTimeout(timerId);
        timerId = null;
      }
    } else {
      poll();
    }
  });

  if (!document.hidden) poll();
})();
