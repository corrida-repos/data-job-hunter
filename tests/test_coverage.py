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

    def test_scanner_cadence_counts_triggers_within_seven_days(self):
        now = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'coverage.sqlite3')
            try:
                for run_id, elapsed, event, finished in [
                    ('old', timedelta(days=8), 'schedule', True),
                    ('first', timedelta(hours=4), 'schedule', True),
                    ('failed', timedelta(hours=3), 'schedule', False),
                    ('recovery', timedelta(hours=2), 'push', True),
                    ('latest', timedelta(hours=1), 'schedule', True),
                ]:
                    timestamp = now - elapsed
                    with patch('job_hunter.store.utcnow', return_value=timestamp):
                        store.run_started(run_id, event)
                        if finished:
                            store.run_finished(run_id, 40)
                with patch('job_hunter.coverage.utcnow', return_value=now):
                    result = report([], store)
            finally:
                store.db.close()

        runner = result['runner']
        self.assertEqual(runner['recent_runs'], 4)
        self.assertEqual(runner['scheduled_runs'], 3)
        self.assertEqual(runner['completed_by_event'], {'push': 1, 'schedule': 2})
        self.assertEqual(runner['median_scheduled_interval_minutes'], 180)
        self.assertEqual(runner['median_completed_interval_minutes'], 90)
        self.assertEqual(runner['max_completed_interval_minutes'], 120)
        self.assertIn('Completed scanner runs by trigger: push 1, schedule 2', markdown(result))

    def test_outbox_report_distinguishes_awaiting_retry_and_terminal_detections(self):
        now = datetime(2026, 12, 26, 22, tzinfo=timezone.utc)
        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / 'coverage.sqlite3')
            try:
                with store.db:
                    for identity, delivered in [('pending', None), ('retry', None),
                                                ('terminal', None), ('delivered', now.isoformat()),
                                                ('discovery-delivered', now.isoformat())]:
                        payload = '{"selection":"first_discovery"}' if identity in (
                            'pending', 'discovery-delivered') else '{}'
                        store.db.execute(
                            'INSERT INTO vacancies(id,company,first_seen,payload,detected_at,delivered_at)'
                            ' VALUES(?,?,?,?,?,?)',
                            (identity, 'fixture', now.isoformat(), payload, now.isoformat(), delivered))
                store.retry('retry', now+timedelta(minutes=5), 'fixture')
                store.terminal('terminal', 'expired')
                with patch('job_hunter.coverage.utcnow', return_value=now):
                    result = report([], store)
            finally:
                store.db.close()

        self.assertEqual(result['outbox'], {
            'awaiting_delivery': 1, 'retry_scheduled': 1, 'terminal': 1})
        self.assertEqual(result['detection_to_delivery_seconds']['samples'], 2)
        self.assertEqual(result['discoveries'], {'queued': 2, 'delivered': 1})
        self.assertIn('First-discovery picks recorded: 2; acknowledged by ntfy: 1.',
                      markdown(result))
        self.assertIn('Undelivered detections: 1 awaiting delivery, 1 scheduled for retry, 1 terminal.',
                      markdown(result))
