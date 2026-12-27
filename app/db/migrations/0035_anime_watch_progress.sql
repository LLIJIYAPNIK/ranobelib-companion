-- Wave 42 (PR 375): per-user anime episode watch progress (timecode and watched flag).
-- Stores only release/episode identifiers and playback position, never SDK metadata.

CREATE TABLE anime_watch_progress (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    release_alias TEXT NOT NULL,
    episode_id TEXT NOT NULL,
    episode_ordinal TEXT NOT NULL,
    position_seconds INTEGER NOT NULL DEFAULT 0 CHECK (position_seconds >= 0),
    duration_seconds INTEGER NOT NULL DEFAULT 0 CHECK (duration_seconds >= 0),
    is_watched BOOLEAN NOT NULL DEFAULT FALSE,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (user_id, release_alias, episode_id)
);

CREATE INDEX idx_anime_watch_progress_user_release
    ON anime_watch_progress (user_id, release_alias, updated_at DESC);

CREATE INDEX idx_anime_watch_progress_user_updated
    ON anime_watch_progress (user_id, updated_at DESC);
