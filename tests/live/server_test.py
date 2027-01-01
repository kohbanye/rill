#!/usr/bin/env python3
"""Tests of a running server over TCP. Build //tests/live/echo_server first.

They are of what the proofs leave out: that a server answers at all, and while other clients are slow. They are short, so
they are no soak test, and one machine is client and server.

@req REQ-REL-003
"""

import calendar
import contextlib
import re
import select
import selectors
import socket
import struct
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

from client import CANNOT_LISTEN, DATE, GONE, PATIENCE, SERVER, BadResponse, Connection, Response, Server, first_response

GET = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
DATED = b"Date: Sat, 26 Dec 2026 00:00:00 GMT\r\n"
CHUNKED = b"POST / HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n"


def get(target):
    return b"GET %s HTTP/1.1\r\nHost: a\r\n\r\n" % target


def greeting(target):
    return Response(200, False, b"GET %s\n" % target)


def post(body):
    return b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: %d\r\n\r\n" % len(body) + body


def posted(body):
    return Response(200, False, b"POST /\n" + body)


def refused(status):
    return Response(status, True, b"")


GREETING = greeting(b"/")


def dated_now():
    return time.strftime("Date: {}\r\n".format(DATE), time.gmtime()).encode()


class ServerTest(unittest.TestCase):
    settings = {}

    @classmethod
    def setUpClass(cls):
        cls.server = Server(**cls.settings)

    @classmethod
    def tearDownClass(cls):
        if not cls.server.ends_well():
            raise AssertionError("the server ended by itself or stopped answering")

    def assert_answers(self, *pieces, answers, pause=0.0):
        """The client keeps its side open until it has all answers, or until the server closes, if it has to."""
        has_to_close = answers[-1].closes
        found = self.server.exchange(*pieces, pause=pause, ends_after=None if has_to_close else len(answers))
        self.assertEqual(found, answers)


class ByDefault(ServerTest):
    def test_keeps_a_connection_for_the_next_request(self):
        with self.server.connect() as connection:
            for number in range(1000):
                self.assertEqual(connection.ask(get(b"/%d" % number)), greeting(b"/%d" % number))
            self.assertEqual(connection.end(), [])

    def test_dates_its_responses(self):
        """@req REQ-HTTP-020"""
        with self.server.connect() as connection:
            for request in (GET, GET, b"GET /\r\n\r\n"):
                before = int(time.time())
                connection.send(request)
                while b"\r\n\r\n" not in connection.received:
                    some = connection.socket.recv(65536)
                    self.assertTrue(some)
                    connection.received += some
                after = int(time.time())
                date = re.search(rb"\r\nDate: (.*)\r\n", connection.received)[1].decode()
                self.assertTrue(before <= calendar.timegm(time.strptime(date, DATE)) <= after)
                self.assertEqual(connection.response(), GREETING if request == GET else refused(400))
                time.sleep(1.1)

    def test_answers_pipelined_requests_in_order(self):
        with self.server.connect() as connection:
            for turn in range(2):
                targets = [b"/%d/%d" % (turn, number) for number in range(5000)]
                connection.send(b"".join(map(get, targets)))
                for target in targets:
                    self.assertEqual(connection.response(), greeting(target))
            self.assertEqual(connection.end(), [])

    def test_states_no_length_for_head_if_there_is_no_content(self):
        """@req REQ-HTTP-003"""
        with self.server.connect() as connection:
            connection.send(GET.replace(b"GET", b"HEAD") + GET)
            while connection.received.count(b"\r\n\r\n") < 2:
                some = connection.socket.recv(65536)
                self.assertTrue(some)
                connection.received += some
            self.assertNotIn(b"content-length", connection.received[: connection.received.find(b"\r\n\r\n")].lower())
            self.assertEqual(connection.response(b"HEAD"), Response(200, False, b""))
            self.assertEqual(connection.response(), GREETING)

    def test_closes_when_the_client_asks(self):
        last = get(b"/last").replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n")
        closing = greeting(b"/last")._replace(closes=True)
        self.assert_answers(GET + last + get(b"/more"), answers=[GREETING, closing])
        self.assert_answers(b"GET /last HTTP/1.0\r\n\r\n" + get(b"/more"), answers=[closing])

    def test_closes_after_a_malformed_request(self):
        self.assert_answers(GET + b"GET /\r\n\r\n" + get(b"/more"), answers=[GREETING, refused(400)])

    def test_does_not_answer_what_is_cut_off(self):
        whole = post(b"12345")
        for length in range(1, len(whole)):
            self.assertEqual(self.server.exchange(GET, get(b"/last") + whole[:length], ends_after=0), [GREETING, greeting(b"/last")])

    def test_reads_requests_that_come_byte_by_byte(self):
        request = post(b"hello") + CHUNKED + b"2\r\nwo\r\n3\r\nrld\r\n0\r\n\r\n"
        pieces = [bytes([byte]) for byte in request]
        self.assert_answers(*pieces, pause=0.001, answers=[posted(b"hello"), posted(b"world")])

    def test_asks_for_a_body_that_the_client_holds_back(self):
        head, body = post(b"hello").split(b"\r\n\r\n")
        with self.server.connect() as connection:
            self.assertEqual(connection.ask(head + b"\r\nExpect: 100-continue\r\n\r\n").status, 100)
            self.assertEqual(connection.ask(body), posted(b"hello"))
            self.assertEqual(connection.end(), [])

    def test_splits_lists_only_outside_quoted_strings(self):
        """@req REQ-HTTP-004, REQ-HTTP-019"""
        asked = Response(100, False, b"")
        expecting = {
            (b'a="b,c", 100-continue',): [asked],
            (b'a="b', b'c", 100-continue'): [asked],
            (b'a="b,100-continue,c"',): [],
            (b'a="b\\",100-continue,c"',): [],
            (b'a="b', b"100-continue"): [],
        }
        for values, before in expecting.items():
            lines = b"".join(b"\r\nExpect: " + value for value in values)
            with self.subTest(values=values):
                self.assert_answers(post(b"hello").replace(b"\r\n\r\n", lines + b"\r\n\r\n"), answers=before + [posted(b"hello")])
        codings = {b'gzip;a="b, chunked': 400, b'gzip;a="b, chunked"': 400, b'gzip;a="b, chunked, c", chunked': 501}
        for value, status in codings.items():
            with self.subTest(value=value):
                self.assert_answers(CHUNKED.replace(b"chunked", value) + b"0\r\n\r\n", answers=[refused(status)])

    def test_refuses_a_trace_with_content(self):
        for stated in (b"Content-Length: 5", b"Transfer-Encoding: chunked", b"Content-Length: 5\r\nExpect: 100-continue"):
            with self.subTest(stated=stated):
                trace = GET.replace(b"GET", b"TRACE").replace(b"\r\n\r\n", b"\r\n" + stated + b"\r\n\r\n")
                self.assert_answers(trace + b"0\r\n\r\n" + GET, answers=[refused(400)])

    def test_reads_the_largest_body(self):
        largest = bytes(range(256)) * 8192
        self.assert_answers(post(largest) + GET, answers=[posted(largest), GREETING])
        self.assert_answers(post(largest + b"a"), answers=[refused(413)])
        self.assert_answers(post(largest + b"a")[: -len(largest) - 1], answers=[refused(413)])

    def test_waits_for_a_client_that_reads_late(self):
        bodies = [bytes([number]) * (2 << 20) for number in range(8)]
        with self.server.connect() as connection, ThreadPoolExecutor(1) as sender:
            sending = sender.submit(connection.send, b"".join(map(post, bodies)))
            select.select([connection.socket], [], [], 60)
            time.sleep(1)
            for body in bodies:
                self.assertEqual(connection.response(), posted(body))
            sending.result()
            self.assertEqual(connection.end(), [])

    def test_serves_many_connections(self):
        connections = [self.server.connect() for _ in range(400)]
        try:
            for turn in range(5):
                for number, connection in enumerate(connections):
                    connection.send(get(b"/%d/%d" % (turn, number)))
                for number, connection in enumerate(connections):
                    self.assertEqual(connection.response(), greeting(b"/%d/%d" % (turn, number)))
            for connection in connections:
                self.assertEqual(connection.end(), [])
        finally:
            for connection in connections:
                connection.socket.close()

    def test_takes_new_connections_after_many_others(self):
        for number in range(3000):
            with self.server.connect() as connection:
                self.assertEqual(connection.ask(get(b"/%d" % number)), greeting(b"/%d" % number))
                self.assertEqual(connection.end(), [])


class WithSmallLimits(ServerTest):
    settings = dict(
        MAX_HEAD_BYTES=200, MAX_REQUEST_LINE=40, MAX_FIELD_BYTES=30, MAX_FIELDS=3, MAX_BODY=100, MAX_CHUNKED=130
    )

    def check(self, fitting, answer, status, exceeding):
        self.assert_answers(fitting + get(b"/next"), answers=[answer, greeting(b"/next")])
        self.assert_answers(exceeding + get(b"/next"), answers=[refused(status)])

    def test_limits_the_request_line(self):
        self.check(get(b"/" + b"a" * 24), greeting(b"/" + b"a" * 24), 414, get(b"/" + b"a" * 25))

    def test_limits_fields(self):
        def value(length):
            return b"GET / HTTP/1.1\r\nHost: a\r\nX: " + b"a" * (length - 1) + b"\r\n\r\n"

        def count(fields):
            return b"GET / HTTP/1.1\r\nHost: a\r\n" + b"X: a\r\n" * (fields - 1) + b"\r\n"

        self.check(value(30), GREETING, 431, value(31))
        self.check(count(3), GREETING, 431, count(4))

    def test_limits_the_head(self):
        def head(length):
            start = b"GET / HTTP/1.1\r\nHost: a\r\nX:"
            return start + b" " * (length - len(start) - 4) + b"\r\n\r\n"

        self.check(head(200), GREETING, 431, head(201))

    def test_limits_bodies(self):
        self.check(post(bytes(100)), posted(bytes(100)), 413, post(bytes(101)))
        fitting = CHUNKED + b"64\r\n" + bytes(100) + b"\r\n0\r\n\r\n"
        self.check(fitting, posted(bytes(100)), 413, CHUNKED + b"65\r\n" + bytes(101) + b"\r\n0\r\n\r\n")

    def test_limits_what_a_chunked_body_takes(self):
        def chunked(length):
            return CHUNKED + b"1;" + b"a" * (length - 12) + b"\r\n.\r\n0\r\n\r\n"

        self.check(chunked(130), posted(b"."), 413, chunked(131))


class WithShortTimes(ServerTest):
    seconds = 4
    slack = 15
    watchdog = 60
    settings = dict(HEAD_SECONDS=seconds, BODY_SECONDS=seconds, MAX_WAIT_SECONDS=seconds)

    def assert_answers_during_a_stall(self, connection, target):
        asked = time.monotonic()
        self.assertEqual(connection.ask(get(target)), greeting(target))
        self.assertLess(time.monotonic() - asked, self.seconds - 1)

    def test_gives_up_unfinished_requests_and_serves_others(self):
        starts = {b"GET / HT": [refused(408)], post(b"12345")[:-1]: [refused(408)], CHUNKED + b"5\r\n12": [refused(408)], b"": []}
        held_back = post(b"a").replace(b"\r\n\r\n", b"\r\nExpect: 100-continue\r\n\r\n")[:-1]
        starts[held_back] = [refused(408)]
        with self.server.connect() as other, selectors.DefaultSelector() as pending:
            started = time.monotonic()
            for start in starts:
                connection = self.server.connect()
                self.addCleanup(connection.socket.close)
                connection.send(start)
                if start == held_back:
                    self.assertEqual(connection.response().status, 100)
                pending.register(connection.socket, selectors.EVENT_READ, (connection, starts[start]))
            served = served_meanwhile = 0
            while pending.get_map():
                self.assertLess(time.monotonic() - started, self.watchdog)
                served += 1
                self.assert_answers_during_a_stall(other, b"/%d" % served)
                ended = pending.select(timeout=0.05)
                if not ended:
                    served_meanwhile += len(pending.get_map()) == len(starts)
                for key, _ in ended:
                    self.assertGreaterEqual(time.monotonic() - started, self.seconds)
                    connection, wanted = key.data
                    self.assertEqual(connection.rest(), wanted)
                    pending.unregister(key.fileobj)
            self.assertEqual(other.end(), [])
            self.assertGreater(served_meanwhile, 0)

    def test_gives_a_client_that_sends_slowly_no_more_time(self):
        for start in (b"GET / HTTP/1.1\r\nX: ", post(bytes(1000))[:-1000]):
            started = time.monotonic()
            with self.server.connect() as connection, selectors.DefaultSelector() as pending:
                connection.send(start)
                pending.register(connection.socket, selectors.EVENT_READ)
                while not pending.select(timeout=0.2):
                    self.assertLess(time.monotonic() - started, self.seconds + self.slack)
                    try:
                        connection.send(b"a")
                    except OSError as error:
                        self.assertIn(error.errno, GONE)
                self.assertGreaterEqual(time.monotonic() - started, self.seconds)
                self.assertEqual(connection.rest(), [refused(408)])

    def test_drops_a_client_that_reads_nothing(self):
        def flood(connection, until):
            try:
                while time.monotonic() < until:
                    connection.send(GET * 1000)
            except OSError as error:
                return time.monotonic(), error.errno
            return time.monotonic(), None

        with self.server.connect() as idle, ThreadPoolExecutor(1) as sender:
            time.sleep(self.seconds / 2)
            started, served, served_meanwhile, longest = time.monotonic(), 0, 0, 0
            self.assertEqual(idle.ask(get(b"/last")), greeting(b"/last"))
            for option in (socket.SO_SNDBUF, socket.SO_RCVBUF):
                idle.socket.setsockopt(socket.SOL_SOCKET, option, 4096)
            other = self.server.connect()
            self.addCleanup(other.socket.close)
            flooding = sender.submit(flood, idle, started + self.seconds + self.slack)
            while not flooding.done():
                served, asked = served + 1, time.monotonic()
                was_stuck = self.server.unsent_to(idle) > 0
                self.assert_answers_during_a_stall(other, b"/%d" % served)
                with self.server.connect() as new:
                    self.assert_answers_during_a_stall(new, b"/new/%d" % served)
                    self.assertEqual(new.end(), [])
                self.assertLess(time.monotonic() - asked, self.seconds - 1)
                served_meanwhile = served_meanwhile + 1 if was_stuck and self.server.unsent_to(idle) > 0 else 0
                longest = max(longest, served_meanwhile)
                time.sleep(0.05)
            dropped, error = flooding.result()
            self.assertIn(error, GONE)
            self.assertGreaterEqual(dropped - started, self.seconds)
            self.assertLess(dropped - started, self.seconds + self.slack)
            self.assertGreaterEqual(longest, max(1, served / 2))
            self.assertEqual(other.end(), [])


class WithAMinimumRate(ServerTest):
    """@req REQ-HTTP-022"""

    rate = 1_000_000
    count = 16
    body = bytes(2 << 20)
    settings = dict(MIN_RATE=rate, GRACE_SECONDS=1)

    def takes(self, rate, delay=0.0, seconds=60):
        """How many whole responses a client gets that has asked for more than the kernel holds and takes them at this rate after a delay,
        and whether the server closed the connection before that many seconds were over."""
        received, taken, is_closed = [], 0, False
        with self.server.connect() as connection, ThreadPoolExecutor(1) as sender:
            connection.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 16)
            connection.send(post(self.body))
            size = len(self.whole_response(connection.socket))

            def ask():
                with contextlib.suppress(OSError):
                    connection.send(post(self.body) * self.count)

            sending, ends = sender.submit(ask), time.monotonic() + seconds
            time.sleep(delay)
            started = time.monotonic()
            while taken < size * self.count and not is_closed and time.monotonic() < ends:
                time.sleep(max(0, taken / rate - (time.monotonic() - started)))
                try:
                    piece = connection.socket.recv(1 << 14)
                except ConnectionResetError:
                    piece = b""
                is_closed = not piece
                received.append(piece)
                taken += len(piece)
            with contextlib.suppress(OSError):
                connection.socket.shutdown(socket.SHUT_RDWR)
            sending.result()
        return len(re.findall(rb"HTTP/1\.1 200 [^\0]*\r\n\r\nPOST /\n\0{%d}" % len(self.body), b"".join(received))), is_closed

    def whole_response(self, client):
        received = bytearray()
        while received.count(b"\0") < len(self.body):
            piece = client.recv(1 << 14)
            self.assertTrue(piece)
            received += piece
        return received

    def test_drops_a_client_that_goes_on_taking_too_little(self):
        responses, is_closed = self.takes(self.rate / 4)
        self.assertTrue(is_closed)
        self.assertLess(responses, self.count)

    def test_keeps_a_client_that_takes_enough_after_a_short_delay(self):
        self.assertEqual(self.takes(self.rate * 2, delay=0.8), (self.count, False))


class WithoutAMinimumRate(WithAMinimumRate):
    settings = dict(MIN_RATE=0, GRACE_SECONDS=1)

    test_drops_a_client_that_goes_on_taking_too_little = None
    test_keeps_a_client_that_takes_enough_after_a_short_delay = None

    def test_keeps_a_client_that_takes_little(self):
        _, is_closed = self.takes(self.rate / 4, seconds=40)
        self.assertFalse(is_closed)


class WithLongerLinger(ServerTest):
    """@req REQ-HTTP-021"""

    seconds = 7
    slack = 10
    settings = dict(LINGER_SECONDS=seconds)

    def sends_until_it_fails(self, connection):
        while time.monotonic() < connection.deadline:
            try:
                connection.send(b"a" * 1000)
            except OSError as error:
                self.assertIn(error.errno, GONE)
                return time.monotonic()
            time.sleep(0.05)
        self.fail("the server never closes")

    def test_keeps_reading_after_its_last_response(self):
        with self.server.connect() as connection:
            connection.send(get(b"/last").replace(b"\r\n\r\n", b"\r\nConnection: close\r\n\r\n"))
            self.assertEqual(connection.rest(), [greeting(b"/last")._replace(closes=True)])
            ended = time.monotonic()
            while time.monotonic() - ended < self.seconds / 2:
                connection.send(GET)
                time.sleep(0.05)
            with self.server.connect() as other:
                self.assertEqual(other.ask(GET), GREETING)
                self.assertEqual(other.end(), [])

    def test_lets_a_client_read_the_refusal_of_a_body_that_it_goes_on_sending(self):
        with self.server.connect() as connection:
            connection.send(b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: 1000000000\r\n\r\n")
            for _ in range(20):
                connection.send(bytes(100000))
                time.sleep(0.02)
            self.assertEqual(connection.rest(), [refused(413)])

    def test_gives_a_client_that_goes_on_sending_no_more_time(self):
        with self.server.connect() as connection:
            asked = time.monotonic()
            connection.send(b"GET /\r\n\r\n")
            self.assertEqual(connection.rest(), [refused(400)])
            answered = time.monotonic()
            closed = self.sends_until_it_fails(connection)
            self.assertGreaterEqual(closed - asked, self.seconds)
            self.assertLess(closed - answered, self.seconds + self.slack)


class WithDistinctTimes(ServerTest):
    head_seconds, idle_seconds, body_seconds = 5, 9, 14
    slack = 15
    settings = dict(HEAD_SECONDS=head_seconds, MAX_WAIT_SECONDS=idle_seconds, BODY_SECONDS=body_seconds)

    def send_at(self, pieces):
        """Sends each piece at its second, and returns all responses."""
        started = time.monotonic()
        with self.server.connect() as connection:
            for second, piece in pieces:
                time.sleep(max(0, started + second - time.monotonic()))
                connection.send(piece)
                self.assertLess(time.monotonic() - started - second, 1.5, "this client was late itself")
            return connection.rest(ends_after=1)

    def seconds_until_refused(self, start, goes_on):
        started = time.monotonic()
        with self.server.connect() as connection, selectors.DefaultSelector() as pending:
            connection.send(start)
            pending.register(connection.socket, selectors.EVENT_READ)
            while not pending.select(timeout=0.2):
                self.assertLess(time.monotonic() - started, self.body_seconds + self.slack)
                try:
                    if goes_on:
                        connection.send(b"a")
                except OSError as error:
                    self.assertIn(error.errno, GONE)
            seconds = time.monotonic() - started
            self.assertEqual(connection.rest(), [refused(408)])
            return seconds

    def test_keeps_the_times_of_a_head_a_pause_and_a_body_apart(self):
        head, unfinished = post(b"abc")[:-3], post(bytes(1000))[:-1000]
        with ThreadPoolExecutor(4) as clients:
            # Head and body are each in time, but not within the time of a body together, and a pause is longer than that of a head.
            in_time = clients.submit(self.send_at, [(0, head[:9]), (3, head[9:]), (9.5, b"a"), (14.5, b"bc")])
            slow_head = clients.submit(self.seconds_until_refused, b"GET / HTTP/1.1\r\nX: ", goes_on=True)
            pause = clients.submit(self.seconds_until_refused, unfinished + b"a", goes_on=False)
            slow_body = clients.submit(self.seconds_until_refused, unfinished, goes_on=True)
        self.assertEqual(in_time.result(), [posted(b"abc")])
        for seconds, least, limit in (
            (slow_head.result(), self.head_seconds, self.idle_seconds),
            (pause.result(), self.idle_seconds, self.body_seconds),
            (slow_body.result(), self.body_seconds, self.body_seconds + self.slack),
        ):
            self.assertGreaterEqual(seconds, least)
            self.assertLess(seconds, limit)


class SeveralServers(unittest.TestCase):
    """@req REQ-RT-002"""

    def start(self, port=None, **settings):
        server = Server(port=port, **settings)
        self.addCleanup(server.stop)
        return server

    def ask_all(self, port, count, clients):
        for number in range(count):
            connection = clients.enter_context(Connection(port))
            self.assertEqual(connection.ask(get(b"/%d" % number)), greeting(b"/%d" % number))

    def test_share_the_clients_of_a_port(self):
        first = self.start(REUSE_PORT=1)
        others = [self.start(first.port, REUSE_PORT=1) for _ in range(3)]
        idle = [server.sockets() for server in (first, *others)]
        with contextlib.ExitStack() as clients:
            self.ask_all(first.port, 200, clients)
            taken = [server.sockets() - before for server, before in zip((first, *others), idle)]
        self.assertEqual(sum(taken), 200)
        self.assertGreater(min(taken), 0)
        self.assertTrue(first.stop())
        with contextlib.ExitStack() as clients:
            self.ask_all(first.port, 200, clients)
        for server in others:
            self.assertTrue(server.stop())

    def sharing(self, value):
        return {} if value is None else {"REUSE_PORT": value}

    def test_a_second_server_ends_unless_both_share(self):
        for held, asked in ((None, None), (None, 1), (1, None), (0, 0), (0, 1), (1, 0)):
            with self.subTest(held=held, asked=asked):
                first = self.start(**self.sharing(held))
                settings = {name: value for name, value in first.environment.items() if name != "RILL_REUSE_PORT"}
                settings.update({"RILL_" + name: str(value) for name, value in self.sharing(asked).items()}, RILL_PORT=str(first.port))
                second = subprocess.run([SERVER], env=settings, stdin=subprocess.DEVNULL, timeout=PATIENCE)
                self.assertEqual(second.returncode, CANNOT_LISTEN)
                self.assertTrue(first.ends_well())


class StrictClient(unittest.TestCase):
    def test_refuses_malformed_responses(self):
        start = b"HTTP/1.1 200 OK\r\n" + DATED
        for fields in (b"", b"Content-Length: -40\r\n", b"Content-Length: 0\r\ncontent-length: 14\r\n", b"Content-Length : 0\r\n"):
            with self.assertRaises(BadResponse):
                first_response(start + fields + b"\r\n", b"GET")

        for head in (b"HTTP/1.1 101 Switching Protocols\r\n" + DATED, b"HTTP/1.1 000 No\r\n" + DATED, b"HTTP/1.1 204 No\r\nContent-Length: 1\r\n" + DATED,
                     b"HTTP/1.1 100 Continue\r\nContent-Length: 0\r\n", b"HTTP/1.1 100 Continue\r\n" + DATED, b"HTTP/1.1 204 No\r\n"):
            with self.assertRaises(BadResponse):
                first_response(head + b"\r\n", b"GET")
        for fields in (b"Content-Length: a\r\n", b"Content-Length: 0\r\n", b"Content-Length: 00\r\n", b"Connection: Close\r\n", b"Upgrade: h2c\r\n", DATED):
            with self.assertRaises(BadResponse):
                first_response(start + fields + b"\r\n", b"HEAD")
        with self.assertRaises(BadResponse):
            first_response(b"HTTP/1.1 200 OK\r\nDate: Sun, 26 Dec 2026 00:00:00 GMT\r\n\r\n", b"HEAD")

    def test_waits_for_the_whole_response(self):
        whole = b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n" + DATED + b"\r\nab"
        for length in range(len(whole)):
            self.assertIsNone(first_response(whole[:length], b"GET"))
        self.assertEqual(first_response(whole + b"HTTP", b"GET"), (Response(200, False, b"ab"), len(whole)))

    def test_refuses_an_answer_before_its_request(self):
        answer = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n" + dated_now() + b"\r\n"
        for is_read in (False, True):
            with self.subTest(is_read=is_read), socket.create_server(("127.0.0.1", 0)) as listener:
                listener.settimeout(5)
                with Connection(listener.getsockname()[1]) as connection:
                    other, _ = listener.accept()
                    with other:
                        other.sendall(answer * 2)
                        time.sleep(0.1)
                        if is_read:
                            self.assertEqual(connection.response(), Response(200, False, b""))
                        with self.assertRaises(BadResponse):
                            connection.ask(GET)
                        with self.assertRaises(BadResponse):
                            connection.rest(ends_after=0, then=GET)

    def test_accepts_a_reset_only_after_a_response_that_closes(self):
        def answer_and_reset(listener, answer):
            listener.settimeout(5)
            connection, _ = listener.accept()
            with connection:
                connection.recv(1)
                connection.sendall(answer)
                connection.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))

        ok = b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n" + dated_now()
        for pieces in ([b"a"], [b"a"] * 2, [b"a"] * 4):
            for answer, is_accepted in ((b"", False), (ok + b"\r\n", False), (ok + b"Connection: close\r\n\r\n", True)):
                with self.subTest(pieces=len(pieces), answer=answer), socket.create_server(("127.0.0.1", 0)) as listener:
                    server = Server.__new__(Server)
                    server.port = listener.getsockname()[1]
                    with ThreadPoolExecutor(1) as other:
                        other.submit(answer_and_reset, listener, answer)
                        if is_accepted:
                            self.assertEqual(server.exchange(*pieces, pause=0.1), [Response(200, True, b"")])
                        else:
                            with self.assertRaises(BadResponse):
                                server.exchange(*pieces, pause=0.1)


if __name__ == "__main__":
    unittest.main()
