"""Durable vacancy identity, source history, freshness and notification outbox."""
import json
import re
import sqlite3
from urllib.parse import urlsplit, parse_qs
from datetime import timedelta
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from .models import canonical_url, parse_date, utcnow
from .posting_dates import publication_candidate, publication_window


def acknowledged(row):
    return bool(row['delivered_at'] or row['message_id'] or row['acknowledged_at'])


class Store:
    def __init__(self, path):
        self.path = str(path)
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
            CREATE TABLE IF NOT EXISTS runner_runs (
                run_id TEXT PRIMARY KEY, event TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, checked_sources INTEGER);
            CREATE TABLE IF NOT EXISTS imported_announcements (
                digest TEXT PRIMARY KEY, imported_at TEXT NOT NULL, disposition TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS coverage_events (
                source_id TEXT NOT NULL, recorded_at TEXT NOT NULL, previous TEXT, current TEXT NOT NULL, evidence TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source_checks (
                id INTEGER PRIMARY KEY, source_id TEXT NOT NULL, started_at TEXT NOT NULL,
                finished_at TEXT NOT NULL, summary TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source_state (
                source_id TEXT NOT NULL, environment TEXT NOT NULL,
                first_due_at TEXT NOT NULL, next_safe_at TEXT,
                first_attempted_at TEXT, attempted_count INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(source_id,environment));
            CREATE TABLE IF NOT EXISTS undated_lookup_state (
                source_id TEXT NOT NULL, environment TEXT NOT NULL,
                cursor INTEGER NOT NULL DEFAULT 0,
                resolved INTEGER NOT NULL DEFAULT 0,
                attempted INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0,
                deferred INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY(source_id,environment));
            CREATE TABLE IF NOT EXISTS host_cooldowns (
                host TEXT NOT NULL, environment TEXT NOT NULL,
                next_safe_at_utc REAL NOT NULL,
                PRIMARY KEY(host,environment));
        ''')
        # Add additive columns for deployments with older schemas.
        for statement in (
            "ALTER TABLE vacancies ADD COLUMN validity_end TEXT",
            "ALTER TABLE vacancies ADD COLUMN superseded_by TEXT",
            "ALTER TABLE vacancies ADD COLUMN terminal_reason TEXT",
            "ALTER TABLE vacancies ADD COLUMN uncertain_send TEXT",
            "ALTER TABLE vacancies ADD COLUMN publication_kind TEXT",
            "ALTER TABLE vacancies ADD COLUMN publication_precision TEXT",
            "ALTER TABLE vacancies ADD COLUMN next_retry_at TEXT",
            "ALTER TABLE vacancies ADD COLUMN failure_kind TEXT",
            "ALTER TABLE vacancies ADD COLUMN acknowledged_at TEXT",
        ):
            try:
                self.db.execute(statement)
            except sqlite3.OperationalError:
                pass

    def load_host_cooldowns(self, environment, *, now=None):
        now=(now or utcnow()).timestamp()
        with self.db:
            self.db.execute(
                'DELETE FROM host_cooldowns WHERE next_safe_at_utc<=?', (now,))
            rows=self.db.execute(
                'SELECT host,next_safe_at_utc FROM host_cooldowns '
                'WHERE environment=? AND next_safe_at_utc>? ',
                (environment,now)).fetchall()
        return {row['host']:row['next_safe_at_utc'] for row in rows}

    def save_host_cooldowns(self, environment, cooldowns, *, now=None):
        now=(now or utcnow()).timestamp()
        with self.db:
            for host, deadline in cooldowns.items():
                if not isinstance(host,str) or not host:
                    raise ValueError('Cooldown host must be a non-empty string')
                deadline=float(deadline)
                if deadline<=now:
                    continue
                self.db.execute(
                    'INSERT INTO host_cooldowns(host,environment,next_safe_at_utc) '
                    'VALUES(?,?,?) ON CONFLICT(host,environment) DO UPDATE SET '
                    'next_safe_at_utc=MAX(host_cooldowns.next_safe_at_utc,'
                    'excluded.next_safe_at_utc)',
                    (host,environment,deadline))
            self.db.execute(
                'DELETE FROM host_cooldowns WHERE next_safe_at_utc<=?', (now,))

    def save_host_cooldown(self, environment, host, deadline):
        if not isinstance(host,str) or not host:
            raise ValueError('Cooldown host must be a non-empty string')
        deadline=float(deadline)
        with sqlite3.connect(self.path, timeout=30) as db:
            db.execute(
                'INSERT INTO host_cooldowns(host,environment,next_safe_at_utc) '
                'VALUES(?,?,?) ON CONFLICT(host,environment) DO UPDATE SET '
                'next_safe_at_utc=MAX(host_cooldowns.next_safe_at_utc,'
                'excluded.next_safe_at_utc)',
                (host,environment,deadline))

    def observe(self, job, assessment, *, kind='official', author=None):
        now = utcnow()
        aliases = {f'{job.company_id}:url:{canonical_url(job.url)}'}
        for url in job.metadata.get('application_links', []):
            if not isinstance(url,str):
                continue
            p=urlsplit(url)
            query=parse_qs(p.query)
            vacancy_path=bool(re.search(r'(?:/jobs?/|/job/|/careers/job/|/position/|/vacanc(?:y|ies)/|/vagas/)',p.path,re.I))
            requisition_query=bool(query.keys() & {'gh_jid','ashby_jid','jobid','job_id','requisition_id','req_id','id'})
            if p.scheme=='https' and (vacancy_path or requisition_query):
                aliases.add(f'{job.company_id}:url:{canonical_url(url)}')
        requisition = job.metadata.get('requisition_id')
        if requisition:
            aliases.add(f'{job.company_id}:req:{requisition}')
        if job.source_id and kind == 'official':
            aliases.add(f'{job.company_id}:source:{job.metadata.get("adapter", "")}:id:{job.source_id}')
        candidate = publication_candidate(job, accept_employer_dates=True)
        publication = parse_date(candidate['value']) if candidate else None
        freshness = publication_window(candidate, now)
        valid_through = parse_date(job.valid_through)
        closed = bool(job.metadata.get('closed') or job.metadata.get('superseded')
                      or valid_through and valid_through <= now)
        payload = {'company': job.company, 'title': job.title, 'link': job.url,
                   'kind': kind, 'author': author, 'publication': candidate,
                   'freshness': freshness,
                   'valid_through': valid_through.isoformat() if valid_through else None,
                   'assessment': assessment, 'location': job.location,
                   'publication_precision':'day' if candidate and re.fullmatch(r'\d{4}-\d{2}-\d{2}',str(candidate['value'])) else 'timestamp'}
        with self.db:
            existing = None
            ids = {row[0] for alias in aliases for row in self.db.execute('SELECT vacancy_id FROM aliases WHERE alias=?', (alias,))}
            if ids:
                # Resolve each identity separately. Employers can reuse the
                # same listing URL for two different requisitions.
                known={item: {r[0] for r in self.db.execute(
                    'SELECT alias FROM aliases WHERE vacancy_id=?', (item,))
                    if r[0].startswith(f'{job.company_id}:req:')} for item in ids}
                if requisition:
                    current=f'{job.company_id}:req:{requisition}'
                    ids={item for item in ids if not known[item] or known[item]=={current}}
                elif len(set().union(*known.values()))>1:
                    # Ambiguous evidence without a requisition must not merge
                    # or alert on either of two distinct vacancies.
                    return None
            if ids:
                rows = [self.db.execute('SELECT * FROM vacancies WHERE id=?', (item,)).fetchone() for item in ids]
                rows.sort(key=lambda row: (not acknowledged(row), row['detected_at'] is None, row['first_seen']))
                existing = rows[0]
                identity = existing['id']
                for duplicate in rows[1:]:
                    other = duplicate['id']
                    self.db.execute('UPDATE aliases SET vacancy_id=? WHERE vacancy_id=?', (identity, other))
                    self.db.execute('INSERT OR IGNORE INTO observations SELECT ?,source_url,kind,observed_at,publication,payload FROM observations WHERE vacancy_id=?', (identity, other))
                    self.db.execute('DELETE FROM observations WHERE vacancy_id=?', (other,))
                    self.db.execute('DELETE FROM vacancies WHERE id=?', (other,))
            else:
                identity_url = sorted(job.metadata.get('application_links') or [job.url])[0]
                identity_key = (f'{job.company_id}:req:{requisition}' if requisition
                                else job.company_id + ':' + canonical_url(identity_url))
                identity = str(uuid5(NAMESPACE_URL, identity_key))
                self.db.execute('INSERT INTO vacancies(id,company,first_seen,payload) VALUES(?,?,?,?)', (identity,job.company_id,now.isoformat(),json.dumps(payload)))
            self.db.executemany('INSERT OR IGNORE INTO aliases VALUES(?,?)', [(alias,identity) for alias in aliases])
            self.db.execute('INSERT OR REPLACE INTO observations VALUES(?,?,?,?,?,?)', (identity,canonical_url(job.url),kind,now.isoformat(),publication.isoformat() if publication else None,json.dumps(payload)))
            if closed:
                self.db.execute(
                    'UPDATE vacancies SET terminal_reason=? WHERE id=?',
                    ('closed_or_superseded',identity))
            else:
                self._consider_for_alert(identity, existing, payload, now)
        return identity

    def _consider_for_alert(self, identity, existing, current, now):
        stored = json.loads(existing['payload']) if existing else {}
        previous = stored.get('publication')
        previous_freshness = publication_window(previous, now)
        terminal = existing['terminal_reason'] if existing else None
        if existing and acknowledged(existing):
            return
        if terminal and (terminal != 'expired' or previous_freshness == 'expired'):
            return

        evidence = stored if previous else current
        candidate = current['publication']
        if previous and candidate and current['kind'] == 'official':
            previous_date = parse_date(previous['value'])
            publication = parse_date(candidate['value'])
            previous_original = previous['kind'] == 'original_posted'
            original = candidate['kind'] == 'original_posted'
            less_precise = (previous_date.date() == publication.date()
                            and stored.get('publication_precision') == 'timestamp'
                            and current['publication_precision'] == 'day')
            more_precise = (previous_date.date() == publication.date()
                            and stored.get('publication_precision') == 'day'
                            and current['publication_precision'] == 'timestamp')
            comparable = original or not previous_original
            stronger = original and not previous_original
            if not less_precise and (stronger or (comparable and (more_precise or publication < previous_date))):
                evidence = current

        selected = evidence.get('publication')
        freshness = publication_window(selected, now)
        reconciled = dict(publication=selected, freshness=freshness,
                          publication_precision=evidence.get('publication_precision','timestamp'),
                          valid_through=current['valid_through'] or stored.get('valid_through'))
        excluded = {'expired','future'}
        if current['assessment'] and current['freshness'] not in excluded and freshness not in excluded:
            updated = dict(current, **reconciled, selection='first_discovery')
            self.db.execute(
                'UPDATE vacancies SET payload=?, detected_at=COALESCE(detected_at,?), '
                'terminal_reason=NULL WHERE id=?', (json.dumps(updated), now.isoformat(), identity))
            return

        if existing:
            if existing['detected_at'] and freshness == 'expired':
                terminal = 'expired'
            self.db.execute('UPDATE vacancies SET payload=?, terminal_reason=? WHERE id=?',
                            (json.dumps(dict(stored, **reconciled)), terminal, identity))

    def pending(self):
        now=utcnow()
        rows=self.db.execute(
            'SELECT * FROM vacancies WHERE detected_at IS NOT NULL '
            'AND delivered_at IS NULL AND message_id IS NULL AND acknowledged_at IS NULL '
            'AND terminal_reason IS NULL '
            'AND (next_retry_at IS NULL OR next_retry_at<=?) ORDER BY detected_at',
            (now.isoformat(),)).fetchall()
        valid=[]
        for row in rows:
            payload=json.loads(row['payload'])
            valid_through = parse_date(payload.get('valid_through'))
            if valid_through and valid_through <= now:
                self.terminal(row['id'],'closed_or_superseded')
                continue
            candidate=payload.get('publication')
            if payload.get('selection') == 'first_discovery':
                freshness=publication_window(candidate,now)
                if freshness=='expired':
                    self.terminal(row['id'],'expired')
                    continue
                if freshness=='future':
                    continue
            else:
                # The rollout leaves the old outbox's publication policy intact.
                publication=parse_date(candidate.get('value')) if candidate else None
                if publication is None or publication > now:
                    continue
                if publication < now-timedelta(hours=48):
                    self.terminal(row['id'],'expired')
                    continue
            valid.append(row)
        return valid

    def terminal(self, identity, reason):
        with self.db:
            self.db.execute(
                'UPDATE vacancies SET terminal_reason=? WHERE id=?',
                (reason,identity))

    def retry(self, identity, at, kind):
        with self.db:
            self.db.execute(
                'UPDATE vacancies SET next_retry_at=?, failure_kind=? WHERE id=?',
                (at.isoformat(),kind,identity))

    def lookup_cursor(self, source_id, environment='local'):
        row=self.db.execute(
            'SELECT * FROM undated_lookup_state WHERE source_id=? AND environment=?',
            (source_id,environment)).fetchone()
        return dict(row) if row else {
            'source_id':source_id,'environment':environment,'cursor':0,
            'resolved':0,'attempted':0,'failed':0,'deferred':0}

    def delivered(self, identity, message_id):
        with self.db:
            self.db.execute('UPDATE vacancies SET delivered_at=?, message_id=? WHERE id=?', (utcnow().isoformat(),message_id,identity))

    def checked(self, source_id, started, summary):
        previous=self.last_status(source_id)
        current=summary.get('status','unknown')
        old=json.loads(previous['summary']).get('status') if previous else None
        with self.db:
            if current!=old:
                self.db.execute('INSERT INTO coverage_events VALUES(?,?,?,?,?)',(source_id,utcnow().isoformat(),old,current,json.dumps(summary)))
            self.db.execute('INSERT INTO source_checks(source_id,started_at,finished_at,summary) VALUES(?,?,?,?)', (source_id,started.isoformat(),utcnow().isoformat(),json.dumps(summary)))
            environment=summary.get('environment','local')
            self.db.execute(
                'INSERT INTO source_state(source_id,environment,first_due_at,first_attempted_at,attempted_count) '
                'VALUES(?,?,?,?,1) ON CONFLICT(source_id,environment) DO UPDATE SET '
                'first_attempted_at=COALESCE(source_state.first_attempted_at,excluded.first_attempted_at), '
                'attempted_count=source_state.attempted_count+1',
                (source_id,environment,started.isoformat(),started.isoformat()))

            lookups=summary.get('publication_lookups')
            if lookups:
                attempted=lookups.get('attempted',0)
                self.db.execute(
                    'INSERT INTO undated_lookup_state(source_id,environment,cursor,resolved,attempted,failed,deferred)'
                    ' VALUES(?,?,?,?,?,?,?) ON CONFLICT(source_id,environment) DO UPDATE SET'
                    ' cursor=cursor+excluded.cursor,resolved=resolved+excluded.resolved,'
                    ' attempted=attempted+excluded.attempted,failed=failed+excluded.failed,'
                    ' deferred=deferred+excluded.deferred',
                    (source_id,environment,attempted,lookups.get('resolved',0),attempted,
                     lookups.get('failed',0),lookups.get('deferred',0)))

    def last_check(self, source_id, environment=None):
        row = self.last_status(source_id,environment)
        return parse_date(row['finished_at']) if row else None

    def last_status(self, source_id, environment=None):
        if environment:
            return self.db.execute("SELECT * FROM source_checks WHERE source_id=? AND json_extract(summary,'$.environment')=? ORDER BY finished_at DESC,id DESC LIMIT 1",(source_id,environment)).fetchone()
        return self.db.execute('SELECT * FROM source_checks WHERE source_id=? ORDER BY finished_at DESC,id DESC LIMIT 1',(source_id,)).fetchone()

    def ensure_source_state(self, source_id, environment, now=None):
        now=now or utcnow()
        with self.db:
            self.db.execute(
                'INSERT OR IGNORE INTO source_state(source_id,environment,first_due_at) VALUES(?,?,?)',
                (source_id,environment,now.isoformat()))

    def source_state(self, source_id, environment):
        return self.db.execute(
            'SELECT * FROM source_state WHERE source_id=? AND environment=?',
            (source_id,environment)).fetchone()

    def run_started(self,run_id,event):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO runner_runs(run_id,event,started_at) VALUES(?,?,?)',(run_id,event,utcnow().isoformat()))

    def run_finished(self,run_id,checked):
        with self.db:
            self.db.execute('UPDATE runner_runs SET finished_at=?,checked_sources=? WHERE run_id=?',(utcnow().isoformat(),checked,run_id))

    def imported(self,digest):
        return self.db.execute('SELECT 1 FROM imported_announcements WHERE digest=?',(digest,)).fetchone() is not None

    def record_import(self,digest,disposition):
        with self.db:
            self.db.execute('INSERT OR IGNORE INTO imported_announcements VALUES(?,?,?)',(digest,utcnow().isoformat(),disposition))

    def prune_checks(self):
        cutoff=(utcnow()-timedelta(days=14)).isoformat()
        with self.db:
            self.db.execute('DELETE FROM source_checks WHERE finished_at < ? AND id NOT IN (SELECT MAX(id) FROM source_checks GROUP BY source_id)', (cutoff,))
