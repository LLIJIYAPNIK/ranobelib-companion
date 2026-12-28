-- Per-user personal anime library (bookmarks). Stores only user_id and release_alias;
-- per-episode playback progress lives in anime_watch_progress, and release metadata lives
-- in py-aniliberty's public cache.

CREATE TABLE anime_library_entries (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    release_alias TEXT NOT NULL,
    added_at TEXT NOT NULL,
    in_library BOOLEAN NOT NULL DEFAULT TRUE,
    PRIMARY KEY (user_id, release_alias)
);

CREATE INDEX idx_anime_library_user_saved
    ON anime_library_entries (user_id, in_library, added_at DESC);
