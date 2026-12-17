"""Incremental run history with one fully durable transaction per safety boundary."""
from __future__ import annotations

import errno
import json
from pathlib import Path
import sqlite3

from .fileops import sync_directory


class Entry(dict):
    def __init__(self, values, owner, index):
        super().__init__(values)
        self.owner, self.index = owner, index

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.owner.dirty.add(self.index)

    def update(self, *args, **kwargs):
        for key, value in dict(*args, **kwargs).items():
            self[key] = value


class RunState(dict):
    def __init__(self, values):
        super().__init__({**values, 'entries': []})
        self.dirty = set()
        self.header_dirty = True
        self.connection = None
        self.last_payload_bytes = 0
        for value in values.get('entries', []):
            self.append_entry(value)

    def __setitem__(self, key, value):
        super().__setitem__(key, value)
        self.header_dirty = True

    def append_entry(self, values):
        index = len(self['entries'])
        entry = Entry(values, self, index)
        self['entries'].append(entry)
        self.dirty.add(index)
        return entry

    def close(self):
        if self.connection is not None:
            self.connection.close()
            self.connection = None


def connect(path: Path):
    connection = sqlite3.connect(path, timeout=5)
    try:
        if connection.execute('PRAGMA journal_mode=DELETE').fetchone()[0] != 'delete':
            raise OSError('Durable rollback journal mode is unavailable')
        connection.execute('PRAGMA synchronous=EXTRA')
        if connection.execute('PRAGMA synchronous').fetchone()[0] != 3:
            raise OSError('Durable SQLite synchronization is unavailable')
        return connection
    except BaseException:
        connection.close()
        raise


def save(path: Path, run: RunState):
    try:
        if run.connection is None:
            run.connection = connect(path)
        connection = run.connection
        written = 0
        with connection:
            connection.execute('CREATE TABLE IF NOT EXISTS metadata (id INTEGER PRIMARY KEY CHECK(id=1), payload TEXT NOT NULL)')
            connection.execute('CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY, payload TEXT NOT NULL)')
            if run.header_dirty:
                payload = json.dumps({k: v for k, v in run.items() if k != 'entries'}, separators=(',', ':'))
                connection.execute('INSERT OR REPLACE INTO metadata VALUES (1, ?)', (payload,))
                written += len(payload.encode())
            for index in sorted(run.dirty):
                payload = json.dumps(run['entries'][index], separators=(',', ':'))
                connection.execute('INSERT OR REPLACE INTO entries VALUES (?, ?)', (index, payload))
                written += len(payload.encode())
        # EXTRA synchronizes rollback-journal deletion; also explicitly sync the
        # containing directory before a caller is allowed to mutate any media.
        sync_directory(path.parent)
        run.last_payload_bytes = written
        run.dirty.clear()
        run.header_dirty = False
    except sqlite3.Error as error:
        result = getattr(error, 'sqlite_errorcode', 0)
        full = (result & 255) == 13 or str(error) == 'database or disk is full'
        code = errno.ENOSPC if full else errno.EIO
        raise OSError(code, f'Unable to durably save run history: {error}', str(path)) from error


def read(path: Path) -> RunState:
    # mode=rw prevents accidental creation while allowing SQLite to recover a
    # hot rollback journal after a killed writer. Never discard that sidecar.
    try:
        with sqlite3.connect(path.resolve().as_uri() + '?mode=rw', uri=True) as connection:
            header, = connection.execute('SELECT payload FROM metadata WHERE id=1').fetchone()
            values = json.loads(header)
            rows = connection.execute('SELECT id, payload FROM entries ORDER BY id').fetchall()
            if [row[0] for row in rows] != list(range(len(rows))):
                raise ValueError('Non-contiguous history entries')
            if not isinstance(values, dict) or values.get('run_id') != path.stem:
                raise ValueError('Invalid run metadata or identifier')
            values['entries'] = [json.loads(row[1]) for row in rows]
            if any(not isinstance(entry, dict) for entry in values['entries']):
                raise ValueError('Invalid history entry')
            run = RunState(values)
            if run.get('schema_version') != 3:
                raise ValueError('Unsupported transactional history schema')
            run.dirty.clear()
            run.header_dirty = False
            return run
    except (sqlite3.Error, TypeError, ValueError) as error:
        raise ValueError(f'Invalid transactional run history: {path}: {error}') from error
    finally:
        if 'connection' in locals():
            connection.close()
