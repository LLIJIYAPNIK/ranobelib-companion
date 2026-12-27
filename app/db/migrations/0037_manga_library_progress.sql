-- Wave 43 (PR 385): per-user manga library entries, page-level reading position,
-- and per-chapter read markers. Stores only slug_url/volume/number/page identifiers,
-- never SDK metadata.

CREATE TABLE manga_library_entries (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug_url TEXT NOT NULL,
    added_at TEXT NOT NULL,
    in_library BOOLEAN NOT NULL DEFAULT TRUE,
    last_read_volume TEXT,
    last_read_number TEXT,
    last_read_page INTEGER NOT NULL DEFAULT 0 CHECK (last_read_page >= 0),
    last_read_page_total INTEGER NOT NULL DEFAULT 0 CHECK (last_read_page_total >= 0),
    last_read_at TEXT,
    PRIMARY KEY (user_id, slug_url)
);

CREATE INDEX idx_manga_library_user_saved
    ON manga_library_entries (user_id, in_library, last_read_at DESC, added_at DESC);

CREATE TABLE manga_read_chapters (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug_url TEXT NOT NULL,
    volume TEXT NOT NULL,
    number TEXT NOT NULL,
    read_at TEXT NOT NULL,
    PRIMARY KEY (user_id, slug_url, volume, number)
);

CREATE INDEX idx_manga_read_chapters_user_slug
    ON manga_read_chapters (user_id, slug_url);
