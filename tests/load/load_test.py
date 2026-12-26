#!/usr/bin/env python3
"""Tests of the load generator, and a short run of measure.py. Build //tests/live/echo_server first.

They fail if a reply is wrong or missing, or if the generator hides that a server stood still. What they print of the speed of
the server decides nothing, since it depends on the machine."""

import signal
import threading
import time
import unittest

import measure
from generator import Exchange, Generator, LoadFailure, echo

from client import Server

EVERYWHERE = "0-4095"
PERIOD = 0.5
STOPPED = 0.1


class LoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = Generator()
        cls.generator.__enter__()
        cls.addClassCleanup(cls.generator.__exit__)

    def setUp(self):
        self.serve(Server(self.generator.reference))

    def serve(self, server):
        self.server = server
        self.addCleanup(server.stop)

    def load(self, exchange, connections=1, rate=1000, seconds=0.5):
        return self.generator.run(self.server.port, exchange, connections, rate, seconds, 0)

    def assert_refuses(self, exchange, reason):
        with self.assertRaisesRegex(LoadFailure, reason):
            self.load(exchange)

    def stop_now_and_then(self, is_over, stops):
        while not is_over.wait(PERIOD - STOPPED):
            self.server.process.send_signal(signal.SIGSTOP)
            since = time.monotonic()
            time.sleep(STOPPED)
            stops.append(time.monotonic() - since)
            self.server.process.send_signal(signal.SIGCONT)

    def test_latencies_count_the_requests_that_a_stopped_server_kept_waiting(self):
        rate, seconds, stops, is_over = 10000, 4, [], threading.Event()
        stopping = threading.Thread(target=self.stop_now_and_then, args=(is_over, stops))
        stopping.start()
        try:
            result = self.load(echo(0), connections=16, rate=rate, seconds=seconds)
        finally:
            is_over.set()
            stopping.join()
        waits = [stop - request / rate for stop in stops[: int(seconds / PERIOD) - 1] for request in range(int(stop * rate))]
        expected = sorted(waits)[-rate * seconds // 100] * 1e6
        self.assertGreater(result["p99"], expected * 0.9)
        self.assertLess(result["p50"], expected / 2)

    def test_each_request_that_is_due_is_answered_or_counted_as_unsent(self):
        result = self.load(echo(100), connections=8, rate=2000, seconds=1)
        self.assertEqual((result["replies"], result["unsent"]), (2000, 0))
        result = self.load(echo(1000000), rate=100000, seconds=1)
        self.assertGreater(result["unsent"], 0)
        self.assertEqual(result["replies"] + result["unsent"], 100000)

    def test_a_wrong_reply_fails(self):
        request, body = echo(100)
        self.assert_refuses(Exchange(request, body[:-1] + b"y"), "a wrong reply")
        self.assert_refuses(Exchange(request, body[:-1]), "a wrong reply")
        self.assert_refuses(Exchange(request, body + b"x"), "a wrong reply")

    def test_another_status_fails(self):
        self.serve(Server())
        self.assert_refuses(Exchange(b"GET / HTTP/1.1\r\n\r\n", b""), "a wrong reply")

    def test_a_connection_that_the_server_closes_fails(self):
        self.serve(Server())
        self.assert_refuses(Exchange(b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n", b"GET /\n"), "closed a connection")

    def test_missing_replies_fail(self):
        self.server.process.send_signal(signal.SIGSTOP)
        self.assert_refuses(echo(0), "replies are missing")

    def test_the_echo_server_answers_every_request(self):
        measure.main(["--only=echo", "--seconds=1", "--repeats=1", "--cores", EVERYWHERE, EVERYWHERE, EVERYWHERE])


if __name__ == "__main__":
    unittest.main()
