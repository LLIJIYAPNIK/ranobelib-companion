-- AI-detected manga panel layouts for Guided View ("Плавная манга").
-- Stored per chapter so opening a chapter fetches one tiny row, supports incremental
-- chapter upserts, and is automatically included in Postgres backups.

CREATE TABLE manga_panel_layouts (
    slug_url TEXT NOT NULL,
    volume TEXT NOT NULL,
    number TEXT NOT NULL,
    direction TEXT NOT NULL DEFAULT 'rtl' CHECK (direction IN ('rtl', 'ltr')),
    model_name TEXT NOT NULL DEFAULT '',
    pages_json JSONB NOT NULL,
    page_count INTEGER NOT NULL DEFAULT 0 CHECK (page_count >= 0),
    panel_count INTEGER NOT NULL DEFAULT 0 CHECK (panel_count >= 0),
    updated_at TEXT NOT NULL,
    PRIMARY KEY (slug_url, volume, number)
);

CREATE INDEX idx_manga_panel_layouts_slug
    ON manga_panel_layouts (slug_url);
