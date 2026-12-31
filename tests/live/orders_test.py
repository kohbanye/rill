#!/usr/bin/env python3
"""Tests of `orders_server`, which does once what a request with an `Idempotency-Key` asks for. Build //tests/orders_server first.

@req REQ-DB-001, REQ-DB-007, REQ-RT-006, REQ-WEB-007, REQ-WEB-008, REQ-WEB-010, REQ-WEB-011, REQ-WEB-014, REQ-WEB-021, REQ-WEB-030
"""

import contextlib
import http.client
import json
import secrets
import select
import signal
import socket
import time
import unittest

from client import ROOT, Response, Server
from postgres import Postgres
from relay import Relay

ORDERS = ROOT / "bazel-bin/tests/orders_server/orders_server"
LOCKED = "SELECT count(*) FROM pg_stat_activity WHERE usename = 'orders' AND wait_event_type = 'Lock'"
PATIENCE = 60
GUIDE = "tests/orders_server/README.md"


def problem(status, section, title):
    named = "https://github.com/kohbanye/rill/blob/main/{}#{}".format(GUIDE, section)
    return Response(status, False, json.dumps({"type": named, "title": title, "status": status}, separators=(",", ":")).encode())


UNREADABLE = Response(400, False, b"")
UNKNOWN = Response(401, False, b"")
NO_ORDER = Response(422, False, b"")
LATE = Response(504, False, b"")
EMPTY_KEY = problem(400, "empty-key", "The Idempotency-Key is empty")
RUNS = problem(409, "busy", "Another request is at work")
OTHER_ITEM = problem(422, "other-item", "The Idempotency-Key was used for another item")
UNFIT = problem(422, "unfit-item", "The item can't be stored")
UNMADE = problem(503, "no-order", "This request made no order")
UNAVAILABLE = problem(503, "unknown-outcome", "It is not known whether the order was made")


def order(item, *keys, token=b"a"):
    return post(json.dumps({"item": item}).encode(), *keys, token=token)


def post(body, *keys, token=b"a"):
    head = b"POST /orders HTTP/1.1\r\nHost: a\r\n"
    if token:
        head += b"Authorization: Bearer " + token + b"\r\n"
    for key in keys:
        head += b"Idempotency-Key: " + key + b"\r\n"
    return head + b"Content-Type: application/json\r\nContent-Length: %d\r\n\r\n" % len(body) + body


class OrdersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE orders LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP TABLE IF EXISTS purchase, rill_once",
            "CREATE TABLE purchase (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, buyer text NOT NULL, item text NOT NULL,"
            " CHECK (getdatabaseencoding() = 'UTF8'))",
            "CREATE TABLE rill_once (key bytea PRIMARY KEY, request bytea NOT NULL, answer bytea, made timestamptz NOT NULL DEFAULT now())",
            "GRANT SELECT, INSERT ON purchase TO orders",
            "GRANT SELECT, INSERT, UPDATE ON rill_once TO orders",
        )

    @contextlib.contextmanager
    def serving(self, port=None, connections=8, line=PATIENCE, **settings):
        server = Server(
            ORDERS, DB_PORT=port or self.database.port, DB_USER="orders", DB_DATABASE="postgres", DB_PASSWORD=self.password,
            DB_WAIT_SECONDS=PATIENCE, DB_CONNECTIONS=connections, LINE_SECONDS=line, **settings,
        )
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def assert_made(self, response, item):
        """Returns the number of the order."""
        self.assertEqual((response.status, response.closes), (200, False))
        made = json.loads(response.body)
        self.assertEqual(made, {"id": made["id"], "item": item})
        return made["id"]

    def assert_kept(self, *orders):
        kept = self.database.ask("SELECT coalesce(json_agg(json_build_array(id::text, buyer, item)), '[]') FROM purchase")
        self.assertCountEqual(json.loads(kept), [list(order) for order in orders])

    def wait_for_locks(self, count):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask(LOCKED) != str(count):
            self.assertLess(time.monotonic(), deadline)

    def test_makes_an_order_once(self):
        with self.serving() as server, server.connect() as connection:
            first = connection.ask(order("tea", b'"k1"'))
            number = self.assert_made(first, "tea")
            self.assertEqual(connection.ask(order("tea", b'"k1"')), first)
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(order("tea", b'"k1"')), first)
        self.assert_kept((number, "Aiko", "tea"))

    def test_keeps_an_item_in_any_script(self):
        item = "tea \u00a6 \u8336 \U0001f375"
        with self.serving() as server, server.connect() as connection:
            first = connection.ask(order(item, b'"k1"'))
            number = self.assert_made(first, item)
            self.assertEqual(connection.ask(order(item, b'"k1"')), first)
        self.assert_kept((number, "Aiko", item))

    def test_makes_an_order_for_each_key(self):
        with self.serving() as server, server.connect() as connection:
            numbers = [self.assert_made(connection.ask(order("tea", key)), "tea") for key in (b'"k1"', b'"k2"')]
        self.assertEqual(len(set(numbers)), 2)
        self.assert_kept(*((number, "Aiko", "tea") for number in numbers))

    def test_keeps_the_keys_of_two_clients_apart(self):
        with self.serving() as server, server.connect() as connection:
            one = self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")
            other = self.assert_made(connection.ask(order("tea", b'"k1"', token=b"b")), "tea")
            for number, token in ((one, b"a"), (other, b"b")):
                self.assertEqual(self.assert_made(connection.ask(order("tea", b'"k1"', token=token)), "tea"), number)
        self.assert_kept((one, "Aiko", "tea"), (other, "Ben", "tea"))

    def test_refuses_a_key_for_another_item(self):
        with self.serving() as server, server.connect() as connection:
            number = self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")
            self.assertEqual(connection.ask(order("coffee", b'"k1"')), OTHER_ITEM)
        self.assert_kept((number, "Aiko", "tea"))

    def test_refuses_a_request_without_one_key(self):
        with self.serving() as server, server.connect() as connection:
            for keys in ((), (b"k1",), (b'"k1"', b'"k1"'), (b'"' + b"a" * 256 + b'"',)):
                self.assertEqual(connection.ask(order("tea", *keys)), UNREADABLE)
            self.assertEqual(connection.ask(order("tea", b'""')), EMPTY_KEY)
            self.assertEqual(connection.ask(order("tea", b'"k1"', token=None)), UNKNOWN)
            self.assertEqual(connection.ask(order("tea", b'"k1"', token=b"c")), UNKNOWN)
        self.assert_kept()

    def test_takes_the_key_of_a_client_from_the_only_such_field(self):
        body = b'{"item": "tea"}'
        fields = (b"Host: a", b'Idempotency-Key: "k1"', b"Content-Type: application/json", b"Content-Length: %d" % len(body))
        key = b"Authorization: Bearer a"

        def sent(*lines):
            return b"\r\n".join((b"POST /orders HTTP/1.1", *lines, b"", body))

        with self.serving() as server, server.connect() as connection:
            for lines in ((key, *fields, key), (*fields, key, b"authorization: Bearer b"), fields):
                self.assertEqual(connection.ask(sent(*lines)), UNKNOWN)
            self.assert_kept()
            number = self.assert_made(connection.ask(sent(*fields, key)), "tea")
            for line in (key, b"Authorization: bEARER   a"):
                self.assertEqual(self.assert_made(connection.ask(sent(line, *fields)), "tea"), number)
        self.assert_kept((number, "Aiko", "tea"))

    def test_says_that_a_refusal_is_a_problem(self):
        with self.serving() as server, contextlib.closing(http.client.HTTPConnection("127.0.0.1", server.port, timeout=PATIENCE)) as client:
            fields = {"Idempotency-Key": '""', "Content-Type": "application/json", "Authorization": "Bearer a"}
            client.request("POST", "/orders", json.dumps({"item": "tea"}), fields)
            response = client.getresponse()
            self.assertEqual(response.status, 400)
            self.assertEqual(response.headers.get_all("Content-Type"), ["application/problem+json"])
            self.assertEqual(response.headers.get_all("Cache-Control"), ["no-store"])
            self.assertEqual(json.loads(response.read())["status"], response.status)

    def test_names_sections_that_the_guide_has(self):
        lines = (ROOT / GUIDE).read_text(encoding="utf-8").splitlines()
        sections = {line[3:].lower().replace(" ", "-") for line in lines if line.startswith("## ")}
        named = {json.loads(refusal.body)["type"].partition("#")[2] for refusal in (EMPTY_KEY, RUNS, OTHER_ITEM, UNFIT, UNMADE, UNAVAILABLE)}
        self.assertEqual(sections, named)

    def test_refuses_a_body_that_is_no_order(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(post(b'{"item": ', b'"k1"')), UNREADABLE)
            for body in (b"{}", b'{"item": 42}', b'{"item": null}'):
                self.assertEqual(connection.ask(post(body, b'"k1"')), NO_ORDER)
            self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")

    def test_makes_one_order_of_two_requests_at_once(self):
        """The first waits for the table while it holds the key. The second is told so at once, and gets the order later."""
        with self.serving() as server, server.connect() as first, server.connect() as second, server.connect() as other:
            with self.database.holding("LOCK TABLE purchase"):
                first.send(order("tea", b'"k1"'))
                self.wait_for_locks(1)
                self.assertEqual(second.ask(order("tea", b'"k1"')), RUNS)
                other.send(order("tea", b'"k2"'))
                self.wait_for_locks(2)
                self.assertEqual(select.select([first.socket, other.socket], [], [], 0)[0], [])
            made = first.response()
            number = self.assert_made(made, "tea")
            self.assertEqual(second.ask(order("tea", b'"k1"')), made)
            another = self.assert_made(other.response(), "tea")
        self.assert_kept((number, "Aiko", "tea"), (another, "Aiko", "tea"))

    def test_makes_one_order_of_many_requests_at_once(self):
        with self.serving() as server, contextlib.ExitStack() as opened:
            connections = [opened.enter_context(server.connect()) for _ in range(8)]
            for connection in connections:
                connection.send(order("tea", b'"k1"'))
            answers = [connection.response() for connection in connections]
            made = connections[0].ask(order("tea", b'"k1"'))
            number = self.assert_made(made, "tea")
            for answer in answers:
                self.assertIn(answer, (made, RUNS))
            self.assertIn(made, answers)
        self.assert_kept((number, "Aiko", "tea"))

    def test_makes_an_order_once_though_the_end_of_its_commit_is_lost(self):
        """The first request gets 503 whether the database got the `COMMIT` or not. Sent again, it gets the order that is there."""
        for passes_on in (False, True):
            with (
                self.subTest(passes_on=passes_on), Relay(self.database.port, b"COMMIT\0", passes_on) as relay,
                self.serving(port=relay.port) as server, server.connect() as connection,
            ):
                self.setUp()
                self.assertEqual(connection.ask(order("tea", b'"k1"')), UNAVAILABLE)
                self.assertTrue(relay.has_cut)
                self.assertEqual(self.database.ask("SELECT count(*) FROM purchase"), "1" if passes_on else "0")
                answer = connection.ask(order("tea", b'"k1"'))
                deadline = time.monotonic() + PATIENCE
                while answer == RUNS:
                    self.assertLess(time.monotonic(), deadline)
                    answer = connection.ask(order("tea", b'"k1"'))
                self.assert_kept((self.assert_made(answer, "tea"), "Aiko", "tea"))

    def wait_for_transactions(self):
        deadline = time.monotonic() + PATIENCE
        while self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'orders' AND state <> 'idle'") != "0":
            self.assertLess(time.monotonic(), deadline)

    def test_makes_an_order_once_though_its_time_is_up_during_the_commit(self):
        """A deferred trigger holds the `COMMIT` up until the client has its 504. PostgreSQL commits it all the same, and the client gets the order that is there."""
        self.database.ask(
            "CREATE OR REPLACE FUNCTION linger() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN PERFORM pg_advisory_xact_lock(7); RETURN NULL; END $$",
            "CREATE CONSTRAINT TRIGGER lingers AFTER INSERT ON purchase DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION linger()",
        )
        with self.serving() as server, server.connect() as connection:
            with self.database.holding("SELECT pg_advisory_xact_lock(7)"):
                self.assertEqual(connection.ask(order("tea", b'"k1"')), LATE)
                self.assertEqual(self.database.ask("SELECT query FROM pg_stat_activity WHERE usename = 'orders' AND wait_event_type = 'Lock'"), "COMMIT")
                self.assertEqual(connection.ask(order("tea", b'"k1"')), RUNS)
            self.wait_for_transactions()
            self.assertEqual(self.database.ask("SELECT count(*) FROM purchase"), "1")
            number = self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")
        self.assert_kept((number, "Aiko", "tea"))

    def test_makes_no_order_if_its_time_is_up_before_the_commit(self):
        """The request that is sent again makes the order, since nothing is kept of the first one."""
        with self.serving() as server, server.connect() as connection:
            with self.database.holding("LOCK TABLE purchase"):
                self.assertEqual(connection.ask(order("tea", b'"k1"')), LATE)
                self.assertEqual(connection.ask(order("tea", b'"k1"')), RUNS)
            self.wait_for_transactions()
            self.assertEqual(self.database.ask("SELECT (SELECT count(*) FROM purchase) + (SELECT count(*) FROM rill_once)"), "0")
            number = self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")
        self.assert_kept((number, "Aiko", "tea"))

    def test_makes_the_order_that_runs_when_its_client_ends_its_input(self):
        """@req REQ-HTTP-010

        The client has sent two orders. It gets both replies, or where the end of its input counts, neither, and the second order is not begun."""
        for half_close in (1, 0):
            with self.subTest(half_close=half_close), self.serving(HALF_CLOSE=half_close) as server, server.connect() as connection:
                self.setUp()
                with self.database.holding("LOCK TABLE purchase"):
                    connection.send(order("tea", b'"k1"'))
                    self.wait_for_locks(1)
                    connection.send(order("rice", b'"k2"'))
                    connection.socket.shutdown(socket.SHUT_WR)
                    if not half_close:
                        with contextlib.suppress(ConnectionResetError):
                            self.assertEqual(connection.socket.recv(1), b"")
                if half_close:
                    number = self.assert_made(connection.response(), "tea")
                    other = self.assert_made(connection.response(), "rice")
                    self.assert_kept((number, "Aiko", "tea"), (other, "Aiko", "rice"))
                else:
                    deadline = time.monotonic() + PATIENCE
                    while self.database.ask("SELECT count(*) FROM purchase") != "1":
                        self.assertLess(time.monotonic(), deadline)
                        time.sleep(0.01)
                    time.sleep(0.5)
                    self.assertEqual(self.database.ask("SELECT item FROM purchase"), "tea")

    def test_says_that_a_request_made_no_order_if_no_connection_came_free(self):
        with self.serving(connections=1, line=1) as server, server.connect() as first, server.connect() as second:
            with self.database.holding("LOCK TABLE purchase"):
                first.send(order("tea", b'"k1"'))
                self.wait_for_locks(1)
                self.assertEqual(second.ask(order("rice", b'"k2"')), UNMADE)
                self.assertEqual(select.select([first.socket], [], [], 0)[0], [])
            number = self.assert_made(first.response(), "tea")
            other = self.assert_made(second.ask(order("rice", b'"k2"')), "rice")
        self.assert_kept((number, "Aiko", "tea"), (other, "Aiko", "rice"))

    def test_says_that_a_request_made_no_order_if_the_database_is_gone(self):
        with socket.create_server(("127.0.0.1", 0)) as unused:
            port = unused.getsockname()[1]
        with self.serving(port=port) as server, server.connect() as connection:
            self.assertEqual(connection.ask(order("tea", b'"k1"')), UNMADE)
        self.assert_kept()

    def test_gives_the_key_back_if_the_order_cannot_be_made(self):
        with self.serving() as server, server.connect() as connection:
            self.assertEqual(connection.ask(order("a\0b", b'"k1"')), UNFIT)
            number = self.assert_made(connection.ask(order("tea", b'"k1"')), "tea")
            self.database.ask("REVOKE INSERT ON purchase FROM orders")
            self.assertEqual(connection.ask(order("tea", b'"k2"')), UNMADE)
            self.database.ask("GRANT INSERT ON purchase TO orders")
            other = self.assert_made(connection.ask(order("tea", b'"k2"')), "tea")
        self.assert_kept((number, "Aiko", "tea"), (other, "Aiko", "tea"))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
