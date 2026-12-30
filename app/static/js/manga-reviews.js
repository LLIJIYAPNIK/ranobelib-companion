"use strict";

(() => {
  const root = document.querySelector('[data-role="manga-reviews"]');
  if (!root) return;

  const slug = root.dataset.slug || "";
  if (!slug) return;

  const isAuthenticated = root.dataset.authenticated === "1";
  const isEmailVerified = root.dataset.emailVerified === "1";
  const viewerAvatar = root.dataset.viewerAvatar || "";
  const viewerInitials = root.dataset.viewerInitials || "?";

  const countEl = root.querySelector('[data-role="mr-reviews-count"]');
  const sortBtns = Array.from(root.querySelectorAll('[data-role="mr-reviews-sort-btn"]'));
  const writeBtn = root.querySelector('[data-role="mr-reviews-write"]');
  const composerSlot = root.querySelector('[data-role="mr-reviews-composer-slot"]');
  const listEl = root.querySelector('[data-role="mr-reviews-list"]');

  let currentSort = "popular";
  let composerOpen = false;
  const expandedReplies = new Set();

  const THUMB_UP_PATH =
    "M7 10v10M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z";
  const THUMB_DOWN_PATH =
    "M17 14V4M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z";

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
    el.style.height = `${Math.min(el.scrollHeight, 260)}px`;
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

  function stripHtmlText(html) {
    if (!html) return "";
    const tmp = document.createElement("div");
    tmp.innerHTML = html;
    return (tmp.textContent || "").replace(/\s+/g, " ").trim();
  }

  function countDescendants(node) {
    if (!Array.isArray(node.replies) || !node.replies.length) return 0;
    return node.replies.reduce((acc, child) => acc + 1 + countDescendants(child), 0);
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
  document.addEventListener("click", (e) => {
    if (activeMenu && !activeMenu.wrap.contains(e.target)) closeActiveMenu();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && activeMenu) {
      const trig = activeMenu.trigger;
      closeActiveMenu();
      trig.focus();
    }
  });

  function buildKebabMenu(items) {
    if (!items.length) return null;
    const wrap = document.createElement("div");
    wrap.className = "an-c-menu";

    const trigger = document.createElement("button");
    trigger.type = "button";
    trigger.className = "an-c-menu__trigger";
    trigger.setAttribute("aria-label", "Действия");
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
        closeActiveMenu();
        entry.onClick(btn);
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

  function buildVoteButtons(item) {
    const wrap = document.createElement("div");
    wrap.className = "an-review-post__votes";

    let likes = Number(item.likes || 0);
    let dislikes = Number(item.dislikes || 0);
    let myReaction = item.my_reaction ?? null;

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

    function sync() {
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

    async function vote(value) {
      if (!isAuthenticated) {
        window.location.href = "/login";
        return;
      }
      likeBtn.disabled = true;
      dislikeBtn.disabled = true;
      try {
        const res = await fetch(
          `/manga/${encodeURIComponent(slug)}/comments/${item.id}/reaction`,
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
          sync();
        }
      } finally {
        likeBtn.disabled = false;
        dislikeBtn.disabled = false;
      }
    }

    sync();
    likeBtn.addEventListener("click", () => vote(1));
    dislikeBtn.addEventListener("click", () => vote(-1));
    wrap.append(likeBtn, dislikeBtn);
    return wrap;
  }

  function openInlineEdit(hostEl, bodyEl, item) {
    if (hostEl.querySelector(":scope > .an-c-edit-form")) return;
    const editForm = document.createElement("form");
    editForm.className = "an-c-edit-form";

    const ta = document.createElement("textarea");
    ta.className = "an-c-yt-input";
    ta.rows = 3;
    ta.maxLength = 2000;
    ta.value = item.body_raw ?? item.body ?? "";
    ta.addEventListener("input", () => autoResize(ta));

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;

    const row = document.createElement("div");
    row.className = "an-c-edit-actions";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "an-c-cancel-btn";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => {
      editForm.remove();
      bodyEl.hidden = false;
    });
    const save = document.createElement("button");
    save.type = "submit";
    save.className = "an-c-submit-btn";
    save.textContent = "Сохранить";
    row.append(cancel, save);
    editForm.append(ta, err, row);

    editForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      save.disabled = true;
      err.hidden = true;
      try {
        const res = await fetch(
          `/manga/${encodeURIComponent(slug)}/comments/${item.id}`,
          {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ body: ta.value }),
          }
        );
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось сохранить изменения";
          err.hidden = false;
          return;
        }
        await loadReviews();
      } finally {
        save.disabled = false;
      }
    });

    bodyEl.hidden = true;
    bodyEl.after(editForm);
    autoResize(ta);
    ta.focus();
  }

  function renderReplyNode(reply, rootReviewId) {
    const item = document.createElement("article");
    item.className = "an-c-item an-c-item--reply";
    item.dataset.commentId = String(reply.id);
    item.appendChild(
      createAvatarEl(reply.avatar_url, reply.avatar_initials, {
        small: true,
        userId: reply.user_id,
      })
    );

    const main = document.createElement("div");
    main.className = "an-c-main";

    const head = document.createElement("header");
    head.className = "an-c-item__head";
    const who = document.createElement("div");
    who.className = "an-c-item__who";
    const author = document.createElement("a");
    author.className = "an-c-author";
    author.href = `/profile/${reply.user_id}`;
    author.textContent = reply.author;
    const time = document.createElement("time");
    time.className = "an-c-time hm-num";
    time.dateTime = reply.created_at || "";
    time.textContent = formatRelativeDate(reply.created_at);
    who.append(author, time);
    if (reply.updated_at && !reply.is_deleted) {
      const ed = document.createElement("span");
      ed.className = "an-c-edited";
      ed.textContent = "(изменено)";
      who.appendChild(ed);
    }
    head.appendChild(who);

    const body = document.createElement("div");
    body.className = "an-c-body";
    if (reply.is_deleted) {
      const p = document.createElement("p");
      p.className = "an-c-placeholder";
      p.textContent = "Комментарий удалён";
      body.appendChild(p);
    } else if (reply.is_hidden && !reply.is_owner) {
      const p = document.createElement("p");
      p.className = "an-c-placeholder";
      p.textContent = "Комментарий скрыт модератором";
      body.appendChild(p);
    } else {
      body.innerHTML = reply.body_html || "";
    }

    if (!reply.is_deleted && !reply.is_hidden) {
      const items = [];
      if (reply.can_edit) {
        items.push({ label: "Изменить", onClick: () => openInlineEdit(main, body, reply) });
      }
      if (reply.can_delete) {
        items.push({
          label: "Удалить",
          danger: true,
          onClick: async () => {
            const res = await fetch(
              `/manga/${encodeURIComponent(slug)}/comments/${reply.id}`,
              { method: "DELETE" }
            );
            if (res.ok) await loadReviews();
          },
        });
      }
      if (reply.can_report) {
        items.push({
          label: "Пожаловаться",
          onClick: (opener) => {
            window.reportForm?.open({
              targetType: "manga_comment",
              targetId: String(reply.id),
              opener,
            });
          },
        });
      }
      const menu = buildKebabMenu(items);
      if (menu) head.appendChild(menu);
    }

    main.append(head, body);

    if (!reply.is_deleted && !reply.is_hidden) {
      const actions = document.createElement("div");
      actions.className = "an-c-actions";
      actions.appendChild(buildVoteButtons(reply));
      main.appendChild(actions);
    }

    if (Array.isArray(reply.replies) && reply.replies.length) {
      reply.replies.forEach((child) => main.appendChild(renderReplyNode(child, rootReviewId)));
    }

    item.appendChild(main);
    return item;
  }

  function buildReplyComposer(review) {
    const form = document.createElement("form");
    form.className = "an-c-inline-reply";
    form.noValidate = true;

    form.appendChild(createAvatarEl(viewerAvatar, viewerInitials, { small: true }));

    const rMain = document.createElement("div");
    rMain.className = "an-c-inline-reply__main";

    const ta = document.createElement("textarea");
    ta.className = "an-c-yt-input";
    ta.rows = 1;
    ta.maxLength = 2000;
    ta.placeholder = "Введите текст";
    ta.setAttribute("aria-label", `Ответ на рецензию ${review.author}`);
    ta.addEventListener("input", () => autoResize(ta));

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;

    const foot = document.createElement("div");
    foot.className = "an-c-inline-reply__foot";
    const send = document.createElement("button");
    send.type = "submit";
    send.className = "an-c-submit-btn";
    send.textContent = "Ответить";
    foot.appendChild(send);

    rMain.append(ta, err, foot);
    form.appendChild(rMain);

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = ta.value.trim();
      if (!body) {
        err.textContent = "Напишите текст ответа";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      send.disabled = true;
      const fd = new FormData();
      fd.set("body", body);
      fd.set("parent_comment_id", String(review.id));
      try {
        const res = await fetch(`/manga/${encodeURIComponent(slug)}/reviews`, {
          method: "POST",
          body: fd,
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось отправить ответ";
          err.hidden = false;
          return;
        }
        expandedReplies.add(review.id);
        await loadReviews();
      } catch (_err) {
        err.textContent = "Сетевая ошибка — попробуйте ещё раз";
        err.hidden = false;
      } finally {
        send.disabled = false;
      }
    });
    return form;
  }

  function buildReviewCard(review) {
    const card = document.createElement("article");
    card.className = "an-review-post";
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

    const menuItems = [];
    if (review.can_edit) {
      menuItems.push({ label: "Изменить", onClick: () => openInlineEdit(card, body, review) });
    }
    if (review.can_delete) {
      menuItems.push({
        label: "Удалить",
        danger: true,
        onClick: async () => {
          const res = await fetch(
            `/manga/${encodeURIComponent(slug)}/comments/${review.id}`,
            { method: "DELETE" }
          );
          if (res.ok) await loadReviews();
        },
      });
    }
    if (review.can_report) {
      menuItems.push({
        label: "Пожаловаться",
        onClick: (opener) => {
          window.reportForm?.open({
            targetType: "manga_comment",
            targetId: String(review.id),
            opener,
          });
        },
      });
    }
    const menuEl = buildKebabMenu(menuItems);
    if (menuEl) head.appendChild(menuEl);

    card.append(head, body);

    if (stripHtmlText(review.body_html || "").length > 320) {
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
    foot.appendChild(buildVoteButtons(review));

    const repliesCount = countDescendants(review);
    const repliesSection = document.createElement("div");
    repliesSection.className = "an-review-post__replies";
    const isOpen = expandedReplies.has(review.id);
    repliesSection.hidden = !isOpen;

    const discussBtn = document.createElement("button");
    discussBtn.type = "button";
    discussBtn.className = "an-review-post__link";
    const syncDiscuss = (open) => {
      if (open) discussBtn.textContent = "Скрыть";
      else if (repliesCount > 0) {
        discussBtn.textContent = `${repliesCount} ${pluralRu(repliesCount, "ответ", "ответа", "ответов")}`;
      } else {
        discussBtn.textContent = "Обсудить";
      }
    };
    syncDiscuss(isOpen);

    function populateReplies() {
      repliesSection.replaceChildren();
      if (Array.isArray(review.replies) && review.replies.length) {
        review.replies.forEach((rep) => repliesSection.appendChild(renderReplyNode(rep, review.id)));
      }
      if (isAuthenticated && isEmailVerified) {
        repliesSection.appendChild(buildReplyComposer(review));
      } else if (!repliesCount) {
        const gate = document.createElement("p");
        gate.className = "an-c-gate";
        gate.innerHTML =
          '<a class="hm-link" href="/login" data-role="auth-modal-trigger">Войдите</a>, чтобы обсуждать рецензии.';
        repliesSection.appendChild(gate);
      }
    }

    if (isOpen) populateReplies();

    discussBtn.addEventListener("click", () => {
      const nextOpen = repliesSection.hidden;
      repliesSection.hidden = !nextOpen;
      if (nextOpen) {
        expandedReplies.add(review.id);
        populateReplies();
      } else {
        expandedReplies.delete(review.id);
      }
      syncDiscuss(nextOpen);
    });
    foot.appendChild(discussBtn);

    card.append(foot, repliesSection);
    return card;
  }

  function renderComposer() {
    if (!composerSlot) return;
    composerSlot.replaceChildren();
    if (!composerOpen) return;

    const wrap = document.createElement("div");
    wrap.className = "an-review-composer";

    if (!isAuthenticated) {
      const p = document.createElement("p");
      p.className = "an-c-gate";
      p.innerHTML =
        '<a class="hm-link" href="/login" data-role="auth-modal-trigger">Войдите</a>, чтобы написать рецензию.';
      wrap.appendChild(p);
      composerSlot.appendChild(wrap);
      return;
    }
    if (!isEmailVerified) {
      const p = document.createElement("p");
      p.className = "an-c-gate";
      p.innerHTML =
        'Подтвердите email в <a class="hm-link" href="/settings/account">настройках аккаунта</a>, чтобы публиковать рецензии.';
      wrap.appendChild(p);
      composerSlot.appendChild(wrap);
      return;
    }

    const form = document.createElement("form");
    form.className = "an-review-composer__form";
    form.noValidate = true;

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
      composerOpen = false;
      renderComposer();
    });
    const submit = document.createElement("button");
    submit.type = "submit";
    submit.className = "an-c-submit-btn";
    submit.textContent = "Опубликовать";
    foot.append(cancel, submit);
    form.append(ta, err, foot);

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = ta.value.trim();
      if (!body) {
        err.textContent = "Напишите текст рецензии";
        err.hidden = false;
        return;
      }
      err.hidden = true;
      submit.disabled = true;
      const fd = new FormData();
      fd.set("body", body);
      try {
        const res = await fetch(`/manga/${encodeURIComponent(slug)}/reviews`, {
          method: "POST",
          body: fd,
        });
        if (!res.ok) {
          const data = await res.json().catch(() => ({}));
          err.textContent = data.detail || "Не удалось опубликовать рецензию";
          err.hidden = false;
          return;
        }
        composerOpen = false;
        renderComposer();
        await loadReviews();
      } catch (_err) {
        err.textContent = "Сетевая ошибка — попробуйте ещё раз";
        err.hidden = false;
      } finally {
        submit.disabled = false;
      }
    });

    wrap.appendChild(form);
    composerSlot.appendChild(wrap);
    window.requestAnimationFrame(() => ta.focus());
  }

  async function loadReviews() {
    if (!listEl) return;
    try {
      const res = await fetch(
        `/manga/${encodeURIComponent(slug)}/reviews?sort=${encodeURIComponent(currentSort)}`,
        { headers: { Accept: "application/json" } }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      const valid = Array.isArray(data.reviews)
        ? data.reviews.filter((r) => !r.is_deleted && !r.is_hidden)
        : [];
      if (countEl) countEl.textContent = String(data.count ?? valid.length);
      listEl.replaceChildren();
      if (!valid.length) {
        const empty = document.createElement("p");
        empty.className = "an-c-status";
        empty.textContent = "Рецензий на эту мангу пока нет. Поделитесь впечатлениями!";
        listEl.appendChild(empty);
        return;
      }
      valid.forEach((rev) => listEl.appendChild(buildReviewCard(rev)));
    } catch (_err) {
      listEl.replaceChildren();
      const p = document.createElement("p");
      p.className = "an-c-status";
      p.textContent = "Не удалось загрузить рецензии.";
      listEl.appendChild(p);
    }
  }

  sortBtns.forEach((btn) => {
    btn.addEventListener("click", () => {
      const next = btn.dataset.sort === "newest" ? "newest" : "popular";
      if (next === currentSort) return;
      currentSort = next;
      sortBtns.forEach((b) => {
        const active = b.dataset.sort === currentSort;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-pressed", active ? "true" : "false");
      });
      loadReviews();
    });
  });

  if (writeBtn) {
    writeBtn.addEventListener("click", () => {
      composerOpen = !composerOpen;
      renderComposer();
    });
  }

  loadReviews();
})();
