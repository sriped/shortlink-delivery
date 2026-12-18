ALTER TABLE short_links
    ADD COLUMN clicks INTEGER NOT NULL DEFAULT 0
    CHECK (typeof(clicks) = 'integer' AND clicks >= 0);
