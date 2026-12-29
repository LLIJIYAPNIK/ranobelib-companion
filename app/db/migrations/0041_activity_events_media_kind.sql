-- Expand activity_events domain to track Ranobe, Manga, and Anime uniformly.
-- Existing rows default to 'ranobe'. Existing manga_read_chapters and
-- anime_watch_progress records are backfilled idempotently via deterministic event_ids
-- so users immediately see their historical reading/watching activity on /profile and /activity.

ALTER TABLE activity_events
    ADD COLUMN IF NOT EXISTS media_kind TEXT NOT NULL DEFAULT 'ranobe'
    CHECK (media_kind IN ('ranobe', 'manga', 'anime'));

CREATE INDEX IF NOT EXISTS idx_activity_events_user_media_created
    ON activity_events (user_id, media_kind, created_at);

-- Backfill finished manga chapters as chapter_read events.
INSERT INTO activity_events (user_id, kind, media_kind, slug_url, volume, number, created_at, event_id)
SELECT
    user_id,
    'chapter_read',
    'manga',
    slug_url,
    volume,
    number,
    read_at,
    'bf:manga:' || slug_url || ':' || volume || ':' || number
FROM manga_read_chapters
ON CONFLICT (user_id, event_id) DO NOTHING;

-- Backfill watched / started (>=15s) anime episodes as episode_watch events.
INSERT INTO activity_events (user_id, kind, media_kind, slug_url, volume, number, created_at, event_id)
SELECT
    user_id,
    'episode_watch',
    'anime',
    release_alias,
    NULL,
    episode_ordinal,
    updated_at,
    'bf:anime:ep:' || release_alias || ':' || episode_id
FROM anime_watch_progress
WHERE is_watched = TRUE OR position_seconds >= 15
ON CONFLICT (user_id, event_id) DO NOTHING;

-- Backfill anime watch duration as heartbeat seconds.
INSERT INTO activity_events (user_id, kind, media_kind, slug_url, seconds, created_at, event_id)
SELECT
    user_id,
    'heartbeat',
    'anime',
    release_alias,
    LEAST(
        86400,
        CASE
            WHEN is_watched = TRUE AND duration_seconds > 0
                THEN GREATEST(position_seconds, duration_seconds)
            ELSE position_seconds
        END
    ),
    updated_at,
    'bf:anime:time:' || release_alias || ':' || episode_id
FROM anime_watch_progress
WHERE (is_watched = TRUE AND duration_seconds > 0) OR position_seconds > 0
ON CONFLICT (user_id, event_id) DO NOTHING;
