#!/usr/bin/env python3
"""Tests of the limits of time that questions to the database have, with `timed_server`. Build //tests/timed_server first.

@req REQ-HTTP-025, REQ-RT-006, REQ-WEB-013
"""

import contextlib
import os
import secrets
import signal
import time
import unittest

from client import ROOT, Response, Server
from postgres import Postgres

TIMED = ROOT / "bazel-bin/tests/timed_server/timed_server"
PATIENCE = 60
DONE = Response(200, False, b"done")
LATE = Response(503, False, b"")
UNKNOWN = Response(404, False, b"")
NOWHERE = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
MORE_THAN_ONE_READ = 1000000


def rests(limit, seconds, answer=1):
    return "GET /rests/{}/{}/{} HTTP/1.1\r\nHost: a\r\n\r\n".format(limit, seconds, answer).encode()


def moves(limit, seconds):
    return "POST /moves/{}/{} HTTP/1.1\r\nHost: a\r\nContent-Length: 0\r\n\r\n".format(limit, seconds).encode()


@contextlib.contextmanager
def lasting(at_least, less_than):
    begun = time.monotonic()
    yield
    passed = time.monotonic() - begun
    if not at_least <= passed < less_than:
        raise AssertionError("it took {:.2f} seconds, not {} to {}".format(passed, at_least, less_than))


class TimedTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask(
            "CREATE ROLE timed LOGIN PASSWORD '{}'".format(cls.password), "ALTER ROLE timed SET client_connection_check_interval = '100ms'",
        )

    def setUp(self):
        self.database.ask(
            "DROP TABLE IF EXISTS moved", "CREATE TABLE moved (times int NOT NULL)", "INSERT INTO moved VALUES (0)",
            "GRANT SELECT, UPDATE ON moved TO timed",
        )

    @contextlib.contextmanager
    def serving(self, connections=1):
        server = Server(
            TIMED, DB_PORT=self.database.port, DB_USER="timed", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=PATIENCE,
            DB_CONNECTIONS=connections, LINE_SECONDS=PATIENCE,
        )
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def ask_while_the_server_stands_still(self, server, connection, request, since, until):
        """The server neither reads nor looks at its clock from `since` to `until`, in seconds after the request."""
        connection.send(request)
        time.sleep(since)
        os.kill(server.process.pid, signal.SIGSTOP)
        try:
            time.sleep(until - since)
        finally:
            os.kill(server.process.pid, signal.SIGCONT)
        return connection.response()

    def wait_until_none_is_busy(self):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'timed' AND state <> 'idle'") != "0":
            self.assertLess(time.monotonic(), deadline)

    def assert_told_that_the_time_is_up(self, response, seconds):
        self.assertEqual((response.status, response.closes, len(response.body)), (200, False, 1))
        self.assertIn(response.body[0], range(seconds, seconds + 10))

    def assert_moved(self, times):
        self.assertEqual(self.database.ask("SELECT times FROM moved"), str(times))

    def test_waits_as_long_as_it_takes_without_a_limit(self):
        with self.serving() as server, server.connect() as connection, lasting(3, PATIENCE):
            self.assertEqual(connection.ask(rests(0, 3)), DONE)

    def test_tells_a_handler_that_the_time_of_its_question_is_up(self):
        with self.serving() as server, server.connect() as connection:
            for limit in (1, 2):
                with lasting(limit, 10):
                    self.assert_told_that_the_time_is_up(connection.ask(rests(limit, 20)), limit)
            self.assertEqual(connection.ask(rests(5, 0)), DONE)
            self.wait_until_none_is_busy()

    def test_tells_a_handler_that_waits_for_a_connection(self):
        with self.serving() as server, server.connect() as first, server.connect() as second:
            first.send(rests(0, 6))
            time.sleep(0.5)
            with lasting(1, 5):
                self.assert_told_that_the_time_is_up(second.ask(rests(1, 0)), 1)
            self.assertEqual(first.response(), DONE)
            self.assertEqual(second.ask(rests(1, 0)), DONE)

    def test_takes_an_answer_that_is_whole_when_the_time_is_up(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(self.ask_while_the_server_stands_still(server, connection, rests(2, 1), 0.5, 3), DONE)

    def test_takes_an_answer_longer_than_one_read_for_late(self):
        request = rests(2, 1, MORE_THAN_ONE_READ)
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(request), DONE)
            self.assert_told_that_the_time_is_up(self.ask_while_the_server_stands_still(server, connection, request, 0.5, 3), 2)
            self.assertEqual(connection.ask(rests(2, 0)), DONE)

    def test_cuts_off_a_handler_that_waits_for_a_connection(self):
        with self.serving() as server, server.connect() as first, server.connect() as second:
            first.send(rests(0, 7))
            time.sleep(0.5)
            with lasting(2, 6):
                self.assertEqual(second.ask(moves(0, 0)), LATE)
            self.assertEqual(first.response(), DONE)
            self.assertEqual(second.ask(moves(0, 0)), DONE)
        self.assert_moved(1)

    def test_counts_from_the_first_question(self):
        """It waits for a connection and then for an answer, each for less than the limit."""
        with self.serving() as server, server.connect() as first, server.connect() as second:
            first.send(rests(0, 1.7))
            time.sleep(0.5)
            with lasting(2, 6):
                self.assertEqual(second.ask(moves(0, 1.4)), LATE)
            self.assertEqual(first.response(), DONE)
        self.assert_moved(0)

    def test_serves_others_while_a_handler_asks_again_and_again(self):
        """From the first second on, the limit of its question is up each time that it asks, so it gets none though one is free after 1.5 seconds."""
        with self.serving() as server, server.connect() as first, server.connect() as second, server.connect() as other:
            first.send(rests(0, 2))
            time.sleep(0.5)
            with lasting(2, 6):
                second.send(moves(1, 0))
                time.sleep(1.2)
                for _ in range(50):
                    with lasting(0, 0.5):
                        self.assertEqual(other.ask(NOWHERE), UNKNOWN)
                self.assertEqual(second.response(), LATE)
            self.assertEqual(first.response(), DONE)
        self.assert_moved(0)

    def test_undoes_a_transaction_whose_time_is_up(self):
        """Once while the database works on a question, and once between two questions, where only the `COMMIT` comes too late."""
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(moves(0, 20)), LATE)
            self.assertEqual(self.ask_while_the_server_stands_still(server, connection, moves(0, 1), 0.5, 3), LATE)
            with lasting(0, 2):
                self.assertEqual(connection.ask(moves(0, 0)), DONE)
            self.assert_moved(1)
            self.wait_until_none_is_busy()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
