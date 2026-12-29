#!/usr/bin/env python3
"""Tests of `letters_server`, a protected `async fn` that asks PostgreSQL. Build //tests/letters_server first.

@req REQ-WEB-004, REQ-WEB-008, REQ-WEB-010, REQ-WEB-011, REQ-WEB-030, REQ-RT-005, REQ-RT-011, REQ-DB-001, REQ-DB-002, REQ-DB-003
"""

import contextlib
import json
import secrets
import select
import signal
import time
import unittest
from urllib.parse import quote

from client import ROOT, Response, Server
from postgres import Postgres

LETTERS = ROOT / "bazel-bin/tests/letters_server/letters_server"
LOCKED = "SELECT count(*) FROM pg_stat_activity WHERE usename = 'letters' AND wait_event_type = 'Lock'"
PATIENCE = 60
MISSING = Response(404, False, b"")
UNKNOWN = Response(401, False, b"")
UNREADABLE = Response(400, False, b"")
UNAVAILABLE = Response(503, False, b"")
MOST = 1 << 24


def get(code, *keys, name=b"Authorization"):
    signed = b"".join(name + b": " + key + b"\r\n" for key in keys)
    return b"GET /letters/" + code + b" HTTP/1.1\r\nHost: a\r\n" + signed + b"\r\n"


class LettersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        password = secrets.token_hex(16)
        cls.database.ask(
            "CREATE ROLE letters LOGIN PASSWORD '{}'".format(password),
            "CREATE TABLE letter (code text PRIMARY KEY, reader text NOT NULL, text text NOT NULL, CHECK (getdatabaseencoding() = 'UTF8'))",
            "GRANT SELECT ON letter TO letters",
            "INSERT INTO letter VALUES ('x1', 'Aiko', 'Hello'), ('x2', 'Ben', 'Hi')",
        )
        cls.password = password

    @contextlib.contextmanager
    def serving(self, connections=8):
        server = Server(
            LETTERS, DB_PORT=self.database.port, DB_USER="letters", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=60,
            DB_CONNECTIONS=connections,
        )
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def assert_letter(self, response, code, reader, text):
        self.assertEqual((response.status, response.closes), (200, False))
        self.assertEqual(json.loads(response.body), {"code": code, "reader": reader, "text": text})

    def wait_for_locks(self, count):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask(LOCKED) != str(count):
            self.assertLess(time.monotonic(), deadline)

    def test_gives_a_letter_to_its_reader_only(self):
        with self.serving() as server, server.connect() as connection:
            self.assert_letter(connection.ask(get(b"x1", b"Bearer a")), "x1", "Aiko", "Hello")
            self.assert_letter(connection.ask(get(b"x2", b"Bearer b")), "x2", "Ben", "Hi")
            self.assertEqual(connection.ask(get(b"x1", b"Bearer b")), MISSING)
            self.assertEqual(connection.ask(get(b"x3", b"Bearer b")), MISSING)
            self.assert_letter(connection.ask(get(b"x1", b"bEARER   a")), "x1", "Aiko", "Hello")

    def test_answers_both_of_two_tasks_that_ask(self):
        """That a task which waits for an answer isn't passed off as `Stuck`, which would give 503, is only tested, and not proved."""
        for connections in (1, 2):
            with self.subTest(connections=connections), self.serving(connections) as server, server.connect() as connection:
                self.database.ask("INSERT INTO letter VALUES ('x4', 'Aiko', 'Bye') ON CONFLICT DO NOTHING")
                for one, other in (("x1", "x4"), ("x4", "x1"), ("x1", "x1")):
                    response = connection.ask(get("{}/and/{}".format(one, other).encode(), b"Bearer a"))
                    self.assertEqual((response.status, response.closes), (200, False))
                    self.assertEqual([letter["code"] for letter in json.loads(response.body)], [one, other])
                for pair in (b"x1/and/x2", b"x2/and/x1", b"x2/and/x3"):
                    self.assertEqual(connection.ask(get(pair, b"Bearer a")), MISSING)
                self.assertEqual(connection.ask(get(b"x1/and/x4")), UNKNOWN)

    def test_asks_nothing_for_a_client_that_is_not_signed_in(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(get(b"x1")), UNKNOWN)
            self.assertEqual(connection.ask(get(b"x1", b"Bearer c")), UNKNOWN)
            self.assertEqual(connection.ask(get(b"x1", b"Bearer a", name=b"X-Note")), UNKNOWN)
            self.assertEqual(connection.ask(get(b"x1", b"Bearer a", b"Bearer b")), UNKNOWN)
            self.assertEqual(self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'letters'"), "0")

    def test_refuses_a_code_that_is_no_text(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(get(b"%ff", b"Bearer a")), UNREADABLE)
            self.assertEqual(connection.ask(get(b"a%00", b"Bearer a")), MISSING)

    def test_takes_a_code_as_a_value(self):
        with self.serving() as server, server.connect() as connection:
            for code in ("' OR 1=1 --", "$2", "\" OR \"reader\" = 'Aiko", "日本 語", "%"):
                path = quote(code, safe="").encode()
                self.assertEqual(connection.ask(get(path, b"Bearer a")), MISSING)
                self.database.ask("INSERT INTO letter VALUES ('{}', 'Aiko', 'Hello')".format(code.replace("'", "''")))
                self.assert_letter(connection.ask(get(path, b"Bearer a")), code, "Aiko", "Hello")
                self.assertEqual(connection.ask(get(path, b"Bearer b")), MISSING)

    def test_tells_nobody_else_of_a_letter_over_the_limit(self):
        self.database.ask("INSERT INTO letter VALUES ('long', 'Aiko', repeat('x', {}))".format(MOST))
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(get(b"long", b"Bearer b")), MISSING)
            self.assertEqual(connection.ask(get(b"long", b"Bearer a")), UNAVAILABLE)
            self.assertEqual(connection.ask(get(b"long", b"Bearer b")), MISSING)

    def test_keeps_two_readers_apart_while_both_wait(self):
        """With one connection the second waits in line, and with two both ask at once. A round of the server that answers the last request
        began after the second one had come, and so has read that too."""
        for connections in (1, 2):
            with (
                self.subTest(connections=connections), self.serving(connections) as server,
                server.connect() as first, server.connect() as second, server.connect() as other,
            ):
                with self.database.holding("LOCK TABLE letter"):
                    first.send(get(b"x1", b"Bearer a"))
                    self.wait_for_locks(1)
                    second.send(get(b"x1", b"Bearer b"))
                    for _ in range(3):
                        self.assertEqual(other.ask(get(b"x1")), UNKNOWN)
                    self.wait_for_locks(connections)
                    self.assertEqual(select.select([first.socket, second.socket], [], [], 0)[0], [])
                self.assert_letter(first.response(), "x1", "Aiko", "Hello")
                self.assertEqual(second.response(), MISSING)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
