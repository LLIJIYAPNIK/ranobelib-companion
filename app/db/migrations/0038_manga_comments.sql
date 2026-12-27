-- Wave 43 (PR 387): threaded comments on manga chapters and specific pages, plus report support.
-- page_number = 0 means a chapter-level comment ("К главе"); page_number > 0 scopes
-- the comment to that specific page ("К стр. N").

CREATE TABLE manga_comments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    slug_url TEXT NOT NULL,
    volume TEXT NOT NULL,
    number TEXT NOT NULL,
    page_number INTEGER NOT NULL DEFAULT 0 CHECK (page_number >= 0),
    parent_comment_id INTEGER REFERENCES manga_comments(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    attachment_path TEXT,
    attachment_kind TEXT,
    hidden_at TEXT,
    hidden_reason TEXT
);

CREATE INDEX idx_manga_comments_target
    ON manga_comments (slug_url, volume, number, page_number, created_at ASC);

CREATE INDEX idx_manga_comments_parent
    ON manga_comments (parent_comment_id)
    WHERE parent_comment_id IS NOT NULL;

CREATE INDEX idx_manga_comments_user
    ON manga_comments (user_id, created_at DESC);

ALTER TABLE reports DROP CONSTRAINT IF EXISTS reports_target_type_check;
ALTER TABLE reports
    ADD CONSTRAINT reports_target_type_check
    CHECK (target_type IN ('comment', 'profile', 'user_title', 'anime_comment', 'manga_comment'));

ALTER TABLE reports DROP CONSTRAINT IF EXISTS reports_target_ref_check;
ALTER TABLE reports
    ADD CONSTRAINT reports_target_ref_check CHECK (
        (
            target_type IN ('comment', 'profile', 'anime_comment', 'manga_comment')
            AND target_id IS NOT NULL
            AND target_uuid IS NULL
        )
        OR (
            target_type = 'user_title'
            AND target_uuid IS NOT NULL
            AND target_id IS NULL
        )
    );
