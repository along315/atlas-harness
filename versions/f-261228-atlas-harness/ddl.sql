-- PostgreSQL 17 首次部署基线，需在独立空库执行。重复执行会回滚，禁止覆盖已有表。

BEGIN;

CREATE TABLE atlas_accounts (
    id VARCHAR(64) NOT NULL,
    username VARCHAR(100) NOT NULL,
    name VARCHAR(120) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    role VARCHAR(24) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    enabled BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (username)
);

CREATE TABLE atlas_audit (
    id VARCHAR(40) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    user_id VARCHAR(128) NOT NULL,
    action VARCHAR(160) NOT NULL,
    resource VARCHAR(512) NOT NULL,
    detail JSON NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (id)
);

CREATE INDEX ix_atlas_audit_shop_id ON atlas_audit (shop_id);

CREATE TABLE atlas_login_rate (
    key VARCHAR(64) NOT NULL,
    hits INTEGER NOT NULL,
    until BIGINT NOT NULL,
    PRIMARY KEY (key)
);

CREATE INDEX ix_atlas_login_rate_until ON atlas_login_rate (until);

CREATE TABLE harness_runs (
    id VARCHAR(32) NOT NULL,
    trace_id VARCHAR(32) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    user_id VARCHAR(128) NOT NULL,
    request_id VARCHAR(128) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    session_id VARCHAR(128) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    message VARCHAR NOT NULL,
    previous_intents JSON NOT NULL,
    config JSON NOT NULL,
    status VARCHAR(20) NOT NULL,
    reason VARCHAR(80) NOT NULL,
    answer VARCHAR NOT NULL,
    steps JSON NOT NULL,
    sources JSON NOT NULL,
    model_steps INTEGER NOT NULL,
    tool_calls INTEGER NOT NULL,
    tokens INTEGER NOT NULL,
    retries INTEGER NOT NULL,
    elapsed_ms INTEGER NOT NULL,
    lease VARCHAR(32) NOT NULL,
    lease_until BIGINT NOT NULL,
    ticket_id VARCHAR(32),
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    purged BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (shop_id, user_id, request_id)
);

CREATE INDEX ix_harness_history ON harness_runs (shop_id, user_id, session_id, created_at);

CREATE INDEX ix_harness_timeline ON harness_runs (shop_id, created_at);

CREATE TABLE harness_references (
    id VARCHAR(32) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    key VARCHAR(40) NOT NULL,
    kind VARCHAR(20) NOT NULL,
    start_seconds INTEGER,
    text VARCHAR NOT NULL,
    version INTEGER NOT NULL,
    approved BOOLEAN NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (shop_id, product_id, key)
);

CREATE TABLE harness_local_products (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    title VARCHAR(120) NOT NULL,
    enabled BOOLEAN NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY (shop_id, product_id)
);

CREATE TABLE harness_playbooks (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    revision INTEGER NOT NULL,
    active_version INTEGER,
    PRIMARY KEY (shop_id, product_id)
);

CREATE TABLE atlas_sessions (
    digest VARCHAR(64) NOT NULL,
    user_id VARCHAR(64) NOT NULL,
    expires BIGINT NOT NULL,
    PRIMARY KEY (digest),
    FOREIGN KEY(user_id) REFERENCES atlas_accounts (id) ON DELETE CASCADE
);

CREATE INDEX ix_atlas_sessions_user_id ON atlas_sessions (user_id);

CREATE INDEX ix_atlas_sessions_expires ON atlas_sessions (expires);

CREATE TABLE harness_tickets (
    id VARCHAR(32) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    run_id VARCHAR(32) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    question VARCHAR NOT NULL,
    reason VARCHAR(80) NOT NULL,
    status VARCHAR(16) NOT NULL,
    demonstration_id VARCHAR(32),
    created_at BIGINT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (run_id),
    FOREIGN KEY(run_id) REFERENCES harness_runs (id)
);

CREATE INDEX ix_harness_tickets ON harness_tickets (shop_id, created_at);

CREATE TABLE harness_reference_editions (
    reference_id VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    question VARCHAR NOT NULL,
    text VARCHAR NOT NULL,
    approved BOOLEAN NOT NULL,
    author VARCHAR(128) NOT NULL,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (reference_id, version),
    FOREIGN KEY(reference_id) REFERENCES harness_references (id)
);

CREATE TABLE harness_reference_terms (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    term VARCHAR(40) NOT NULL,
    reference_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (shop_id, product_id, term, reference_id),
    FOREIGN KEY(reference_id) REFERENCES harness_references (id)
);

CREATE TABLE harness_playbook_versions (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    version INTEGER NOT NULL,
    summary VARCHAR NOT NULL,
    examples JSON NOT NULL,
    manual BOOLEAN NOT NULL,
    based_on INTEGER,
    provider VARCHAR(32) NOT NULL,
    model VARCHAR(128) NOT NULL,
    author VARCHAR(128) NOT NULL,
    created_at BIGINT NOT NULL,
    status VARCHAR(16) NOT NULL,
    reviewer VARCHAR(128),
    reviewed_at BIGINT,
    PRIMARY KEY (shop_id, product_id, version),
    FOREIGN KEY(shop_id, product_id) REFERENCES harness_playbooks (shop_id, product_id)
);

CREATE TABLE harness_demonstrations (
    id VARCHAR(32) NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    ticket_id VARCHAR(32),
    question VARCHAR NOT NULL,
    answer VARCHAR NOT NULL,
    reason VARCHAR NOT NULL,
    author VARCHAR(128) NOT NULL,
    revision INTEGER NOT NULL,
    active_version INTEGER,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE (ticket_id),
    FOREIGN KEY(ticket_id) REFERENCES harness_tickets (id)
);

CREATE INDEX ix_harness_demo_product ON harness_demonstrations (shop_id, product_id, created_at, id);

CREATE INDEX ix_harness_demos ON harness_demonstrations (shop_id, created_at);

CREATE TABLE harness_versions (
    demonstration_id VARCHAR(32) NOT NULL,
    version INTEGER NOT NULL,
    shop_id VARCHAR(100) NOT NULL,
    summary VARCHAR NOT NULL,
    manual BOOLEAN NOT NULL,
    status VARCHAR(16) NOT NULL,
    author VARCHAR(128) NOT NULL,
    reviewer VARCHAR(128),
    reviewed_at BIGINT,
    created_at BIGINT NOT NULL,
    PRIMARY KEY (demonstration_id, version),
    FOREIGN KEY(demonstration_id) REFERENCES harness_demonstrations (id)
);

CREATE TABLE harness_terms (
    shop_id VARCHAR(100) NOT NULL,
    product_id VARCHAR(64) NOT NULL,
    term VARCHAR(40) NOT NULL,
    demonstration_id VARCHAR(32) NOT NULL,
    PRIMARY KEY (shop_id, product_id, term, demonstration_id),
    FOREIGN KEY(demonstration_id) REFERENCES harness_demonstrations (id)
);

COMMIT;
