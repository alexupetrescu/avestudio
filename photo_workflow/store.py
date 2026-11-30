"""Small persistent local workspace. One processing worker; independent HTTP requests."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import uuid


def now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, directory):
        self.root = Path(directory).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.database = self.root / 'workspace.sqlite3'
        with self.connect() as db:
            db.executescript('''
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, created TEXT NOT NULL, updated TEXT NOT NULL,
                    status TEXT NOT NULL, operation TEXT, progress INTEGER DEFAULT 0,
                    total INTEGER DEFAULT 0, message TEXT DEFAULT '', pause INTEGER DEFAULT 0,
                    document TEXT NOT NULL, config TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS assets (
                    job_id TEXT NOT NULL REFERENCES jobs(id), id TEXT NOT NULL,
                    document TEXT NOT NULL, PRIMARY KEY(job_id,id)
                );
                CREATE TABLE IF NOT EXISTS cache (
                    key TEXT PRIMARY KEY, document TEXT NOT NULL
                );
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def create(self, document, config):
        identifier = uuid.uuid4().hex
        with self.connect() as db:
            db.execute('INSERT INTO jobs(id,created,updated,status,document,config) VALUES(?,?,?,?,?,?)',
                       (identifier, now(), now(), 'ready', json.dumps(document), json.dumps(config)))
        return identifier

    def get(self, identifier):
        with self.connect() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (identifier,)).fetchone()
        if row is None:
            raise ValueError('Job was not found.')
        row = dict(row)
        row['document'], row['config'] = json.loads(row['document']), json.loads(row['config'])
        return row

    def list(self):
        with self.connect() as db:
            rows = db.execute('SELECT id,created,status,message,document FROM jobs ORDER BY created DESC').fetchall()
        return [{**{k: row[k] for k in ('id', 'created', 'status', 'message')},
                 'name': ', '.join(dict.fromkeys(c['school'] for c in json.loads(row['document'])['classes'])) or 'Empty export'}
                for row in rows]

    def update(self, identifier, **values):
        allowed = {'status', 'operation', 'progress', 'total', 'message', 'pause', 'config'}
        if not values or set(values) - allowed:
            raise ValueError('Invalid job update.')
        if 'config' in values:
            values['config'] = json.dumps(values['config'])
        values['updated'] = now()
        with self.connect() as db:
            db.execute('UPDATE jobs SET ' + ','.join(f'{key}=?' for key in values) + ' WHERE id=?',
                       [*values.values(), identifier])

    def enqueue(self, identifier, operation):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            active = db.execute("SELECT id FROM jobs WHERE status IN ('running','queued')").fetchone()
            if active:
                raise ValueError('Finish or pause the current operation first.')
            count = db.execute('UPDATE jobs SET status=?,operation=?,pause=0,progress=0,total=0,message=?,updated=? WHERE id=?',
                               ('queued', operation, 'Waiting to start', now(), identifier)).rowcount
            if not count:
                raise ValueError('Job was not found.')

    def pending(self):
        with self.connect() as db:
            row = db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY updated LIMIT 1").fetchone()
        return row['id'] if row else None

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='paused',message='Interrupted. Choose an operation to continue.' WHERE status IN ('running','queued')")

    def assets(self, identifier):
        with self.connect() as db:
            rows = db.execute('SELECT document FROM assets WHERE job_id=? ORDER BY id', (identifier,)).fetchall()
        return [json.loads(row['document']) for row in rows]

    def asset(self, identifier, asset_id):
        with self.connect() as db:
            row = db.execute('SELECT document FROM assets WHERE job_id=? AND id=?', (identifier, asset_id)).fetchone()
        if row is None:
            raise ValueError('Photo was not found.')
        return json.loads(row['document'])

    def put_asset(self, identifier, asset):
        with self.connect() as db:
            db.execute('INSERT INTO assets(job_id,id,document) VALUES(?,?,?) ON CONFLICT(job_id,id) DO UPDATE SET document=excluded.document',
                       (identifier, asset['id'], json.dumps(asset, allow_nan=False)))

    def remove_missing(self, identifier, present):
        with self.connect() as db:
            for row in db.execute('SELECT id FROM assets WHERE job_id=?', (identifier,)).fetchall():
                if row['id'] not in present:
                    db.execute('DELETE FROM assets WHERE job_id=? AND id=?', (identifier, row['id']))

    def cache_get(self, key):
        with self.connect() as db:
            row = db.execute('SELECT document FROM cache WHERE key=?', (key,)).fetchone()
        return json.loads(row['document']) if row else None

    def cache_set(self, key, value):
        with self.connect() as db:
            db.execute('INSERT INTO cache(key,document) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET document=excluded.document',
                       (key, json.dumps(value, allow_nan=False)))
