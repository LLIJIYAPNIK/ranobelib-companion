-- Wave 42 (PR 376): threaded comments on anime releases and episodes, plus report support.
-- episode_id = '' means a release-level comment ("К релизу"); a non-empty episode UUID
-- scopes the comment to that specific episode ("К серии").

CREATE TABLE anime_comments (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    release_alias TEXT NOT NULL,
    episode_id TEXT NOT NULL DEFAULT '',
    parent_comment_id INTEGER REFERENCES anime_comments(id) ON DELETE CASCADE,
    body TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT,
    is_deleted BOOLEAN NOT NULL DEFAULT FALSE,
    attachment_path TEXT,
    attachment_kind TEXT,
    hidden_at TEXT,
    hidden_reason TEXT
);

CREATE INDEX idx_anime_comments_target
    ON anime_comments (release_alias, episode_id, created_at ASC);

CREATE INDEX idx_anime_comments_parent
    ON anime_comments (parent_comment_id)
    WHERE parent_comment_id IS NOT NULL;

CREATE INDEX idx_anime_comments_user
    ON anime_comments (user_id, created_at DESC);

-- Extend reports constraints so visitors can report anime comments with integer target_id.
ALTER TABLE reports DROP CONSTRAINT IF EXISTS reports_target_type_check;
ALTER TABLE reports
    ADD CONSTRAINT reports_target_type_check
    CHECK (target_type IN ('comment', 'profile', 'user_title', 'anime_comment'));

ALTER TABLE reports DROP CONSTRAINT IF EXISTS reports_target_ref_check;
ALTER TABLE reports
    ADD CONSTRAINT reports_target_ref_check CHECK (
        (
            target_type IN ('comment', 'profile', 'anime_comment')
            AND target_id IS NOT NULL
            AND target_uuid IS NULL
        )
        OR (
            target_type = 'user_title'
            AND target_uuid IS NOT NULL
            AND target_id IS NULL
        )
    );
