-- Track whether a download_history row came from a ranobe or manga export so
-- /downloads can link history entries and covers to the right section (/titles vs /manga).
ALTER TABLE download_history
    ADD COLUMN IF NOT EXISTS media_kind TEXT NOT NULL DEFAULT 'ranobe';
