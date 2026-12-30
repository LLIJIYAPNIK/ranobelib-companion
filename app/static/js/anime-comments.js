"use strict";

(() => {
  const root = document.querySelector('[data-role="anime-comments"]');
  if (!root) return;

  const alias = root.dataset.releaseAlias || "";
  const episodeId = root.dataset.episodeId || "";
  const isAuthenticated = root.dataset.authenticated === "1";
  const isEmailVerified = root.dataset.emailVerified === "1";
  const viewerAvatar = root.dataset.viewerAvatar || "";
  const viewerInitials = root.dataset.viewerInitials || "?";
  if (!alias) return;

  const sortBtns = Array.from(root.querySelectorAll('[data-role="ac-sort-btn"]'));
  const totalHeadingEl = root.querySelector('[data-role="ac-total-heading"]');
  const listEl = root.querySelector('[data-role="ac-list"]');
  const form = root.querySelector('[data-role="ac-form"]');
  const input = root.querySelector('[data-role="ac-input"]');
  const composerFoot = root.querySelector('[data-role="ac-composer-foot"]');
  const cancelBtn = root.querySelector('[data-role="ac-cancel"]');
  const fileInput = root.querySelector('[data-role="ac-file"]');
  const submitBtn = root.querySelector('[data-role="ac-submit"]');
  const errorEl = root.querySelector('[data-role="ac-error"]');
  const replyingBar = root.querySelector('[data-role="ac-replying"]');
  const replyingLabel = root.querySelector('[data-role="ac-replying-label"]');
  const replyCancel = root.querySelector('[data-role="ac-reply-cancel"]');
  const previewBox = root.querySelector('[data-role="ac-attach-preview"]');
  const previewThumb = root.querySelector('[data-role="ac-attach-thumb"]');
  const previewName = root.querySelector('[data-role="ac-attach-name"]');
  const previewClear = root.querySelector('[data-role="ac-attach-clear"]');
  const teaserBtn = document.querySelector('[data-role="ac-teaser"]');
  const teaserCountEl = document.querySelector('[data-role="ac-teaser-count"]');
  const teaserAvatarEl = document.querySelector('[data-role="ac-teaser-avatar"]');
  const teaserTextEl = document.querySelector('[data-role="ac-teaser-text"]');
  const sheetHead = root.querySelector('[data-role="ac-sheet-head"]');
  const sheetCloseBtn = root.querySelector('[data-role="ac-sheet-close"]');
  const feedReviewsSlot = document.querySelector('[data-role="an-feed-reviews"]');
  const feedReviewsCountEl = document.querySelector('[data-role="an-feed-reviews-count"]');
  const sheetMedia = window.matchMedia("(max-width: 1159px)");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  let sheetOpen = false;
  let sheetClosing = false;

  const currentScope = episodeId ? "episode" : "release";
  let currentSort = "popular";
  let replyParentId = null;
  let previewObjectUrl = null;
  let reviewComposerOpen = false;
  const expandedThreads = new Set();
  const expandedReviewReplies = new Set();

  const TIMESTAMP_RE = /\b(?:(\d{1,2}):)?([0-5]?\d):([0-5]\d)\b/g;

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
    errorEl.textContent = msg;
    errorEl.hidden = !msg;
  }

  function clearReply() {
    replyParentId = null;
    if (replyingBar) replyingBar.hidden = true;
    if (replyingLabel) replyingLabel.textContent = "";
  }

  function clearAttachment() {
    if (previewObjectUrl) {
      URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = null;
    }
    if (fileInput) fileInput.value = "";
    if (previewThumb) previewThumb.replaceChildren();
    if (previewName) previewName.textContent = "";
    if (previewBox) previewBox.hidden = true;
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
    let total = 0;
    comment.replies.forEach((child) => {
      total += 1 + countDescendants(child);
    });
    return total;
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

  function linkifyTimestamps(container) {
    const stage = document.querySelector('[data-role="anime-player-stage"]');
    if (!stage) return;
    const maxDur = Number(stage.dataset.episodeDuration || "0") || 0;

    const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT);
    const textNodes = [];
    let current = walker.nextNode();
    while (current) {
      const parent = current.parentElement;
      if (parent && !parent.closest("a, code, pre, button")) {
        if (TIMESTAMP_RE.test(current.nodeValue || "")) {
          textNodes.push(current);
        }
        TIMESTAMP_RE.lastIndex = 0;
      }
      current = walker.nextNode();
    }

    textNodes.forEach((node) => {
      const text = node.nodeValue || "";
      TIMESTAMP_RE.lastIndex = 0;
      const frag = document.createDocumentFragment();
      let lastIndex = 0;
      let match = TIMESTAMP_RE.exec(text);
      while (match) {
        const [full, hStr, mStr, sStr] = match;
        const hours = hStr ? Number(hStr) : 0;
        const mins = Number(mStr);
        const secs = Number(sStr);
        const totalSec = hours * 3600 + mins * 60 + secs;
        // Skip implausible timestamps past video duration + tolerance (if duration known).
        const plausible = !maxDur || totalSec <= maxDur + 120;
        if (plausible) {
          if (match.index > lastIndex) {
            frag.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
          }
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "an-c-ts hm-num";
          btn.dataset.seekSeconds = String(totalSec);
          btn.textContent = full;
          btn.title = `Перейти к ${full}`;
          btn.addEventListener("click", () => {
            const playerStage = document.querySelector('[data-role="anime-player-stage"]');
            playerStage?._animePlayer?.seekTo(totalSec, { play: true, announce: true });
            const rect = playerStage?.getBoundingClientRect();
            if (rect && (rect.top < 0 || rect.top > window.innerHeight * 0.5)) {
              playerStage.scrollIntoView({ behavior: "smooth", block: "center" });
            }
          });
          frag.appendChild(btn);
          lastIndex = match.index + full.length;
        }
        match = TIMESTAMP_RE.exec(text);
      }
      if (lastIndex > 0) {
        if (lastIndex < text.length) {
          frag.appendChild(document.createTextNode(text.slice(lastIndex)));
        }
        node.replaceWith(frag);
      }
    });
  }

  function renderAttachment(comment) {
    if (!comment.attachment_url) return null;
    const wrap = document.createElement("div");
    wrap.className = "an-c-media";
    if (comment.attachment_kind === "gif") {
      const video = document.createElement("video");
      video.src = comment.attachment_url;
      video.autoplay = true;
      video.loop = true;
      video.muted = true;
      video.playsInline = true;
      wrap.appendChild(video);
    } else if (comment.attachment_kind === "video") {
      const video = document.createElement("video");
      video.src = comment.attachment_url;
      video.controls = true;
      video.playsInline = true;
      wrap.appendChild(video);
    } else {
      const img = document.createElement("img");
      img.src = comment.attachment_url;
      img.alt = "Вложение к комментарию";
      img.loading = "lazy";
      wrap.appendChild(img);
    }
    return wrap;
  }

  function makeSvgIcon(pathD, { size = 16, filled = false } = {}) {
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

  const THUMB_UP_PATH =
    "M7 10v10M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z";
  const THUMB_DOWN_PATH =
    "M17 14V4M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z";
  const CHEVRON_DOWN_PATH = "m6 9 6 6 6-6";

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

  let activeKebabMenu = null;
  function closeActiveKebabMenu() {
    if (!activeKebabMenu) return;
    activeKebabMenu.pop.hidden = true;
    activeKebabMenu.trigger.setAttribute("aria-expanded", "false");
    activeKebabMenu.wrap.classList.remove("is-open");
    activeKebabMenu = null;
  }

  document.addEventListener("click", (event) => {
    if (activeKebabMenu && !activeKebabMenu.wrap.contains(event.target)) {
      closeActiveKebabMenu();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && activeKebabMenu) {
      const trigger = activeKebabMenu.trigger;
      closeActiveKebabMenu();
      trigger.focus();
    }
  });

  function buildCommentKebabMenu(items) {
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
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        closeActiveKebabMenu();
        entry.onClick(btn);
      });
      pop.appendChild(btn);
    });

    trigger.addEventListener("click", (e) => {
      e.stopPropagation();
      const willOpen = pop.hidden;
      closeActiveKebabMenu();
      if (willOpen) {
        pop.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        wrap.classList.add("is-open");
        activeKebabMenu = { wrap, trigger, pop };
      }
    });

    wrap.append(trigger, pop);
    return wrap;
  }

  function openInlineReply(mainCol, comment, rootId, { scope = currentScope, onReload = loadComments } = {}) {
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

    replyForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const body = textarea.value.trim();
      if (!body) {
        err.textContent = "Напишите текст ответа";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      send.disabled = true;
      const fd = new FormData();
      fd.set("scope", scope);
      if (scope === "episode" && episodeId) fd.set("episode_id", episodeId);
      fd.set("body", body);
      fd.set("parent_comment_id", String(comment.id));
      try {
        const res = await fetch(`/anime/${encodeURIComponent(alias)}/comments`, {
          method: "POST",
          body: fd,
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось отправить ответ";
          err.hidden = false;
          return;
        }
        expandedThreads.add(rootId);
        replyForm.remove();
        await onReload();
      } catch (_e) {
        err.textContent = "Сетевая ошибка — попробуйте ещё раз";
        err.hidden = false;
      } finally {
        send.disabled = false;
      }
    });

    const actions = mainCol.querySelector(":scope > .an-c-actions");
    if (actions) {
      actions.after(replyForm);
    } else {
      mainCol.appendChild(replyForm);
    }
    textarea.focus();
  }

  function renderCommentNode(comment, depth = 0, rootId = comment.id, opts = {}) {
    const nodeScope = opts.scope || currentScope;
    const onReload = opts.onReload || loadComments;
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

    const authorLink = document.createElement("a");
    authorLink.className = "an-c-author";
    authorLink.href = `/profile/${comment.user_id}`;
    authorLink.textContent = comment.author;
    who.appendChild(authorLink);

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
      if (comment.body_html) {
        // body_html is double-sanitized server-side via markdown_render.render_comment_body.
        bodyWrap.innerHTML = comment.body_html;
        linkifyTimestamps(bodyWrap);
      }
      const media = renderAttachment(comment);
      if (media) bodyWrap.appendChild(media);
    }
    mainCol.appendChild(bodyWrap);

    // Kebab menu (⋮) in top-right of header: Изменить / Удалить / Пожаловаться
    if (!comment.is_deleted && !comment.is_hidden) {
      const menuItems = [];
      if (comment.is_owner) {
        menuItems.push({
          label: "Изменить",
          onClick: () => openInlineEdit(mainCol, bodyWrap, comment, onReload),
        });
        menuItems.push({
          label: "Удалить",
          danger: true,
          onClick: async () => {
            const res = await fetch(
              `/anime/${encodeURIComponent(alias)}/comments/${comment.id}`,
              { method: "DELETE" }
            );
            if (res.ok) await onReload();
          },
        });
      } else if (isAuthenticated && isEmailVerified) {
        menuItems.push({
          label: "Пожаловаться",
          onClick: (openerBtn) => {
            window.reportForm?.open({
              targetType: "anime_comment",
              targetId: String(comment.id),
              opener: openerBtn,
            });
          },
        });
      }
      const menuEl = buildCommentKebabMenu(menuItems);
      if (menuEl) head.appendChild(menuEl);
    }

    // Long comment collapse ("Читать дальше" like YouTube).
    if (!comment.is_deleted && !comment.is_hidden && (bodyWrap.textContent || "").length > 360) {
      bodyWrap.classList.add("an-c-body--clamped");
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "an-c-readmore";
      moreBtn.textContent = "Читать дальше";
      moreBtn.addEventListener("click", () => {
        const clamped = bodyWrap.classList.toggle("an-c-body--clamped");
        moreBtn.textContent = clamped ? "Читать дальше" : "Свернуть";
      });
      mainCol.appendChild(moreBtn);
    }

    if (!comment.is_deleted && !(comment.is_hidden && !comment.is_owner)) {
      const actions = document.createElement("div");
      actions.className = "an-c-actions";

      let likes = Number(comment.likes || 0);
      let dislikes = Number(comment.dislikes || 0);
      let myReaction = comment.my_reaction ?? null;

      const likeBtn = document.createElement("button");
      likeBtn.type = "button";
      likeBtn.className = "an-c-vote an-c-vote--like";
      likeBtn.dataset.role = "ac-like";
      likeBtn.setAttribute("aria-label", "Нравится");

      const likeCountSpan = document.createElement("span");
      likeCountSpan.className = "hm-num";

      const dislikeBtn = document.createElement("button");
      dislikeBtn.type = "button";
      dislikeBtn.className = "an-c-vote an-c-vote--dislike";
      dislikeBtn.dataset.role = "ac-dislike";
      dislikeBtn.setAttribute("aria-label", "Не нравится");

      const dislikeCountSpan = document.createElement("span");
      dislikeCountSpan.className = "hm-num";

      function syncVotes() {
        likeBtn.replaceChildren(
          makeSvgIcon(THUMB_UP_PATH, { size: 15, filled: myReaction === 1 }),
          likeCountSpan
        );
        likeCountSpan.textContent = likes > 0 ? String(likes) : "";
        likeBtn.classList.toggle("is-active", myReaction === 1);
        likeBtn.setAttribute("aria-pressed", myReaction === 1 ? "true" : "false");

        dislikeBtn.replaceChildren(
          makeSvgIcon(THUMB_DOWN_PATH, { size: 15, filled: myReaction === -1 }),
          dislikeCountSpan
        );
        dislikeCountSpan.textContent = dislikes > 0 ? String(dislikes) : "";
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
            `/anime/${encodeURIComponent(alias)}/comments/${comment.id}/reaction`,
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

      if (!comment.is_hidden) {
        syncVotes();
        likeBtn.addEventListener("click", () => sendVote(1));
        dislikeBtn.addEventListener("click", () => sendVote(-1));
        actions.append(likeBtn, dislikeBtn);
      }

      if (isAuthenticated && isEmailVerified && !comment.is_hidden) {
        const replyBtn = document.createElement("button");
        replyBtn.type = "button";
        replyBtn.className = "an-c-action";
        replyBtn.textContent = "Ответить";
        replyBtn.addEventListener("click", () =>
          openInlineReply(mainCol, comment, rootId, { scope: nodeScope, onReload })
        );
        actions.appendChild(replyBtn);
      }

      if (actions.childElementCount > 0) {
        mainCol.appendChild(actions);
      }
    }

    if (Array.isArray(comment.replies) && comment.replies.length > 0) {
      const repliesWrap = document.createElement("div");
      repliesWrap.className = "an-c-replies";
      comment.replies.forEach((reply) => {
        repliesWrap.appendChild(renderCommentNode(reply, depth + 1, rootId, opts));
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

  function openInlineEdit(mainCol, bodyWrap, comment, onReload = loadComments) {
    if (mainCol.querySelector(":scope > .an-c-edit-form")) return;
    const editForm = document.createElement("form");
    editForm.className = "an-c-edit-form";

    const textarea = document.createElement("textarea");
    textarea.className = "an-c-yt-input";
    textarea.rows = 2;
    textarea.maxLength = 2000;
    textarea.value = comment.body_raw || "";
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

    editForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      save.disabled = true;
      err.hidden = true;
      try {
        const res = await fetch(
          `/anime/${encodeURIComponent(alias)}/comments/${comment.id}`,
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
        await onReload();
      } finally {
        save.disabled = false;
      }
    });

    bodyWrap.hidden = true;
    bodyWrap.after(editForm);
    autoResize(textarea);
    textarea.focus();
  }

  function updateHeadingCount(activeCount) {
    if (submitBtn) {
      submitBtn.textContent = "Оставить комментарий";
    }
    if (!totalHeadingEl) return;
    if (activeCount > 0) {
      totalHeadingEl.textContent = `${activeCount} ${pluralRu(activeCount, "комментарий", "комментария", "комментариев")}`;
    } else {
      totalHeadingEl.textContent = "Комментарии";
    }
  }

  function buildReviewComposer() {
    const wrap = document.createElement("div");
    wrap.className = "an-review-composer";
    wrap.dataset.role = "an-review-composer";

    if (!isAuthenticated) {
      const p = document.createElement("p");
      p.className = "an-c-gate";
      p.innerHTML =
        '<a class="hm-link" href="/login" data-role="auth-modal-trigger">Войдите</a>, чтобы написать рецензию.';
      wrap.appendChild(p);
      return wrap;
    }
    if (!isEmailVerified) {
      const p = document.createElement("p");
      p.className = "an-c-gate";
      p.innerHTML =
        'Подтвердите email в <a class="hm-link" href="/settings/account">настройках аккаунта</a>, чтобы публиковать рецензии.';
      wrap.appendChild(p);
      return wrap;
    }

    const rForm = document.createElement("form");
    rForm.className = "an-review-composer__form";
    rForm.noValidate = true;

    const ta = document.createElement("textarea");
    ta.className = "an-c-yt-input";
    ta.rows = 3;
    ta.maxLength = 2000;
    ta.placeholder = "Введите текст";
    ta.setAttribute("aria-label", "Текст рецензии");
    ta.addEventListener("input", () => autoResize(ta));

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;

    const foot = document.createElement("div");
    foot.className = "an-review-composer__foot";

    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "an-c-cancel-btn";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => {
      reviewComposerOpen = false;
      wrap.remove();
    });

    const submit = document.createElement("button");
    submit.type = "submit";
    submit.className = "an-c-submit-btn";
    submit.textContent = "Опубликовать";

    foot.append(cancel, submit);
    rForm.append(ta, err, foot);

    rForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      const body = ta.value.trim();
      if (!body) {
        err.textContent = "Напишите текст рецензии";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      submit.disabled = true;
      const fd = new FormData();
      fd.set("scope", "release");
      fd.set("body", body);
      try {
        const res = await fetch(`/anime/${encodeURIComponent(alias)}/comments`, {
          method: "POST",
          body: fd,
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось опубликовать рецензию";
          err.hidden = false;
          return;
        }
        reviewComposerOpen = false;
        await loadFeedReviews();
      } catch (_e) {
        err.textContent = "Сетевая ошибка — попробуйте ещё раз";
        err.hidden = false;
      } finally {
        submit.disabled = false;
      }
    });

    wrap.appendChild(rForm);
    window.requestAnimationFrame(() => ta.focus());
    return wrap;
  }

  function buildReviewPostCard(review, { compact = false } = {}) {
    const card = document.createElement("article");
    card.className = `an-review-post${compact ? " an-review-post--compact" : ""}`;
    card.dataset.reviewId = String(review.id);

    const head = document.createElement("header");
    head.className = "an-review-post__head";
    head.appendChild(
      createAvatarEl(review.avatar_url, review.avatar_initials, {
        small: true,
        userId: review.user_id,
      })
    );

    const who = document.createElement("div");
    who.className = "an-review-post__who";
    const nameRow = document.createElement("div");
    nameRow.className = "an-review-post__name-row";
    const author = document.createElement("a");
    author.className = "an-review-post__author";
    author.href = `/profile/${review.user_id}`;
    author.textContent = review.author;
    const badge = document.createElement("span");
    badge.className = "an-review-post__badge";
    badge.textContent = "Рецензия";
    nameRow.append(author, badge);
    who.appendChild(nameRow);

    const dateEl = document.createElement("time");
    dateEl.className = "an-review-post__time";
    dateEl.dateTime = review.created_at;
    dateEl.textContent = formatRelativeDate(review.created_at);
    who.appendChild(dateEl);
    head.appendChild(who);

    const body = document.createElement("div");
    body.className = "an-review-post__body";
    body.innerHTML = review.body_html || "";

    // Kebab menu (⋮) on review card
    const menuItems = [];
    if (review.is_owner) {
      menuItems.push({
        label: "Изменить",
        onClick: () => openInlineEdit(card, body, review, loadFeedReviews),
      });
      menuItems.push({
        label: "Удалить",
        danger: true,
        onClick: async () => {
          const res = await fetch(
            `/anime/${encodeURIComponent(alias)}/comments/${review.id}`,
            { method: "DELETE" }
          );
          if (res.ok) await loadFeedReviews();
        },
      });
    } else if (isAuthenticated && isEmailVerified) {
      menuItems.push({
        label: "Пожаловаться",
        onClick: (openerBtn) => {
          window.reportForm?.open({
            targetType: "anime_comment",
            targetId: String(review.id),
            opener: openerBtn,
          });
        },
      });
    }
    const menuEl = buildCommentKebabMenu(menuItems);
    if (menuEl) head.appendChild(menuEl);

    card.append(head, body);

    const plainLen = stripHtmlText(review.body_html || "").length;
    if (plainLen > 240) {
      body.classList.add("is-clamped");
      const moreBtn = document.createElement("button");
      moreBtn.type = "button";
      moreBtn.className = "an-review-post__more";
      moreBtn.textContent = "Читать полностью";
      moreBtn.addEventListener("click", () => {
        const clamped = body.classList.toggle("is-clamped");
        moreBtn.textContent = clamped ? "Читать полностью" : "Свернуть";
      });
      card.appendChild(moreBtn);
    }

    const foot = document.createElement("footer");
    foot.className = "an-review-post__foot";

    const votesWrap = document.createElement("div");
    votesWrap.className = "an-review-post__votes";

    let likes = Number(review.likes || 0);
    let dislikes = Number(review.dislikes || 0);
    let myReaction = review.my_reaction ?? null;

    const likeBtn = document.createElement("button");
    likeBtn.type = "button";
    likeBtn.className = "an-c-vote an-c-vote--like";
    likeBtn.dataset.role = "ar-like";
    likeBtn.setAttribute("aria-label", "Нравится");
    const likeCount = document.createElement("span");
    likeCount.className = "hm-num";

    const dislikeBtn = document.createElement("button");
    dislikeBtn.type = "button";
    dislikeBtn.className = "an-c-vote an-c-vote--dislike";
    dislikeBtn.dataset.role = "ar-dislike";
    dislikeBtn.setAttribute("aria-label", "Не нравится");
    const dislikeCount = document.createElement("span");
    dislikeCount.className = "hm-num";

    function syncReviewVotes() {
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

    async function voteReview(value) {
      if (!isAuthenticated) {
        window.location.href = "/login";
        return;
      }
      likeBtn.disabled = true;
      dislikeBtn.disabled = true;
      try {
        const res = await fetch(
          `/anime/${encodeURIComponent(alias)}/comments/${review.id}/reaction`,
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
          syncReviewVotes();
        }
      } finally {
        likeBtn.disabled = false;
        dislikeBtn.disabled = false;
      }
    }

    syncReviewVotes();
    likeBtn.addEventListener("click", () => voteReview(1));
    dislikeBtn.addEventListener("click", () => voteReview(-1));
    votesWrap.append(likeBtn, dislikeBtn);
    foot.appendChild(votesWrap);

    const repliesCount = countDescendants(review);
    const repliesSection = document.createElement("div");
    repliesSection.className = "an-review-post__replies";
    const repliesOpen = expandedReviewReplies.has(review.id);
    repliesSection.hidden = !repliesOpen;

    const discussBtn = document.createElement("button");
    discussBtn.type = "button";
    discussBtn.className = "an-review-post__link";
    const syncDiscussLabel = (open) => {
      if (open) {
        discussBtn.textContent = "Скрыть";
      } else if (repliesCount > 0) {
        discussBtn.textContent = `${repliesCount} ${pluralRu(repliesCount, "ответ", "ответа", "ответов")}`;
      } else {
        discussBtn.textContent = "Обсудить";
      }
    };
    syncDiscussLabel(repliesOpen);

    function populateReviewReplies() {
      repliesSection.replaceChildren();
      if (Array.isArray(review.replies) && review.replies.length) {
        review.replies.forEach((rep) => {
          repliesSection.appendChild(
            renderCommentNode(rep, 1, review.id, {
              scope: "release",
              onReload: loadFeedReviews,
            })
          );
        });
      }
      if (isAuthenticated && isEmailVerified) {
        const inlineWrap = document.createElement("div");
        inlineWrap.className = "an-review-post__reply-box";
        repliesSection.appendChild(inlineWrap);
        openInlineReply(inlineWrap, review, review.id, {
          scope: "release",
          onReload: () => {
            expandedReviewReplies.add(review.id);
            return loadFeedReviews();
          },
        });
      } else if (!repliesCount) {
        const gate = document.createElement("p");
        gate.className = "an-c-gate";
        gate.innerHTML =
          '<a class="hm-link" href="/login" data-role="auth-modal-trigger">Войдите</a>, чтобы обсуждать рецензии.';
        repliesSection.appendChild(gate);
      }
    }

    if (repliesOpen) populateReviewReplies();

    discussBtn.addEventListener("click", () => {
      const nextOpen = repliesSection.hidden;
      repliesSection.hidden = !nextOpen;
      if (nextOpen) {
        expandedReviewReplies.add(review.id);
        populateReviewReplies();
      } else {
        expandedReviewReplies.delete(review.id);
      }
      syncDiscussLabel(nextOpen);
    });
    foot.appendChild(discussBtn);

    card.append(foot, repliesSection);
    return card;
  }

  function renderFeedReviews(reviews) {
    if (!feedReviewsSlot) return;
    const valid = Array.isArray(reviews)
      ? reviews.filter((r) => !r.is_deleted && !r.is_hidden)
      : [];
    if (feedReviewsCountEl) {
      feedReviewsCountEl.textContent = String(valid.length);
      feedReviewsCountEl.hidden = valid.length === 0;
    }

    feedReviewsSlot.replaceChildren();
    feedReviewsSlot.dataset.feedHasItems = valid.length > 0 ? "1" : "0";

    const header = document.createElement("div");
    header.className = "an-feed-reviews__head";
    const label = document.createElement("h3");
    label.className = "an-feed-group__label";
    label.textContent = valid.length > 0 ? `Рецензии · ${valid.length}` : "Рецензии";
    const writeBtn = document.createElement("button");
    writeBtn.type = "button";
    writeBtn.className = "an-feed-reviews__write";
    writeBtn.textContent = "Написать";
    writeBtn.addEventListener("click", () => {
      const existing = feedReviewsSlot.querySelector('[data-role="an-review-composer"]');
      if (existing) {
        reviewComposerOpen = false;
        existing.remove();
        return;
      }
      reviewComposerOpen = true;
      // Ensure reviews section is visible if user clicked inside "Все" or "Рецензии"
      const composer = buildReviewComposer();
      header.after(composer);
    });
    header.append(label, writeBtn);
    feedReviewsSlot.appendChild(header);

    if (reviewComposerOpen) {
      feedReviewsSlot.appendChild(buildReviewComposer());
    }

    if (!valid.length) {
      const empty = document.createElement("p");
      empty.className = "an-ep-empty";
      empty.textContent = "Рецензий на этот релиз пока нет. Поделитесь впечатлениями!";
      feedReviewsSlot.appendChild(empty);
      window.dispatchEvent(new CustomEvent("wn:anime-feed-sync"));
      return;
    }

    valid.forEach((rev, idx) => {
      const card = buildReviewPostCard(rev, { compact: idx > 0 });
      if (idx > 0) card.classList.add("an-review-post--extra");
      feedReviewsSlot.appendChild(card);
    });

    if (valid.length > 1) {
      const allBtn = document.createElement("button");
      allBtn.type = "button";
      allBtn.className = "an-feed-reviews__all";
      allBtn.textContent = `Все рецензии (${valid.length})`;
      allBtn.addEventListener("click", () => {
        document.querySelector('[data-role="an-feed-chip"][data-feed-filter="reviews"]')?.click();
      });
      feedReviewsSlot.appendChild(allBtn);
    }

    window.dispatchEvent(new CustomEvent("wn:anime-feed-sync"));
  }

  async function loadFeedReviews() {
    if (!feedReviewsSlot) return;
    try {
      const res = await fetch(
        `/anime/${encodeURIComponent(alias)}/comments?scope=release&sort=popular`
      );
      if (!res.ok) return;
      const data = await res.json();
      renderFeedReviews(data.comments || []);
    } catch (_err) {
      // Graceful degradation
    }
  }

  function stripHtmlText(html) {
    if (!html) return "";
    const tmp = document.createElement("div");
    tmp.innerHTML = html;
    return (tmp.textContent || "").replace(/\s+/g, " ").trim();
  }

  function updateMobileTeaser(activeCount, comments) {
    if (teaserCountEl) {
      teaserCountEl.textContent = String(activeCount);
    }
    const lead = Array.isArray(comments)
      ? comments.find((c) => !c.is_deleted && !c.is_hidden)
      : null;
    if (teaserAvatarEl) {
      teaserAvatarEl.replaceChildren();
      const src = lead ? lead.avatar_url : viewerAvatar;
      const initials = lead ? lead.avatar_initials : viewerInitials;
      if (src) {
        const img = document.createElement("img");
        img.src = src;
        img.alt = "";
        img.loading = "lazy";
        teaserAvatarEl.appendChild(img);
      } else {
        teaserAvatarEl.textContent = initials || "?";
      }
    }
    if (teaserTextEl) {
      if (lead) {
        const excerpt = stripHtmlText(lead.body_html) || (lead.attachment_url ? "Вложение" : "");
        teaserTextEl.textContent = excerpt ? `${lead.author}: ${excerpt}` : lead.author;
        teaserTextEl.classList.remove("is-muted");
      } else {
        teaserTextEl.textContent = isAuthenticated
          ? "Оставьте первый комментарий к серии…"
          : "Открыть обсуждение серии…";
        teaserTextEl.classList.add("is-muted");
      }
    }
  }

  function syncSheetOffset() {
    if (!sheetOpen) return;
    const playerWrap = document.querySelector(".an-watch__player");
    const bottom = playerWrap ? Math.max(0, Math.round(playerWrap.getBoundingClientRect().bottom)) : 0;
    root.style.setProperty("--an-sheet-top", `${bottom}px`);
  }

  function setSheetOpen(open) {
    const next = Boolean(open && sheetMedia.matches);
    if (next) {
      sheetClosing = false;
      sheetOpen = true;
      syncSheetOffset();
      root.classList.add("is-sheet-open");
      document.documentElement.classList.add("an-comments-sheet-open");
      if (teaserBtn) teaserBtn.setAttribute("aria-expanded", "true");
      root.scrollTop = 0;
      if (!reducedMotion.matches) {
        root.style.transition = "none";
        root.style.transform = "translateY(100%)";
        void root.offsetHeight;
        root.style.transition = "transform 280ms cubic-bezier(.22,.9,.24,1)";
        root.style.transform = "translateY(0)";
      } else {
        root.style.transition = "";
        root.style.transform = "";
      }
      return;
    }

    if (!sheetOpen || sheetClosing) {
      root.classList.remove("is-sheet-open");
      document.documentElement.classList.remove("an-comments-sheet-open");
      root.style.removeProperty("--an-sheet-top");
      root.style.transition = "";
      root.style.transform = "";
      if (teaserBtn) teaserBtn.setAttribute("aria-expanded", "false");
      sheetOpen = false;
      return;
    }

    sheetClosing = true;
    closeActiveKebabMenu();
    const finishClose = () => {
      sheetClosing = false;
      sheetOpen = false;
      root.classList.remove("is-sheet-open");
      document.documentElement.classList.remove("an-comments-sheet-open");
      root.style.removeProperty("--an-sheet-top");
      root.style.transition = "";
      root.style.transform = "";
      if (teaserBtn) teaserBtn.setAttribute("aria-expanded", "false");
    };

    if (reducedMotion.matches || !sheetMedia.matches) {
      finishClose();
      return;
    }
    root.style.transition = "transform 220ms cubic-bezier(.4,0,1,1)";
    root.style.transform = "translateY(100%)";
    window.setTimeout(finishClose, 225);
  }

  // Swipe-down-to-close gesture on mobile comments sheet (header drag + top-of-list pull).
  let sheetDrag = null;
  let sheetBodyTouch = null;

  function sheetDragStart(y) {
    sheetDrag = {
      y0: y,
      dy: 0,
      height: Math.max(240, root.offsetHeight),
      samples: [{ t: performance.now(), y }],
    };
    root.style.transition = "none";
  }

  function sheetDragMove(y) {
    if (!sheetDrag) return;
    sheetDrag.dy = Math.max(0, y - sheetDrag.y0);
    sheetDrag.samples.push({ t: performance.now(), y });
    if (sheetDrag.samples.length > 8) sheetDrag.samples.shift();
    root.style.transform = `translateY(${sheetDrag.dy}px)`;
  }

  function sheetDragEnd() {
    const d = sheetDrag;
    sheetDrag = null;
    if (!d) return;
    const now = performance.now();
    const last = d.samples[d.samples.length - 1];
    const first = d.samples.find((s) => now - s.t <= 100) || d.samples[0];
    const speed = now - last.t > 80 ? 0 : (last.y - first.y) / Math.max(16, last.t - first.t);
    const far = d.dy > Math.min(140, d.height * 0.28);
    if (far || (speed > 0.5 && d.dy > 16)) {
      setSheetOpen(false);
    } else {
      root.style.transition = reducedMotion.matches
        ? "none"
        : "transform 220ms cubic-bezier(.22,.9,.24,1)";
      root.style.transform = "translateY(0)";
    }
  }

  if (sheetHead) {
    sheetHead.addEventListener("pointerdown", (event) => {
      if (!sheetOpen || sheetClosing || event.target.closest("button, a, input")) return;
      if (event.pointerType === "mouse" && event.button !== 0) return;
      sheetDragStart(event.clientY);
      try {
        sheetHead.setPointerCapture(event.pointerId);
      } catch (_err) {
        // Ignore if pointer cannot be captured.
      }
      const onMove = (e) => sheetDragMove(e.clientY);
      const onUp = () => {
        sheetHead.removeEventListener("pointermove", onMove);
        sheetHead.removeEventListener("pointerup", onUp);
        sheetHead.removeEventListener("pointercancel", onUp);
        sheetDragEnd();
      };
      sheetHead.addEventListener("pointermove", onMove);
      sheetHead.addEventListener("pointerup", onUp);
      sheetHead.addEventListener("pointercancel", onUp);
    });
  }

  root.addEventListener(
    "touchstart",
    (event) => {
      if (!sheetOpen || sheetClosing || event.touches.length > 1) {
        sheetBodyTouch = null;
        return;
      }
      sheetBodyTouch = { y0: event.touches[0].clientY, top: root.scrollTop, on: false };
    },
    { passive: true }
  );

  root.addEventListener(
    "touchmove",
    (event) => {
      const t = sheetBodyTouch;
      if (!t) return;
      const y = event.touches[0].clientY;
      const dy = y - t.y0;
      if (!t.on) {
        if (dy > 8 && t.top <= 0 && root.scrollTop <= 0) {
          t.on = true;
          sheetDragStart(y);
        } else {
          if (Math.abs(dy) > 8) sheetBodyTouch = null;
          return;
        }
      }
      event.preventDefault();
      sheetDragMove(y);
    },
    { passive: false }
  );

  const onSheetBodyTouchEnd = () => {
    if (sheetBodyTouch?.on) sheetDragEnd();
    sheetBodyTouch = null;
  };
  root.addEventListener("touchend", onSheetBodyTouchEnd);
  root.addEventListener("touchcancel", onSheetBodyTouchEnd);

  if (teaserBtn) {
    teaserBtn.addEventListener("click", () => setSheetOpen(true));
  }
  if (sheetCloseBtn) {
    sheetCloseBtn.addEventListener("click", () => setSheetOpen(false));
  }
  window.addEventListener("resize", () => {
    if (!sheetMedia.matches && sheetOpen) {
      setSheetOpen(false);
    } else if (sheetOpen) {
      syncSheetOffset();
    }
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && sheetOpen) {
      setSheetOpen(false);
      teaserBtn?.focus();
    }
  });

  async function loadComments() {
    if (!listEl) return;
    const params = new URLSearchParams({ scope: currentScope, sort: currentSort });
    if (episodeId) params.set("episode_id", episodeId);
    try {
      const res = await fetch(`/anime/${encodeURIComponent(alias)}/comments?${params.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const activeCount =
        currentScope === "episode" ? Number(data.episode_count || 0) : Number(data.release_count || 0);
      updateHeadingCount(activeCount);
      updateMobileTeaser(activeCount, data.comments || []);
      if (currentScope === "release") {
        renderFeedReviews(data.comments || []);
      }

      listEl.replaceChildren();
      if (!data.comments || !data.comments.length) {
        const empty = document.createElement("p");
        empty.className = "an-c-status";
        empty.textContent = "К этой серии ещё нет комментариев. Будьте первым!";
        listEl.appendChild(empty);
        return;
      }
      data.comments.forEach((c) => listEl.appendChild(renderCommentNode(c, 0, c.id)));
    } catch (_err) {
      listEl.replaceChildren();
      const errP = document.createElement("p");
      errP.className = "an-c-status";
      errP.textContent = "Не удалось загрузить комментарии.";
      listEl.appendChild(errP);
    }
  }

  // Sort switching ("Популярные" / "Сначала новые")
  sortBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const nextSort = btn.dataset.sort;
      if (!nextSort || nextSort === currentSort) return;
      currentSort = nextSort;
      sortBtns.forEach((b) => {
        const active = b.dataset.sort === currentSort;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
      loadComments();
    });
  });

  if (replyCancel) replyCancel.addEventListener("click", clearReply);
  if (previewClear) previewClear.addEventListener("click", clearAttachment);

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
      const file = fileInput.files && fileInput.files[0];
      if (!file) {
        clearAttachment();
        return;
      }
      if (previewObjectUrl) URL.revokeObjectURL(previewObjectUrl);
      previewObjectUrl = URL.createObjectURL(file);
      if (previewThumb) {
        previewThumb.replaceChildren();
        if (file.type.startsWith("image/")) {
          const img = document.createElement("img");
          img.src = previewObjectUrl;
          img.alt = "";
          previewThumb.appendChild(img);
        }
      }
      if (previewName) previewName.textContent = file.name;
      if (previewBox) previewBox.hidden = false;
      if (composerFoot) composerFoot.hidden = false;
    });
  }

  if (form && input && submitBtn) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      const body = input.value.trim();
      const file = fileInput?.files?.[0] || null;
      if (!body && !file) {
        showError("Напишите текст или прикрепите файл");
        return;
      }

      const fd = new FormData();
      fd.set("scope", currentScope);
      if (currentScope === "episode" && episodeId) fd.set("episode_id", episodeId);
      fd.set("body", body);
      if (replyParentId !== null) fd.set("parent_comment_id", String(replyParentId));
      if (file) fd.set("attachment", file);

      submitBtn.disabled = true;
      try {
        const res = await fetch(`/anime/${encodeURIComponent(alias)}/comments`, {
          method: "POST",
          body: fd,
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          showError(data.detail || "Не удалось отправить комментарий");
          return;
        }
        input.value = "";
        input.style.height = "";
        clearReply();
        clearAttachment();
        if (composerFoot) composerFoot.hidden = true;
        await loadComments();
      } catch (_err) {
        showError("Сетевая ошибка — попробуйте ещё раз");
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  loadComments();
  if (currentScope !== "release") {
    loadFeedReviews();
  }
})();
