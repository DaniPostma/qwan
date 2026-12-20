-- 0001_initial.sql — all §4.4.4 tables
-- Applied once, forward-only. Checksum recorded in schema_migrations.

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,
  applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY,
  root TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL, last_opened_at TEXT NOT NULL,
  bank_path TEXT, bank_digest TEXT,
  dataset_path TEXT, config_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  client_id TEXT NOT NULL, bank_digest TEXT NOT NULL,
  title TEXT NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL, deleted_at TEXT,
  meta_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS sessions_by_client ON sessions(client_id, updated_at DESC) WHERE deleted_at IS NULL;

CREATE TABLE IF NOT EXISTS query_cards (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  ordinal INTEGER NOT NULL,
  question TEXT NOT NULL, answer TEXT,
  status TEXT NOT NULL CHECK (status IN ('pending','certified','abstained','error','cancelled')),
  reason_code TEXT, proof_id TEXT, bank_digest TEXT NOT NULL,
  options_json TEXT NOT NULL, context_json TEXT NOT NULL DEFAULT '{}',
  timing_json TEXT, nearest_misses_json TEXT, warnings_json TEXT,
  created_at TEXT NOT NULL, completed_at TEXT,
  UNIQUE(session_id, ordinal)
);
CREATE INDEX IF NOT EXISTS cards_by_proof ON query_cards(proof_id);

CREATE TABLE IF NOT EXISTS drafts (
  id TEXT PRIMARY KEY, client_id TEXT NOT NULL, kind TEXT NOT NULL,
  ref_id TEXT, content TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS proofs (
  proof_id TEXT PRIMARY KEY,
  bank_digest TEXT NOT NULL, admitted INTEGER NOT NULL, abstained INTEGER NOT NULL,
  goal TEXT NOT NULL, claim TEXT NOT NULL, root TEXT, rejection TEXT NOT NULL DEFAULT '',
  consistency_energy REAL, consistency_threshold REAL,
  spectral_gap_value REAL, spectral_gap_threshold REAL, confidence REAL,
  node_count INTEGER NOT NULL, source_count INTEGER NOT NULL,
  certificate_json TEXT NOT NULL,
  certificate_sha256 TEXT NOT NULL,
  created_at TEXT NOT NULL,
  CHECK (admitted + abstained = 1)
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  workspace_id TEXT NOT NULL REFERENCES workspaces(id),
  kind TEXT NOT NULL CHECK (kind IN ('compile','train','eval','ablate','scrape')),
  subject TEXT, status TEXT NOT NULL CHECK (status IN
    ('queued','running','verifying','promoting','completed','failed','cancelled','interrupted')),
  resumable INTEGER NOT NULL DEFAULT 0,
  stop_reason TEXT, error_code TEXT, error_json TEXT,
  bank_path TEXT, bank_digest TEXT, parent_run_id TEXT,
  budget_json TEXT, created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT,
  heartbeat_at TEXT, checkpoint_json TEXT
);
CREATE INDEX IF NOT EXISTS runs_active ON runs(status)
  WHERE status IN ('queued','running','verifying','promoting');

CREATE TABLE IF NOT EXISTS run_events (
  run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL, ts TEXT NOT NULL, kind TEXT NOT NULL,
  phase TEXT, subphase TEXT, level TEXT, payload_json TEXT NOT NULL,
  PRIMARY KEY (run_id, seq)
);
CREATE INDEX IF NOT EXISTS run_events_by_kind ON run_events(run_id, kind, seq);

CREATE TABLE IF NOT EXISTS notifications (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
  severity TEXT NOT NULL CHECK (severity IN ('info','success','warning','error')),
  ref_json TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, read_at TEXT,
  snoozed_until TEXT, dismissed_at TEXT
);
CREATE INDEX IF NOT EXISTS notifications_unread ON notifications(created_at DESC)
  WHERE read_at IS NULL AND dismissed_at IS NULL;

CREATE TABLE IF NOT EXISTS ui_state (
  client_id TEXT NOT NULL, key TEXT NOT NULL, value_json TEXT NOT NULL,
  updated_at TEXT NOT NULL, PRIMARY KEY (client_id, key)
);

CREATE TABLE IF NOT EXISTS proof_view (
  client_id TEXT NOT NULL, proof_id TEXT NOT NULL, bank_digest TEXT NOT NULL,
  selected_node TEXT, expanded_json TEXT NOT NULL DEFAULT '[]',
  scroll_anchor TEXT, diff_peer TEXT, updated_at TEXT NOT NULL,
  PRIMARY KEY (client_id, proof_id)
);

CREATE TABLE IF NOT EXISTS view_state (
  client_id TEXT NOT NULL, view TEXT NOT NULL, key TEXT NOT NULL,
  value_json TEXT NOT NULL, updated_at TEXT NOT NULL,
  PRIMARY KEY (client_id, view, key)
);

CREATE TABLE IF NOT EXISTS pins (
  client_id TEXT NOT NULL, kind TEXT NOT NULL, ref_id TEXT NOT NULL,
  label TEXT NOT NULL, meta_json TEXT NOT NULL DEFAULT '{}',
  pinned_at TEXT NOT NULL, PRIMARY KEY (client_id, kind, ref_id)
);

CREATE TABLE IF NOT EXISTS recents (
  client_id TEXT NOT NULL, kind TEXT NOT NULL, ref_id TEXT NOT NULL,
  label TEXT NOT NULL, visited_at TEXT NOT NULL,
  PRIMARY KEY (client_id, kind, ref_id)
);

CREATE TABLE IF NOT EXISTS command_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT NOT NULL,
  text TEXT NOT NULL, source TEXT NOT NULL CHECK (source IN ('cli','palette','command_line',':')),
  exit_code INTEGER, ran_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS search_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT NOT NULL,
  scope TEXT NOT NULL CHECK (scope IN ('palette','quick_open','workspace')),
  query TEXT NOT NULL, submitted_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT NOT NULL,
  action_id TEXT NOT NULL, label TEXT NOT NULL, inverse_json TEXT NOT NULL,
  created_at TEXT NOT NULL, undone_at TEXT
);

CREATE TABLE IF NOT EXISTS action_audit (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL,
  kind TEXT NOT NULL, actor TEXT NOT NULL, payload_json TEXT NOT NULL, at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dataset_records (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('inbox','accepted','rejected','duplicate')),
  quality REAL, source TEXT, license TEXT, tags_json TEXT NOT NULL DEFAULT '[]',
  reason TEXT, added_at TEXT NOT NULL, reviewed_at TEXT
);

CREATE TABLE IF NOT EXISTS eval_runs (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, suite_path TEXT NOT NULL,
  suite_sha256 TEXT NOT NULL, bank_digest TEXT NOT NULL, baseline_bank_digest TEXT,
  total INTEGER NOT NULL, passed INTEGER NOT NULL, abstained INTEGER NOT NULL,
  failed INTEGER NOT NULL, invalid_proof INTEGER NOT NULL,
  gate_result TEXT NOT NULL CHECK (gate_result IN ('pass','fail')),
  created_at TEXT NOT NULL, result_json TEXT NOT NULL
);
