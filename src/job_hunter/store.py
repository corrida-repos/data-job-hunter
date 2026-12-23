"""Durable vacancy identity, source history, freshness and notification outbox."""
import json
import sqlite3
from datetime import timedelta
from pathlib import Path
from uuid import uuid4
from .models import canonical_url, parse_date, utcnow
from .posting_dates import publication_candidate


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
            CREATE TABLE IF NOT EXISTS vacancies (
                id TEXT PRIMARY KEY, company TEXT NOT NULL, first_seen TEXT NOT NULL,
                payload TEXT NOT NULL, detected_at TEXT, delivered_at TEXT, message_id TEXT);
            CREATE TABLE IF NOT EXISTS aliases (
                alias TEXT PRIMARY KEY, vacancy_id TEXT NOT NULL REFERENCES vacancies(id));
            CREATE TABLE IF NOT EXISTS observations (
                vacancy_id TEXT NOT NULL, source_url TEXT NOT NULL, kind TEXT NOT NULL,
                observed_at TEXT NOT NULL, publication TEXT, payload TEXT NOT NULL,
                PRIMARY KEY(vacancy_id,source_url));
            CREATE TABLE IF NOT EXISTS source_checks (
                id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL, summary TEXT NOT NULL);
        ''')

    def observe(self, job, assessment, *, kind='official', author=None):
        now = utcnow()
        aliases = {f'{job.company_id}:url:{canonical_url(job.url)}'}
        for url in job.metadata.get('application_links', []):
            aliases.add(f'{job.company_id}:url:{canonical_url(url)}')
        requisition = job.metadata.get('requisition_id')
        if requisition:
            aliases.add(f'{job.company_id}:req:{requisition}')
        if job.source_id and kind == 'official':
            aliases.add(f'{job.company_id}:source:{job.metadata.get("adapter", "")}:id:{job.source_id}')
        candidate = publication_candidate(job, accept_employer_dates=True)
        publication = parse_date(candidate['value']) if candidate else None
        fresh = publication is not None and now-timedelta(hours=48) <= publication <= now
        payload = {'company': job.company, 'title': job.title, 'link': job.url,
                   'kind': kind, 'author': author, 'publication': candidate,
                   'freshness': 'confirmed' if fresh else 'unverified' if publication is None or publication > now else 'expired',
                   'assessment': assessment, 'location': job.location}
        with self.db:
            ids = {row[0] for alias in aliases for row in self.db.execute('SELECT vacancy_id FROM aliases WHERE alias=?', (alias,))}
            if ids:
                rows = [self.db.execute('SELECT * FROM vacancies WHERE id=?', (item,)).fetchone() for item in ids]
                rows.sort(key=lambda row: (row['delivered_at'] is None, row['detected_at'] is None, row['first_seen']))
                identity = rows[0]['id']
                for duplicate in rows[1:]:
                    other = duplicate['id']
                    self.db.execute('UPDATE aliases SET vacancy_id=? WHERE vacancy_id=?', (identity, other))
                    self.db.execute('INSERT OR IGNORE INTO observations SELECT ?,source_url,kind,observed_at,publication,payload FROM observations WHERE vacancy_id=?', (identity, other))
                    self.db.execute('DELETE FROM observations WHERE vacancy_id=?', (other,))
                    self.db.execute('DELETE FROM vacancies WHERE id=?', (other,))
            else:
                identity = str(uuid4())
                self.db.execute('INSERT INTO vacancies(id,company,first_seen,payload) VALUES(?,?,?,?)', (identity,job.company_id,now.isoformat(),json.dumps(payload)))
            self.db.executemany('INSERT OR IGNORE INTO aliases VALUES(?,?)', [(alias,identity) for alias in aliases])
            self.db.execute('INSERT OR REPLACE INTO observations VALUES(?,?,?,?,?,?)', (identity,canonical_url(job.url),kind,now.isoformat(),publication.isoformat() if publication else None,json.dumps(payload)))
            if fresh and assessment:
                self.db.execute('UPDATE vacancies SET detected_at=?, payload=? WHERE id=? AND detected_at IS NULL', (now.isoformat(),json.dumps(payload),identity))
        return identity

    def pending(self):
        return self.db.execute('SELECT * FROM vacancies WHERE detected_at IS NOT NULL AND delivered_at IS NULL ORDER BY detected_at').fetchall()

    def delivered(self, identity, message_id):
        with self.db:
            self.db.execute('UPDATE vacancies SET delivered_at=?, message_id=? WHERE id=?', (utcnow().isoformat(),message_id,identity))

    def checked(self, source_id, started, summary):
        with self.db:
            self.db.execute('INSERT INTO source_checks(source_id,started_at,finished_at,summary) VALUES(?,?,?,?)', (source_id,started.isoformat(),utcnow().isoformat(),json.dumps(summary)))

    def last_check(self, source_id):
        row = self.db.execute('SELECT finished_at FROM source_checks WHERE source_id=? ORDER BY id DESC LIMIT 1', (source_id,)).fetchone()
        return parse_date(row[0]) if row else None
