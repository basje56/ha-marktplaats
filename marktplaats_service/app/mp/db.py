"""SQLite storage. One short-lived connection per transaction (WAL mode), which
is plenty for a handful of users and one scheduler thread."""

from __future__ import annotations

from contextlib import contextmanager
import sqlite3
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 6
# Older databases are upgraded step by step in Database._init_schema.
MIGRATIONS = {
    2: ["ALTER TABLE feeds ADD COLUMN total_results INTEGER",
        "ALTER TABLE feeds ADD COLUMN total_at REAL"],
    3: ["ALTER TABLE results ADD COLUMN price_known INTEGER NOT NULL DEFAULT 1",
        # Existing rows: judge by the text ('€ 25.00' / 'Gratis' = a real amount).
        "UPDATE results SET price_known = CASE WHEN price_text LIKE '€%' OR price_text = 'Gratis' "
        "THEN 1 ELSE 0 END WHERE price_text IS NOT NULL"],
    4: ["ALTER TABLE users ADD COLUMN email TEXT"],
    5: ["ALTER TABLE searches ADD COLUMN link TEXT",
        "ALTER TABLE searches ADD COLUMN filters TEXT",
        "ALTER TABLE feeds ADD COLUMN filters TEXT"],
    6: ["ALTER TABLE results ADD COLUMN details TEXT",
        "ALTER TABLE results ADD COLUMN price_before REAL",
        "ALTER TABLE results ADD COLUMN price_dropped_at REAL"],
}

SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    home_zip TEXT,
    email TEXT,                       -- where focus notifications go (NULL = none)
    is_admin INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);

-- A feed is one distinct request to marktplaats.nl. Identical searches of
-- different users share one feed (and thus one request).
CREATE TABLE feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT NOT NULL UNIQUE,
    query TEXT NOT NULL,
    zip_code TEXT,
    distance_km INTEGER,
    price_min INTEGER,
    price_max INTEGER,
    next_due_at REAL NOT NULL DEFAULT 0,
    last_success_at REAL,
    last_full_at REAL,
    force_full INTEGER NOT NULL DEFAULT 1,
    fail_count INTEGER NOT NULL DEFAULT 0,
    backoff_until REAL,
    idle_runs INTEGER NOT NULL DEFAULT 0,
    last_status TEXT,
    last_error TEXT,
    total_results INTEGER,            -- matches at marktplaats.nl, from the last full fetch
    total_at REAL,
    filters TEXT                      -- JSON from a Marktplaats search link (see mplink.py)
);

CREATE TABLE searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    feed_id INTEGER REFERENCES feeds(id),
    query TEXT NOT NULL,
    exclude TEXT NOT NULL DEFAULT '[]',
    price_min INTEGER,
    price_max INTEGER,
    distance_km INTEGER,              -- NULL = heel Nederland
    kind TEXT NOT NULL CHECK (kind IN ('focus', 'follow')),
    interval_minutes INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    baseline_pending INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    last_viewed_at REAL,
    link TEXT,                        -- pasted Marktplaats search link (NULL = none)
    filters TEXT                      -- what was read from that link (JSON)
);
CREATE INDEX searches_user ON searches(user_id);
CREATE INDEX searches_feed ON searches(feed_id);

-- 'visible' = shown; 'expired' / 'hidden' keep only the id (a tombstone) so the
-- listing is not announced as new again.
CREATE TABLE results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
    listing_id TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'visible' CHECK (state IN ('visible', 'expired', 'hidden')),
    title TEXT,
    description TEXT,
    price REAL,
    price_text TEXT,
    price_known INTEGER NOT NULL DEFAULT 1,   -- 0 for "Bieden", "Zie omschrijving" ...
    link TEXT,
    image_url TEXT,
    city TEXT,
    listing_date TEXT,
    first_seen_at REAL NOT NULL,
    seen_at REAL,
    favourite INTEGER NOT NULL DEFAULT 0,
    details TEXT,                     -- '2021 · 112.812 km · Elektrisch · Automaat'
    price_before REAL,                -- price before it was lowered (NULL = not lowered)
    price_dropped_at REAL,            -- when it was last lowered
    UNIQUE (search_id, listing_id)
);
CREATE INDEX results_search_state ON results(search_id, state, seen_at);

CREATE TABLE request_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    feed_id INTEGER,
    mode TEXT,
    outcome TEXT NOT NULL,
    http_status INTEGER,
    results INTEGER,
    requests INTEGER NOT NULL DEFAULT 1,
    duration_ms INTEGER
);
CREATE INDEX request_log_ts ON request_log(ts);

CREATE TABLE system_state (
    key TEXT PRIMARY KEY,
    value TEXT
);
"""


class Database:
    """Creates the schema on first use and hands out transactions."""

    def __init__(self, path: Path | str) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _init_schema(self) -> None:
        conn = self._connect()
        try:
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.executescript(SCHEMA)
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                conn.commit()
            elif version > SCHEMA_VERSION:
                raise RuntimeError(
                    f"Database is from a newer version (schema {version} > {SCHEMA_VERSION})"
                )
            else:
                for target in range(version + 1, SCHEMA_VERSION + 1):
                    for statement in MIGRATIONS[target]:
                        conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {target}")
                conn.commit()
        finally:
            conn.close()

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A transaction: commits on success, rolls back on any exception."""
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()
