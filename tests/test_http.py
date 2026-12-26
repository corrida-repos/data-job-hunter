import threading
import unittest
import urllib.error
from email.message import Message
from email.utils import formatdate
from types import SimpleNamespace
from unittest.mock import patch

from job_hunter.http import FetchError, HttpClient


class ControlledClock:
    def __init__(self, wall_time):
        self.wall_time = wall_time

    def monotonic(self):
        return 100.0

    def time(self):
        return self.wall_time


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


if __name__ == '__main__':
    unittest.main()
