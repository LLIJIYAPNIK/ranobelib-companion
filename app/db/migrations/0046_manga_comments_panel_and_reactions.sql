-- Frame-level panel targeting for manga comments + YouTube-style like/dislike reactions
-- (supports both chapter/page/frame comments and title-level manga reviews where volume='' and number='').

ALTER TABLE manga_comments
    ADD COLUMN IF NOT EXISTS panel_index INTEGER CHECK (panel_index >= 0);

CREATE TABLE IF NOT EXISTS manga_comment_reactions (
    comment_id INTEGER NOT NULL REFERENCES manga_comments(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    value SMALLINT NOT NULL CHECK (value IN (-1, 1)),
    created_at TEXT NOT NULL,
    PRIMARY KEY (comment_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_manga_comment_reactions_comment
    ON manga_comment_reactions (comment_id, value);
