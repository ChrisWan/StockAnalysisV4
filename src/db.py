"""SQLite storage for holdings, recommendation history, backtest results and the journal.

Single-user, single-file database - no migration framework needed, schema
creation is idempotent (CREATE TABLE IF NOT EXISTS) and runs on every
connection open.
"""

import sqlite3

import config

# Module-level so tests can point it at a temporary file.
DB_FILE = config.DB_FILE

SCHEMA = """
CREATE TABLE IF NOT EXISTS holdings (
    symbol TEXT PRIMARY KEY,
    shares REAL NOT NULL,
    cost_basis_per_share REAL NOT NULL,
    purchase_date TEXT,
    notes TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recommendation_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    recorded_date TEXT NOT NULL,
    label TEXT NOT NULL,
    total_score REAL NOT NULL,
    sector_score REAL,
    growth_score REAL,
    technical_score REAL,
    profile TEXT NOT NULL,
    UNIQUE(symbol, recorded_date, profile)
);

CREATE TABLE IF NOT EXISTS backtest_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL,
    profile TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    holding_period_days INTEGER NOT NULL,
    run_at TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS label_track_records (
    symbol TEXT NOT NULL,
    profile TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    steps_evaluated INTEGER NOT NULL,
    fundamentals_available INTEGER NOT NULL,
    label_performance_json TEXT NOT NULL,
    PRIMARY KEY (symbol, profile)
);

CREATE TABLE IF NOT EXISTS theses (
    symbol TEXT PRIMARY KEY,
    thesis TEXT,
    exit_criteria TEXT,
    review_date TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    symbol TEXT,
    author TEXT NOT NULL,
    kind TEXT NOT NULL,
    body TEXT NOT NULL,
    data_json TEXT,
    run_id INTEGER
);

CREATE INDEX IF NOT EXISTS journal_entries_symbol ON journal_entries (symbol, created_at);

CREATE TABLE IF NOT EXISTS digest_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);
"""


# Columns added after the first release: (table, column, definition). Existing
# databases get them via ALTER TABLE; CREATE TABLE above stays the original
# shape so both paths end with the same schema.
ADDED_COLUMNS = [
    ('holdings', 'underlying_symbol', 'TEXT'),
]


def _add_missing_columns(connection):
    for table, column, definition in ADDED_COLUMNS:
        existing = {row['name'] for row in connection.execute(f'PRAGMA table_info({table})')}
        if column not in existing:
            connection.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    connection.commit()


def get_connection():
    """Open a connection to the database, creating the schema if needed."""
    connection = sqlite3.connect(DB_FILE)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    _add_missing_columns(connection)
    return connection
