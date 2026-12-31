#!/usr/bin/env python3
"""Tests of `examples/notes` with a PostgreSQL server. Build //examples/notes first.

The proofs take the database at its word. These tests are of what it then does: that it knows the messages, keeps or rolls
back what it is told, and can go away and come back.

@req REQ-DB-001, REQ-DB-005, REQ-DB-006, REQ-HTTP-003, REQ-HTTP-025, REQ-WEB-004
"""

import contextlib
import json
import re
import secrets
import select
import signal
import socket
import struct
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from client import ROOT, Response, Server
from postgres import Postgres
from relay import Relay

NOTES = ROOT / "bazel-bin/examples/notes/notes"
MOST_NOTES = 100
LIST = b"GET /notes HTTP/1.1\r\nHost: a\r\n\r\n"
HEALTH = b"GET /health HTTP/1.1\r\nHost: a\r\n\r\n"
ASK_READY = b"GET /ready HTTP/1.1\r\nHost: a\r\n\r\n"
ADDED = Response(204, False, b"")
IS_READY = Response(204, False, b"")
UNAVAILABLE = Response(503, False, b"")
FULL = Response(409, False, b"")
WAIT = 2
DELAY = 2.5
PROMPT = 1
LINE = 1
LONG_LINE = 4
LATER = 0.5
PATIENCE = 60
MOST_ROUNDS = 1000000
FIRST_WITH_ROUNDS = 160000
NOTICE = b"SNOTICE\0C00000\0Mstill starting\0\0"
TOO_MANY = b"SFATAL\0C53300\0Mtoo many clients\0\0"


def add(text):
    body = json.dumps({"text": text}).encode()
    head = b"POST /notes HTTP/1.1\r\nHost: a\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body)
    return head + body


def message(kind, body):
    return kind + struct.pack("!I", len(body) + 4) + body


def say_nothing(_):
    pass


def send_notices(connection):
    while True:
        connection.sendall(message(b"N", NOTICE))
        time.sleep(0.01)


def turn_away(connection):
    connection.sendall(message(b"E", TOO_MANY))


class OddDatabase:
    """Takes connections on a port of its own, and does `answer` on each once a client has said hello. It keeps them all open."""

    def __init__(self, answer):
        self.answer = answer
        self.connections = []
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for one in [self.listener, *self.connections]:
            with contextlib.suppress(OSError):
                one.shutdown(socket.SHUT_RDWR)
            one.close()

    def accept(self):
        with contextlib.suppress(OSError):
            while True:
                connection, _ = self.listener.accept()
                self.connections.append(connection)
                threading.Thread(target=self.talk, args=(connection,), daemon=True).start()

    def talk(self, connection):
        with contextlib.suppress(OSError):
            if connection.recv(65536):
                self.answer(connection)


def processor_time(server):
    """What the server has used so far, in ticks. Unlike the time that passes, it hardly depends on what else the machine does."""
    fields = Path("/proc/{}/stat".format(server.process.pid)).read_text().rpartition(")")[2].split()
    return int(fields[11]) + int(fields[12])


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
    def serving(self, wait=WAIT, port=None, password=None, **settings):
        """A server that has to run until the end of the test. It gives up a database that is silent for `wait` seconds."""
        server = Server(
            NOTES, DB_PORT=port or self.database.port, DB_USER="notes", DB_DATABASE="postgres", DB_PASSWORD=password or self.password,
            DB_WAIT_SECONDS=wait, **settings,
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
        self.assertIsInstance(listed, list)
        self.assertTrue(all(note.keys() == {"text"} for note in listed))
        self.assertCountEqual([note["text"] for note in listed], texts)

    def assert_ended_with(self, statement):
        """This was the last that the server asked, and its connection is outside a transaction."""
        last = self.database.ask("SELECT state, query FROM pg_stat_activity WHERE usename = 'notes'")
        self.assertEqual(last, "idle|" + statement)

    def wait_until(self, count, sessions):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(DISTINCT pid) FROM {}".format(sessions)) != str(count):
            self.assertLess(time.monotonic(), deadline)

    def wait_for_blocked(self, count):
        """Until so many sessions of the servers wait for a lock."""
        self.wait_until(count, "pg_locks JOIN pg_stat_activity USING (pid) WHERE usename = 'notes' AND NOT granted")

    def serve_until_answered(self, other, *asking):
        """How many requests the server answers on `other`, each at once, before there is an answer on any of `asking`."""
        count, deadline = 0, time.monotonic() + PATIENCE
        while not select.select([one.socket for one in asking], [], [], 0)[0]:
            started = time.monotonic()
            self.assertLess(started, deadline)
            self.assertEqual(other.ask(HEALTH).status, 200)
            self.assertLess(time.monotonic() - started, PROMPT)
            count += 1
        return count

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

    def serve_several_clients(self, add_one, **settings):
        """Each of 8 clients adds 10 notes with `add_one`, and sees all of its own after each."""
        texts = ["{} {}".format(name, number) for name in range(8) for number in range(10)]
        all_added = threading.Barrier(8, timeout=PATIENCE)

        def client(server, name):
            try:
                with server.connect() as connection:
                    for number in range(10):
                        add_one(connection, "{} {}".format(name, number))
                        listed = [note["text"] for note in json.loads(connection.ask(LIST).body)]
                        mine = [other for other in listed if other.startswith("{} ".format(name))]
                        self.assertCountEqual(mine, ["{} {}".format(name, earlier) for earlier in range(number + 1)])
                    all_added.wait()
                    self.assert_lists(connection, texts)
            except BaseException:
                all_added.abort()
                raise

        with ThreadPoolExecutor(8) as clients, self.serving(**settings) as server:
            for done in [clients.submit(client, server, name) for name in range(8)]:
                done.result()
        self.assertCountEqual(self.kept(), texts)

    def test_serves_several_clients(self):
        """The database refuses one of two transactions that don't fit together. Its client gets 503, and asks again."""

        def add_until_added(connection, text):
            deadline = time.monotonic() + PATIENCE
            while (response := connection.ask(add(text))) != ADDED:
                self.assertEqual(response, UNAVAILABLE)
                self.assertLess(time.monotonic(), deadline)

        self.serve_several_clients(add_until_added)

    def test_refuses_no_client_with_one_connection(self):
        """One transaction follows the other, so all fit together."""
        self.serve_several_clients(lambda connection, text: self.assertEqual(connection.ask(add(text)), ADDED), DB_CONNECTIONS=1)

    def test_keeps_the_limit_when_two_servers_add(self):
        """The database refuses one of two transactions that don't fit together. Its client gets 503, and asks again."""

        def client(server, name):
            added = []
            deadline = time.monotonic() + PATIENCE
            with server.connect() as connection:
                for number in range(20):
                    text, response = "{} {}".format(name, number), UNAVAILABLE
                    while response == UNAVAILABLE:
                        self.assertLess(time.monotonic(), deadline)
                        response = connection.ask(add(text))
                    if response == ADDED:
                        added.append(text)
                    else:
                        self.assertEqual(response, FULL)
                        self.assertEqual(len(self.kept()), MOST_NOTES)
            return added

        with ThreadPoolExecutor(6) as clients, self.serving() as one, self.serving() as other:
            running = [clients.submit(client, server, name) for name, server in enumerate([one, other] * 3)]
            added = [text for done in running for text in done.result()]
        self.assertEqual(len(added), MOST_NOTES)
        self.assertCountEqual(self.kept(), added)

    def test_adds_one_note_when_two_servers_have_counted_the_same(self):
        """Both see room for one more, and none can add before both have counted."""
        self.database.ask(
            "INSERT INTO note SELECT 'old' FROM generate_series(1, {})".format(MOST_NOTES - 1),
            "CREATE OR REPLACE FUNCTION wait() RETURNS trigger LANGUAGE plpgsql AS"
            " $$ BEGIN PERFORM pg_advisory_xact_lock_shared(1); RETURN NEW; END $$",
            "CREATE TRIGGER waits BEFORE INSERT ON note FOR EACH ROW EXECUTE FUNCTION wait()",
        )
        with self.serving(PATIENCE) as one, self.serving(PATIENCE) as other, one.connect() as first, other.connect() as second:
            with self.database.holding("SELECT pg_advisory_xact_lock(1)"):
                first.send(add("new"))
                second.send(add("new"))
                self.wait_for_blocked(2)
            answers = {first: first.response(), second: second.response()}
            self.assertCountEqual(answers.values(), [ADDED, UNAVAILABLE])
            for connection in answers:
                self.assertEqual(connection.ask(add("newer")), FULL)
        self.assertCountEqual(self.kept(), ["old"] * (MOST_NOTES - 1) + ["new"])

    def test_lists_no_more_than_the_limit(self):
        self.database.ask("INSERT INTO note SELECT 'old ' || number FROM generate_series(1, {}) AS number".format(MOST_NOTES + 50))
        with self.serving() as server, server.connect() as connection:
            for _ in range(2):
                response = connection.ask(LIST)
                self.assertEqual((response.status, response.closes), (200, False))
                listed = [note["text"] for note in json.loads(response.body)]
                self.assertEqual((len(listed), len(set(listed))), (MOST_NOTES, MOST_NOTES))
                self.assertLessEqual(set(listed), set(self.kept()))

    def test_commits_what_it_counted_when_there_is_no_room(self):
        self.database.ask("INSERT INTO note SELECT 'old' FROM generate_series(1, {})".format(MOST_NOTES))
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("new")), FULL)
            self.assert_ended_with("COMMIT")
            self.assertEqual(self.kept(), ["old"] * MOST_NOTES)
            self.database.ask("DELETE FROM note")
            self.assertEqual(connection.ask(add("new")), ADDED)
        self.assertEqual(self.kept(), ["new"])

    def test_tells_of_no_room_only_once_that_is_committed(self):
        self.database.ask("INSERT INTO note SELECT 'old' FROM generate_series(1, {})".format(MOST_NOTES))
        with (
            Relay(self.database.port, b"COMMIT") as relay, self.serving(port=relay.port) as server, server.connect() as connection,
        ):
            self.assertEqual(connection.ask(add("new")), UNAVAILABLE)
            self.assertTrue(relay.has_cut)
        self.assertEqual(self.kept(), ["old"] * MOST_NOTES)

    def test_rolls_back_a_note_that_the_database_cannot_take(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("a\0b")), Response(422, False, b""))
            self.assert_ended_with("ROLLBACK")
            self.assertEqual(connection.ask(add("x" * 1001)), Response(413, False, b""))
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertEqual(self.kept(), ["after"])

    def test_tells_of_a_note_that_the_database_rolled_back(self):
        """One fault shows at the INSERT, and one only at the COMMIT, after the INSERT was done. A sequence keeps its next number
        through a rollback, so it tells that its fault was reached."""
        self.database.ask(
            "DROP SEQUENCE IF EXISTS early, late", "CREATE SEQUENCE early", "CREATE SEQUENCE late",
            "CREATE OR REPLACE FUNCTION refuse() RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS"
            " $$ BEGIN PERFORM nextval(TG_NAME::text::regclass); RAISE 'refused'; END $$",
            "CREATE TRIGGER early AFTER INSERT ON note FOR EACH ROW WHEN (NEW.text = 'early') EXECUTE FUNCTION refuse()",
            "CREATE CONSTRAINT TRIGGER late AFTER INSERT ON note DEFERRABLE INITIALLY DEFERRED FOR EACH ROW"
            " WHEN (NEW.text = 'late') EXECUTE FUNCTION refuse()",
        )
        with self.serving() as server, server.connect() as connection:
            for text, end in (("early", "ROLLBACK"), ("late", "COMMIT")):
                with self.subTest(text=text):
                    self.assertEqual(connection.ask(add(text)), UNAVAILABLE)
                    self.assertEqual(self.database.ask("SELECT is_called FROM {}".format(text)), "t")
                    self.assertEqual(self.kept(), [])
                    self.assert_ended_with(end)
            self.assertEqual(connection.ask(add("after")), ADDED)
        self.assertEqual(self.kept(), ["after"])

    def test_answers_others_while_the_database_works(self):
        with (
            self.serving(PATIENCE, DB_CONNECTIONS=1) as server,
            server.connect() as slow, server.connect() as queued, server.connect() as other,
        ):
            with self.database.holding("LOCK TABLE note"):
                slow.send(add("slow"))
                self.wait_for_blocked(1)
                queued.send(LIST)
                for _ in range(50):
                    self.assertEqual(other.ask(HEALTH).status, 200)
                with server.connect() as late:
                    self.assertEqual(late.ask(HEALTH).status, 200)
                    self.assertEqual(server.waiting_sockets(), [])
                self.assertEqual(select.select([slow.socket, queued.socket], [], [], 0)[0], [])
                self.wait_for_blocked(1)
            self.assertEqual(slow.response(), ADDED)
            self.assertEqual(json.loads(queued.response().body), [{"text": "slow"}])
            self.wait_until(1, "pg_stat_activity WHERE usename = 'notes'")

    def timed(self, connection, line=LINE):
        started = time.monotonic()
        response = connection.ask(LIST)
        passed = time.monotonic() - started
        self.assertGreaterEqual(passed, line)
        self.assertLess(passed, line + DELAY)
        return response

    def test_turns_away_a_request_whose_time_in_line_is_up(self):
        with (
            self.serving(PATIENCE, DB_CONNECTIONS=1, LINE_SECONDS=LINE) as server,
            server.connect() as holder, server.connect() as queued,
        ):
            with self.database.holding("LOCK TABLE note"):
                holder.send(add("held"))
                self.wait_for_blocked(1)
                self.assertEqual(self.timed(queued), UNAVAILABLE)
                self.assertEqual(select.select([holder.socket], [], [], 0)[0], [])
            self.assertEqual(holder.response(), ADDED)
            self.assert_lists(queued, ["held"])

    def test_turns_away_a_request_while_a_database_does_not_let_it_in(self):
        with (
            OddDatabase(say_nothing) as odd, self.serving(PATIENCE, port=odd.port, DB_CONNECTIONS=1, LINE_SECONDS=LINE) as server,
            server.connect() as connection,
        ):
            self.assertEqual(self.timed(connection), UNAVAILABLE)

    def test_keeps_the_place_and_time_of_the_next_in_line(self):
        with (
            self.serving(PATIENCE, DB_CONNECTIONS=1, LINE_SECONDS=LINE) as server,
            server.connect() as holder, server.connect() as first, server.connect() as second,
        ):
            with self.database.holding("LOCK TABLE note"):
                holder.send(add("held"))
                self.wait_for_blocked(1)
                first.send(add("turned away"))
                time.sleep(LATER)
                second.send(LIST)
                self.assertEqual(first.response(), UNAVAILABLE)
                self.assertEqual(select.select([holder.socket, second.socket], [], [], 0)[0], [])
            self.assertEqual(holder.response(), ADDED)
            self.assertEqual(json.loads(second.response().body), [{"text": "held"}])
        self.assertEqual(self.kept(), ["held"])

    def test_counts_the_time_of_the_next_in_line_from_its_own_start(self):
        with (
            self.serving(PATIENCE, DB_CONNECTIONS=1, LINE_SECONDS=LONG_LINE) as server,
            server.connect() as holder, server.connect() as first, server.connect() as second,
        ):
            with self.database.holding("LOCK TABLE note"):
                holder.send(add("held"))
                self.wait_for_blocked(1)
                first.send(LIST)
                time.sleep(LATER)
                self.assertEqual(self.timed(second, LONG_LINE), UNAVAILABLE)
                self.assertEqual(first.response(), UNAVAILABLE)
            self.assertEqual(holder.response(), ADDED)

    def test_asks_for_several_clients_at_once(self):
        """Up to as many as the server may have connections. The rest wait in line, and those that ask nothing do not wait."""
        with contextlib.ExitStack() as opened:
            server = opened.enter_context(self.serving(PATIENCE, DB_CONNECTIONS=3))
            asking = [opened.enter_context(server.connect()) for _ in range(5)]
            other = opened.enter_context(server.connect())
            with self.database.holding("LOCK TABLE note"):
                for one in asking:
                    one.send(LIST)
                self.wait_for_blocked(3)
                for _ in range(50):
                    self.assertEqual(other.ask(HEALTH).status, 200)
                self.wait_for_blocked(3)
                self.assertEqual(server.waiting_sockets(), [])
                self.assertEqual(select.select([one.socket for one in asking], [], [], 0)[0], [])
            for one in asking:
                self.assertEqual(json.loads(one.response().body), [])
            self.wait_until(3, "pg_stat_activity WHERE usename = 'notes'")

    def test_goes_on_with_several_transactions_at_once(self):
        """Each handler waits in the middle of its own transaction, and goes on with its own note. The database may refuse some,
        which can then be sent again."""
        with contextlib.ExitStack() as opened:
            server = opened.enter_context(self.serving(PATIENCE, DB_CONNECTIONS=3))
            adding = {"note {}".format(name): opened.enter_context(server.connect()) for name in range(5)}
            other = opened.enter_context(server.connect())
            with self.database.holding("LOCK TABLE note"):
                for text, one in adding.items():
                    one.send(add(text))
                self.wait_for_blocked(3)
                self.wait_until(3, "pg_stat_activity WHERE usename = 'notes' AND xact_start IS NOT NULL")
                self.assertEqual(other.ask(HEALTH).status, 200)
                self.assertEqual(select.select([one.socket for one in adding.values()], [], [], 0)[0], [])
            answers = {text: one.response() for text, one in adding.items()}
            added = [text for text, answer in answers.items() if answer == ADDED]
            refused = [text for text, answer in answers.items() if answer == UNAVAILABLE]
            self.assertEqual(len(added) + len(refused), len(adding), answers)
            self.assertGreater(len(added), 0)
            self.assertCountEqual(self.kept(), added)
            for text in refused:
                self.assertEqual(adding[text].ask(add(text)), ADDED)
            self.assertCountEqual(self.kept(), adding)

    def test_refuses_to_start_with_more_connections_than_places(self):
        with self.assertRaisesRegex(RuntimeError, "status 2"), self.serving(DB_CONNECTIONS=994):
            pass
        with self.serving(DB_CONNECTIONS=993) as server, server.connect() as connection:
            self.assert_lists(connection, [])

    def test_finishes_a_request_whose_client_has_left(self):
        with self.serving(PATIENCE, DB_CONNECTIONS=1) as server, server.connect() as other:
            with self.database.holding("LOCK TABLE note"):
                with server.connect() as leaver:
                    leaver.send(add("left"))
                    self.wait_for_blocked(1)
                self.assertEqual(other.ask(HEALTH).status, 200)
            self.assertEqual(other.ask(add("after")), ADDED)
            self.assert_ended_with("COMMIT")
        self.assertCountEqual(self.kept(), ["left", "after"])

    def test_gives_head_the_head_that_get_gets(self):
        """@req REQ-HTTP-003"""
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(add("kept")), ADDED)
            connection.send(LIST.replace(b"GET", b"HEAD") + LIST)
            while connection.received.count(b"\r\n\r\n") < 2:
                some = connection.socket.recv(65536)
                self.assertTrue(some)
                connection.received += some
            of_head, of_get = (re.sub(rb"\r\nDate: [^\r]*", b"", head) for head in bytes(connection.received).split(b"\r\n\r\n")[:2])
            self.assertEqual(of_head, of_get)
            self.assertEqual(connection.response(b"HEAD"), Response(200, False, b""))
            body = connection.response().body
            self.assertIn(b"\r\nContent-Length: %d" % len(body), of_head)
            self.assertEqual(json.loads(body), [{"text": "kept"}])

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

    def test_connects_again_after_a_restart_that_no_request_saw(self):
        for connections, request, answer in ((1, LIST, 200), (1, add("one"), 204), (8, LIST, 200), (8, add("several"), 204)):
            with (
                self.subTest(connections=connections, request=request),
                self.serving(DB_CONNECTIONS=connections) as server, server.connect() as connection,
            ):
                self.assertEqual(connection.ask(LIST).status, 200)
                self.database.stop()
                self.database.start()
                self.assertEqual(connection.ask(request).status, answer)
        self.assertCountEqual(self.kept(), ["one", "several"])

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

    def test_is_ready_with_its_table(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(ASK_READY), IS_READY)

    def test_is_ready_once_its_table_is_made(self):
        self.database.ask("DROP TABLE note")
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(ASK_READY), UNAVAILABLE)
            self.database.ask("CREATE TABLE note (text text NOT NULL)", "GRANT SELECT, INSERT ON note TO notes")
            self.assertEqual(connection.ask(ASK_READY), IS_READY)

    def test_is_not_ready_when_the_catalogue_may_not_be_read(self):
        with self.serving() as server, server.connect() as connection:
            self.database.ask("REVOKE SELECT ON pg_catalog.pg_attribute FROM PUBLIC")
            try:
                self.assertEqual(connection.ask(ASK_READY), UNAVAILABLE)
            finally:
                self.database.ask("GRANT SELECT ON pg_catalog.pg_attribute TO PUBLIC")
            self.assertEqual(connection.ask(ASK_READY), IS_READY)

    def test_is_not_ready_while_the_database_is_stopped(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(ASK_READY), IS_READY)
            self.database.stop()
            try:
                self.assertEqual(connection.ask(ASK_READY), UNAVAILABLE)
                self.assertEqual(connection.ask(HEALTH).status, 200)
            finally:
                self.database.start()
            self.assertEqual(connection.ask(ASK_READY), IS_READY)

    def test_gives_up_a_database_that_does_not_answer(self):
        """No time between the server's two limits passes for both of them."""

        def timed(connection):
            started = time.monotonic()
            return connection.ask(add("lost")), time.monotonic() - started

        for wait in (1, 4):
            with self.subTest(wait=wait), ThreadPoolExecutor(1) as client, self.serving(wait) as server, server.connect() as connection:
                self.assert_lists(connection, [])
                with self.database.holding("LOCK TABLE note"):
                    asked = client.submit(timed, connection)
                    self.wait_for_blocked(1)
                    response, passed = asked.result()
                self.assertEqual(response, UNAVAILABLE)
                self.assertGreater(passed, 0.9 * wait)
                self.assertLess(passed, wait + DELAY)
                self.wait_until(0, "pg_stat_activity WHERE usename = 'notes'")
                self.assert_lists(connection, [])
                self.assertEqual(connection.ask(add("after")), ADDED)
                self.assertEqual(self.kept(), ["after"])
                self.assert_ended_with("COMMIT")
                self.database.ask("DELETE FROM note")

    def test_answers_others_while_a_database_does_not_let_it_in(self):
        """All that wait are told of the one failure, and only a later request has it try again."""
        for answer in (say_nothing, send_notices):
            with (
                self.subTest(answer=answer.__name__), OddDatabase(answer) as odd, self.serving(port=odd.port) as server,
                server.connect() as first, server.connect() as queued, server.connect() as other,
            ):
                for attempt in (1, 2):
                    started = time.monotonic()
                    first.send(LIST)
                    queued.send(add("lost"))
                    self.assertGreater(self.serve_until_answered(other, first, queued), 1)
                    self.assertGreater(time.monotonic() - started, 0.9 * WAIT)
                    self.assertEqual((first.response(), queued.response()), (UNAVAILABLE, UNAVAILABLE))
                    passed = time.monotonic() - started
                    self.assertLess(passed, WAIT + DELAY)
                    self.assertEqual(len(odd.connections), attempt)

    def test_tells_at_once_that_a_database_turns_it_away(self):
        with (
            OddDatabase(turn_away) as odd, self.serving(PATIENCE, port=odd.port) as server, server.connect() as connection,
            server.connect() as other,
        ):
            for attempt in (1, 2):
                started = time.monotonic()
                self.assertEqual(connection.ask(LIST), UNAVAILABLE)
                self.assertLess(time.monotonic() - started, PROMPT)
                self.assertEqual(other.ask(HEALTH).status, 200)
                self.assertEqual(len(odd.connections), attempt)

    def test_logs_in_only_with_the_right_password(self):
        other_password = secrets.token_hex(16)
        with self.serving(password=other_password) as server, server.connect() as connection, server.connect() as other:
            for request in (LIST, add("lost")):
                self.assertEqual(connection.ask(request), UNAVAILABLE)
                self.assertEqual(other.ask(HEALTH).status, 200)
            self.addCleanup(self.database.ask, "ALTER ROLE notes PASSWORD '{}'".format(self.password))
            self.database.ask("ALTER ROLE notes PASSWORD '{}'".format(other_password))
            self.assert_lists(connection, [])

    def test_answers_others_while_it_computes_the_key_of_a_password(self):
        if int(self.database.ask("SHOW server_version_num")) < FIRST_WITH_ROUNDS:
            self.skipTest("this PostgreSQL can't be told how many rounds a password takes")
        self.addCleanup(self.database.ask, "ALTER ROLE notes PASSWORD '{}'".format(self.password))
        self.database.ask("SET scram_iterations = {}".format(MOST_ROUNDS), "ALTER ROLE notes PASSWORD '{}'".format(self.password))
        with self.serving(PATIENCE) as server, server.connect() as asking, server.connect() as other:
            before, count, most, deadline = processor_time(server), 0, 0, time.monotonic() + PATIENCE
            asking.send(LIST)
            while not select.select([asking.socket], [], [], 0)[0]:
                self.assertLess(time.monotonic(), deadline)
                started = processor_time(server)
                self.assertEqual(other.ask(HEALTH).status, 200)
                count, most = count + 1, max(most, processor_time(server) - started)
            self.assertGreater(count, 100)
            self.assertLess(most, (processor_time(server) - before) / 2)
            self.assertEqual(json.loads(asking.response().body), [])
        with self.serving(PATIENCE) as server, server.connect() as alone:
            self.assert_lists(alone, [])


class RepliesOfSeveralRoundsTest(unittest.TestCase):
    """The replies to the requests of one read take more than 64 KiB. So the server makes the last of them only once the others are written.

    @req REQ-HTTP-022
    """

    refused = b"X /notes HTTP/1.1\r\nHost:a\r\n\r\n"
    rate, grace, slack = 1_000_000, 2, 15

    def closed_after(self, taken_per_second):
        """The seconds until the server ends the connection of a client that asks for more than the kernel holds and takes this much. None if it doesn't."""
        server = Server(NOTES, MIN_RATE=self.rate, GRACE_SECONDS=self.grace, DB_PORT=1, DB_USER="nobody")
        self.addCleanup(server.stop)
        with socket.socket() as client:
            client.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2304)
            client.connect(("127.0.0.1", server.port))
            client.setblocking(False)
            port, taken = client.getsockname()[1], 0
            requests, started = memoryview(self.refused * 200_000), time.monotonic()
            while time.monotonic() - started < self.grace + self.slack:
                with contextlib.suppress(BlockingIOError, ConnectionError):
                    requests = requests[client.send(requests):]
                with contextlib.suppress(BlockingIOError, ConnectionError):
                    taken += len(client.recv(max(0, int((time.monotonic() - started) * taken_per_second) - taken)))
                if server.held(port) is None:
                    seconds = time.monotonic() - started
                    with server.connect() as another:
                        another.send(self.refused)
                        self.assertEqual(another.response().status, 405)
                    return seconds
                time.sleep(0.02)
        return None

    def test_a_client_that_takes_nothing_is_dropped(self):
        seconds = self.closed_after(0)
        self.assertIsNotNone(seconds)
        self.assertGreaterEqual(seconds, self.grace)

    def test_a_client_that_takes_too_little_is_dropped(self):
        self.assertIsNotNone(self.closed_after(self.rate / 100))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
