#!/usr/bin/env python3
"""Tests of handlers that ask the database, or reply early, while a body comes in pieces. Build //tests/imports_server first.

@req REQ-HTTP-010, REQ-HTTP-025, REQ-HTTP-028
"""

import secrets
import socket
import struct
import time
import unittest

from client import PATIENCE, ROOT, CleansUp, Response, Server, uninterrupted
from postgres import Postgres

IMPORTS = ROOT / "bazel-bin/tests/imports_server/imports_server"
DONE = Response(200, False, b"done")
LENGTH = 8000000


def post(path, size):
    return b"POST " + path + b" HTTP/1.1\r\nHost: a\r\nContent-Length: %d\r\n\r\n" % size


class ImportTest(CleansUp):
    @classmethod
    def setUpClass(cls):
        with uninterrupted():
            cls.database = Postgres()
            cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE importer LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask("DROP TABLE IF EXISTS imports", "CREATE TABLE imports (what text NOT NULL)", "GRANT INSERT ON imports TO importer")

    def started(self, **settings):
        with uninterrupted():
            server = Server(
                IMPORTS, DB_PORT=self.database.port, DB_USER="importer", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=PATIENCE,
                DB_CONNECTIONS=1, LINE_SECONDS=PATIENCE, **settings,
            )
            self.addCleanup(server.stop)
        return server

    def connected(self, server):
        connection = server.connect()
        self.addCleanup(connection.socket.close)
        return connection

    def wait_until(self, condition):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'importer' AND " + condition) != "1":
            self.assertLess(time.monotonic(), deadline)

    def wait_for_sockets(self, server, count):
        deadline = time.monotonic() + PATIENCE
        while server.sockets() != count:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def assert_imported(self, *what):
        self.assertEqual(self.database.ask("SELECT what FROM imports").split(), list(what))

    def assert_serves(self, server):
        """The only connection to the database is free again."""
        before = self.database.ask("SELECT what FROM imports").split()
        self.assertEqual(self.connected(server).ask(post(b"/imports", 3) + b"abc"), DONE)
        self.assert_imported(*before, "began", "whole")
        self.assertTrue(server.is_running())

    def test_reads_within_a_transaction(self):
        server = self.started()
        connection = self.connected(server)
        for _ in range(2):
            self.assertEqual(connection.ask(post(b"/imports", 3) + b"abc"), DONE)
        self.assert_imported("began", "whole", "began", "whole")

    def test_ends_the_transaction_of_a_client_that_stops_within_the_body(self):
        server = self.started(ROOM_SECONDS=1)
        connection = self.connected(server)
        begun = time.monotonic()
        self.assertEqual(connection.ask(post(b"/imports", 100) + b"abc"), Response(408, True, b""))
        self.assertLess(0.9, time.monotonic() - begun)
        self.assertLess(time.monotonic() - begun, 5)
        self.assert_imported()
        self.assert_serves(server)

    def reset_while_the_database_is_asked(self, server, request):
        with self.database.holding("LOCK TABLE imports"):
            leaving = self.connected(server)
            leaving.send(request)
            self.wait_until("wait_event_type = 'Lock'")
            sockets = server.sockets()
            leaving.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            leaving.socket.close()
            self.wait_for_sockets(server, sockets - 1)

    def wait_for_the_end(self):
        self.wait_until("state = 'idle'")

    def test_says_that_the_body_is_whole_after_its_client_has_gone(self):
        server = self.started()
        self.reset_while_the_database_is_asked(server, post(b"/imports", 3) + b"abc")
        self.wait_for_the_end()
        self.assert_imported("began", "whole")
        self.assert_serves(server)

    def test_says_that_a_client_has_gone_within_its_body(self):
        server = self.started()
        self.reset_while_the_database_is_asked(server, post(b"/imports", 100) + b"abc")
        self.wait_for_the_end()
        self.assert_imported("began", "gone")
        self.assert_serves(server)

    def test_sends_a_long_early_reply_whole_to_a_client_that_takes_it_slowly(self):
        """A part of the body stays unsent. All of the reply takes longer than a client may take for one step."""
        server = self.started(MAX_WAIT_SECONDS=1)
        connection = self.connected(server)
        connection.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 16)
        connection.send(post(b"/early", 5000) + bytes(1500))
        received, begun = b"", time.monotonic()
        while True:
            piece = connection.socket.recv(1 << 18)
            if not piece:
                break
            received += piece
            time.sleep(0.05)
        self.assertLess(1, time.monotonic() - begun)
        head, _, content = received.partition(b"\r\n\r\n")
        self.assertTrue(head.startswith(b"HTTP/1.1 200 "))
        self.assertIn(b"connection: close", head.lower())
        self.assertEqual(content, b"a" * LENGTH)
        self.assertTrue(server.is_running())


if __name__ == "__main__":
    unittest.main()
