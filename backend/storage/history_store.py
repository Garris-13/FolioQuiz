"""Immutable, versioned local snapshots scoped by owner. No uploaded PPTX or executable data stored."""
import hashlib
import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from project_paths import PROJECT_ROOT
from contextlib import contextmanager


@contextmanager
def connect():
    root = Path(os.environ.get('COURSEWORK_DATA_DIR', PROJECT_ROOT/'data'))
    root.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(root/'history.sqlite3', timeout=10)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS snapshots (id TEXT PRIMARY KEY, created TEXT NOT NULL, title TEXT NOT NULL, payload TEXT NOT NULL, digest TEXT NOT NULL, owner TEXT)')
            if 'owner' not in {r[1] for r in db.execute('PRAGMA table_info(snapshots)')}:
                db.execute('ALTER TABLE snapshots ADD COLUMN owner TEXT')
            yield db
    finally:
        db.close()


def save(owner, snapshot, title):
    token = uuid.uuid4().hex
    created = datetime.now(timezone.utc).isoformat()
    payload = json.dumps(dict(version=1, created=created, **snapshot), ensure_ascii=False, separators=(',', ':'))
    digest = hashlib.sha256(payload.encode('utf-8')).hexdigest()
    with connect() as db:
        db.execute('INSERT INTO snapshots (id,created,title,payload,digest,owner) VALUES (?,?,?,?,?,?)', (token,created,title,payload,digest,owner))
    return dict(id=token, created=created, title=title)


def listing(owner):
    with connect() as db:
        return [dict(row) for row in db.execute('SELECT id,created,title FROM snapshots WHERE owner=? ORDER BY rowid DESC LIMIT 100', (owner,))]


def load(owner, token):
    with connect() as db:
        row = db.execute('SELECT payload,digest FROM snapshots WHERE id=? AND owner=?', (token, owner)).fetchone()
    if row is None:
        raise KeyError(token)
    payload = row['payload']
    if hashlib.sha256(payload.encode('utf-8')).hexdigest() != row['digest']:
        raise ValueError('历史记录校验失败，请使用备份恢复。')
    snapshot = json.loads(payload)
    if snapshot.get('version') != 1:
        raise ValueError('历史记录版本暂不支持。')
    return snapshot


def claim_legacy(owner):
    with connect() as db:
        return db.execute('UPDATE snapshots SET owner=? WHERE owner IS NULL', (owner,)).rowcount


def usage():
    with connect() as db:
        return {r['owner']: r['n'] for r in db.execute('SELECT owner,count(*) AS n FROM snapshots GROUP BY owner')}


def purge(owner):
    with connect() as db:
        return db.execute('DELETE FROM snapshots WHERE owner=?', (owner,)).rowcount
