-- Anime comment likes/dislikes (YouTube-style watch page redesign).
-- Mirrors comment_reactions (migration 0013), keyed by anime_comments(id).

CREATE TABLE anime_comment_reactions (
    id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    comment_id INTEGER NOT NULL REFERENCES anime_comments(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    value INTEGER NOT NULL CHECK (value IN (1, -1)),
    created_at TEXT NOT NULL,
    UNIQUE(comment_id, user_id)
);

CREATE INDEX idx_anime_comment_reactions_comment
    ON anime_comment_reactions (comment_id);
