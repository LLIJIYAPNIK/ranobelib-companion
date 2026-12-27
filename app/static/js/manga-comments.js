"use strict";

(() => {
  const readerRoot = document.querySelector('[data-role="manga-reader"]');
  const triggerBtn = document.querySelector('[data-role="mr-comments-btn"]');
  const badgeEl = document.querySelector('[data-role="mr-comments-badge"]');
  const sheetContent = document.querySelector('[data-role="mr-comments-content"]');
  if (!readerRoot || !triggerBtn || !sheetContent) return;

  const tabs = Array.from(sheetContent.querySelectorAll('[data-role="mc-scope-tab"]'));
  const pageTabLabel = sheetContent.querySelector('[data-role="mc-page-tab-label"]');
  const pageCountEl = sheetContent.querySelector('[data-role="mc-count-page"]');
  const chapterCountEl = sheetContent.querySelector('[data-role="mc-count-chapter"]');
  const listEl = sheetContent.querySelector('[data-role="mc-list"]');
  const form = sheetContent.querySelector('[data-role="mc-form"]');
  const input = sheetContent.querySelector('[data-role="mc-input"]');
  const fileInput = sheetContent.querySelector('[data-role="mc-file"]');
  const attachPreview = sheetContent.querySelector('[data-role="mc-attach-preview"]');
  const attachName = sheetContent.querySelector('[data-role="mc-attach-name"]');
  const attachClear = sheetContent.querySelector('[data-role="mc-attach-clear"]');
  const replyingBox = sheetContent.querySelector('[data-role="mc-replying"]');
  const replyingLabel = sheetContent.querySelector('[data-role="mc-replying-label"]');
  const replyCancel = sheetContent.querySelector('[data-role="mc-reply-cancel"]');
  const errorEl = sheetContent.querySelector('[data-role="mc-error"]');
  const submitBtn = sheetContent.querySelector('[data-role="mc-submit"]');

  let scope = "page"; // "page" | "chapter"
  let currentSlug = readerRoot.dataset.slugUrl || "";
  let currentVol = readerRoot.dataset.volume || "";
  let currentNum = readerRoot.dataset.number || "";
  let currentPage = Math.max(1, Number(readerRoot.dataset.initialPage || "1") || 1);
  let replyParentId = null;
  let pageCountsCache = {};
  let sheetOpen = false;

  function showError(msg) {
    if (!errorEl) return;
    errorEl.textContent = msg || "";
    errorEl.hidden = !msg;
  }

  function clearReply() {
    replyParentId = null;
    if (replyingBox) replyingBox.hidden = true;
  }

  function clearAttachment() {
    if (fileInput) fileInput.value = "";
    if (attachPreview) attachPreview.hidden = true;
    if (attachName) attachName.textContent = "";
  }

  function updateCountersFromCache() {
    const chCount = Number(pageCountsCache["0"] || 0);
    const pgCount = Number(pageCountsCache[String(currentPage)] || 0);
    if (pageTabLabel) pageTabLabel.textContent = `К стр. ${currentPage}`;
    if (pageCountEl) pageCountEl.textContent = String(pgCount);
    if (chapterCountEl) chapterCountEl.textContent = String(chCount);
    if (badgeEl) badgeEl.textContent = String(pgCount + chCount);
  }

  function formatDate(iso) {
    try {
      return new Intl.DateTimeFormat("ru-RU", {
        day: "2-digit",
        month: "short",
        hour: "2-digit",
        minute: "2-digit",
      }).format(new Date(iso));
    } catch (_err) {
      return "";
    }
  }

  function commentsBaseUrl() {
    return `/manga/${encodeURIComponent(currentSlug)}/chapters/${encodeURIComponent(currentVol)}/${encodeURIComponent(currentNum)}/comments`;
  }

  function renderCommentNode(comment, depth = 0) {
    const article = document.createElement("article");
    article.className = "an-c-item" + (depth > 0 ? " an-c-item--reply" : "");
    article.dataset.commentId = String(comment.id);

    const head = document.createElement("header");
    head.className = "an-c-item__head";

    const avatar = document.createElement("span");
    avatar.className = "an-c-avatar";
    if (comment.avatar_url) {
      const img = document.createElement("img");
      img.src = comment.avatar_url;
      img.alt = "";
      avatar.appendChild(img);
    } else {
      avatar.textContent = comment.avatar_initials || "?";
    }

    const meta = document.createElement("div");
    meta.className = "an-c-item__meta";
    const author = document.createElement("span");
    author.className = "an-c-author";
    author.textContent = comment.author;
    const time = document.createElement("span");
    time.className = "an-c-time hm-num";
    time.textContent = formatDate(comment.created_at) + (comment.updated_at ? " · изм." : "");
    meta.append(author, time);
    head.append(avatar, meta);
    article.appendChild(head);

    const body = document.createElement("div");
    body.className = "an-c-body";
    if (comment.is_deleted) {
      body.classList.add("an-c-body--muted");
      body.textContent = "Комментарий удалён";
    } else if (comment.is_hidden && !comment.is_owner) {
      body.classList.add("an-c-body--muted");
      body.textContent = "Комментарий скрыт модератором";
    } else if (comment.body_html) {
      body.innerHTML = comment.body_html;
    }
    article.appendChild(body);

    if (comment.attachment_url && !comment.is_deleted) {
      const media = document.createElement("div");
      media.className = "an-c-media";
      if (comment.attachment_kind === "video") {
        const video = document.createElement("video");
        video.src = comment.attachment_url;
        video.autoplay = true;
        video.loop = true;
        video.muted = true;
        video.playsInline = true;
        media.appendChild(video);
      } else {
        const img = document.createElement("img");
        img.src = comment.attachment_url;
        img.alt = "";
        img.loading = "lazy";
        media.appendChild(img);
      }
      article.appendChild(media);
    }

    const actions = document.createElement("div");
    actions.className = "an-c-actions";
    if (form && !comment.is_deleted && !comment.is_hidden) {
      const replyBtn = document.createElement("button");
      replyBtn.type = "button";
      replyBtn.className = "an-c-action";
      replyBtn.textContent = "Ответить";
      replyBtn.addEventListener("click", () => {
        replyParentId = comment.id;
        if (replyingLabel) replyingLabel.textContent = `Ответ пользователю ${comment.author}`;
        if (replyingBox) replyingBox.hidden = false;
        input?.focus();
      });
      actions.appendChild(replyBtn);
    }
    if (comment.can_edit) {
      const editBtn = document.createElement("button");
      editBtn.type = "button";
      editBtn.className = "an-c-action";
      editBtn.textContent = "Изменить";
      editBtn.addEventListener("click", () => openInlineEdit(article, body, comment));
      actions.appendChild(editBtn);
    }
    if (comment.can_delete) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "an-c-action an-c-action--danger";
      delBtn.textContent = "Удалить";
      delBtn.addEventListener("click", async () => {
        const res = await fetch(
          `/manga/${encodeURIComponent(currentSlug)}/comments/${comment.id}`,
          { method: "DELETE" }
        );
        if (res.ok) loadComments();
      });
      actions.appendChild(delBtn);
    }
    if (comment.can_report) {
      const repBtn = document.createElement("button");
      repBtn.type = "button";
      repBtn.className = "an-c-action";
      repBtn.dataset.reportTrigger = "";
      repBtn.dataset.reportTarget = "manga_comment";
      repBtn.dataset.reportId = String(comment.id);
      repBtn.textContent = "Пожаловаться";
      actions.appendChild(repBtn);
    }
    if (actions.children.length) article.appendChild(actions);

    if (Array.isArray(comment.replies) && comment.replies.length) {
      const repliesWrap = document.createElement("div");
      repliesWrap.className = "an-c-replies";
      comment.replies.forEach((child) => {
        repliesWrap.appendChild(renderCommentNode(child, depth + 1));
      });
      article.appendChild(repliesWrap);
    }
    return article;
  }

  function openInlineEdit(article, bodyEl, comment) {
    if (article.querySelector(".an-c-edit-form")) return;
    const editForm = document.createElement("form");
    editForm.className = "an-c-edit-form";
    const ta = document.createElement("textarea");
    ta.className = "ui-input an-c-textarea";
    ta.rows = 2;
    ta.value = comment.body || "";
    const row = document.createElement("div");
    row.className = "an-c-edit-actions";
    const saveBtn = document.createElement("button");
    saveBtn.type = "submit";
    saveBtn.className = "wn-btn wn-btn--primary";
    saveBtn.textContent = "Сохранить";
    const cancelBtn = document.createElement("button");
    cancelBtn.type = "button";
    cancelBtn.className = "wn-btn wn-btn--secondary";
    cancelBtn.textContent = "Отмена";
    cancelBtn.addEventListener("click", () => {
      editForm.remove();
      bodyEl.hidden = false;
    });
    row.append(saveBtn, cancelBtn);
    editForm.append(ta, row);
    editForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await fetch(
        `/manga/${encodeURIComponent(currentSlug)}/comments/${comment.id}`,
        {
          method: "PATCH",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ body: ta.value }),
        }
      );
      if (res.ok) loadComments();
    });
    bodyEl.hidden = true;
    bodyEl.after(editForm);
    ta.focus();
  }

  async function loadComments({ countsOnly = false } = {}) {
    const targetPage = scope === "page" ? currentPage : 0;
    try {
      const res = await fetch(`${commentsBaseUrl()}?page_number=${targetPage}`, {
        headers: { Accept: "application/json" },
      });
      if (!res.ok) return;
      const data = await res.json();
      pageCountsCache = data.page_counts || {};
      updateCountersFromCache();
      if (countsOnly || !listEl) return;
      listEl.innerHTML = "";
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
      data.comments.forEach((c) => listEl.appendChild(renderCommentNode(c, 0)));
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
      loadComments();
    });
  });

  if (replyCancel) replyCancel.addEventListener("click", clearReply);
  if (attachClear) attachClear.addEventListener("click", clearAttachment);
  if (fileInput) {
    fileInput.addEventListener("change", () => {
      const f = fileInput.files?.[0];
      if (!f) {
        clearAttachment();
        return;
      }
      if (attachName) attachName.textContent = f.name;
      if (attachPreview) attachPreview.hidden = false;
    });
  }

  if (form) {
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      showError("");
      const fd = new FormData();
      fd.set("page_number", String(scope === "page" ? currentPage : 0));
      fd.set("body", input ? input.value : "");
      if (replyParentId !== null) fd.set("parent_comment_id", String(replyParentId));
      if (fileInput?.files?.[0]) fd.set("attachment", fileInput.files[0]);

      if (submitBtn) submitBtn.disabled = true;
      try {
        const res = await fetch(commentsBaseUrl(), { method: "POST", body: fd });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) {
          showError(data.detail || "Не удалось отправить комментарий");
          return;
        }
        if (input) input.value = "";
        clearReply();
        clearAttachment();
        loadComments();
      } finally {
        if (submitBtn) submitBtn.disabled = false;
      }
    });
  }

  function openCommentsSheet() {
    if (!window.bottomSheet) return;
    sheetOpen = true;
    window.bottomSheet.open({
      title: "Комментарии",
      content: sheetContent,
      opener: triggerBtn,
      onClose: () => {
        sheetOpen = false;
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
    updateCountersFromCache();
    if (chapterChanged) {
      loadComments({ countsOnly: !sheetOpen });
    } else if (sheetOpen && scope === "page") {
      loadComments();
    }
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
