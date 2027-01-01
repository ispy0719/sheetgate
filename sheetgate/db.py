"""SQLite 持久层：建表与连接管理。"""
import os
import sqlite3
import threading
import time

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def data_dir() -> str:
    d = os.environ.get("DATA_DIR") or os.path.join(BASE_DIR, "data")
    os.makedirs(d, exist_ok=True)
    return d


def db_path() -> str:
    return os.path.join(data_dir(), "app.db")


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL DEFAULT '',
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user' CHECK (role IN ('admin', 'user')),
    disabled INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL,
    expires_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    filename TEXT NOT NULL DEFAULT '',
    sheet_name TEXT NOT NULL DEFAULT '',
    sheet_id TEXT NOT NULL DEFAULT '',
    header_row INTEGER NOT NULL DEFAULT 0,
    key_column_name TEXT NOT NULL DEFAULT '',
    snapshot_json TEXT NOT NULL DEFAULT '{"version":1,"sheets":[]}',
    columns_json TEXT NOT NULL,
    col_formats_json TEXT NOT NULL DEFAULT '[]',
    key_col INTEGER NOT NULL DEFAULT 0,
    row_count INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS dataset_rows (
    dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    row_index INTEGER NOT NULL,
    key_value TEXT NOT NULL DEFAULT '',
    data_json TEXT NOT NULL,
    PRIMARY KEY (dataset_id, row_index)
);
CREATE INDEX IF NOT EXISTS idx_rows_key ON dataset_rows(dataset_id, key_value);

CREATE TABLE IF NOT EXISTS permissions (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    dataset_id INTEGER NOT NULL REFERENCES datasets(id) ON DELETE CASCADE,
    key_value TEXT NOT NULL,
    PRIMARY KEY (user_id, dataset_id, key_value)
);
CREATE INDEX IF NOT EXISTS idx_perms_dataset ON permissions(dataset_id, key_value);

CREATE TABLE IF NOT EXISTS downloads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    dataset_id INTEGER,
    dataset_name TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT '',
    row_count INTEGER NOT NULL DEFAULT 0,
    format TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);

-- 操作日志：仅管理员可查看。user_id 故意不加外键，账号删除后日志仍需保留
CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER,
    username TEXT NOT NULL DEFAULT '',
    display_name TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    action TEXT NOT NULL,
    action_label TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    detail TEXT NOT NULL DEFAULT '',
    ip TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_logs(action, id);
"""

_init_lock = threading.Lock()
_initialized = False


# 旧库（第一版只读模型）缺的列：启动时按需补齐
_DATASETS_MIGRATIONS = (
    ("sheet_id", "TEXT NOT NULL DEFAULT ''"),
    ("header_row", "INTEGER NOT NULL DEFAULT 0"),
    ("key_column_name", "TEXT NOT NULL DEFAULT ''"),
    ("snapshot_json", "TEXT NOT NULL DEFAULT '{\"version\":1,\"sheets\":[]}'"),
)


def _migrate(conn: sqlite3.Connection) -> None:
    existing = {r[1] for r in conn.execute("PRAGMA table_info(datasets)").fetchall()}
    for name, ddl in _DATASETS_MIGRATIONS:
        if name not in existing:
            conn.execute(f"ALTER TABLE datasets ADD COLUMN {name} {ddl}")
    conn.commit()


def init_db() -> None:
    global _initialized
    with _init_lock:
        if _initialized:
            return
        conn = sqlite3.connect(db_path(), timeout=15)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)
            conn.commit()
            _migrate(conn)
        finally:
            conn.close()
        _initialized = True


def reset_initialized_flag() -> None:
    """测试中切换 DATA_DIR 后重新建表。"""
    global _initialized
    _initialized = False


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def now() -> float:
    return time.time()
