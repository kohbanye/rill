#!/usr/bin/env python3
"""Tests that a server which is sent SIGTERM or SIGINT stops in order. Build //examples/configured and //examples/notes first.

@req REQ-RT-013, REQ-IO-006
"""

import json
import os
import secrets
import select
import signal
import socket
import threading
import time
import unittest
from collections import Counter
from pathlib import Path

from client import PATIENCE, ROOT, BadResponse, CleansUp, Reset, Response, Server, uninterrupted
from postgres import Postgres

CONFIGURED = ROOT / "bazel-bin/examples/configured/configured"
NOTES = ROOT / "bazel-bin/examples/notes/notes"
HELLO = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
LIST = b"GET /notes HTTP/1.1\r\nHost: a\r\n\r\n"
ADD = b'POST /notes HTTP/1.1\r\nHost: a\r\nContent-Type: application/json\r\nContent-Length: 15\r\n\r\n{"text": "new"}'
LAST_HELLO = Response(200, True, b"Hello, world!\n")
MORE_HELLO = Response(200, False, b"Hello, world!\n")
BLOCKED = "SELECT count(DISTINCT pid) FROM pg_locks JOIN pg_stat_activity USING (pid) WHERE usename = 'notes' AND NOT granted"
BUSY, OPEN = 16, 64
STARTS = 400
LONGEST_DELAY = 0.002
STEP = 0.00002
BLOCKS_TERM = 1 << (signal.SIGTERM - 1)


def wait_until(is_so, what):
    deadline = time.monotonic() + PATIENCE
    while not is_so():
        if time.monotonic() > deadline:
            raise AssertionError("{} not within {} s".format(what, PATIENCE))
        time.sleep(0.005)


class StopTest(CleansUp):
    def started(self, program, **settings):
        with uninterrupted():
            server = Server(program, **settings)
            self.addCleanup(server.stop)
        return server

    def connected(self, server):
        connection = server.connect()
        self.addCleanup(connection.socket.close)
        return connection

    def tell(self, server, number=signal.SIGTERM):
        server.process.send_signal(number)
        wait_until(lambda: not server.listens(), "the end of the listener")

    def assert_ends(self, server):
        self.assertEqual(server.process.wait(PATIENCE), 0)

    def assert_no_reply(self, connection):
        try:
            self.assertIsNone(connection.response())
        except Reset:
            self.assertEqual(connection.received, b"")


class WithoutDatabase(StopTest):
    def test_answers_every_open_request_under_load(self):
        """The server has read the first half of each request of the open clients when the signal comes. The busy ones send one request after another. A
        stopping server may close their connection before it has read the next one, but no reply is cut off."""
        server = self.started(CONFIGURED)
        faults, counts, is_told = [], [], threading.Event()

        def ask_on():
            count = 0
            try:
                with server.connect() as connection:
                    while True:
                        try:
                            response = connection.ask(HELLO)
                        except (Reset, BrokenPipeError, ConnectionResetError):
                            response = None
                        if response is None:
                            if connection.received or not is_told.is_set():
                                faults.append("ended after {} replies, {!r}".format(count, bytes(connection.received)))
                            break
                        count += 1
                        if response == LAST_HELLO:
                            if not is_told.is_set() or connection.response() is not None:
                                faults.append("a last reply that is not the last")
                            break
                        if response != MORE_HELLO:
                            faults.append(response)
                            break
            except (OSError, BadResponse) as error:
                faults.append(repr(error))
            counts.append(count)

        opened = [self.connected(server) for _ in range(OPEN)]
        for number, connection in enumerate(opened):
            connection.send(HELLO[: 1 + number % (len(HELLO) - 1)])
        busy = [threading.Thread(target=ask_on, daemon=True) for _ in range(BUSY)]
        for thread in busy:
            thread.start()
        for connection in opened:
            port = connection.socket.getsockname()[1]
            wait_until(lambda: server.held(port) == (0, 0), "the first half")
        time.sleep(0.2)
        is_told.set()
        self.tell(server)
        for number, connection in enumerate(opened):
            connection.send(HELLO[1 + number % (len(HELLO) - 1):])
        self.assertEqual([connection.response() for connection in opened], [LAST_HELLO] * OPEN)
        self.assertEqual([connection.response() for connection in opened], [None] * OPEN)
        for connection in opened:
            connection.socket.close()
        for thread in busy:
            thread.join(PATIENCE)
        self.assertEqual((faults, len(counts)), ([], BUSY))
        self.assertGreater(min(counts), 0)
        self.assert_ends(server)

    def test_closes_an_idle_connection_and_takes_no_new_one(self):
        for number in (signal.SIGTERM, signal.SIGINT):
            with self.subTest(number=number):
                server = self.started(CONFIGURED)
                idle, held = self.connected(server), self.connected(server)
                self.assertEqual(idle.ask(HELLO), MORE_HELLO)
                held.send(HELLO[:5])
                port = held.socket.getsockname()[1]
                wait_until(lambda: server.held(port) == (0, 0), "the first bytes")
                self.tell(server, number)
                self.assertIsNone(idle.response())
                with self.assertRaises(ConnectionRefusedError):
                    server.connect()
                held.send(HELLO[5:])
                self.assertEqual(held.response(), LAST_HELLO)
                idle.socket.close()
                held.socket.close()
                self.assert_ends(server)

    def test_ends_once_its_time_is_up(self):
        server = self.started(CONFIGURED, STOP_SECONDS=1)
        slow = self.connected(server)
        slow.send(HELLO[:5])
        port = slow.socket.getsockname()[1]
        wait_until(lambda: server.held(port) == (0, 0), "the first bytes")
        told = time.monotonic()
        server.process.send_signal(signal.SIGTERM)
        self.assert_ends(server)
        self.assertGreaterEqual(time.monotonic() - told, 1)
        self.assertLess(time.monotonic() - told, 10)
        self.assert_no_reply(slow)

    def test_ends_in_order_or_has_not_started(self):
        """Signals around the moment at which the program blocks them. After a start that the signal killed, the next one is sent a little later, and
        after one that ended in order a little earlier, so that they stay close to that moment on any machine."""
        seen, delay = Counter(), 0
        for _ in range(STARTS):
            status = self.end_of_start(lambda _: self.pause(delay))
            seen[status] += 1
            delay = max(0, delay + (STEP if status else -STEP))
        self.assertLessEqual(set(seen), {0, -signal.SIGTERM}, seen)

    def test_reads_a_signal_that_came_once_it_blocks_them(self):
        """Once the signals are seen to be blocked, one that comes is read, however early in the start."""
        for count in range(STARTS):
            def once_blocked(process):
                wait_until(lambda: self.blocks(process), "the subscription")
                self.pause(LONGEST_DELAY * count / STARTS)

            self.assertEqual(self.end_of_start(once_blocked), 0)

    def end_of_start(self, before_signal):
        """How a program ends that is sent SIGTERM at its start. `subprocess` would return only once the program has replaced the child."""
        with socket.create_server(("127.0.0.1", 0)) as probe:
            port = probe.getsockname()[1]
        ready, told = os.pipe()
        unblocked = signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGINT, signal.SIGTERM))
        handler = signal.signal(signal.SIGTERM, signal.SIG_DFL)
        process = os.fork()
        if process == 0:
            try:
                signal.pthread_sigmask(signal.SIG_SETMASK, unblocked)
                os.write(told, b".")
                os.execve(CONFIGURED, [str(CONFIGURED)], {"RILL_PORT": str(port)})
            finally:
                os._exit(127)
        try:
            signal.signal(signal.SIGTERM, handler)
            signal.pthread_sigmask(signal.SIG_SETMASK, unblocked)
            os.close(told)
            self.assertTrue(select.select([ready], [], [], PATIENCE)[0] and os.read(ready, 1), "the child did not start")
            before_signal(process)
            os.kill(process, signal.SIGTERM)
            wait_until(lambda: os.waitid(os.P_PID, process, os.WEXITED | os.WNOHANG | os.WNOWAIT), "the end")
        finally:
            with uninterrupted():
                os.close(ready)
                os.kill(process, signal.SIGKILL)
                status = os.waitpid(process, 0)[1]
        return os.waitstatus_to_exitcode(status)

    @staticmethod
    def blocks(process):
        for line in Path("/proc", str(process), "status").read_text().splitlines():
            if line.startswith("SigBlk:"):
                return bool(int(line.split()[1], 16) & BLOCKS_TERM)
        return False

    @staticmethod
    def pause(seconds):
        until = time.perf_counter() + seconds
        while time.perf_counter() < until:
            pass


class WithDatabase(StopTest):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask(
            "CREATE ROLE notes LOGIN PASSWORD '{}'".format(cls.password), "CREATE TABLE note (text text NOT NULL)", "GRANT SELECT, INSERT ON note TO notes",
            "INSERT INTO note VALUES ('kept')",
        )

    def asking(self, count, connections, requests=LIST, **settings):
        """A server with so many requests, of which as many wait for the database as it has connections, and the others in line."""
        server = self.started(
            NOTES, DB_PORT=self.database.port, DB_USER="notes", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=PATIENCE,
            DB_CONNECTIONS=connections, **settings,
        )
        clients = [self.connected(server) for _ in range(count)]
        for one in clients:
            one.send(requests)
        wait_until(lambda: self.database.ask(BLOCKED) == str(min(count, connections)), "the requests")
        for one in clients:
            port = one.socket.getsockname()[1]
            wait_until(lambda: server.held(port) == (0, 0), "a request")
        return server, clients

    def test_answers_requests_that_wait_for_the_database(self):
        with self.database.holding("LOCK TABLE note"):
            server, clients = self.asking(5, connections=2)
            self.tell(server)
            self.assertEqual(select.select([one.socket for one in clients], [], [], 0.5)[0], [])
        for one in clients:
            response = one.response()
            self.assertEqual((response.status, response.closes, json.loads(response.body)), (200, True, [{"text": "kept"}]))
            self.assertIsNone(one.response())
            one.socket.close()
        self.assert_ends(server)

    def test_ends_in_its_time_with_a_request_in_line(self):
        with self.database.holding("LOCK TABLE note"):
            server, (holder,) = self.asking(1, connections=1, LINE_SECONDS=1, STOP_SECONDS=3)
            queued = self.connected(server)
            queued.send(LIST)
            port = queued.socket.getsockname()[1]
            wait_until(lambda: server.held(port) == (0, 0), "the request in line")
            told = time.monotonic()
            self.tell(server)
            self.assertEqual(queued.response(), Response(503, True, b""))
            self.assertIsNone(queued.response())
            queued.socket.close()
            self.assert_ends(server)
            self.assertLess(time.monotonic() - told, 10)
            self.assert_no_reply(holder)

    def test_does_nothing_for_what_follows_the_last_reply(self):
        with self.database.holding("LOCK TABLE note"):
            server, (one,) = self.asking(1, connections=2, requests=LIST + ADD)
            self.tell(server)
        response = one.response()
        self.assertEqual((response.status, response.closes, json.loads(response.body)), (200, True, [{"text": "kept"}]))
        self.assertIsNone(one.response())
        one.socket.close()
        self.assert_ends(server)
        self.assertEqual(self.database.ask("SELECT text FROM note"), "kept")

    def test_ends_at_once_with_a_second_signal(self):
        with self.database.holding("LOCK TABLE note"):
            server, clients = self.asking(2, connections=1)
            self.tell(server)
            self.assertTrue(server.is_running())
            told = time.monotonic()
            server.process.send_signal(signal.SIGINT)
            self.assert_ends(server)
            self.assertLess(time.monotonic() - told, 5)
            for one in clients:
                self.assert_no_reply(one)

    def test_gives_the_database_up_once_its_time_is_up(self):
        with self.database.holding("LOCK TABLE note"):
            server, clients = self.asking(2, connections=1, STOP_SECONDS=1)
            told = time.monotonic()
            server.process.send_signal(signal.SIGTERM)
            self.assert_ends(server)
            self.assertLess(time.monotonic() - told, 10)
            for one in clients:
                self.assert_no_reply(one)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
