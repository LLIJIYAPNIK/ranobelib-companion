"use strict";

(() => {
  const root = document.querySelector('[data-role="anime-comments"]');
  if (!root) return;

  const alias = root.dataset.releaseAlias || "";
  const episodeId = root.dataset.episodeId || "";
  const isAuthenticated = root.dataset.authenticated === "1";
  const isEmailVerified = root.dataset.emailVerified === "1";
  if (!alias) return;

  const scopeTabs = Array.from(root.querySelectorAll('[data-role="ac-scope-tab"]'));
  const epCountEl = root.querySelector('[data-role="ac-count-episode"]');
  const relCountEl = root.querySelector('[data-role="ac-count-release"]');
  const listEl = root.querySelector('[data-role="ac-list"]');
  const form = root.querySelector('[data-role="ac-form"]');
  const input = root.querySelector('[data-role="ac-input"]');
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

  let currentScope = episodeId ? "episode" : "release";
  let replyParentId = null;
  let previewObjectUrl = null;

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

  function formatDate(iso) {
    if (!iso) return "";
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return "";
    return date.toLocaleString("ru-RU", {
      day: "2-digit",
      month: "short",
      hour: "2-digit",
      minute: "2-digit",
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

  function renderCommentNode(comment, depth = 0) {
    const item = document.createElement("article");
    item.className = `an-c-item${depth > 0 ? " an-c-item--reply" : ""}`;
    item.dataset.commentId = String(comment.id);

    const head = document.createElement("header");
    head.className = "an-c-item__head";

    const avatar = document.createElement("span");
    avatar.className = "an-c-avatar";
    avatar.setAttribute("aria-hidden", "true");
    if (comment.avatar_url) {
      const img = document.createElement("img");
      img.src = comment.avatar_url;
      img.alt = "";
      avatar.appendChild(img);
    } else {
      avatar.textContent = comment.avatar_initials || "?";
    }
    head.appendChild(avatar);

    const who = document.createElement("div");
    who.className = "an-c-who";
    const authorLink = document.createElement("a");
    authorLink.className = "an-c-author";
    authorLink.href = `/profile/${comment.user_id}`;
    authorLink.textContent = comment.author;
    who.appendChild(authorLink);

    const time = document.createElement("span");
    time.className = "an-c-time hm-num";
    time.textContent = formatDate(comment.created_at);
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
    item.appendChild(head);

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
      }
      const media = renderAttachment(comment);
      if (media) bodyWrap.appendChild(media);
    }
    item.appendChild(bodyWrap);

    if (!comment.is_deleted && !(comment.is_hidden && !comment.is_owner)) {
      const actions = document.createElement("div");
      actions.className = "an-c-actions";

      if (isAuthenticated && isEmailVerified && !comment.is_hidden) {
        const replyBtn = document.createElement("button");
        replyBtn.type = "button";
        replyBtn.className = "an-c-action";
        replyBtn.textContent = "Ответить";
        replyBtn.addEventListener("click", () => {
          replyParentId = comment.id;
          if (replyingLabel) replyingLabel.textContent = `Ответ для ${comment.author}`;
          if (replyingBar) replyingBar.hidden = false;
          input?.focus();
        });
        actions.appendChild(replyBtn);
      }

      if (comment.is_owner && !comment.is_hidden) {
        const editBtn = document.createElement("button");
        editBtn.type = "button";
        editBtn.className = "an-c-action";
        editBtn.textContent = "Редактировать";
        editBtn.addEventListener("click", () => openInlineEdit(item, bodyWrap, comment));
        actions.appendChild(editBtn);

        const delBtn = document.createElement("button");
        delBtn.type = "button";
        delBtn.className = "an-c-action an-c-action--danger";
        delBtn.textContent = "Удалить";
        delBtn.addEventListener("click", async () => {
          delBtn.disabled = true;
          try {
            const res = await fetch(
              `/anime/${encodeURIComponent(alias)}/comments/${comment.id}`,
              { method: "DELETE" }
            );
            if (res.ok) await loadComments();
          } finally {
            delBtn.disabled = false;
          }
        });
        actions.appendChild(delBtn);
      }

      if (isAuthenticated && isEmailVerified && !comment.is_owner && !comment.is_hidden) {
        const reportBtn = document.createElement("button");
        reportBtn.type = "button";
        reportBtn.className = "an-c-action";
        reportBtn.textContent = "Пожаловаться";
        reportBtn.addEventListener("click", () => {
          window.reportForm?.open({
            targetType: "anime_comment",
            targetId: String(comment.id),
            opener: reportBtn,
          });
        });
        actions.appendChild(reportBtn);
      }

      if (actions.childElementCount > 0) {
        item.appendChild(actions);
      }
    }

    if (Array.isArray(comment.replies) && comment.replies.length > 0) {
      const repliesWrap = document.createElement("div");
      repliesWrap.className = "an-c-replies";
      comment.replies.forEach((reply) => {
        repliesWrap.appendChild(renderCommentNode(reply, depth + 1));
      });
      item.appendChild(repliesWrap);
    }

    return item;
  }

  function openInlineEdit(item, bodyWrap, comment) {
    if (item.querySelector(".an-c-edit-form")) return;
    const editForm = document.createElement("form");
    editForm.className = "an-c-edit-form";

    const textarea = document.createElement("textarea");
    textarea.className = "ui-input an-c-textarea";
    textarea.rows = 3;
    textarea.maxLength = 2000;
    textarea.value = comment.body_raw || "";
    editForm.appendChild(textarea);

    const err = document.createElement("p");
    err.className = "an-c-error";
    err.hidden = true;
    editForm.appendChild(err);

    const row = document.createElement("div");
    row.className = "an-c-edit-actions";
    const save = document.createElement("button");
    save.type = "submit";
    save.className = "wn-btn wn-btn--primary an-stage__nav-btn";
    save.textContent = "Сохранить";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "wn-btn wn-btn--secondary an-stage__nav-btn";
    cancel.textContent = "Отмена";
    cancel.addEventListener("click", () => {
      editForm.remove();
      bodyWrap.hidden = false;
    });
    row.append(save, cancel);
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
        await loadComments();
      } finally {
        save.disabled = false;
      }
    });

    bodyWrap.hidden = true;
    bodyWrap.after(editForm);
    textarea.focus();
  }

  async function loadComments() {
    if (!listEl) return;
    const params = new URLSearchParams({ scope: currentScope });
    if (episodeId) params.set("episode_id", episodeId);
    try {
      const res = await fetch(`/anime/${encodeURIComponent(alias)}/comments?${params.toString()}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (epCountEl && typeof data.episode_count === "number") {
        epCountEl.textContent = String(data.episode_count);
      }
      if (relCountEl && typeof data.release_count === "number") {
        relCountEl.textContent = String(data.release_count);
      }
      listEl.replaceChildren();
      if (!data.comments || !data.comments.length) {
        const empty = document.createElement("p");
        empty.className = "an-c-status";
        empty.textContent =
          currentScope === "episode"
            ? "К этой серии ещё нет комментариев. Будьте первым!"
            : "К этому релизу ещё нет комментариев. Будьте первым!";
        listEl.appendChild(empty);
        return;
      }
      data.comments.forEach((c) => listEl.appendChild(renderCommentNode(c, 0)));
    } catch (_err) {
      listEl.replaceChildren();
      const errP = document.createElement("p");
      errP.className = "an-c-status";
      errP.textContent = "Не удалось загрузить комментарии.";
      listEl.appendChild(errP);
    }
  }

  // Scope switching ("К серии" / "К релизу")
  scopeTabs.forEach((tab) => {
    tab.addEventListener("click", () => {
      const nextScope = tab.dataset.scope;
      if (!nextScope || nextScope === currentScope) return;
      currentScope = nextScope;
      clearReply();
      scopeTabs.forEach((btn) => {
        const active = btn.dataset.scope === currentScope;
        btn.classList.toggle("is-active", active);
        btn.setAttribute("aria-selected", active ? "true" : "false");
      });
      loadComments();
    });
  });

  if (replyCancel) replyCancel.addEventListener("click", clearReply);
  if (previewClear) previewClear.addEventListener("click", clearAttachment);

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
        clearReply();
        clearAttachment();
        await loadComments();
      } catch (_err) {
        showError("Сетевая ошибка — попробуйте ещё раз");
      } finally {
        submitBtn.disabled = false;
      }
    });
  }

  loadComments();
})();
