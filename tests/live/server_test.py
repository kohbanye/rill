#!/usr/bin/env python3
"""Tests of a running server over TCP. Build //examples/configured first.

They are of what the proofs leave out: that a server answers at all, and in time. They are short, so they are no soak
test, and one machine is client and server.

@req REQ-REL-003
"""

import socket
import time
import unittest

from client import GET, GREETING, Server, read_to_end, responses

CHUNKED = b"POST / HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n"


def post(body):
    return b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: %d\r\n\r\n" % len(body) + body


def statuses(written, methods=()):
    return [status for status, _, _ in responses(written, methods)]


def one_answer(connection):
    received = b""
    while GREETING not in received:
        some = connection.recv(65536)
        if not some:
            raise AssertionError("closed after {!r}".format(received))
        received += some
    return received


class ServerTest(unittest.TestCase):
    settings = {}

    @classmethod
    def setUpClass(cls):
        cls.server = Server(**cls.settings)

    @classmethod
    def tearDownClass(cls):
        was_running = cls.server.is_running()
        cls.server.stop()
        if not was_running:
            raise AssertionError("the server ended by itself")


class ByDefault(ServerTest):
    def test_keeps_a_connection_for_the_next_request(self):
        with self.server.connect() as connection:
            for _ in range(1000):
                connection.sendall(GET)
                self.assertEqual(responses(one_answer(connection)), [(200, {b"Content-Length": b"14"}, GREETING)])

    def test_answers_pipelined_requests(self):
        for count in (2, 5000):
            self.assertEqual(statuses(self.server.exchange(GET * count)), [200] * count)

    def test_closes_when_the_client_asks(self):
        last = GET.replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n")
        [_, (status, fields, _)] = responses(self.server.exchange(GET + last + GET, ends=False))
        self.assertEqual((status, fields[b"Connection"]), (200, b"close"))
        self.assertEqual(statuses(self.server.exchange(b"GET / HTTP/1.0\r\n\r\n" + GET, ends=False)), [200])

    def test_closes_after_a_malformed_request(self):
        self.assertEqual(statuses(self.server.exchange(GET + b"GET /\r\n\r\n" + GET, ends=False)), [200, 400])

    def test_does_not_answer_what_is_cut_off(self):
        whole = post(b"12345")
        for length in range(1, len(whole)):
            self.assertEqual(statuses(self.server.exchange(GET, whole[:length])), [200])

    def test_reads_requests_that_come_byte_by_byte(self):
        request = post(b"hello") + CHUNKED + b"5\r\nhello\r\n0\r\n\r\n"
        pieces = [bytes([byte]) for byte in request]
        self.assertEqual(statuses(self.server.exchange(*pieces, pause=0.001)), [200, 200])

    def test_asks_for_a_body_that_the_client_holds_back(self):
        head, body = post(b"hello").split(b"\r\n\r\n")
        with self.server.connect() as connection:
            connection.sendall(head + b"\r\nExpect: 100-continue\r\n\r\n")
            self.assertEqual(connection.recv(65536), b"HTTP/1.1 100 Continue\r\n\r\n")
            connection.sendall(body)
            self.assertEqual(statuses(one_answer(connection)), [200])

    def test_reads_the_largest_body(self):
        largest = 2 * 1024 * 1024
        self.assertEqual(statuses(self.server.exchange(post(bytes(largest)) + GET)), [200, 200])
        self.assertEqual(statuses(self.server.exchange(post(bytes(largest + 1)))), [413])

    def test_serves_many_connections(self):
        connections = [self.server.connect() for _ in range(400)]
        try:
            for _ in range(5):
                for connection in connections:
                    connection.sendall(GET)
                for connection in connections:
                    self.assertEqual(statuses(one_answer(connection)), [200])
        finally:
            for connection in connections:
                connection.close()

    def test_takes_new_connections_after_many_others(self):
        for _ in range(3000):
            with self.server.connect() as connection:
                connection.sendall(GET)
                one_answer(connection)


class WithSmallLimits(ServerTest):
    settings = dict(
        MAX_HEAD_BYTES=200, MAX_REQUEST_LINE=40, MAX_FIELD_BYTES=30, MAX_FIELDS=3, MAX_BODY=100, MAX_CHUNKED=130
    )

    def check(self, fitting, status, exceeding):
        self.assertEqual(statuses(self.server.exchange(fitting + GET)), [200, 200])
        self.assertEqual(statuses(self.server.exchange(exceeding + GET)), [status])

    def test_limits_the_request_line(self):
        def line(length):
            return b"GET /" + b"a" * (length - 16) + b" HTTP/1.1\r\nHost: a\r\n\r\n"

        self.check(line(40), 414, line(41))

    def test_limits_fields(self):
        def value(length):
            return b"GET / HTTP/1.1\r\nHost: a\r\nX: " + b"a" * (length - 1) + b"\r\n\r\n"

        def count(fields):
            return b"GET / HTTP/1.1\r\nHost: a\r\n" + b"X: a\r\n" * (fields - 1) + b"\r\n"

        self.check(value(30), 431, value(31))
        self.check(count(3), 431, count(4))

    def test_limits_the_head(self):
        def head(length):
            start = b"GET / HTTP/1.1\r\nHost: a\r\nX:"
            return start + b" " * (length - len(start) - 4) + b"\r\n\r\n"

        self.check(head(200), 431, head(201))

    def test_limits_bodies(self):
        self.check(post(bytes(100)), 413, post(bytes(101)))
        self.check(CHUNKED + b"64\r\n" + bytes(100) + b"\r\n0\r\n\r\n", 413, CHUNKED + b"65\r\n" + bytes(101) + b"\r\n0\r\n\r\n")

    def test_limits_what_a_chunked_body_takes(self):
        def chunked(length):
            return CHUNKED + b"1;" + b"a" * (length - 12) + b"\r\n.\r\n0\r\n\r\n"

        self.check(chunked(130), 413, chunked(131))


class WithShortTimes(ServerTest):
    settings = dict(HEAD_SECONDS=2, BODY_SECONDS=2, MAX_WAIT_SECONDS=2)

    def test_gives_up_unfinished_requests_and_serves_others(self):
        started = time.monotonic()
        slow = [self.server.connect() for _ in range(4)]
        try:
            slow[0].sendall(b"GET / HT")
            slow[1].sendall(post(b"12345")[:-1])
            slow[2].sendall(CHUNKED + b"5\r\n12")
            with self.server.connect() as other:
                while time.monotonic() < started + 1.5:
                    asked = time.monotonic()
                    other.sendall(GET)
                    one_answer(other)
                    self.assertLess(time.monotonic() - asked, 1)
                    time.sleep(0.05)
            for connection, wanted in zip(slow, ([408], [408], [408], [])):
                self.assertEqual(statuses(read_to_end(connection)), wanted)
                self.assertGreater(time.monotonic() - started, 1.9)
        finally:
            for connection in slow:
                connection.close()

    def test_gives_a_client_that_sends_slowly_no_more_time(self):
        with self.server.connect() as connection:
            started = time.monotonic()
            connection.sendall(b"GET / HTTP/1.1\r\nX: ")
            connection.settimeout(0.2)
            while True:
                self.assertLess(time.monotonic() - started, 15)
                try:
                    received = connection.recv(65536)
                    break
                except socket.timeout:
                    connection.sendall(b"a")
            self.assertEqual(statuses(received), [408])
            self.assertGreater(time.monotonic() - started, 1.9)

    def test_drops_a_client_that_reads_nothing(self):
        with self.server.connect() as connection:
            connection.settimeout(0.1)
            started = time.monotonic()
            with self.assertRaises((BrokenPipeError, ConnectionResetError)):
                while time.monotonic() < started + 30:
                    try:
                        connection.send(GET * 1000)
                    except socket.timeout:
                        with self.server.connect() as other:
                            other.sendall(GET)
                            one_answer(other)


if __name__ == "__main__":
    unittest.main()
