"""SQLite schema for the library, shared by initial setup and legacy startup checks."""


def initialize_library(connection):
    connection.execute('PRAGMA journal_mode=WAL')
    connection.execute('PRAGMA synchronous=NORMAL')
    connection.execute('CREATE TABLE IF NOT EXISTS works (id TEXT PRIMARY KEY, metadata BLOB NOT NULL)')
    connection.execute(
        'CREATE TABLE IF NOT EXISTS work_favorites (source TEXT, id TEXT, metadata BLOB NOT NULL, updated REAL NOT NULL, PRIMARY KEY(source,id))'
    )
    ensure_personal_tables(connection)


def ensure_personal_tables(connection):
    connection.execute(
        'CREATE TABLE IF NOT EXISTS favorites (kind TEXT, id TEXT, metadata BLOB NOT NULL, PRIMARY KEY(kind,id))'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS following (id TEXT PRIMARY KEY, metadata BLOB NOT NULL, updated REAL NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS search_history (id TEXT PRIMARY KEY, metadata BLOB NOT NULL, updated REAL NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS reading_progress (id TEXT PRIMARY KEY, metadata BLOB NOT NULL, updated REAL NOT NULL)'
    )
    connection.execute(
        'CREATE TABLE IF NOT EXISTS reading_pace (id INTEGER PRIMARY KEY, metadata BLOB NOT NULL)'
    )
