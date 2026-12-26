from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from job_hunter.coverage import markdown, report
from job_hunter.store import Store


class Coverage(unittest.TestCase):
    def test_priority_cadence_uses_only_complete_cloud_scans(self):
        now = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
        companies = [
            {'id': name, 'name': name, 'rank': rank, 'source': {'adapter': 'career_site'}}
            for name, rank in [('A', 1), ('B', 2), ('C', 41)]
        ]
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'coverage.sqlite3')
            try:
                for source, minutes, environment, status, complete in [
                    ('A', 150, 'cloud', 'ok', True),
                    ('A', 100, 'cloud', 'ok', False),
                    ('A', 90, 'cloud', 'ok', True),
                    ('A', 40, 'cloud', 'partial', False),
                    ('A', 20, 'cloud', 'ok', True),
                    ('A', 10, 'local', 'ok', True),
                    ('B', 5, 'cloud', 'blocked', False),
                    ('C', 5, 'cloud', 'ok', True),
                ]:
                    timestamp = now - timedelta(minutes=minutes)
                    with patch('job_hunter.store.utcnow', return_value=timestamp):
                        store.checked(source, timestamp, {
                            'environment': environment, 'status': status, 'complete': complete})
                with patch('job_hunter.coverage.utcnow', return_value=now):
                    result = report(companies, store)
            finally:
                store.db.close()

        self.assertEqual(result['priority_cadence'], {
            'sources': 2, 'attempted_in_window': 2, 'completed_in_window': 1,
            'completed_in_last_hour': 1, 'success_intervals': 2,
            'success_intervals_within_hour': 1,
        })
        source = result['employers'][0]['sources'][0]
        self.assertEqual(source['max_interval_minutes'], 50)
        self.assertEqual(source['max_success_interval_minutes'], 70)
        self.assertEqual(source['last_cloud_success'], (now-timedelta(minutes=20)).isoformat())
        self.assertIn('1/2 observed gaps between complete scans were at most 60 minutes',
                      markdown(result))
