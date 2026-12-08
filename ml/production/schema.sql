CREATE TABLE pred_user (
    user_id text PRIMARY KEY,
    registered boolean NOT NULL DEFAULT false,
    level text CHECK (level IN ('warming_up', 'cruising', 'high_speed', 'autonomous')),
    question_count smallint CHECK (question_count BETWEEN 1 AND 3),
    settings_revision bigint NOT NULL DEFAULT 0 CHECK (settings_revision >= 0)
);

CREATE TABLE pred_user_skill (
    user_id text NOT NULL REFERENCES pred_user,
    skill text NOT NULL CHECK (skill IN ('fact', 'inference', 'vocab', 'main_idea')),
    theta double precision NOT NULL CHECK (theta > '-Infinity'::float8 AND theta < 'Infinity'::float8),
    attempts bigint NOT NULL CHECK (attempts > 0),
    PRIMARY KEY (user_id, skill)
);

CREATE TABLE pred_publication (
    passage_id text PRIMARY KEY,
    active_version text
);

CREATE TABLE pred_release (
    passage_id text NOT NULL REFERENCES pred_publication,
    quiz_version text NOT NULL,
    publication_order bigint GENERATED ALWAYS AS IDENTITY UNIQUE,
    passage_body text NOT NULL,
    difficulty_hint smallint CHECK (difficulty_hint BETWEEN 1 AND 5),
    metadata jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (passage_id, quiz_version)
);

ALTER TABLE pred_publication ADD CONSTRAINT pred_active_release_fk
    FOREIGN KEY (passage_id, active_version) REFERENCES pred_release (passage_id, quiz_version);

CREATE TABLE pred_item (
    item_id text PRIMARY KEY,
    passage_id text NOT NULL,
    quiz_version text NOT NULL,
    slot smallint NOT NULL CHECK (slot BETWEEN 0 AND 2),
    skill text NOT NULL CHECK (skill IN ('fact', 'inference', 'vocab', 'main_idea')),
    stem text NOT NULL,
    options text[] NOT NULL CHECK (cardinality(options) = 4),
    answer_index smallint NOT NULL CHECK (answer_index BETWEEN 0 AND 3),
    explanation jsonb NOT NULL DEFAULT '{}',
    stars smallint CHECK (stars BETWEEN 1 AND 5),
    difficulty_scale double precision NOT NULL CHECK (difficulty_scale BETWEEN 0 AND 1),
    difficulty double precision NOT NULL CHECK (difficulty > '-Infinity'::float8 AND difficulty < 'Infinity'::float8),
    attempts bigint NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    UNIQUE (passage_id, quiz_version, slot),
    UNIQUE (passage_id, quiz_version, skill),
    UNIQUE (passage_id, quiz_version, item_id),
    FOREIGN KEY (passage_id, quiz_version) REFERENCES pred_release
);

CREATE TABLE pred_cursor (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    sequence bigint NOT NULL DEFAULT 0 CHECK (sequence >= 0),
    last_at timestamptz
);
INSERT INTO pred_cursor DEFAULT VALUES;

CREATE TABLE pred_event (
    sequence bigint PRIMARY KEY CHECK (sequence > 0),
    event_id text NOT NULL UNIQUE,
    user_id text NOT NULL REFERENCES pred_user,
    applied_at timestamptz NOT NULL,
    event jsonb NOT NULL,
    attempt jsonb
);
CREATE INDEX pred_event_user_time ON pred_event (user_id, applied_at, sequence);

CREATE TABLE pred_exposure (
    exposure_id text PRIMARY KEY,
    user_id text NOT NULL REFERENCES pred_user,
    passage_id text NOT NULL,
    quiz_version text NOT NULL,
    sequence bigint NOT NULL UNIQUE REFERENCES pred_event,
    occurred_at timestamptz NOT NULL,
    FOREIGN KEY (passage_id, quiz_version) REFERENCES pred_release,
    UNIQUE (user_id, passage_id),
    UNIQUE (exposure_id, user_id),
    UNIQUE (exposure_id, passage_id, quiz_version)
);
CREATE INDEX pred_exposure_user_sequence ON pred_exposure (user_id, sequence DESC);

CREATE TABLE pred_exposure_item (
    exposure_id text NOT NULL,
    passage_id text NOT NULL,
    quiz_version text NOT NULL,
    item_id text NOT NULL,
    ordinal smallint NOT NULL CHECK (ordinal BETWEEN 0 AND 2),
    PRIMARY KEY (exposure_id, item_id),
    UNIQUE (exposure_id, ordinal),
    FOREIGN KEY (exposure_id, passage_id, quiz_version)
        REFERENCES pred_exposure (exposure_id, passage_id, quiz_version),
    FOREIGN KEY (passage_id, quiz_version, item_id) REFERENCES pred_item (passage_id, quiz_version, item_id)
);

CREATE TABLE pred_submission (
    submission_id text PRIMARY KEY,
    exposure_id text NOT NULL,
    user_id text NOT NULL,
    item_id text NOT NULL,
    choice_index smallint NOT NULL CHECK (choice_index BETWEEN 0 AND 3),
    is_correct boolean NOT NULL,
    is_retry boolean NOT NULL,
    sequence bigint NOT NULL UNIQUE REFERENCES pred_event,
    FOREIGN KEY (exposure_id, item_id) REFERENCES pred_exposure_item,
    FOREIGN KEY (exposure_id, user_id) REFERENCES pred_exposure (exposure_id, user_id)
);
CREATE UNIQUE INDEX pred_submission_first ON pred_submission (user_id, item_id) WHERE NOT is_retry;
CREATE INDEX pred_submission_exposure ON pred_submission (exposure_id, sequence) WHERE NOT is_retry;

CREATE TABLE pred_completion (
    exposure_id text PRIMARY KEY REFERENCES pred_exposure,
    sequence bigint NOT NULL UNIQUE REFERENCES pred_event,
    status text NOT NULL CHECK (status IN ('completed', 'abandoned'))
);
