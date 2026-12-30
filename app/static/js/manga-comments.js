"use strict";

(() => {
  const readerRoot = document.querySelector('[data-role="manga-reader"]');
  const triggerBtn = document.querySelector('[data-role="mr-comments-btn"]');
  const badgeEl = document.querySelector('[data-role="mr-comments-badge"]');
  const sheetContent = document.querySelector('[data-role="mr-comments-content"]');
  if (!readerRoot || !triggerBtn || !sheetContent) return;

  const isAuthenticated = sheetContent.dataset.authenticated === "1";
  const isEmailVerified = sheetContent.dataset.emailVerified === "1";
  const viewerAvatar = sheetContent.dataset.viewerAvatar || "";
  const viewerInitials = sheetContent.dataset.viewerInitials || "?";

  const tabs = Array.from(sheetContent.querySelectorAll('[data-role="mc-scope-tab"]'));
  const sortBtns = Array.from(sheetContent.querySelectorAll('[data-role="mc-sort-btn"]'));
  const pageTabLabel = sheetContent.querySelector('[data-role="mc-page-tab-label"]');
  const pageCountEl = sheetContent.querySelector('[data-role="mc-count-page"]');
  const chapterCountEl = sheetContent.querySelector('[data-role="mc-count-chapter"]');
  const listEl = sheetContent.querySelector('[data-role="mc-list"]');
  const form = sheetContent.querySelector('[data-role="mc-form"]');
  const input = sheetContent.querySelector('[data-role="mc-input"]');
  const composerFoot = sheetContent.querySelector('[data-role="mc-composer-foot"]');
  const cancelBtn = sheetContent.querySelector('[data-role="mc-cancel"]');
  const fileInput = sheetContent.querySelector('[data-role="mc-file"]');
  const attachPreview = sheetContent.querySelector('[data-role="mc-attach-preview"]');
  const attachThumb = sheetContent.querySelector('[data-role="mc-attach-thumb"]');
  const attachName = sheetContent.querySelector('[data-role="mc-attach-name"]');
  const attachClear = sheetContent.querySelector('[data-role="mc-attach-clear"]');
  const replyingBox = sheetContent.querySelector('[data-role="mc-replying"]');
  const replyingLabel = sheetContent.querySelector('[data-role="mc-replying-label"]');
  const replyCancel = sheetContent.querySelector('[data-role="mc-reply-cancel"]');
  const panelBindRow = sheetContent.querySelector('[data-role="mc-panel-bind-row"]');
  const panelToggleBtn = sheetContent.querySelector('[data-role="mc-panel-toggle"]');
  const panelToggleLabel = sheetContent.querySelector('[data-role="mc-panel-toggle-label"]');
  const errorEl = sheetContent.querySelector('[data-role="mc-error"]');
  const submitBtn = sheetContent.querySelector('[data-role="mc-submit"]');

  let scope = "page"; // "page" | "chapter"
  let currentSort = "popular";
  let currentSlug = readerRoot.dataset.slugUrl || "";
  let currentVol = readerRoot.dataset.volume || "";
  let currentNum = readerRoot.dataset.number || "";
  let currentPage = Math.max(1, Number(readerRoot.dataset.initialPage || "1") || 1);
  let activePanelIndex = null; // 0-based panel index currently focused in Guided View
  let bindToActivePanel = true;
  let replyParentId = null;
  let previewObjectUrl = null;
  let pageCountsCache = {};
  let sheetOpen = false;
  const expandedThreads = new Set();

  const THUMB_UP_PATH =
    "M7 10v10M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z";
  const THUMB_DOWN_PATH =
    "M17 14V4M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z";
  const CHEVRON_DOWN_PATH = "m6 9 6 6 6-6";

  function pluralRu(n, one, few, many) {
    const mod10 = n % 10;
    const mod100 = n % 100;
    if (mod10 === 1 && mod100 !== 11) return one;
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
    return many;
  }

  function autoResize(el) {
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 220)}px`;
  }

  function showError(msg) {
    if (!errorEl) return;
    errorEl.textContent = msg || "";
    errorEl.hidden = !msg;
  }

  function clearReply() {
    replyParentId = null;
    if (replyingBox) replyingBox.hidden = true;
    if (replyingLabel) replyingLabel.textContent = "";
  }

  function clearAttachment() {
    if (previewObjectUrl) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
    if (fileInput) fileInput.value = "";
    if (attachThumb) attachThumb.replaceChildren();
    if (attachPreview) attachPreview.hidden = true;
    if (attachName) attachName.textContent = "";
  }

  function syncPanelBindUi() {
    const canBind = scope === "page" && activePanelIndex !== null;
    if (panelBindRow) panelBindRow.hidden = !canBind;
    if (!canBind || !panelToggleBtn || !panelToggleLabel) return;
    const humanIdx = activePanelIndex + 1;
    panelToggleBtn.classList.toggle("is-active", bindToActivePanel);
    panelToggleBtn.setAttribute("aria-pressed", bindToActivePanel ? "true" : "false");
    panelToggleLabel.textContent = bindToActivePanel
      ? `К кадру ${humanIdx} · нажать, чтобы ко всей стр.`
      : `Ко всей стр. · привязать к кадру ${humanIdx}`;
  }

  function updateCountersFromCache() {
    const chCount = Number(pageCountsCache["0"] || 0);
    const pgCount = Number(pageCountsCache[String(currentPage)] || 0);
    if (pageTabLabel) pageTabLabel.textContent = `К стр. ${currentPage}`;
    if (pageCountEl) pageCountEl.textContent = String(pgCount);
    if (chapterCountEl) chapterCountEl.textContent = String(chCount);
    if (badgeEl) badgeEl.textContent = String(pgCount + chCount);
  }

  function formatExactDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "short",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function formatRelativeDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    const diffSec = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000));
    if (diffSec < 60) return "только что";
    const mins = Math.floor(diffSec / 60);
    if (mins < 60) return `${mins} мин назад`;
    const hours = Math.floor(mins / 60);
    if (hours < 24) return `${hours} ${pluralRu(hours, "час", "часа", "часов")} назад`;
    const days = Math.floor(hours / 24);
    if (days < 7) return `${days} ${pluralRu(days, "день", "дня", "дней")} назад`;
    const weeks = Math.floor(days / 7);
    if (days < 30) return `${weeks} ${pluralRu(weeks, "неделю", "недели", "недель")} назад`;
    const months = Math.floor(days / 30);
    if (months < 12) return `${months} ${pluralRu(months, "месяц", "месяца", "месяцев")} назад`;
    const years = Math.floor(days / 365);
    return `${years} ${pluralRu(years, "год", "года", "лет")} назад`;
  }

  function countDescendants(comment) {
    if (!Array.isArray(comment.replies) || !comment.replies.length) return 0;
    return comment.replies.reduce((acc, child) => acc + 1 + countDescendants(child), 0);
  }

  function makeSvgIcon(pathD, { size = 15, filled = false } = {}) {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", String(size));
    svg.setAttribute("height", String(size));
    svg.setAttribute("fill", filled ? "currentColor" : "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "1.9");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");
    const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
    path.setAttribute("d", pathD);
    svg.appendChild(path);
    return svg;
  }

  function makeKebabIcon() {
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("width", "16");
    svg.setAttribute("height", "16");
    svg.setAttribute("fill", "currentColor");
    svg.setAttribute("aria-hidden", "true");
    [5, 12, 19].forEach((cy) => {
      const c = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      c.setAttribute("cx", "12");
      c.setAttribute("cy", String(cy));
      c.setAttribute("r", "1.7");
      svg.appendChild(c);
    });
    return svg;
  }

  let activeMenu = null;
  function closeActiveMenu() {
    if (!activeMenu) return;
    activeMenu.pop.hidden = true;
    activeMenu.trigger.setAttribute("aria-expanded", "false");
    activeMenu.wrap.classList.remove("is-open");
    activeMenu = null;
  }

  document.addEventListener("click", (event) => {
    if (activeMenu && !activeMenu.wrap.contains(event.target)) closeActiveMenu();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && activeMenu) {
      const trigger = activeMenu.trigger;
      closeActiveMenu();
      trigger.focus();
    }
  });

  function buildKebabMenu(items) {
    if (!items.length) return null;
    const wrap = document.createElement("div");
    wrap.className = "an-c-menu";

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "an-c-menu__trigger";
    trigger.setAttribute("aria-label", "Действия с комментарием");
    trigger.setAttribute("aria-haspopup", "menu");
    trigger.setAttribute("aria-expanded", "false");
    trigger.appendChild(makeKebabIcon());

    const pop = document.createElement("div");
    pop.className = "an-c-menu__pop";
    pop.setAttribute("role", "menu");
    pop.hidden = true;

    items.forEach((entry) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `an-c-menu__item${entry.danger ? " an-c-menu__item--danger" : ""}`;
      btn.setAttribute("role", "menuitem");
      btn.textContent = entry.label;
      if (entry.reportId) {
        btn.dataset.reportTrigger = "";
        btn.dataset.reportTarget = "manga_comment";
        btn.dataset.reportId = String(entry.reportId);
      }
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        closeActiveMenu();
        entry.onClick?.(btn);
      });
      pop.appendChild(btn);
    });

    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = pop.hidden;
      closeActiveMenu();
      if (willOpen) {
        pop.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        wrap.classList.add("is-open");
        activeMenu = { wrap, trigger, pop };
      }
    });

    wrap.append(trigger, pop);
    return wrap;
  }

  function createAvatarEl(avatarUrl, initials, { small = false, userId = null } = {}) {
    const el = document.createElement(userId ? "a" : "span");
    el.className = `an-c-avatar${small ? " an-c-avatar--sm" : ""}`;
    if (userId) {
      el.href = `/profile/${userId}`;
      el.setAttribute("aria-hidden", "true");
      el.tabIndex = -1;
    } else {
      el.setAttribute("aria-hidden", "true");
    }
    if (avatarUrl) {
      const img = document.createElement("img");
      img.src = avatarUrl;
      img.alt = "";
      img.loading = "lazy";
      el.appendChild(img);
    } else {
      el.textContent = initials || "?";
    }
    return el;
  }

  function buildPanelReferenceChip(comment) {
    if (comment.page_number <= 0 || comment.panel_index === null || comment.panel_index === undefined) {
      return null;
    }
    const pIdx = Number(comment.panel_index);
    if (!Number.isInteger(pIdx) || pIdx < 0) return null;

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "mg-c-panel-badge hm-num";
    btn.dataset.role = "mc-panel-jump";
    btn.title = `Перейти к стр. ${comment.page_number}, кадр ${pIdx + 1}`;

    // Render cropped panel thumbnail if reader knows this page's panel bbox
    const pageInfo = readerRoot._mangaReader?.getPageInfo?.(comment.page_number);
    const bbox = Array.isArray(pageInfo?.panels) ? pageInfo.panels[pIdx] : null;
    if (pageInfo?.url && Array.isArray(bbox) && bbox.length === 4) {
      const [rx, ry, rw, rh] = bbox;
      const thumb = document.createElement("span");
      thumb.className = "mg-c-panel-thumb";
      const img = document.createElement("img");
      img.src = pageInfo.url;
      img.alt = "";
      img.loading = "lazy";
      const safeW = Math.max(0.08, rw);
      const safeH = Math.max(0.08, rh);
      img.style.width = `${(100 / safeW).toFixed(1)}%`;
      img.style.height = `${(100 / safeH).toFixed(1)}%`;
      img.style.left = `${((-rx / safeW) * 100).toFixed(1)}%`;
      img.style.top = `${((-ry / safeH) * 100).toFixed(1)}%`;
      thumb.appendChild(img);
      btn.appendChild(thumb);
    }

    const label = document.createElement("span");
    label.textContent = `Стр. ${comment.page_number} · Кадр ${pIdx + 1}`;
    btn.appendChild(label);

    btn.addEventListener("click", () => {
      window.bottomSheet?.close?.();
      readerRoot._mangaReader?.jumpToPanel?.(comment.page_number, pIdx);
    });
    return btn;
  }

  function commentsBaseUrl() {
    return `/manga/${encodeURIComponent(currentSlug)}/chapters/${encodeURIComponent(currentVol)}/${encodeURIComponent(currentNum)}/comments`;
  }

  function openInlineReply(mainCol, comment, rootId) {
    const existing = mainCol.querySelector(":scope > .an-c-inline-reply");
    if (existing) {
      existing.querySelector("textarea")?.focus();
      return;
    }

    const replyForm = document.createElement("form");
    replyForm.className = "an-c-inline-reply";
    replyForm.noValidate = true;

    replyForm.appendChild(createAvatarEl(viewerAvatar, viewerInitials, { small: true }));

    const rMain = document.createElement("div");
    rMain.className = "an-c-inline-reply__main";

    const textarea = document.createElement("textarea");
    textarea.className = "an-c-yt-input";
    textarea.rows = 1;
    textarea.maxLength = 2000;
    textarea.placeholder = `Ответить ${comment.author}…`;
    textarea.setAttribute("aria-label", `Ответ для ${comment.author}`);
    textarea.addEventListener("input", () => autoResize(textarea));
    rMain.appendChild(textarea);

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;
    rMain.appendChild(err);

    const foot = document.createElement("div");
    foot.className = "an-c-inline-reply__foot";

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "an-c-cancel-btn";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => replyForm.remove());

    const send = document.createElement("button");
    send.type = "submit";
    send.className = "an-c-submit-btn";
    send.textContent = "Ответить";

    foot.append(cancel, send);
    rMain.appendChild(foot);
    replyForm.appendChild(rMain);

    replyForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = textarea.value.trim();
      if (!body) {
        err.textContent = "Напишите текст ответа";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      send.disabled = true;
      const fd = new FormData();
      fd.set("page_number", String(scope === "page" ? currentPage : 0));
      fd.set("body", body);
      fd.set("parent_comment_id", String(comment.id));
      try {
        const res = await fetch(commentsBaseUrl(), { method: "POST", body: fd });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось отправить ответ";
          err.hidden = false;
          return;
        }
        expandedThreads.add(rootId);
        replyForm.remove();
        await loadComments();
      } catch (_err) {
        err.textContent = "Сетевая ошибка — попробуйте ещё раз";
        err.hidden = false;
      } finally {
        send.disabled = false;
      }
    });

    const actions = mainCol.querySelector(":scope > .an-c-actions");
    if (actions) actions.after(replyForm);
    else mainCol.appendChild(replyForm);
    textarea.focus();
  }

  function openInlineEdit(mainCol, bodyWrap, comment) {
    if (mainCol.querySelector(":scope > .an-c-edit-form")) return;
    const editForm = document.createElement("form");
    editForm.className = "an-c-edit-form";

    const textarea = document.createElement("textarea");
    textarea.className = "an-c-yt-input";
    textarea.rows = 2;
    textarea.maxLength = 2000;
    textarea.value = comment.body_raw ?? comment.body ?? "";
    textarea.addEventListener("input", () => autoResize(textarea));
    editForm.appendChild(textarea);

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;
    editForm.appendChild(err);

    const row = document.createElement("div");
    row.className = "an-c-edit-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "an-c-cancel-btn";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => {
      editForm.remove();
      bodyWrap.hidden = false;
    });
    const save = document.createElement("button");
    save.type = "submit";
    save.className = "an-c-submit-btn";
    save.textContent = "Сохранить";
    row.append(cancel, save);
    editForm.appendChild(row);

    editForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      save.disabled = true;
      err.hidden = true;
      try {
        const res = await fetch(
          `/manga/${encodeURIComponent(currentSlug)}/comments/${comment.id}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ body: textarea.value }),
          }
        );
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось сохранить изменения";
          err.hidden = false;
          return;
        }
        await loadComments();
      } finally {
        save.disabled = false;
      }
    });

    bodyWrap.hidden = true;
    bodyWrap.after(editForm);
    autoResize(textarea);
    textarea.focus();
  }

  function renderCommentNode(comment, depth = 0, rootId = comment.id) {
    const item = document.createElement("article");
    item.className = `an-c-item${depth > 0 ? " an-c-item--reply" : ""}`;
    item.dataset.commentId = String(comment.id);

    item.appendChild(
      createAvatarEl(comment.avatar_url, comment.avatar_initials, {
        small: depth > 0,
        userId: comment.user_id,
      })
    );

    const mainCol = document.createElement("div");
    mainCol.className = "an-c-main";

    const head = document.createElement("header");
    head.className = "an-c-item__head";

    const who = document.createElement("div");
    who.className = "an-c-item__who";

    const author = document.createElement("a");
    author.className = "an-c-author";
    author.href = `/profile/${comment.user_id}`;
    author.textContent = comment.author;
    who.appendChild(author);

    const time = document.createElement("time");
    time.className = "an-c-time hm-num";
    time.dateTime = comment.created_at || "";
    time.title = formatExactDate(comment.created_at);
    time.textContent = formatRelativeDate(comment.created_at);
    who.appendChild(time);

    if (comment.updated_at && !comment.is_deleted) {
      const edited = document.createElement("span");
      edited.className = "an-c-edited";
      edited.textContent = "(изменено)";
      who.appendChild(edited);
    }
    if (comment.is_hidden && comment.is_owner) {
      const hiddenMark = document.createElement("span");
      hiddenMark.className = "an-c-hidden-badge";
      hiddenMark.textContent = "скрыт модератором";
      who.appendChild(hiddenMark);
    }
    head.appendChild(who);
    mainCol.appendChild(head);

    if (!comment.is_deleted && !comment.is_hidden) {
      const panelChip = buildPanelReferenceChip(comment);
      if (panelChip) mainCol.appendChild(panelChip);
    }

    const bodyWrap = document.createElement("div");
    bodyWrap.className = "an-c-body";
    if (comment.is_deleted) {
      const p = document.createElement("p");
      p.className = "an-c-placeholder";
      p.textContent = "Комментарий удалён";
      bodyWrap.appendChild(p);
    } else if (comment.is_hidden && !comment.is_owner) {
      const p = document.createElement("p");
      p.className = "an-c-placeholder";
      p.textContent = "Комментарий скрыт модератором";
      bodyWrap.appendChild(p);
    } else {
      if (comment.body_html) bodyWrap.innerHTML = comment.body_html;
      if (comment.attachment_url) {
        const media = document.createElement("div");
        media.className = "an-c-media";
        if (comment.attachment_kind === "video" || comment.attachment_kind === "gif") {
          const video = document.createElement("video");
          video.src = comment.attachment_url;
          video.autoplay = true;
          video.loop = true;
          video.muted = true;
          video.playsInline = true;
          if (comment.attachment_kind === "video") video.controls = true;
          media.appendChild(video);
        } else {
          const img = document.createElement("img");
          img.src = comment.attachment_url;
          img.alt = "Вложение к комментарию";
          img.loading = "lazy";
          media.appendChild(img);
        }
        bodyWrap.appendChild(media);
      }
    }
    mainCol.appendChild(bodyWrap);

    // Kebab menu (⋮)
    if (!comment.is_deleted && !comment.is_hidden) {
      const menuItems = [];
      if (comment.can_edit) {
        menuItems.push({
          label: "Изменить",
          onClick: () => openInlineEdit(mainCol, bodyWrap, comment),
        });
      }
      if (comment.can_delete) {
        menuItems.push({
          label: "Удалить",
          danger: true,
          onClick: async () => {
            const res = await fetch(
              `/manga/${encodeURIComponent(currentSlug)}/comments/${comment.id}`,
              { method: "DELETE" }
            );
            if (res.ok) await loadComments();
          },
        });
      }
      if (comment.can_report) {
        menuItems.push({
          label: "Пожаловаться",
          reportId: comment.id,
          onClick: (openerBtn) => {
            window.reportForm?.open({
              targetType: "manga_comment",
              targetId: String(comment.id),
              opener: openerBtn,
            });
          },
        });
      }
      const menuEl = buildKebabMenu(menuItems);
      if (menuEl) head.appendChild(menuEl);
    }

    if (!comment.is_deleted && !comment.is_hidden) {
      const actions = document.createElement("div");
      actions.className = "an-c-actions";

      let likes = Number(comment.likes || 0);
      let dislikes = Number(comment.dislikes || 0);
      let myReaction = comment.my_reaction ?? null;

      const likeBtn = document.createElement("button");
      likeBtn.type = "button";
      likeBtn.className = "an-c-vote an-c-vote--like";
      likeBtn.setAttribute("aria-label", "Нравится");
      const likeCount = document.createElement("span");
      likeCount.className = "hm-num";

      const dislikeBtn = document.createElement("button");
      dislikeBtn.type = "button";
      dislikeBtn.className = "an-c-vote an-c-vote--dislike";
      dislikeBtn.setAttribute("aria-label", "Не нравится");
      const dislikeCount = document.createElement("span");
      dislikeCount.className = "hm-num";

      function syncVotes() {
        likeBtn.replaceChildren(
          makeSvgIcon(THUMB_UP_PATH, { size: 15, filled: myReaction === 1 }),
          likeCount
        );
        likeCount.textContent = likes > 0 ? String(likes) : "";
        likeBtn.classList.toggle("is-active", myReaction === 1);
        likeBtn.setAttribute("aria-pressed", myReaction === 1 ? "true" : "false");

        dislikeBtn.replaceChildren(
          makeSvgIcon(THUMB_DOWN_PATH, { size: 15, filled: myReaction === -1 }),
          dislikeCount
        );
        dislikeCount.textContent = dislikes > 0 ? String(dislikes) : "";
        dislikeBtn.classList.toggle("is-active", myReaction === -1);
        dislikeBtn.setAttribute("aria-pressed", myReaction === -1 ? "true" : "false");
      }

      async function sendVote(value) {
        if (!isAuthenticated) {
          window.location.href = "/login";
          return;
        }
        likeBtn.disabled = true;
        dislikeBtn.disabled = true;
        try {
          const res = await fetch(
            `/manga/${encodeURIComponent(currentSlug)}/comments/${comment.id}/reaction`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ value }),
            }
          );
          if (res.status === 401) {
            window.location.href = "/login";
            return;
          }
          if (res.ok) {
            const data = await res.json();
            likes = Number(data.likes || 0);
            dislikes = Number(data.dislikes || 0);
            myReaction = data.my_reaction ?? null;
            syncVotes();
          }
        } finally {
          likeBtn.disabled = false;
          dislikeBtn.disabled = false;
        }
      }

      syncVotes();
      likeBtn.addEventListener("click", () => sendVote(1));
      dislikeBtn.addEventListener("click", () => sendVote(-1));
      actions.append(likeBtn, dislikeBtn);

      if (isAuthenticated && isEmailVerified) {
        const replyBtn = document.createElement("button");
        replyBtn.type = "button";
        replyBtn.className = "an-c-action";
        replyBtn.textContent = "Ответить";
        replyBtn.addEventListener("click", () => openInlineReply(mainCol, comment, rootId));
        actions.appendChild(replyBtn);
      }

      mainCol.appendChild(actions);
    }

    if (Array.isArray(comment.replies) && comment.replies.length) {
      const repliesWrap = document.createElement("div");
      repliesWrap.className = "an-c-replies";
      comment.replies.forEach((child) => {
        repliesWrap.appendChild(renderCommentNode(child, depth + 1, rootId));
      });

      if (depth === 0) {
        const totalReplies = countDescendants(comment);
        const isOpen = expandedThreads.has(comment.id);
        repliesWrap.hidden = !isOpen;

        const toggleBtn = document.createElement("button");
        toggleBtn.type = "button";
        toggleBtn.className = "an-c-replies-toggle";
        toggleBtn.setAttribute("aria-expanded", isOpen ? "true" : "false");

        const labelSpan = document.createElement("span");
        const syncToggle = (open) => {
          toggleBtn.setAttribute("aria-expanded", open ? "true" : "false");
          labelSpan.textContent = open
            ? "Скрыть ответы"
            : `${totalReplies} ${pluralRu(totalReplies, "ответ", "ответа", "ответов")}`;
        };
        toggleBtn.append(makeSvgIcon(CHEVRON_DOWN_PATH, { size: 15 }), labelSpan);
        syncToggle(isOpen);

        toggleBtn.addEventListener("click", () => {
          const nextOpen = repliesWrap.hidden;
          repliesWrap.hidden = !nextOpen;
          if (nextOpen) expandedThreads.add(comment.id);
          else expandedThreads.delete(comment.id);
          syncToggle(nextOpen);
        });
        mainCol.append(toggleBtn, repliesWrap);
      } else {
        mainCol.appendChild(repliesWrap);
      }
    }

    item.appendChild(mainCol);
    return item;
  }

  async function loadComments({ countsOnly = false } = {}) {
    const targetPage = scope === "page" ? currentPage : 0;
    try {
      const res = await fetch(
        `${commentsBaseUrl()}?page_number=${targetPage}&sort=${encodeURIComponent(currentSort)}`,
        { headers: { Accept: "application/json" } }
      );
      if (!res.ok) return;
      const data = await res.json();
      pageCountsCache = data.page_counts || {};
      updateCountersFromCache();
      if (countsOnly || !listEl) return;
      listEl.replaceChildren();
      if (!data.comments || !data.comments.length) {
        const empty = document.createElement("p");
        empty.className = "an-c-status";
        empty.textContent =
          scope === "page"
            ? `На странице ${currentPage} пока нет комментариев.`
            : "К этой главе пока нет комментариев.";
        listEl.appendChild(empty);
        return;
      }
      data.comments.forEach((c) => listEl.appendChild(renderCommentNode(c, 0, c.id)));
    } catch (_err) {
      if (!countsOnly && listEl) {
        listEl.innerHTML = '<p class="an-c-status">Не удалось загрузить комментарии.</p>';
      }
    }
  }

  tabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      scope = tab.dataset.scope === "chapter" ? "chapter" : "page";
      tabs.forEach((b) => {
        const active = b.dataset.scope === scope;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", active ? "true" : "false");
      });
      clearReply();
      syncPanelBindUi();
      loadComments();
    });
  });

  sortBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextSort = btn.dataset.sort === "newest" ? "newest" : "popular";
      if (nextSort === currentSort) return;
      currentSort = nextSort;
      sortBtns.forEach((b) => {
        const active = b.dataset.sort === currentSort;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
      loadComments();
    });
  });

  if (panelToggleBtn) {
    panelToggleBtn.addEventListener("click", () => {
      bindToActivePanel = !bindToActivePanel;
      syncPanelBindUi();
    });
  }

  if (replyCancel) replyCancel.addEventListener("click", clearReply);
  if (attachClear) attachClear.addEventListener("click", clearAttachment);

  if (input) {
    input.addEventListener("focus", () => {
      if (composerFoot) composerFoot.hidden = false;
    });
    input.addEventListener("input", () => {
      autoResize(input);
      if (composerFoot) composerFoot.hidden = false;
    });
  }

  if (cancelBtn) {
    cancelBtn.addEventListener("click", () => {
      if (input) {
        input.value = "";
        input.style.height = "";
      }
      showError("");
      clearReply();
      clearAttachment();
      if (composerFoot) composerFoot.hidden = true;
    });
  }

  if (fileInput) {
    fileInput.addEventListener("change", () => {
      const f = fileInput.files?.[0];
      if (!f) {
        clearAttachment();
        return;
      }
      if (previewObjectUrl) URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = URL.createObjectURL(f);
      if (attachThumb) {
        attachThumb.replaceChildren();
        if (f.type.startsWith("image/")) {
          const img = document.createElement("img");
          img.src = previewObjectUrl;
          img.alt = "";
          attachThumb.appendChild(img);
        }
      }
      if (attachName) attachName.textContent = f.name;
      if (attachPreview) attachPreview.hidden = false;
      if (composerFoot) composerFoot.hidden = false;
    });
  }

  if (form) {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      showError("");
      const body = input ? input.value.trim() : "";
      const file = fileInput?.files?.[0] || null;
      if (!body && !file) {
        showError("Напишите текст или прикрепите файл");
        return;
      }

      const fd = new FormData();
      fd.set("page_number", String(scope === "page" ? currentPage : 0));
      if (scope === "page" && bindToActivePanel && activePanelIndex !== null) {
        fd.set("panel_index", String(activePanelIndex));
      }
      fd.set("body", body);
      if (replyParentId !== null) fd.set("parent_comment_id", String(replyParentId));
      if (file) fd.set("attachment", file);

      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await fetch(commentsBaseUrl(), { method: "POST", body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          showError(data.detail || "Не удалось отправить комментарий");
          return;
        }
        if (input) {
          input.value = "";
          input.style.height = "";
        }
        clearReply();
        clearAttachment();
        if (composerFoot) composerFoot.hidden = true;
        loadComments();
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  function syncStateFromReader(detail) {
    if (!detail) return;
    const prevPanel = activePanelIndex;
    activePanelIndex =
      typeof detail.panelIndex === "number" && detail.panelIndex >= 0
        ? detail.panelIndex
        : null;
    if (activePanelIndex !== null && prevPanel !== activePanelIndex) {
      bindToActivePanel = true;
    }
    syncPanelBindUi();
  }

  function openCommentsSheet() {
    if (!window.bottomSheet) return;
    const state = readerRoot._mangaReader?.getState?.();
    if (state) syncStateFromReader(state);
    sheetOpen = true;
    window.bottomSheet.open({
      title: "Комментарии",
      content: sheetContent,
      opener: triggerBtn,
      onClose: () => {
        sheetOpen = false;
        closeActiveMenu();
      },
    });
    loadComments();
  }

  triggerBtn.addEventListener("click", openCommentsSheet);

  readerRoot.addEventListener("mg:pagechange", (event) => {
    const d = event.detail;
    if (!d) return;
    const chapterChanged = d.volume !== currentVol || d.number !== currentNum;
    currentSlug = d.slugUrl || currentSlug;
    currentVol = d.volume || currentVol;
    currentNum = d.number || currentNum;
    currentPage = Math.max(1, Number(d.page) || 1);
    syncStateFromReader(d);
    updateCountersFromCache();
    if (chapterChanged) {
      loadComments({ countsOnly: !sheetOpen });
    } else if (sheetOpen && scope === "page") {
      loadComments();
    }
  });

  readerRoot.addEventListener("mg:panelchange", (event) => {
    syncStateFromReader(event.detail);
  });

  document.addEventListener("keydown", (event) => {
    const target = event.target;
    if (
      target instanceof HTMLElement &&
      (target.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName))
    ) {
      return;
    }
    if (!event.ctrlKey && !event.metaKey && !event.altKey && event.key.toLowerCase() === "c") {
      event.preventDefault();
      openCommentsSheet();
    }
  });

  loadComments({ countsOnly: true });
})();
