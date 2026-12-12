-- The storage the kernel needs, and nothing more. Three tables:
--   conversations                -- one row per conversation; `context` holds the ledger (JSONB)
--   conversation_control_events  -- the append-only journal of control transitions
--   conversation_messages        -- the transcript; the kernel reads assistant `blocks` only
-- A host may keep more columns of its own; the kernel reads and writes only these.

CREATE TABLE IF NOT EXISTS conversations (
    conversation_id  varchar      PRIMARY KEY,
    tenant_id        varchar      NOT NULL,
    agent_type       varchar      NOT NULL DEFAULT '',
    context          jsonb        NOT NULL DEFAULT '{}'::jsonb,
    created_at       timestamp    NOT NULL DEFAULT now(),
    updated_at       timestamp    NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS conversation_control_events (
    event_id                varchar(40)  PRIMARY KEY,
    tenant_id               varchar(64)  NOT NULL,
    conversation_id         varchar(64)  NOT NULL,
    seq                     bigint       NOT NULL,
    command_id              varchar(64)  NOT NULL,
    event_type              varchar(64)  NOT NULL,
    task_id                 varchar(64),
    agent                   varchar(64),
    kind                    varchar(64),
    control_revision_after  integer,
    causation_id            varchar(64),
    correlation_id          varchar(64),
    payload_json            jsonb        NOT NULL DEFAULT '{}'::jsonb,
    created_at              timestamptz  NOT NULL DEFAULT now(),
    export_status           varchar(16)  NOT NULL DEFAULT 'pending',
    exported_at             timestamptz,
    UNIQUE (tenant_id, conversation_id, seq),
    UNIQUE (tenant_id, conversation_id, command_id)
);

CREATE TABLE IF NOT EXISTS conversation_messages (
    message_id       varchar    PRIMARY KEY,
    conversation_id  varchar    NOT NULL REFERENCES conversations(conversation_id) ON DELETE CASCADE,
    tenant_id        varchar    NOT NULL,
    role             varchar    NOT NULL,
    content          text       NOT NULL,
    blocks           json,
    created_at       timestamp  NOT NULL DEFAULT now()
);
