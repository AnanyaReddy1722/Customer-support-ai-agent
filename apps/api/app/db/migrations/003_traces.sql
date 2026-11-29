-- 003: observability — one row per chat turn / voice response, spans as JSONB.
CREATE TABLE IF NOT EXISTS traces (
    id             TEXT PRIMARY KEY,
    session_id     TEXT NOT NULL,
    kind           TEXT NOT NULL CHECK (kind IN ('chat_turn', 'voice_response', 'voice_tool')),
    started_at     TIMESTAMPTZ NOT NULL,
    duration_ms    DOUBLE PRECISION NOT NULL,
    ttft_ms        DOUBLE PRECISION,            -- user-visible time to first answer token/audio
    llm_calls      INT NOT NULL DEFAULT 0,
    tool_calls     INT NOT NULL DEFAULT 0,
    tool_errors    INT NOT NULL DEFAULT 0,
    input_tokens   INT NOT NULL DEFAULT 0,
    output_tokens  INT NOT NULL DEFAULT 0,
    cost_usd       DOUBLE PRECISION NOT NULL DEFAULT 0,
    fallback_used  BOOLEAN NOT NULL DEFAULT false,
    outcome        TEXT,                         -- answer | answer_with_caveat | escalate | ...
    user_message   TEXT,                         -- redacted
    spans          JSONB NOT NULL DEFAULT '[]'::jsonb
);
CREATE INDEX IF NOT EXISTS traces_session_time ON traces (session_id, started_at DESC);
CREATE INDEX IF NOT EXISTS traces_time ON traces (started_at DESC);
