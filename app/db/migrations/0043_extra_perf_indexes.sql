-- Wave 2 performance indexes:
-- 1. notifications(user_id, is_read, created_at DESC, id DESC): eliminates in-memory Sort
--    when loading the sidebar notification flyout and /notifications page.
-- 2. manga_library_entries(user_id, last_read_at DESC) WHERE last_read_at IS NOT NULL:
--    covers list_manga_reading_entries() without scanning unread library entries.
-- 3. comments(user_id, created_at DESC, id DESC) WHERE is_deleted = 0 AND hidden_at IS NULL:
--    covers latest_comment_by_users() and list_recent_comments_by_user() in order.

CREATE INDEX IF NOT EXISTS idx_notifications_user_read_created_id
    ON notifications (user_id, is_read, created_at DESC, id DESC);

CREATE INDEX IF NOT EXISTS idx_manga_library_user_last_read
    ON manga_library_entries (user_id, last_read_at DESC)
    WHERE last_read_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_comments_user_recent
    ON comments (user_id, created_at DESC, id DESC)
    WHERE is_deleted = 0 AND hidden_at IS NULL;
