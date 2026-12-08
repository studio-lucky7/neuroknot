-- Pilot DDL for one isolated schema. The shared Alembic chain owns deployment.
CREATE TABLE prediction_heads (
    stream_id text COLLATE "C" PRIMARY KEY,
    checkpoint jsonb NOT NULL CHECK (jsonb_typeof(checkpoint) = 'object')
);

CREATE TABLE prediction_events (
    stream_id text COLLATE "C" NOT NULL REFERENCES prediction_heads (stream_id),
    sequence bigint NOT NULL CHECK (sequence > 0),
    event_id text COLLATE "C" NOT NULL,
    record jsonb NOT NULL CHECK (jsonb_typeof(record) = 'object'),
    PRIMARY KEY (stream_id, sequence),
    UNIQUE (stream_id, event_id)
);
