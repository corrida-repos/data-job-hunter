from datetime import datetime, timedelta, timezone
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import URLError

from cryptography.fernet import Fernet

from job_hunter.data_roles import DataRoles
from job_hunter.models import Job, parse_date
from job_hunter.notify import deliver, notification, retry_after_seconds
from job_hunter.snapshot import main as snapshot
from job_hunter.store import Store


class Delivery(unittest.TestCase):
    def test_timeout_recovers_acknowledgement_after_snapshot_restore(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            original = root / 'original.sqlite3'
            encrypted = root / 'snapshot.fernet'
            restored = root / 'restored.sqlite3'
            store = Store(original)
            job = Job('fixture', 'Fixture', 'Data Engineer',
                      'https://example.com/jobs/123',
                      description='Build data pipelines. Remote in Portugal.',
                      metadata={'origin': 'PT', 'requisition_id': '123'})
            assessment = DataRoles().evaluate(job)
            self.assertIsNotNone(assessment)
            identity = store.observe(job, assessment)
            with patch('job_hunter.notify.urllib.request.urlopen', return_value=io.BytesIO()), \
                    patch('job_hunter.notify.publish', side_effect=TimeoutError) as publish:
                self.assertEqual(deliver(store, 'fixture'), [])
                publish.assert_called_once()
                message = publish.call_args.args[1]
                self.assertIn('First found:',message)
                self.assertIn('Publication date: unverified',message)
                self.assertIn('Assessment: potential',message)
                self.assertIn('Portugal base: unconfirmed',message)
                for missing in ('Confirmed:', 'Unconfirmed:', 'Portugal eligibility', 'health insurance'):
                    self.assertNotIn(missing,message)
            self.assertEqual(store.pending(), [])
            store.db.close()

            with patch.dict(os.environ, {'HUNTER_STATE_KEY': Fernet.generate_key().decode()}):
                for args in [('encrypt', original, encrypted), ('decrypt', encrypted, restored)]:
                    with patch('sys.argv', ['snapshot', *map(str, args)]):
                        snapshot()
            store = Store(restored)
            self.addCleanup(store.db.close)
            self.assertEqual(store.observe(job, assessment), identity)
            retry_at = store.db.execute('SELECT next_retry_at FROM vacancies').fetchone()[0]
            clock = parse_date(retry_at)
            event = json.dumps({'event': 'message', 'sequence_id': identity, 'id': 'ack'})
            with patch('job_hunter.store.utcnow', return_value=clock), \
                    patch('job_hunter.notify.urllib.request.urlopen',
                          side_effect=[URLError('offline'), io.BytesIO(event.encode())]), \
                    patch('job_hunter.notify.publish') as publish:
                with patch('job_hunter.notify.utcnow', return_value=clock):
                    self.assertEqual(deliver(store, 'fixture'), [])
                with patch('job_hunter.store.utcnow', return_value=clock + timedelta(minutes=5)):
                    self.assertEqual(deliver(store, 'fixture')[0]['id'], identity)
                publish.assert_not_called()
            self.assertEqual(store.db.execute('SELECT message_id FROM vacancies').fetchone()[0], 'ack')
            self.assertEqual(store.pending(), [])

            completed = root / 'completed.fernet'
            reopened = root / 'reopened.sqlite3'
            with patch.dict(os.environ, {'HUNTER_STATE_KEY': Fernet.generate_key().decode()}):
                for args in [('encrypt', restored, completed), ('decrypt', completed, reopened)]:
                    with patch('sys.argv', ['snapshot', *map(str, args)]):
                        snapshot()
            final = Store(reopened)
            self.addCleanup(final.db.close)
            self.assertEqual(final.observe(job, assessment), identity)
            with patch('job_hunter.notify.publish') as publish:
                self.assertEqual(deliver(final, 'fixture'), [])
                publish.assert_not_called()
            self.assertEqual(final.db.execute('SELECT message_id FROM vacancies').fetchone()[0], 'ack')

    def test_notification_shows_only_requested_fields_in_order(self):
        payload = {
            'title': 'Data Engineer', 'company': 'Fixture', 'kind': 'official',
            'link': 'https://example.com/job/123', 'selection': 'first_discovery',
            'author': 'Fixture author',
            'publication': {'kind': 'last_published', 'value': '2026-12-27'},
            'publication_precision': 'day', 'location': 'Remote, Portugal',
            'assessment': {'status': 'potential', 'salary': [45000, 55000],
                           'confirmed': ['Portugal eligibility', 'remote arrangement'],
                           'unknown': ['health insurance']},
        }
        row = {'first_seen': '2026-12-27T23:00:00+00:00', 'payload': json.dumps(payload)}
        self.assertEqual(notification(row).splitlines(), [
            'Data Engineer — Fixture',
            'Source: official',
            'First found: 2026-12-27T23:00:00+00:00',
            'Publication date: 2026-12-27 (last published)',
            'Assessment: potential',
            'Location: Remote, Portugal',
            'Portugal base: €45,000–€55,000',
            'https://example.com/job/123',
        ])

        payload.update(kind='social', publication=None, location='Porto')
        payload['assessment'].update(confirmed=[], salary=None)
        row['payload'] = json.dumps(payload)
        self.assertEqual(notification(row).splitlines(), [
            'Data Engineer — Fixture',
            'Source: social',
            'First found: 2026-12-27T23:00:00+00:00',
            'Publication date: unverified',
            'Assessment: potential',
            'Location: Porto',
            'Portugal base: unconfirmed',
            'https://example.com/job/123',
        ])

    def test_retry_after_accepts_missing_invalid_and_http_date(self):
        self.assertEqual(retry_after_seconds(None), 300)
        self.assertEqual(retry_after_seconds('invalid'), 300)
        self.assertEqual(retry_after_seconds('120'), 120)
        with patch('job_hunter.notify.utcnow', return_value=datetime(2026, 12, 26, 22, tzinfo=timezone.utc)):
            self.assertEqual(retry_after_seconds('Sat, 26 Dec 2026 22:02:00 GMT'), 120)
