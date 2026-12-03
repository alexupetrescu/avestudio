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
            rows = db.execute('SELECT id,created,updated,status,message,document FROM jobs ORDER BY updated DESC').fetchall()
            counts = {r['job_id']: dict(r) for r in db.execute("SELECT job_id,COUNT(*) AS indexed,SUM(CASE WHEN json_extract(document,'$.review')='approved' THEN 1 ELSE 0 END) AS approved FROM assets GROUP BY job_id").fetchall()}
        result = []
        for row in rows:
            document = json.loads(row['document'])
            classrooms = [{**{k: c.get(k, '') for k in ('id', 'name', 'school', 'school_id', 'session')},
                           'children': sum(child['class_id'] == c['id'] for child in document['children'])} for c in document['classes']]
            result.append({**{k: row[k] for k in ('id', 'created', 'updated', 'status', 'message')},
                           'name': classrooms[0]['name'] if len(classrooms) == 1 else f'{len(classrooms)} classrooms',
                           'school': ', '.join(dict.fromkeys(c['school'] for c in classrooms)),
                           'classrooms': classrooms, 'classes': len(classrooms), 'children': len(document['children']),
                           'indexed': counts.get(row['id'], {}).get('indexed', 0), 'approved': counts.get(row['id'], {}).get('approved', 0)})
        return result

    def replace_snapshot(self, identifier, document, config):
        """Commit an explicitly extended batch without touching indexed files or reviews."""
        with self.connect() as db:
            db.execute('UPDATE jobs SET document=?,config=?,updated=? WHERE id=?',
                       (json.dumps(document, allow_nan=False), json.dumps(config, allow_nan=False), now(), identifier))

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

    def commit_resync(self, identifier, document, config, assets, message=None):
        """Publish the refreshed snapshot and affected assignments in one transaction."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT status FROM jobs WHERE id=?', (identifier,)).fetchone()
            if row is None or row['status'] in ('running', 'queued'):
                raise ValueError('Finish or pause this school before resyncing.')
            db.execute('UPDATE jobs SET document=?,config=?,message=?,updated=? WHERE id=?',
                       (json.dumps(document, allow_nan=False), json.dumps(config, allow_nan=False),
                        message if message is not None else 'Website data resynced. Existing reviews were kept; create a new export for updated orders.', now(), identifier))
            db.executemany('UPDATE assets SET document=? WHERE job_id=? AND id=?',
                           [(json.dumps(asset, allow_nan=False), identifier, asset['id']) for asset in assets])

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

    def enqueue_many(self, identifiers, operation):
        if not isinstance(identifiers, list) or not 1 <= len(identifiers) <= 100 or not all(isinstance(value, str) for value in identifiers) or len(set(identifiers)) != len(identifiers):
            raise ValueError('Choose distinct school batches to process.')
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('running','queued')").fetchone():
                raise ValueError('Finish or pause the current operation first.')
            if any(not db.execute('SELECT 1 FROM jobs WHERE id=?', (identifier,)).fetchone() for identifier in identifiers):
                raise ValueError('School batch was not found.')
            for identifier in identifiers:
                db.execute("UPDATE jobs SET status='queued',operation=?,pause=0,progress=0,total=0,message='Waiting to process school',updated=? WHERE id=?", (operation, now(), identifier))

    def put_assets(self, identifier, assets):
        with self.connect() as db:
            db.executemany('UPDATE assets SET document=? WHERE job_id=? AND id=?',
                           [(json.dumps(asset, allow_nan=False), identifier, asset['id']) for asset in assets])

    def pending(self):
        with self.connect() as db:
            row = db.execute("SELECT id FROM jobs WHERE status='queued' ORDER BY updated LIMIT 1").fetchone()
        return row['id'] if row else None

    def recover(self):
        with self.connect() as db:
            db.execute("UPDATE jobs SET status='paused',message='Interrupted. Choose an operation to continue.' WHERE status IN ('running','queued')")

    def reset_sorting(self, model, threshold, margin):
        """Explicit maintenance action, invoked only after a verified backup."""
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("SELECT 1 FROM jobs WHERE status IN ('running','queued')").fetchone():
                raise ValueError('Finish or pause all operations before resetting sorting.')
            counts = {'jobs': db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0],
                      'assets': db.execute('SELECT COUNT(*) FROM assets').fetchone()[0],
                      'cache_entries': db.execute('SELECT COUNT(*) FROM cache').fetchone()[0]}
            for row in db.execute('SELECT id,document,config FROM jobs').fetchall():
                document, old = json.loads(row['document']), json.loads(row['config'])
                keep = ('import_folder', 'sources', 'dataset', 'recipes', 'reference_replacements')
                config = {k: old[k] for k in keep if k in old}
                config.update(device='cpu', threshold=threshold, margin=margin, engine_model=model, pilot_limit=50,
                              class_ids=[c['id'] for c in document['classes']], print_selections={}, last_export=None,
                              matching_stale=False, reference_exclusions=[], sorting_reset_at=now())
                db.execute("UPDATE jobs SET config=?,status='ready',operation=NULL,progress=0,total=0,pause=0,message=?,updated=? WHERE id=?",
                           (json.dumps(config), 'Sorting reset for YuNet + SFace. Check references and scan the JPEG folder to start again.', now(), row['id']))
            db.execute('DELETE FROM assets')
            db.execute('DELETE FROM cache')
        return counts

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
