#!/usr/bin/env python3
"""Tests of `examples/notes` with a PostgreSQL server. Build //examples/notes first.

The proofs take the database at its word. These tests are of what it then does: that it knows the messages, keeps or rolls
back what it is told, and can go away and come back.

@req REQ-DB-001, REQ-DB-005, REQ-WEB-004
"""

import contextlib
import json
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from client import ROOT, Response, Server
from postgres import Postgres

NOTES = ROOT / "bazel-bin/examples/notes/notes"
MOST_NOTES = 100
LIST = b"GET /notes HTTP/1.1\r\nHost: a\r\n\r\n"
HEALTH = b"GET /health HTTP/1.1\r\nHost: a\r\n\r\n"
ADDED = Response(204, False, b"")
UNAVAILABLE = Response(503, False, b"")
WAIT = 2


def add(text):
    body = json.dumps({"text": text}).encode()
    head = b"POST /notes HTTP/1.1\r\nHost: a\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body)
    return head + body


class NotesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE notes LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP TABLE IF EXISTS note", "CREATE TABLE note (text text NOT NULL)", "GRANT SELECT, INSERT ON note TO notes"
        )

    @contextlib.contextmanager
    def serving(self):
        """A server that has to run until the end of the test."""
        server = Server(
            NOTES, DB_PORT=self.database.port, DB_USER="notes", DB_DATABASE="postgres", DB_PASSWORD=self.password,
            DB_WAIT_SECONDS=WAIT,
        )
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def kept(self):
        return json.loads(self.database.ask("SELECT coalesce(json_agg(text), '[]') FROM note"))

    def assert_lists(self, connection, texts):
        response = connection.ask(LIST)
        self.assertEqual((response.status, response.closes), (200, False))
        listed = json.loads(response.body)
        self.assertTrue(all(note.keys() == {"text"} for note in listed))
        self.assertCountEqual([note["text"] for note in listed], texts)

    def assert_is_outside_transactions(self):
        states = self.database.ask("SELECT state FROM pg_stat_activity WHERE usename = 'notes'")
        self.assertEqual(states, "idle")

    def test_keeps_notes(self):
        texts = ["a", "", "it's \"quoted\" \\ $1; DROP TABLE note", "日本語 🦀", "\n\t\x01", "x" * 1000]
        with self.serving() as server, server.connect() as connection:
            self.assert_lists(connection, [])
            for text in texts:
                self.assertEqual(connection.ask(add(text)), ADDED)
            self.assert_lists(connection, texts)
            self.assertCountEqual(self.kept(), texts)
        with self.serving() as server, server.connect() as connection:
            self.assert_lists(connection, texts)

    def test_serves_several_clients(self):
        def client(server, name):
            with server.connect() as connection:
                for number in range(10):
                    text = "{} {}".format(name, number)
                    self.assertEqual(connection.ask(add(text)), ADDED)
                    listed = [note["text"] for note in json.loads(connection.ask(LIST).body)]
                    mine = [other for other in listed if other.startswith("{} ".format(name))]
                    self.assertCountEqual(mine, ["{} {}".format(name, earlier) for earlier in range(number + 1)])

        with self.serving() as server, ThreadPoolExecutor(8) as clients:
            for done in [clients.submit(client, server, name) for name in range(8)]:
                done.result()
        self.assertCountEqual(self.kept(), ["{} {}".format(name, number) for name in range(8) for number in range(10)])

    def test_keeps_the_limit_when_two_servers_add(self):
        """The database refuses one of two transactions that don't fit together. Its client gets 503, and asks again."""

        def client(server, name):
            added = []
            deadline = time.monotonic() + 60
            with server.connect() as connection:
                for number in range(20):
                    text, response = "{} {}".format(name, number), UNAVAILABLE
                    while response == UNAVAILABLE:
                        self.assertLess(time.monotonic(), deadline)
                        response = connection.ask(add(text))
                    self.assertIn(response.status, (204, 409))
                    added += [text] if response == ADDED else []
            return added

        with self.serving() as one, self.serving() as other, ThreadPoolExecutor(6) as clients:
            running = [clients.submit(client, server, name) for name, server in enumerate([one, other] * 3)]
            added = [text for done in running for text in done.result()]
        self.assertEqual(len(added), MOST_NOTES)
        self.assertCountEqual(self.kept(), added)

    def test_rolls_back_when_there_is_no_room(self):
        self.database.ask("INSERT INTO note SELECT 'old' FROM generate_series(1, {})".format(MOST_NOTES))
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("new")), Response(409, False, b""))
            self.assert_is_outside_transactions()
            self.assertEqual(self.kept(), ["old"] * MOST_NOTES)
            self.database.ask("DELETE FROM note")
            self.assertEqual(connection.ask(add("new")), ADDED)
        self.assertEqual(self.kept(), ["new"])

    def test_rolls_back_a_note_that_the_database_cannot_take(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("a\0b")), Response(422, False, b""))
            self.assert_is_outside_transactions()
            self.assertEqual(connection.ask(add("x" * 1001)), Response(413, False, b""))
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertEqual(self.kept(), ["after"])

    def test_tells_of_a_note_that_the_database_rolled_back(self):
        """One fault shows at the INSERT, and one only at the COMMIT, after the INSERT was done."""
        self.database.ask(
            "CREATE OR REPLACE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE 'refused'; END $$",
            "CREATE TRIGGER early AFTER INSERT ON note FOR EACH ROW WHEN (NEW.text = 'early') EXECUTE FUNCTION refuse()",
            "CREATE CONSTRAINT TRIGGER late AFTER INSERT ON note DEFERRABLE INITIALLY DEFERRED FOR EACH ROW"
            " WHEN (NEW.text = 'late') EXECUTE FUNCTION refuse()",
        )
        with self.serving() as server, server.connect() as connection:
            for text in ("early", "late"):
                with self.subTest(text=text):
                    self.assertEqual(connection.ask(add(text)), UNAVAILABLE)
                    self.assertEqual(self.kept(), [])
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertEqual(self.kept(), ["after"])

    def test_connects_again_after_the_database_has_restarted(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("before")), ADDED)
            self.database.stop()
            try:
                for request in (LIST, add("lost"), LIST):
                    self.assertEqual(connection.ask(request), UNAVAILABLE)
                self.assertEqual(connection.ask(HEALTH).status, 200)
            finally:
                self.database.start()
            self.assert_lists(connection, ["before"])
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertCountEqual(self.kept(), ["before", "after"])

    def test_fails_one_request_after_a_restart_that_it_did_not_see(self):
        for request in (LIST, add("lost")):
            with self.subTest(request=request), self.serving() as server, server.connect() as connection:
                self.assert_lists(connection, [])
                self.database.stop()
                self.database.start()
                self.assertEqual(connection.ask(request), UNAVAILABLE)
                self.assert_lists(connection, [])

    def test_starts_without_a_database(self):
        self.database.stop()
        try:
            with self.serving() as server, server.connect() as connection:
                self.assertEqual(connection.ask(LIST), UNAVAILABLE)
                self.assertEqual(connection.ask(add("lost")), UNAVAILABLE)
                self.assertEqual(connection.ask(HEALTH).status, 200)
                self.database.start()
                self.assert_lists(connection, [])
                self.assertEqual(connection.ask(add("after")), ADDED)
                self.assertEqual(self.kept(), ["after"])
        finally:
            if self.database.process.poll() is not None:
                self.database.start()

    def test_gives_up_a_database_that_does_not_answer(self):
        with self.serving() as server, server.connect() as connection, ThreadPoolExecutor(1) as other:
            self.assert_lists(connection, [])
            holding = other.submit(self.database.ask, "BEGIN; LOCK TABLE note; SELECT pg_sleep({}); COMMIT".format(3 * WAIT))
            while self.database.ask("SELECT count(*) FROM pg_locks WHERE relation = 'note'::regclass AND granted") != "1":
                self.assertFalse(holding.done())
            started = time.monotonic()
            self.assertEqual(connection.ask(add("lost")), UNAVAILABLE)
            self.assertLess(time.monotonic() - started, 2 * WAIT)
            holding.result()
            self.assert_lists(connection, [])
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertEqual(self.kept(), ["after"])


if __name__ == "__main__":
    unittest.main()
