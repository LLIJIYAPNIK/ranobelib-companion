-- Performance indexes for hot per-user queries on /profile, /activity, /library, and /:
-- 1. activity_events(user_id, created_at): covers daily_title_activity() when media_kind
--    is unfiltered ('all'), avoiding scanning a user's entire historical heartbeat log.
-- 2. comments(user_id): covers count_comments_by_user() and list_recent_comments_by_user()
--    (manga_comments and anime_comments already have user_id indexes; comments did not).
-- 3. download_history(user_id, finished_at DESC): covers list_download_history_today()
--    and list_download_history() on Home and Activity.
-- 4. library_entries(user_id, COALESCE(last_read_at, added_at) DESC): covers list_entries()
--    and get_currently_reading_entries() ordering without an in-memory sort.

CREATE INDEX IF NOT EXISTS idx_activity_events_user_created
    ON activity_events (user_id, created_at);

CREATE INDEX IF NOT EXISTS idx_comments_user
    ON comments (user_id);

CREATE INDEX IF NOT EXISTS idx_download_history_user_finished
    ON download_history (user_id, finished_at DESC);

CREATE INDEX IF NOT EXISTS idx_library_entries_user_activity
    ON library_entries (user_id, COALESCE(last_read_at, added_at) DESC);
