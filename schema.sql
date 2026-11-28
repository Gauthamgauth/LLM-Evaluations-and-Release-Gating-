-- eval_items: the golden set, loaded once
CREATE TABLE eval_items (
    id SERIAL PRIMARY KEY,
    item_id VARCHAR(50) UNIQUE NOT NULL,
    category VARCHAR(50) NOT NULL,
    prompt TEXT NOT NULL,
    reference TEXT,
    difficulty VARCHAR(20),
    created_at TIMESTAMP DEFAULT NOW()
);

-- runs: one row per eval run (a "version" being gated)
CREATE TABLE runs (
    id SERIAL PRIMARY KEY,
    version_label VARCHAR(100) NOT NULL,
    model_name VARCHAR(50),
    config JSONB,
    status VARCHAR(20) DEFAULT 'running',
    started_at TIMESTAMP DEFAULT NOW(),
    completed_at TIMESTAMP
);

-- run_results: per-item output + score for a given run
CREATE TABLE run_results (
    id SERIAL PRIMARY KEY,
    run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE,
    item_id VARCHAR(50) REFERENCES eval_items(item_id),
    output TEXT,
    score NUMERIC(4,2),
    score_breakdown JSONB,
    latency_ms INTEGER,
    created_at TIMESTAMP DEFAULT NOW()
);

-- gate_decisions: aggregated verdict comparing a run to its baseline
CREATE TABLE gate_decisions (
    id SERIAL PRIMARY KEY,
    run_id INTEGER REFERENCES runs(id) ON DELETE CASCADE,
    baseline_run_id INTEGER REFERENCES runs(id),
    decision VARCHAR(10), -- PASS / WARN / BLOCK
    category_deltas JSONB,
    reasons TEXT[],
    created_at TIMESTAMP DEFAULT NOW()
);
SELECT table_name
FROM information_schema.tables
WHERE table_schema = 'public'
ORDER BY table_name;