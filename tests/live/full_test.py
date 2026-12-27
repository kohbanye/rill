#!/usr/bin/env python3
"""Tests of a server that has no room for another client. Build //tests/live/echo_server first.

@req REQ-REL-003
"""

import os
import resource
import select
import signal
import time
import unittest

from client import PATIENCE, Response, Server

GET = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
GREETING = Response(200, False, b"GET /\n")
PLACES = 1000
FEW_DESCRIPTORS = 64
NEWCOMERS = 10
MOST_SECONDS_TO_REFUSE = 5


class FullTest(unittest.TestCase):
    def setUp(self):
        _, most = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (most, most))
        self.server = Server()
        self.addCleanup(self.server.stop)
        self.assertEqual(self.server.exchange(GET), [GREETING])
        self.own = self.descriptors()

    def descriptors(self):
        return len(os.listdir("/proc/{}/fd".format(self.server.process.pid)))

    def connect(self):
        connection = self.server.connect()
        self.addCleanup(connection.socket.close)
        return connection

    def assert_refuses(self, count):
        """The server closes newcomers, without a byte, before they ask for anything, and keeps no descriptor of theirs."""
        deadline = time.monotonic() + MOST_SECONDS_TO_REFUSE
        for newcomer in [self.connect() for _ in range(count)]:
            try:
                self.assertEqual(newcomer.socket.recv(1), b"")
            except ConnectionResetError:
                pass
        while self.descriptors() > PLACES:
            time.sleep(0.01)
            self.assertLess(time.monotonic(), deadline)
        self.assertLess(time.monotonic(), deadline)

    def fill(self, room):
        clients = [self.connect() for _ in range(room - self.own)]
        for client in clients:
            self.assertEqual(client.ask(GET), GREETING)
        self.assertEqual(self.descriptors(), room)
        return clients

    def leave(self, clients):
        before = self.descriptors()
        for client in clients:
            client.socket.close()
        deadline = time.monotonic() + PATIENCE
        while self.descriptors() > before - len(clients):
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)

    def test_closes_newcomers_while_all_places_are_taken(self):
        clients = self.fill(PLACES)
        self.assert_refuses(NEWCOMERS)
        for client in clients:
            self.assertEqual(client.ask(GET), GREETING)
        self.leave(clients[:NEWCOMERS])
        for _ in range(NEWCOMERS):
            self.assertEqual(self.connect().ask(GET), GREETING)
        self.assert_refuses(1)
        self.leave(clients[NEWCOMERS:])
        self.assertTrue(self.server.ends_well())

    def test_lets_newcomers_wait_while_descriptors_run_out(self):
        resource.prlimit(self.server.process.pid, resource.RLIMIT_NOFILE, (FEW_DESCRIPTORS, FEW_DESCRIPTORS))
        clients = self.fill(FEW_DESCRIPTORS)
        newcomers = [self.connect() for _ in range(NEWCOMERS)]
        for newcomer in newcomers:
            newcomer.send(GET)
        for client in clients:
            self.assertEqual(client.ask(GET), GREETING)
        self.assertEqual(select.select([newcomer.socket for newcomer in newcomers], [], [], 1)[0], [])
        for client in clients[:NEWCOMERS]:
            client.socket.close()
        for newcomer in newcomers:
            self.assertEqual(newcomer.response(), GREETING)
        self.leave(clients[NEWCOMERS:])
        self.assertTrue(self.server.ends_well())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
