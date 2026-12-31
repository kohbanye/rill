#!/usr/bin/env python3
"""Tests of many clients that connect at once, with `examples/counter`. Build //examples/counter first. It takes port 8080.

@req REQ-HTTP-025
"""

import signal
import unittest

from client import ROOT, Connection, Server

COUNTER = ROOT / "bazel-bin/examples/counter/counter"
PORT = 8080
NEW = 60
BUSY = 32
IN_LINE = 6
READ = 16384
ADD = b"POST /count/1 HTTP/1.1\r\nHost: a\r\nContent-Length: 0\r\n\r\n"
LONG = b"POST /count/1 HTTP/1.1\r\nHost: a\r\nContent-Length: %05d\r\n\r\n"
# The server reads this much of a client in one turn, so it answers one such request in a turn.
WHOLE_TURN = LONG % (READ - len(LONG % 0)) + bytes(READ - len(LONG % 0))


class AcceptTest(unittest.TestCase):
    def setUp(self):
        self.server = Server(COUNTER, port=PORT)
        self.addCleanup(self.server.stop)

    def connect(self):
        connection = Connection(PORT)
        self.addCleanup(connection.socket.close)
        return connection

    def test_takes_all_new_clients_before_it_goes_on_with_the_others(self):
        busy = [self.connect() for _ in range(BUSY)]
        for connection in busy:
            self.assertEqual(connection.ask(ADD).status, 200)
        self.server.process.send_signal(signal.SIGSTOP)
        try:
            for connection in busy:
                connection.send(WHOLE_TURN * IN_LINE)
            new = [self.connect() for _ in range(NEW)]
            for connection in new:
                connection.send(ADD)
        finally:
            self.server.process.send_signal(signal.SIGCONT)
        counts = [int(connection.response().body) for connection in new]
        before = BUSY + NEW
        self.assertLessEqual(max(counts), before + 2 * BUSY)
        for connection in busy:
            for _ in range(IN_LINE):
                self.assertEqual(connection.response().status, 200)
        self.assertEqual(int(self.connect().ask(ADD).body), before + BUSY * IN_LINE + 1)


if __name__ == "__main__":
    unittest.main()
