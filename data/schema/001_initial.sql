CREATE TABLE IF NOT EXISTS workspace (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    root_path TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_scan_at INTEGER
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_workspace_root
    ON workspace(root_path COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS scan_session (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'running'
        CHECK (status IN ('running', 'completed', 'cancelled', 'failed')),
    started_at INTEGER NOT NULL,
    finished_at INTEGER,
    scanned_count INTEGER NOT NULL DEFAULT 0,
    error_count INTEGER NOT NULL DEFAULT 0,
    message TEXT
);

CREATE INDEX IF NOT EXISTS ix_scan_session_workspace
    ON scan_session(workspace_id, started_at);

CREATE TABLE IF NOT EXISTS file_entry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    scan_session_id INTEGER REFERENCES scan_session(id) ON DELETE SET NULL,
    rel_path TEXT NOT NULL,
    name TEXT NOT NULL,
    ext TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL,
    mtime_ns INTEGER NOT NULL,
    quick_hash TEXT,
    sha256 TEXT,
    is_placeholder INTEGER NOT NULL DEFAULT 0,
    device INTEGER,
    inode INTEGER,
    indexed_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_file_entry_path
    ON file_entry(workspace_id, rel_path COLLATE NOCASE);
CREATE INDEX IF NOT EXISTS ix_file_entry_size
    ON file_entry(workspace_id, size);
CREATE INDEX IF NOT EXISTS ix_file_entry_sha256
    ON file_entry(workspace_id, sha256);

CREATE TABLE IF NOT EXISTS rule (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL DEFAULT 100,
    enabled INTEGER NOT NULL DEFAULT 1,
    match_json TEXT NOT NULL,
    target_template TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_rule_workspace
    ON rule(workspace_id, enabled, priority);

CREATE TABLE IF NOT EXISTS plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'executing', 'completed',
                          'failed', 'undone', 'partially_undone')),
    item_count INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    created_at INTEGER NOT NULL,
    approved_at INTEGER,
    executed_at INTEGER,
    undone_at INTEGER
);

CREATE INDEX IF NOT EXISTS ix_plan_workspace
    ON plan(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS plan_item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    plan_id INTEGER NOT NULL REFERENCES plan(id) ON DELETE CASCADE,
    file_id INTEGER REFERENCES file_entry(id) ON DELETE SET NULL,
    action TEXT NOT NULL DEFAULT 'move'
        CHECK (action IN ('move')),
    src_rel TEXT NOT NULL,
    dst_rel TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'done', 'failed', 'skipped')),
    error TEXT,
    executed_at INTEGER
);

CREATE INDEX IF NOT EXISTS ix_plan_item_plan
    ON plan_item(plan_id, status);

CREATE TABLE IF NOT EXISTS operation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    plan_id INTEGER REFERENCES plan(id) ON DELETE SET NULL,
    item_id INTEGER REFERENCES plan_item(id) ON DELETE SET NULL,
    op_type TEXT NOT NULL,
    status TEXT NOT NULL,
    src_rel TEXT,
    dst_rel TEXT,
    message TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_operation_log_workspace
    ON operation_log(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS transfer_record (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    direction TEXT NOT NULL CHECK (direction IN ('upload', 'download')),
    client_ip TEXT,
    file_name TEXT NOT NULL,
    rel_path TEXT,
    size INTEGER,
    sha256 TEXT,
    status TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_transfer_record_workspace
    ON transfer_record(workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS setting (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS snapshot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    workspace_id INTEGER NOT NULL REFERENCES workspace(id) ON DELETE CASCADE,
    commit_hash TEXT NOT NULL,
    trigger_type TEXT NOT NULL
        CHECK (trigger_type IN ('before_plan', 'after_plan', 'after_upload', 'manual')),
    subject TEXT NOT NULL,
    message TEXT,
    file_count INTEGER NOT NULL DEFAULT 0,
    committed_at INTEGER NOT NULL,
    recorded_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS ux_snapshot_commit
    ON snapshot(workspace_id, commit_hash);
CREATE INDEX IF NOT EXISTS ix_snapshot_workspace_time
    ON snapshot(workspace_id, committed_at DESC);

CREATE TABLE IF NOT EXISTS snapshot_file (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id INTEGER NOT NULL REFERENCES snapshot(id) ON DELETE CASCADE,
    rel_path TEXT NOT NULL,
    old_rel_path TEXT,
    change_type TEXT NOT NULL
        CHECK (change_type IN ('A', 'M', 'D', 'R', 'C', 'T')),
    UNIQUE(snapshot_id, rel_path)
);

CREATE INDEX IF NOT EXISTS ix_snapshot_file_snapshot
    ON snapshot_file(snapshot_id);
