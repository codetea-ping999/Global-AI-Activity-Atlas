CREATE INDEX openalex_title_search ON artifacts
USING gin (to_tsvector('simple', title))
WHERE source = 'openalex' AND kind = 'research_work' AND NOT is_pulled;
