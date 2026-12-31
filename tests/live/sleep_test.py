#!/usr/bin/env python3
"""Tests of handlers that sleep, with `sleeping_server`. Build //tests/sleeping_server first.

@req REQ-HTTP-025, REQ-RT-006
"""

import contextlib
import secrets
import signal
import socket
import struct
import time
import unittest

from client import ROOT, Response, Server
from postgres import Postgres

SLEEPING = ROOT / "bazel-bin/tests/sleeping_server/sleeping_server"
PATIENCE = 60
SLEPT = Response(200, False, b"slept")
DONE = Response(200, False, b"done")
LATE = Response(503, False, b"")
UNKNOWN = Response(404, False, b"")
NOWHERE = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"


def get(path):
    return "GET {} HTTP/1.1\r\nHost: a\r\n\r\n".format(path).encode()


def moves(milliseconds):
    return "POST /moves/{} HTTP/1.1\r\nHost: a\r\nContent-Length: 0\r\n\r\n".format(milliseconds).encode()


@contextlib.contextmanager
def lasting(at_least, less_than):
    begun = time.monotonic()
    yield
    passed = time.monotonic() - begun
    if not at_least <= passed < less_than:
        raise AssertionError("it took {:.2f} seconds, not {} to {}".format(passed, at_least, less_than))


class SleepTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE sleeper LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP TABLE IF EXISTS moved", "CREATE TABLE moved (times int NOT NULL)", "INSERT INTO moved VALUES (0)",
            "GRANT SELECT, UPDATE ON moved TO sleeper",
        )

    @contextlib.contextmanager
    def serving(self, **settings):
        server = Server(SLEEPING, **settings)
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def database_settings(self):
        return dict(
            DB_PORT=self.database.port, DB_USER="sleeper", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=PATIENCE,
            DB_CONNECTIONS=1, LINE_SECONDS=PATIENCE,
        )

    def serving_with_database(self, **settings):
        return self.serving(**self.database_settings(), **settings)

    def assert_moved(self, times):
        self.assertEqual(self.database.ask("SELECT times FROM moved"), str(times))

    def wait_for_a_transaction(self):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'sleeper' AND state = 'idle in transaction'") != "1":
            self.assertLess(time.monotonic(), deadline)

    def wait_for_a_lock(self):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'sleeper' AND wait_event_type = 'Lock'") != "1":
            self.assertLess(time.monotonic(), deadline)

    def test_answers_others_while_a_handler_sleeps(self):
        with self.serving() as server, server.connect() as sleeper, server.connect() as other:
            with lasting(0.3, 5):
                sleeper.send(get("/sleeps/300"))
                for _ in range(20):
                    with lasting(0, 0.2):
                        self.assertEqual(other.ask(NOWHERE), UNKNOWN)
                sleeper.refuse_early_answers()
                self.assertEqual(sleeper.response(), SLEPT)

    def test_cuts_off_a_sleep_whose_time_is_up(self):
        with self.serving() as server, server.connect() as connection, lasting(1, 2.5):
            self.assertEqual(connection.ask(get("/timed/3000")), LATE)

    def test_goes_on_after_a_sleep_whose_client_has_closed_its_connection(self):
        """To the server it looks like a client that only ends its input and still reads."""
        with self.serving_with_database() as server, server.connect() as other:
            with server.connect() as leaving:
                leaving.send(moves(1000))
                self.wait_for_a_transaction()
            self.assertEqual(other.ask(NOWHERE), UNKNOWN)
            with lasting(0, 5):
                self.assertEqual(other.ask(moves(0)), DONE)
            self.assert_moved(2)

    def test_replies_after_a_sleep_to_a_client_that_only_ends_its_input(self):
        with self.serving_with_database() as server, server.connect() as connection:
            connection.send(moves(500))
            self.wait_for_a_transaction()
            connection.socket.shutdown(socket.SHUT_WR)
            self.assertEqual(connection.response().body, DONE.body)
            self.assert_moved(1)

    def test_undoes_what_a_handler_did_whose_client_resets_the_connection_during_a_sleep(self):
        with self.serving_with_database() as server, server.connect() as other:
            for done, pause in enumerate((0, 0.001, 0.01, 0.1, 0.5)):
                with self.subTest(pause=pause):
                    with server.connect() as leaving:
                        leaving.send(moves(60000))
                        self.wait_for_a_transaction()
                        time.sleep(pause)
                        leaving.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    with lasting(0, 5):
                        self.assertEqual(other.ask(moves(0)), DONE)
                    self.assert_moved(done + 1)

    def test_undoes_what_a_handler_did_that_sleeps_after_its_client_has_reset_the_connection(self):
        """The client leaves while the handler waits for an answer of the database. The handler goes on with the answer, but only until it sleeps."""
        with self.serving_with_database() as server, server.connect() as other:
            with self.database.holding("LOCK TABLE moved"):
                with server.connect() as leaving:
                    leaving.send(moves(0))
                    self.wait_for_a_lock()
                    leaving.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                self.assertEqual(other.ask(NOWHERE), UNKNOWN)
                time.sleep(0.2)
            with lasting(0, 5):
                self.assertEqual(other.ask(moves(0)), DONE)
            self.assert_moved(1)

    def test_undoes_what_a_handler_did_whose_client_ends_its_input_during_a_sleep_where_that_counts(self):
        with self.serving_with_database(HALF_CLOSE=0) as server, server.connect() as other:
            for done, (closes, pause) in enumerate((closes, pause) for closes in (False, True) for pause in (0, 0.01, 0.3)):
                with self.subTest(closes=closes, pause=pause), server.connect() as leaving:
                    leaving.send(moves(60000))
                    self.wait_for_a_transaction()
                    time.sleep(pause)
                    with lasting(0, 5):
                        if closes:
                            leaving.socket.close()
                        else:
                            leaving.socket.shutdown(socket.SHUT_WR)
                            self.assertEqual(leaving.socket.recv(1), b"")
                        self.assertEqual(other.ask(moves(0)), DONE)
                    self.assert_moved(done + 1)

    def test_commits_once_after_a_sleep(self):
        with self.serving_with_database() as server, server.connect() as connection:
            with lasting(0.3, 5):
                self.assertEqual(connection.ask(moves(300)), DONE)
        self.assert_moved(1)

    def test_answers_others_while_a_handler_sleeps_again_and_again(self):
        with self.serving() as server, server.connect() as sleeper:
            others = [server.connect() for _ in range(50)]
            try:
                sleeper.send(get("/again/200000"))
                for other in others:
                    other.send(NOWHERE)
                for other in others:
                    with lasting(0, 1):
                        self.assertEqual(other.response(), UNKNOWN)
                sleeper.refuse_early_answers()
                self.assertEqual(sleeper.response(), SLEPT)
            finally:
                for other in others:
                    other.socket.close()

    def test_stops_in_time_while_a_handler_sleeps(self):
        server = Server(SLEEPING, STOP_SECONDS=2)
        try:
            with server.connect() as sleeper, server.connect() as other:
                sleeper.send(get("/sleeps/60000"))
                self.assertEqual(other.ask(NOWHERE), UNKNOWN)
                with lasting(1.9, 4):
                    server.process.send_signal(signal.SIGTERM)
                    self.assertEqual(server.process.wait(PATIENCE), 0)
        finally:
            server.stop()

    def test_lets_a_sleep_end_that_is_over_before_the_server_has_to_stop(self):
        server = Server(SLEEPING, STOP_SECONDS=20, **self.database_settings())
        try:
            with server.connect() as sleeper:
                sleeper.send(moves(1500))
                self.wait_for_a_transaction()
                with lasting(0, 15):
                    server.process.send_signal(signal.SIGTERM)
                    self.assertEqual(sleeper.response().body, DONE.body)
                    self.assertEqual(server.process.wait(PATIENCE), 0)
        finally:
            server.stop()
        self.assert_moved(1)

    def test_says_after_the_sleep_that_it_has_no_database(self):
        with self.serving() as server, server.connect() as connection, lasting(1.5, 5):
            self.assertEqual(connection.ask(get("/asks/1500")), Response(200, False, b"no database"))

    def test_sleeps_for_many_at_once(self):
        with self.serving() as server:
            sleepers = [server.connect() for _ in range(100)]
            try:
                with lasting(0.5, 3):
                    for sleeper in sleepers:
                        sleeper.send(get("/sleeps/500"))
                    for sleeper in sleepers:
                        self.assertEqual(sleeper.response(), SLEPT)
            finally:
                for sleeper in sleepers:
                    sleeper.socket.close()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
