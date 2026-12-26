import threading
import sqlite3
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from email.message import Message
from email.utils import formatdate
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from job_hunter.http import FetchError, HttpClient
from job_hunter.store import Store


class ControlledClock:
    def __init__(self, wall_time):
        self.wall_time = wall_time
        self.monotonic_time = 100.0

    def monotonic(self):
        return self.monotonic_time

    def time(self):
        return self.wall_time

    def advance(self, seconds):
        self.wall_time += seconds
        self.monotonic_time += seconds

    def utc_datetime(self):
        return datetime.fromtimestamp(self.wall_time, timezone.utc)


class ObservedLock:
    def __init__(self, waiting_for_lock):
        self.lock = threading.RLock()
        self.waiting_for_lock = waiting_for_lock

    def __enter__(self):
        if threading.current_thread().name == 'waiting-source':
            if self.lock.acquire(blocking=False):
                return self
            self.waiting_for_lock.set()
        else:
            self.lock.acquire()
        if threading.current_thread().name == 'waiting-source':
            self.lock.acquire()
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.lock.release()


class Response:
    def __init__(self, url):
        self.url = url
        self.headers = Message()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        return False

    def read(self, _limit):
        return b'ok'


class HttpCooldown(unittest.TestCase):
    def test_waiter_rechecks_numeric_retry_after_with_production_retries_disabled(self):
        self.assert_shared_host_waiter_cooldown('120', expected_seconds=120)

    def test_waiter_rechecks_http_date_retry_after_with_production_retries_disabled(self):
        wall_time = 1_800_000_000
        retry_after = formatdate(wall_time + 120, usegmt=True)
        self.assert_shared_host_waiter_cooldown(
            retry_after, expected_seconds=120, wall_time=wall_time)

    def assert_shared_host_waiter_cooldown(self, retry_after, *, expected_seconds, wall_time=1_800_000_000):
        client = HttpClient(delay=0, retries=0)
        waiting_for_lock = threading.Event()
        release_first_response = threading.Event()
        first_request_started = threading.Event()
        client._locks['careers.example'] = ObservedLock(waiting_for_lock)
        clock = ControlledClock(wall_time)
        calls = []
        results = {}

        def urlopen(request, timeout):
            url = request.full_url
            calls.append(url)
            if url.endswith('/limited'):
                first_request_started.set()
                if not release_first_response.wait(2):
                    raise TimeoutError('test did not release first response')
                headers = Message()
                headers['Retry-After'] = retry_after
                raise urllib.error.HTTPError(url, 429, 'Too Many Requests', headers, None)
            return Response(url)

        def request(name, url):
            try:
                results[name] = client._request(url)
            except FetchError as error:
                results[name] = error

        with patch('job_hunter.http.time', SimpleNamespace(
                monotonic=clock.monotonic, time=clock.time, sleep=lambda _seconds: None)), \
                patch('job_hunter.http.urllib.request.urlopen', side_effect=urlopen):
            first = threading.Thread(
                name='rate-limited-source',
                target=request,
                args=('first', 'https://careers.example/limited'))
            waiting = threading.Thread(
                name='waiting-source',
                target=request,
                args=('waiting', 'https://careers.example/waiting'))
            first.start()
            self.assertTrue(first_request_started.wait(2))
            waiting.start()
            self.assertTrue(waiting_for_lock.wait(2))
            release_first_response.set()
            first.join(2)
            waiting.join(2)
            self.assertFalse(first.is_alive())
            self.assertFalse(waiting.is_alive())

            other_host = client._request('https://other.example/independent')

        self.assertIsInstance(results['first'], FetchError)
        self.assertEqual(results['first'].kind, 'rate_limited')
        self.assertIsInstance(results['waiting'], FetchError)
        self.assertEqual(results['waiting'].kind, 'rate_limited')
        self.assertEqual(client._next_safe['careers.example'], 100.0 + expected_seconds)
        self.assertEqual(calls, [
            'https://careers.example/limited',
            'https://other.example/independent',
        ])
        self.assertEqual(other_host[0], 'ok')

    def test_429_cooldown_survives_reopened_store_without_blocking_other_hosts(self):
        self.assertEqual(
            HttpClient.host_group('https://tenant.myworkdayjobs.com/job'),
            'myworkdayjobs.com')
        self.assertEqual(
            HttpClient.host_group('https://another.myworkdayjobs.com/search'),
            'myworkdayjobs.com')
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.sqlite3'
            clock = ControlledClock(1_800_000_000)
            calls = []
            limited_once = False

            def urlopen(request, timeout):
                nonlocal limited_once
                url = request.full_url
                calls.append(url)
                if url.endswith('/limited') and not limited_once:
                    limited_once = True
                    headers = Message()
                    headers['Retry-After'] = '120'
                    raise urllib.error.HTTPError(url, 429, 'Too Many Requests', headers, None)
                return Response(url)

            with patch('job_hunter.http.time', SimpleNamespace(
                    monotonic=clock.monotonic, time=clock.time, sleep=lambda _seconds: None)), \
                    patch('job_hunter.http.urllib.request.urlopen', side_effect=urlopen):
                store = Store(path)
                client = HttpClient(
                    delay=0, retries=0,
                    cooldown_callback=lambda host, deadline: store.save_host_cooldown(
                        'cloud', host, deadline))
                with self.assertRaises(FetchError) as response:
                    client._request('https://careers.example/limited')
                self.assertEqual(response.exception.kind, 'rate_limited')
                self.assertEqual(store.load_host_cooldowns(
                    'cloud', now=clock.utc_datetime()), {
                        'careers.example': clock.wall_time + 120,
                    })
                store.db.close()

                clock.advance(119)
                reopened = Store(path)
                client = HttpClient(delay=0, retries=0)
                client.restore_host_cooldowns(reopened.load_host_cooldowns(
                    'cloud', now=clock.utc_datetime()))
                self.assertEqual(reopened.load_host_cooldowns(
                    'local', now=clock.utc_datetime()), {})
                with self.assertRaises(FetchError) as deferred:
                    client._request('https://careers.example/still-cooling-down')
                self.assertEqual(deferred.exception.kind, 'rate_limited')

                other = client._request('https://other.example/available')
                self.assertEqual(other[0], 'ok')
                clock.advance(1)
                resumed = client._request('https://careers.example/after-deadline')
                self.assertEqual(resumed[0], 'ok')

                clock.advance(1)
                self.assertEqual(reopened.load_host_cooldowns(
                    'cloud', now=clock.utc_datetime()), {})
                reopened.db.close()

            self.assertEqual(calls, [
                'https://careers.example/limited',
                'https://other.example/available',
                'https://careers.example/after-deadline',
            ])

    def test_legacy_store_migrates_additive_cooldown_table(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'legacy.sqlite3'
            with sqlite3.connect(path) as db:
                db.execute(
                    'CREATE TABLE vacancies (id TEXT PRIMARY KEY, company TEXT NOT NULL, '
                    'first_seen TEXT NOT NULL, payload TEXT NOT NULL, detected_at TEXT, '
                    'delivered_at TEXT, message_id TEXT)')
                db.execute(
                    'INSERT INTO vacancies(id, company, first_seen, payload) VALUES(?,?,?,?)',
                    ('existing', 'Employer', '2026-12-26T00:00:00+00:00', '{}'))

            store = Store(path)
            try:
                self.assertIsNotNone(store.db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='host_cooldowns'"
                ).fetchone())
                self.assertIsNotNone(store.db.execute(
                    'SELECT 1 FROM vacancies WHERE id=?', ('existing',)).fetchone())
                self.assertEqual(store.load_host_cooldowns('local'), {})
            finally:
                store.db.close()

    def test_concurrent_cooldown_saves_keep_the_longest_deadline(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'state.sqlite3'
            initial = Store(path)
            initial.db.close()
            now = datetime.now(timezone.utc)
            deadlines = [now.timestamp() + 120, now.timestamp() + 300]
            start_together = threading.Barrier(2)
            errors = []

            def save(deadline):
                store = Store(path)
                try:
                    start_together.wait(2)
                    store.save_host_cooldowns(
                        'cloud', {'careers.example': deadline}, now=now)
                except Exception as error:
                    errors.append(error)
                finally:
                    store.db.close()

            workers = [threading.Thread(target=save, args=(deadline,))
                       for deadline in deadlines]
            for worker in workers:
                worker.start()
            for worker in workers:
                worker.join(3)
                self.assertFalse(worker.is_alive())
            self.assertEqual(errors, [])

            store = Store(path)
            try:
                active = store.load_host_cooldowns('cloud', now=now)
                self.assertEqual(active['careers.example'], max(deadlines))
            finally:
                store.db.close()


if __name__ == '__main__':
    unittest.main()


class HttpTransientRetries(unittest.TestCase):
    def test_one_retry_recovers_transient_get_errors(self):
        url = 'https://careers.example/robots.txt'
        for error in (urllib.error.HTTPError(url, 503, 'Unavailable', Message(), None),
                      TimeoutError('first request timed out')):
            with self.subTest(error=error), patch(
                    'job_hunter.http.urllib.request.urlopen',
                    side_effect=[error, Response(url)]) as request, patch(
                    'job_hunter.http.time.sleep') as wait:
                result = HttpClient(delay=0, retries=1)._request(url)
                self.assertEqual(result[0], 'ok')
                self.assertEqual(request.call_count, 2)
                wait.assert_called_once_with(2.0)

    def test_rate_limit_with_retries_enabled_defers_without_retry(self):
        url = 'https://careers.example/jobs'
        for status, header, minimum in [(429, None, 300), (503, '120', 120)]:
            headers = Message()
            if header:
                headers['Retry-After'] = header
            error = urllib.error.HTTPError(url, status, 'Deferred', headers, None)
            client = HttpClient(delay=0, retries=1)
            with self.subTest(status=status), patch(
                    'job_hunter.http.urllib.request.urlopen',
                    side_effect=error) as request, patch(
                    'job_hunter.http.time.monotonic', return_value=100), patch(
                    'job_hunter.http.time.sleep') as wait:
                with self.assertRaises(FetchError) as raised:
                    client._request(url)
                self.assertEqual(raised.exception.kind, 'rate_limited')
                self.assertEqual(client._next_safe['careers.example'], 100+minimum)
                request.assert_called_once()
                wait.assert_not_called()

    def test_nontransient_get_and_post_fail_without_retry(self):
        url = 'https://careers.example/jobs'
        for status, payload in [(403, None), (404, None), (502, {'query': ''})]:
            error = urllib.error.HTTPError(url, status, 'Unavailable', Message(), None)
            with self.subTest(status=status), patch(
                    'job_hunter.http.urllib.request.urlopen',
                    side_effect=error) as request, patch(
                    'job_hunter.http.time.sleep') as wait:
                with self.assertRaises(FetchError):
                    HttpClient(delay=0, retries=1)._request(url, payload=payload)
                request.assert_called_once()
                wait.assert_not_called()
