#!/usr/bin/env python3
"""Tests of `pieces_server`, whose handler gives replies in pieces. Build //tests/pieces_server first.

@req REQ-HTTP-010, REQ-HTTP-020, REQ-HTTP-025, REQ-RT-013
"""

import contextlib
import multiprocessing
import os
import re
import resource
import secrets
import selectors
import signal
import socket
import struct
import sys
import time
import unittest
from pathlib import Path

from client import PATIENCE, ROOT, CleansUp, Server, check_date, uninterrupted
from postgres import Postgres

PIECES = ROOT / "bazel-bin/tests/pieces_server/pieces_server"
DATE = re.compile(rb"\r\nDate: ([^\r\n]{29})\r\n")
ANY_DATE = b"?" * 29
LARGE_PIECES, PIECE = 1024, 65536
MOST_GROWTH_KB = 16 * 1024
RATE, GRACE, SLACK = 1_000_000, 2, 15
LATE_SECONDS = 4
ROOM_LIMIT = 2
MOST_STREAMS, MOST_SECONDS_TO_GO_ON, MOST_SECONDS_BESIDE_THEM = 980, 40, 5
LEAST_PIECES = 200


def request(path, method=b"GET", version=b"1.1"):
    return method + b" " + path + b" HTTP/" + version + b"\r\nHost: a\r\n\r\n"


def head(status, *fields):
    return b"".join([b"HTTP/1.1 " + status + b"\r\nDate: " + ANY_DATE + b"\r\n"] + [field + b"\r\n" for field in fields] + [b"\r\n"])


CHUNKED = b"Transfer-Encoding: chunked"
CLOSE = b"Connection: close"
LAST_CHUNK = b"0\r\n\r\n"


def chunks(*pieces):
    return b"".join(b"%x\r\n%s\r\n" % (len(piece), piece) for piece in pieces if piece)


SMALL = (b"one\n", b"two\n", b"three\n", b"end\n")
WHOLE_CHUNKS = head(b"200 OK", CHUNKED) + chunks(*SMALL) + LAST_CHUNK
WHOLE_EMPTY = head(b"200 OK", CHUNKED) + chunks(b"one\n", b"", b"two\n", b"", b"end\n") + LAST_CHUNK
WHOLE_SIZED = head(b"200 OK", b"Content-Length: 18") + b"".join(SMALL)
ROWS = tuple(b"row %d\n" % number for number in range(1, 6))
WHOLE_ROWS = head(b"200 OK", CHUNKED) + chunks(*ROWS, b"end\n") + LAST_CHUNK
NOT_FOUND = head(b"404 Not Found", b"Content-Length: 0")
UNAVAILABLE = head(b"503 Service Unavailable", b"Content-Length: 0")
BROKEN = head(b"200 OK", CHUNKED) + chunks(b"one\n")
BROKEN_SIZED = head(b"200 OK", b"Content-Length: 100") + b"one\n"
OPENED = head(b"200 OK", CHUNKED)


def large_piece(number):
    cycle = bytes((number % 251 + at) % 251 for at in range(251))
    return (cycle * (PIECE // 251 + 1))[:PIECE]


def large_reply():
    pieces = [b"10000\r\n" + large_piece(number) + b"\r\n" for number in range(LARGE_PIECES)]
    return head(b"200 OK", CHUNKED) + b"".join(pieces) + chunks(b"end\n") + LAST_CHUNK


class Wire:
    """A connection that compares bytes. The `Date`s that it reads are checked and then blanked."""

    def __init__(self, port, receive_buffer=None):
        self.socket = socket.socket()
        if receive_buffer:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
        self.socket.settimeout(PATIENCE)
        self.socket.connect(("127.0.0.1", port))
        self.buffer = bytearray()
        self.opened = time.time()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.socket.close()

    def send(self, data):
        self.socket.sendall(data)

    def blank(self, data):
        for date in DATE.findall(data):
            check_date(date.decode(), self.opened, time.time())
        return DATE.sub(b"\r\nDate: " + ANY_DATE + b"\r\n", data)

    def some(self, most=65536):
        """What has come, or the empty bytes at an end in order, or None after a reset."""
        try:
            return self.socket.recv(most)
        except ConnectionResetError:
            return None

    def exactly(self, expected):
        """As many bytes as `expected` has, or fewer if the connection ends first."""
        deadline = time.monotonic() + 180
        while len(self.buffer) < len(expected):
            some = self.some()
            if not some:
                break
            self.buffer += some
            assert time.monotonic() < deadline, "no end"
        data, self.buffer = bytes(self.buffer[: len(expected)]), self.buffer[len(expected):]
        return self.blank(data)

    def to_the_end(self, pause=0.0):
        """All that comes until the connection ends, and whether it ended in order ("fin") or by "reset"."""
        deadline = time.monotonic() + 180
        while True:
            some = self.some()
            if not some:
                data, self.buffer = bytes(self.buffer), bytearray()
                return self.blank(data), "reset" if some is None else "fin"
            self.buffer += some
            assert time.monotonic() < deadline, "no end"
            time.sleep(pause)

    def quiet(self, seconds=0.2):
        """Whether nothing more comes, and the connection stays."""
        if self.buffer:
            return False
        self.socket.settimeout(seconds)
        try:
            some = self.some()
        except socket.timeout:
            return True
        finally:
            self.socket.settimeout(PATIENCE)
        if some:
            self.buffer += some
        return False

    def leave(self, by_reset):
        if by_reset:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        self.socket.close()


def memory(server, name):
    text = Path("/proc", str(server.process.pid), "status").read_text()
    return int(re.search(r"^{}:\s*(\d+) kB".format(name), text, re.M)[1])


def cpu_seconds(server):
    words = Path("/proc", str(server.process.pid), "stat").read_text().rpartition(")")[2].split()
    return (int(words[11]) + int(words[12])) / os.sysconf("SC_CLK_TCK")


def descriptors(server):
    return len(os.listdir("/proc/{}/fd".format(server.process.pid)))


def read_streams(port, pieces_read):
    """Reads as many endless replies in small pieces at once as there are counts. Fails if one of them ends or has other bytes."""
    chunk = chunks(b"one\n")
    many = chunk * ((1 << 18) // len(chunk) + 2)
    ready = selectors.DefaultSelector()
    wires = [Wire(port) for _ in pieces_read]
    for number, wire in enumerate(wires):
        wire.send(request(b"/many"))
    taken = [0] * len(wires)

    def take(number, some):
        at = taken[number] % len(chunk)
        if some != many[at:at + len(some)]:
            sys.exit("reply {} has other bytes after {} pieces: {!r}".format(number, pieces_read[number], some[-80:]))
        taken[number] += len(some)
        pieces_read[number] = taken[number] // len(chunk)

    for number, wire in enumerate(wires):
        if wire.exactly(OPENED) != OPENED:
            sys.exit("reply {} doesn't begin".format(number))
        take(number, bytes(wire.buffer))
        ready.register(wire.socket, selectors.EVENT_READ, number)
    while True:
        for key, _ in ready.select():
            some = key.fileobj.recv(1 << 18)
            if not some:
                sys.exit("reply {} ended after {} pieces".format(key.data, pieces_read[key.data]))
            take(key.data, some)


class PiecesTest(CleansUp):
    def server(self, **settings):
        with uninterrupted():
            server = Server(PIECES, **settings)
            self.addCleanup(server.stop)
        return server

    def wire(self, server, **options):
        wire = Wire(server.port, **options)
        self.addCleanup(wire.socket.close)
        return wire

    def assert_reply(self, wire, expected):
        got = wire.exactly(expected)
        if got != expected:
            at = next((i for i, (a, b) in enumerate(zip(got, expected)) if a != b), min(len(got), len(expected)))
            self.fail("got {} bytes of {}, first difference at {}: {!r} instead of {!r}".format(
                len(got), len(expected), at, got[max(0, at - 40): at + 80], expected[max(0, at - 40): at + 80]))

    def assert_end(self, wire, expected, how=("fin",)):
        got, ended = wire.to_the_end()
        self.assertEqual(got, expected)
        self.assertIn(ended, how)

    def assert_goes_on(self, wire):
        wire.send(request(b"/nothing"))
        self.assert_reply(wire, NOT_FOUND)
        self.assertTrue(wire.quiet())

    def assert_answers(self, server):
        with Wire(server.port) as wire:
            wire.send(request(b"/chunks"))
            self.assert_reply(wire, WHOLE_CHUNKS)

    def wait_until(self, is_so, what):
        deadline = time.monotonic() + PATIENCE
        while not is_so():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.01)


class WithoutDatabase(PiecesTest):
    def test_1_writes_replies_in_pieces(self):
        server = self.server()
        for path, expected in ((b"/chunks", WHOLE_CHUNKS), (b"/empty-pieces", WHOLE_EMPTY), (b"/sized", WHOLE_SIZED)):
            with self.subTest(path=path):
                wire = self.wire(server)
                wire.send(request(path))
                self.assert_reply(wire, expected)
                self.assertTrue(wire.quiet())
                wire.send(request(path))
                self.assert_reply(wire, expected)
                self.assert_goes_on(wire)

    def test_1_answers_requests_sent_at_once_in_order(self):
        server = self.server()
        wire = self.wire(server)
        wire.send(request(b"/chunks") + request(b"/sized"))
        self.assert_reply(wire, WHOLE_CHUNKS + WHOLE_SIZED)
        self.assertTrue(wire.quiet())
        many = [(b"/sized", WHOLE_SIZED), (b"/chunks", WHOLE_CHUNKS), (b"/nothing", NOT_FOUND), (b"/empty-pieces", WHOLE_EMPTY), (b"/rows", UNAVAILABLE)] * 40
        wire.send(b"".join(request(path) for path, _ in many))
        self.assert_reply(wire, b"".join(reply for _, reply in many))
        self.assert_goes_on(wire)

    def test_2_gives_head_the_head_that_get_gets(self):
        server = self.server()
        for path, opened, whole in (
            (b"/chunks", OPENED, WHOLE_CHUNKS), (b"/empty-pieces", OPENED, WHOLE_EMPTY), (b"/sized", head(b"200 OK", b"Content-Length: 18"), WHOLE_SIZED),
        ):
            with self.subTest(path=path):
                wire = self.wire(server)
                wire.send(request(path, b"HEAD") + request(path) + request(path, b"HEAD"))
                self.assert_reply(wire, opened + whole + opened)
                self.assertTrue(wire.quiet())
                self.assert_goes_on(wire)
                wire.send(request(path, b"HEAD", b"1.0"))
                stated = [b"Content-Length: 18"] if path == b"/sized" else []
                self.assert_end(wire, head(b"200 OK", *stated, CLOSE))

    def test_2_lets_go_of_a_handler_that_has_opened_the_reply_to_a_head_request(self):
        server = self.server()
        for path, opened in ((b"/large", OPENED), (b"/broken", OPENED), (b"/broken-sized", head(b"200 OK", b"Content-Length: 100"))):
            with self.subTest(path=path):
                wire = self.wire(server)
                before = cpu_seconds(server)
                wire.send(request(path, b"HEAD"))
                self.assert_reply(wire, opened)
                self.assertTrue(wire.quiet(0.5))
                self.assertLess(cpu_seconds(server) - before, 0.1)
                self.assert_goes_on(wire)

    def test_3_writes_to_an_http_1_0_client(self):
        server = self.server()
        for path, expected in (
            (b"/chunks", head(b"200 OK", CLOSE) + b"".join(SMALL)),
            (b"/empty-pieces", head(b"200 OK", CLOSE) + b"one\ntwo\nend\n"),
            (b"/sized", head(b"200 OK", b"Content-Length: 18", CLOSE) + b"".join(SMALL)),
        ):
            with self.subTest(path=path):
                wire = self.wire(server)
                wire.send(request(path, version=b"1.0"))
                self.assert_end(wire, expected)

    def test_4_breaks_off(self):
        server = self.server()
        for path, expected in ((b"/broken", BROKEN), (b"/broken-sized", BROKEN_SIZED)):
            for follow in (b"", request(b"/chunks")):
                with self.subTest(path=path, follow=follow):
                    ends = []
                    for _ in range(50):
                        with Wire(server.port) as wire:
                            wire.send(request(path) + follow)
                            got, ended = wire.to_the_end()
                        self.assertEqual(got, expected)
                        ends.append(ended)
                    print("\n{} followed by {} bytes: {} fin, {} reset".format(path.decode(), len(follow), ends.count("fin"), ends.count("reset")))
        with self.subTest(version="1.0"):
            wire = self.wire(server)
            wire.send(request(b"/broken", version=b"1.0"))
            got, ended = wire.to_the_end()
            print("\nHTTP/1.0 /broken: {!r}, {}".format(got, ended))
            self.assertEqual(got, head(b"200 OK", CLOSE) + b"one\n")
        self.assert_answers(server)

    def test_5_holds_the_handler_back_for_a_slow_reader(self):
        server = self.server()
        expected = large_reply()
        self.assert_answers(server)
        before, peak_before = memory(server, "VmRSS"), memory(server, "VmHWM")
        wire = self.wire(server, receive_buffer=1 << 16)
        wire.send(request(b"/large"))
        began, cpu = time.monotonic(), cpu_seconds(server)
        stalled, latencies = [], []

        def another():
            asked = time.monotonic()
            self.assert_answers(server)
            latencies.append(time.monotonic() - asked)

        while time.monotonic() - began < 2:
            another()
            stalled.append(memory(server, "VmRSS"))
            time.sleep(0.1)
        unsent = server.unsent_to(wire)
        stall_cpu = cpu_seconds(server) - cpu
        got, reads, during = bytearray(), 0, []
        while len(got) < len(expected):
            some = wire.some()
            self.assertTrue(some, "ended after {} of {} bytes: {!r}".format(len(got), len(expected), some))
            got += some
            reads += 1
            if reads % 64 == 0:
                time.sleep(0.02)
            if reads % 256 == 0:
                another()
                during.append(memory(server, "VmRSS"))
        took = time.monotonic() - began
        peak = memory(server, "VmHWM")
        print(
            "\n/large: {} bytes in {:.1f} s. RSS before {} kB, while the client read nothing {} kB at most, while it read {} kB at most; "
            "peak (VmHWM) {} -> {} kB. Unsent in the kernel after 2 s: {} bytes. CPU in those 2 s: {:.2f} s. "
            "{} other requests, slowest {:.3f} s".format(
                len(got), took, before, max(stalled), max(during, default=0), peak_before, peak, unsent, stall_cpu, len(latencies), max(latencies)))
        self.assertEqual(len(got), len(expected))
        self.assertTrue(wire.blank(bytes(got[:200])) == expected[:200] and got[200:] == expected[200:], "other bytes")
        self.assertLess(peak - before, MOST_GROWTH_KB)
        self.assertLess(max(latencies), 5)
        self.assert_goes_on(wire)

    def closed_after(self, taken_per_second):
        """The seconds until the server ends the connection of a client that asks for /large and takes this much. None if it doesn't."""
        server = self.server(MIN_RATE=RATE, GRACE_SECONDS=GRACE)
        wire = self.wire(server, receive_buffer=2304)
        wire.send(request(b"/large"))
        port, taken, started = wire.socket.getsockname()[1], 0, time.monotonic()
        while time.monotonic() - started < GRACE + SLACK:
            due = int((time.monotonic() - started) * taken_per_second) - taken
            if due > 0:
                taken += len(wire.some(due) or b"")
            if server.held(port) is None:
                seconds = time.monotonic() - started
                self.assert_answers(server)
                return seconds
            time.sleep(0.02)
        return None

    def test_5_answers_others_beside_many_streams(self):
        few, most = resource.getrlimit(resource.RLIMIT_NOFILE)
        resource.setrlimit(resource.RLIMIT_NOFILE, (most, most))
        self.addCleanup(resource.setrlimit, resource.RLIMIT_NOFILE, (few, most))
        server = self.server()
        pieces_read = multiprocessing.Array("Q", MOST_STREAMS, lock=False)
        reader = multiprocessing.Process(target=read_streams, args=(server.port, pieces_read))
        reader.start()
        self.addCleanup(reader.join)
        self.addCleanup(reader.kill)

        def wait_until_all_go_on():
            """Until each reply has got more pieces than one turn gives."""
            before, began = list(pieces_read), time.monotonic()
            while any(now < then + LEAST_PIECES for now, then in zip(pieces_read, before)):
                self.assertTrue(reader.is_alive(), "a reply ended")
                self.assertLess(time.monotonic() - began, MOST_SECONDS_TO_GO_ON, "not all replies go on")
                time.sleep(0.01)
            self.assertTrue(reader.is_alive(), "a reply ended")

        wait_until_all_go_on()
        kept = self.wire(server)
        latencies = {"a kept connection": [], "a new connection": []}
        for _ in range(20):
            for kind, seconds in latencies.items():
                asked = time.monotonic()
                wire = kept if kind == "a kept connection" else Wire(server.port)
                wire.socket.settimeout(MOST_SECONDS_BESIDE_THEM)
                wire.send(request(b"/nothing"))
                self.assert_reply(wire, NOT_FOUND)
                seconds.append(time.monotonic() - asked)
                if wire is not kept:
                    wire.socket.close()
            wait_until_all_go_on()
        for kind, seconds in latencies.items():
            print("\n{} replies in small pieces at once: {} requests on {} took {:.3f} s at most".format(MOST_STREAMS, len(seconds), kind, max(seconds)))
            self.assertLess(max(seconds), MOST_SECONDS_BESIDE_THEM)

    def test_5_drops_a_client_that_takes_nothing(self):
        """@req REQ-HTTP-022"""
        seconds = self.closed_after(0)
        self.assertIsNotNone(seconds)
        self.assertGreaterEqual(seconds, GRACE)

    def test_5_drops_a_client_that_takes_too_little(self):
        """@req REQ-HTTP-022"""
        self.assertIsNotNone(self.closed_after(RATE / 100))

    def test_6_frees_what_a_client_leaves(self):
        server = self.server()
        self.assert_answers(server)
        self.wait_until(lambda: server.sockets() == 1, "the warm connection to be closed")
        before = descriptors(server)
        for by_reset in (False, True):
            for read in (0, 1, 200000, 3000000):
                with self.subTest(by_reset=by_reset, read=read):
                    for _ in range(10):
                        wire = Wire(server.port, receive_buffer=1 << 16)
                        wire.send(request(b"/large"))
                        got = 0
                        while got < read:
                            some = wire.some()
                            self.assertTrue(some)
                            got += len(some)
                        wire.leave(by_reset)
                    self.wait_until(lambda: descriptors(server) == before, "{} descriptors, {} before".format(descriptors(server), before))
                    self.assert_answers(server)
                    self.wait_until(lambda: descriptors(server) == before, "the descriptors")
        time.sleep(0.5)
        cpu = cpu_seconds(server)
        time.sleep(1)
        print("\nafter 80 clients left /large: RSS {} kB, peak {} kB, CPU in 1 s of rest {:.2f} s".format(
            memory(server, "VmRSS"), memory(server, "VmHWM"), cpu_seconds(server) - cpu))
        self.assertLess(cpu_seconds(server) - cpu, 0.5)
        self.assertTrue(server.is_running())

    def test_6_goes_on_for_a_client_that_only_ends_its_input(self):
        """A probe beyond the list: a half-closed connection still reads."""
        server = self.server()
        expected = large_reply()
        wire = self.wire(server)
        wire.send(request(b"/large"))
        wire.socket.shutdown(socket.SHUT_WR)
        got, ended = wire.to_the_end()
        print("\n/large after SHUT_WR: {} of {} bytes, {}".format(len(got), len(expected), ended))
        self.assertTrue(got == expected, "{} of {} bytes, {}".format(len(got), len(expected), ended))

    def test_7_finishes_a_reply_under_way_when_told_to_stop(self):
        server = self.server()
        expected = large_reply()
        wire = self.wire(server, receive_buffer=1 << 16)
        wire.send(request(b"/large"))
        first = wire.exactly(expected[: 1 << 20])
        self.assertEqual(len(first), 1 << 20)
        told = time.monotonic()
        server.process.send_signal(signal.SIGTERM)
        rest, ended = wire.to_the_end()
        status = server.process.wait(PATIENCE)
        print("\nSIGTERM with a reading client: {} of {} bytes, {}, status {}, {:.2f} s".format(
            len(first) + len(rest), len(expected), ended, status, time.monotonic() - told))
        self.assertTrue(first + rest == expected, "{} of {} bytes".format(len(first) + len(rest), len(expected)))
        self.assertEqual((status, ended), (0, "fin"))
        self.assertLess(time.monotonic() - told, 20)

    def test_7_stops_in_time_with_a_client_that_does_not_read(self):
        server = self.server(STOP_SECONDS=2)
        expected = large_reply()
        wire = self.wire(server, receive_buffer=1 << 16)
        wire.send(request(b"/large"))
        first = wire.exactly(expected[: 1 << 20])
        time.sleep(0.5)
        told = time.monotonic()
        server.process.send_signal(signal.SIGTERM)
        status = server.process.wait(PATIENCE)
        took = time.monotonic() - told
        rest, ended = wire.to_the_end()
        got = first + rest
        print("\nSIGTERM with a client that does not read, 2 s to stop: status {} after {:.2f} s; the client has {} of {} bytes, {}".format(
            status, took, len(got), len(expected), ended))
        self.assertEqual(status, 0)
        self.assertGreater(took, 1)
        self.assertLess(took, 10)
        self.assertLess(len(got), len(expected))
        self.assertTrue(expected.startswith(got), "other bytes")

    def test_8_answers_without_a_database(self):
        server = self.server()
        wire = self.wire(server)
        wire.send(request(b"/rows"))
        self.assert_reply(wire, UNAVAILABLE)
        self.assert_goes_on(wire)
        ends = []
        for _ in range(50):
            with Wire(server.port) as late:
                late.send(request(b"/rows-late") + request(b"/chunks"))
                got, ended = late.to_the_end()
            self.assertEqual(got, OPENED)
            ends.append(ended)
        print("\n/rows-late without a database: {} fin, {} reset".format(ends.count("fin"), ends.count("reset")))
        wire.send(request(b"/chunks"))
        self.assert_reply(wire, WHOLE_CHUNKS)
        self.assertTrue(server.is_running())

    def test_9_gives_pieces_on_16_connections(self):
        server = self.server()
        pipeline = [(b"/chunks", WHOLE_CHUNKS), (b"/sized", WHOLE_SIZED), (b"/rows", UNAVAILABLE), (b"/empty-pieces", WHOLE_EMPTY), (b"/nothing", NOT_FOUND)] * 20
        self.at_once(server, pipeline, (b"/rows-late", OPENED), large_reply())

    def at_once(self, server, pipeline, broken, large):
        """16 connections, two of which get /large. The last request of the others is one after which the connection ends, if there is one."""
        plans = []
        for number in range(16):
            if number < 2:
                plans.append(([(b"/large", large)], False))
            else:
                turned = pipeline[number % 5:] + pipeline[: number % 5]
                plans.append((turned + ([broken] if broken else []), bool(broken)))
        with selectors.DefaultSelector() as chosen:
            states = []
            for plan, ends in plans:
                wire = self.wire(server)
                wire.send(b"".join(request(path) for path, _ in plan))
                state = {"wire": wire, "expected": b"".join(reply for _, reply in plan), "got": bytearray(), "ends": ends, "ended": None}
                states.append(state)
                chosen.register(wire.socket, selectors.EVENT_READ, state)
            deadline = time.monotonic() + 120
            while chosen.get_map():
                self.assertLess(time.monotonic(), deadline, "not done: {}".format([(len(s["got"]), len(s["expected"])) for s in states]))
                for key, _ in chosen.select(1):
                    state = key.data
                    some = state["wire"].some()
                    if some:
                        state["got"] += some
                    else:
                        state["ended"] = "reset" if some is None else "fin"
                    if state["ended"] or (not state["ends"] and len(state["got"]) >= len(state["expected"])):
                        chosen.unregister(key.fileobj)
        for number, state in enumerate(states):
            got = state["wire"].blank(bytes(state["got"]))
            self.assertTrue(got == state["expected"], "connection {}: {} of {} bytes, {}".format(number, len(got), len(state["expected"]), state["ended"]))
            self.assertEqual(state["ended"] is not None, state["ends"], "connection {}".format(number))
        self.assertTrue(server.is_running())


class WithDatabase(PiecesTest):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE pieces LOGIN PASSWORD '{}'".format(cls.password))

    def serving(self, connections=4, **settings):
        return self.server(
            DB_PORT=self.database.port, DB_USER="pieces", DB_DATABASE="postgres", DB_PASSWORD=self.password, DB_WAIT_SECONDS=PATIENCE,
            DB_CONNECTIONS=connections, **settings,
        )

    def waiting_for_the_lock(self):
        return int(self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'pieces' AND wait_event_type = 'Lock'"))

    def assert_asks_on(self):
        last_question = lambda: self.database.ask("SELECT max(query_start) FROM pg_stat_activity WHERE usename = 'pieces'")
        asked = last_question()
        self.wait_until(lambda: last_question() > asked, "another question")

    def holding(self, number):
        return self.database.holding("SELECT pg_advisory_lock({})".format(number))

    def test_8_gives_rows_between_questions(self):
        server = self.serving()
        wire = self.wire(server)
        for path in (b"/rows", b"/rows-late"):
            with self.subTest(path=path):
                wire.send(request(path))
                self.assert_reply(wire, WHOLE_ROWS)
                self.assert_goes_on(wire)
        wire.send(request(b"/rows") + request(b"/rows-late") + request(b"/rows", b"HEAD") + request(b"/rows-late", b"HEAD"))
        self.assert_reply(wire, WHOLE_ROWS + WHOLE_ROWS + OPENED + OPENED)
        self.assert_goes_on(wire)
        wire = self.wire(server)
        wire.send(request(b"/rows", version=b"1.0"))
        self.assert_end(wire, head(b"200 OK", CLOSE) + b"".join(ROWS) + b"end\n")

    def test_8_gives_each_row_once_the_database_has_answered(self):
        server = self.serving()
        for path in (b"/rows", b"/rows-late"):
            with self.subTest(path=path):
                wire = self.wire(server)
                before = OPENED + chunks(*ROWS[:2])
                with self.holding(3):
                    wire.send(request(path) + request(b"/chunks"))
                    self.assert_reply(wire, before)
                    self.assertTrue(wire.quiet(0.5))
                    self.assert_answers(server)
                self.assert_reply(wire, WHOLE_ROWS[len(before):] + WHOLE_CHUNKS)

    def test_8_counts_the_limit_of_a_question_after_the_head_from_that_question(self):
        """@req REQ-RT-006"""
        server = self.serving()
        wire = self.wire(server)
        almost = 0.65 * LATE_SECONDS
        with self.holding(2):
            with self.holding(1):
                wire.send(request(b"/rows-late"))
                self.assert_reply(wire, OPENED)
                self.assertTrue(wire.quiet(almost))
            self.assert_reply(wire, chunks(ROWS[0]))
            self.assertTrue(wire.quiet(almost))
        self.assert_reply(wire, WHOLE_ROWS[len(OPENED + chunks(ROWS[0])):])
        self.assert_goes_on(wire)
        with self.holding(3):
            wire.send(request(b"/rows-late"))
            self.assert_reply(wire, OPENED + chunks(*ROWS[:2]))
            asked = time.monotonic()
            got, _ = wire.to_the_end()
            waited = time.monotonic() - asked
            self.assertEqual(got, b"")
            self.assertTrue(LATE_SECONDS - 1 < waited < LATE_SECONDS + SLACK, waited)
            self.assert_answers(server)

    def test_8_goes_on_when_the_database_stops_between_two_rows(self):
        server = self.serving()
        for path in (b"/rows", b"/rows-late"):
            with self.subTest(path=path):
                wire = self.wire(server)
                before = OPENED + chunks(*ROWS[:2])
                try:
                    with self.holding(3):
                        wire.send(request(path) + request(b"/chunks"))
                        self.assert_reply(wire, before)
                        self.wait_until(lambda: self.waiting_for_the_lock() == 1, "the question for row 3")
                        holder, waiter = (int(self.database.ask(
                            "SELECT pid FROM pg_locks WHERE locktype = 'advisory' AND {}".format(so))) for so in ("granted", "NOT granted"))
                        self.database.stop_with_one_last(holder, [waiter])
                        got, ended = wire.to_the_end()
                    print("\n{} with the database stopped after row 2: then {!r}, {}".format(path.decode(), got, ended))
                    self.assertEqual(got, b"")
                    other = self.wire(server)
                    other.send(request(b"/rows"))
                    self.assert_reply(other, UNAVAILABLE)
                    self.assert_goes_on(other)
                    late = self.wire(server)
                    late.send(request(b"/rows-late"))
                    got, ended = late.to_the_end()
                    print("/rows-late with the database down: {!r}, {}".format(got, ended))
                    self.assertEqual(got, OPENED)
                    self.assert_answers(server)
                finally:
                    if self.database.process.poll() is not None:
                        self.database.start()
                after = self.wire(server)
                after.send(request(b"/rows"))
                self.assert_reply(after, WHOLE_ROWS)

    def test_6_frees_what_a_client_of_rows_leaves(self):
        for by_reset in (False, True):
            for connections, leaving in ((1, 1), (1, 3), (2, 8)):
                with self.subTest(by_reset=by_reset, connections=connections, leaving=leaving):
                    server = self.serving(connections=connections)
                    with Wire(server.port) as warm:
                        warm.send(request(b"/rows"))
                        self.assert_reply(warm, WHOLE_ROWS)
                    self.wait_until(lambda: server.sockets() == 2, "one link and the listener")
                    before = descriptors(server)
                    with self.holding(3):
                        wires = [self.wire(server) for _ in range(leaving)]
                        wires[0].send(request(b"/rows"))
                        self.assert_reply(wires[0], OPENED + chunks(*ROWS[:2]))
                        for wire in wires[1:]:
                            wire.send(request(b"/rows"))
                        self.wait_until(lambda: self.waiting_for_the_lock() == min(connections, leaving), "the questions")
                        for wire in wires:
                            wire.leave(by_reset)
                        time.sleep(0.5)
                        held = descriptors(server), self.waiting_for_the_lock()
                        self.assert_answers(server)
                    time.sleep(0.5)
                    print("\n{} of /rows left by {} with {} link(s): descriptors {} before, {} and {} backends waiting while the lock was held, {} after".format(
                        leaving, "reset" if by_reset else "close", connections, before, held[0], held[1], descriptors(server)))
                    with Wire(server.port) as wire:
                        wire.send(request(b"/rows"))
                        self.assert_reply(wire, WHOLE_ROWS)
                    self.wait_until(lambda: server.sockets() <= 1 + connections, "the clients' sockets")
                    links = server.sockets() - 1
                    self.wait_until(lambda: descriptors(server) == before + links - 1, "{} descriptors, {} before, {} links".format(descriptors(server), before, links))
                    server.stop()

    def test_6_stops_a_silent_handler_whose_client_resets(self):
        """@req REQ-HTTP-010"""
        server = self.serving(connections=1)
        for pause in (0, 0.001, 0.003, 0.01, 0.03, 0.1, 0.3):
            for number in range(5):
                with self.subTest(pause=pause, number=number):
                    silent = self.wire(server)
                    silent.send(request(b"/silent"))
                    self.assert_reply(silent, OPENED)
                    time.sleep(pause)
                    silent.leave(by_reset=True)
                    left = time.monotonic()
                    other = self.wire(server)
                    other.send(request(b"/rows"))
                    self.assert_reply(other, WHOLE_ROWS)
                    self.assertLess(time.monotonic() - left, 5)
        self.assertEqual(self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'pieces' AND state LIKE 'idle in transaction%'").strip(), "0")

    def test_6_goes_on_with_a_silent_handler_whose_client_only_ends_its_input(self):
        """@req REQ-HTTP-010"""
        server = self.serving(connections=1)
        silent = self.wire(server)
        silent.send(request(b"/silent"))
        self.assert_reply(silent, OPENED)
        silent.socket.shutdown(socket.SHUT_WR)
        self.assertTrue(silent.quiet(2))
        self.assert_asks_on()
        self.assertTrue(silent.quiet())

    def test_6_stops_a_silent_handler_whose_client_ends_its_input_where_that_counts(self):
        """@req REQ-HTTP-010"""
        server = self.serving(connections=1, HALF_CLOSE=0)
        for unread in (b"", request(b"/nothing"), request(b"/nothing") * 100):
            for pause in (0, 0.003, 0.03, 0.3):
                for closes in (False, True):
                    with self.subTest(unread=len(unread), pause=pause, closes=closes):
                        silent = self.wire(server)
                        silent.send(request(b"/silent"))
                        self.assert_reply(silent, OPENED)
                        silent.send(unread)
                        time.sleep(pause)
                        left = time.monotonic()
                        if closes:
                            silent.leave(by_reset=False)
                        else:
                            silent.socket.shutdown(socket.SHUT_WR)
                            self.assert_end(silent, b"", how=("fin", "reset"))
                        other = self.wire(server)
                        other.send(request(b"/rows"))
                        self.assert_reply(other, WHOLE_ROWS)
                        self.assertLess(time.monotonic() - left, 5)
        self.assertEqual(self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'pieces' AND state LIKE 'idle in transaction%'").strip(), "0")

    def test_6_goes_on_with_a_silent_handler_whose_client_stays_where_an_end_counts(self):
        """@req REQ-HTTP-010"""
        server = self.serving(connections=1, HALF_CLOSE=0)
        silent = self.wire(server)
        silent.send(request(b"/silent"))
        self.assert_reply(silent, OPENED)
        self.assertTrue(silent.quiet(2))
        self.assert_asks_on()
        self.assertTrue(silent.quiet())

    def idle_in_transaction(self):
        return int(self.database.ask("SELECT count(*) FROM pg_stat_activity WHERE usename = 'pieces' AND state LIKE 'idle in transaction%'"))

    def stalled_in_transaction(self, server):
        wire = self.wire(server, receive_buffer=1 << 16)
        wire.send(request(b"/held-in-transaction"))
        self.wait_until(self.idle_in_transaction, "the transaction")
        return wire

    def test_6_breaks_off_in_a_transaction_for_a_client_that_takes_nothing(self):
        """@req REQ-HTTP-028"""
        server = self.serving(connections=1, ROOM_SECONDS=ROOM_LIMIT)
        for _ in range(2):
            began = time.monotonic()
            stalled = self.stalled_in_transaction(server)
            other = self.wire(server)
            other.send(request(b"/rows"))
            self.assert_reply(other, WHOLE_ROWS)
            waited = time.monotonic() - began
            print("\n/rows beside a client that takes nothing in a transaction: after {:.2f} s with a limit of {} s".format(waited, ROOM_LIMIT))
            self.assertGreater(waited, ROOM_LIMIT - 0.1)
            self.assertLess(waited, ROOM_LIMIT + 5)
            self.assertEqual(self.idle_in_transaction(), 0)
            got, _ = stalled.to_the_end()
            self.assertTrue(got and large_reply().startswith(got), "other bytes")
            self.assertLess(len(got), len(large_reply()))
            self.assert_goes_on(other)

    def test_6_goes_on_in_a_transaction_for_a_client_that_takes_some_in_time(self):
        """@req REQ-HTTP-028"""
        server = self.serving(connections=1, ROOM_SECONDS=ROOM_LIMIT)
        wire, expected = self.stalled_in_transaction(server), large_reply()
        began, got = time.monotonic(), bytearray()
        while time.monotonic() - began < 3 * ROOM_LIMIT:
            time.sleep(0.1)
            for _ in range(2):
                got += wire.some()
        while len(got) < len(expected):
            some = wire.some()
            self.assertTrue(some, "ended after {} of {} bytes".format(len(got), len(expected)))
            got += some
        self.assertTrue(wire.blank(bytes(got[:200])) == expected[:200] and got[200:] == expected[200:], "other bytes")
        self.assert_goes_on(wire)

    def test_6_waits_on_outside_a_transaction_and_without_a_limit(self):
        """@req REQ-HTTP-028"""
        for path, limit in ((b"/held", 1), (b"/held-in-transaction", 0)):
            with self.subTest(path=path):
                server = self.serving(connections=1, ROOM_SECONDS=limit)
                wire = self.wire(server, receive_buffer=1 << 16)
                wire.send(request(path))
                time.sleep(4)
                self.assertTrue(wire.exactly(large_reply()) == large_reply(), "other bytes")
                self.assert_goes_on(wire)

    def test_7_finishes_rows_when_told_to_stop(self):
        """A probe beyond the list."""
        server = self.serving()
        wire = self.wire(server)
        before = OPENED + chunks(*ROWS[:2])
        with self.holding(3):
            wire.send(request(b"/rows"))
            self.assert_reply(wire, before)
            server.process.send_signal(signal.SIGTERM)
            self.wait_until(lambda: not server.listens(), "the end of the listener")
        self.assert_end(wire, WHOLE_ROWS[len(before):])
        self.assertEqual(server.process.wait(PATIENCE), 0)

    def test_9_gives_pieces_on_16_connections(self):
        large = large_reply()
        for connections in (1, 4):
            with self.subTest(connections=connections):
                server = self.serving(connections=connections)
                pipeline = [(b"/chunks", WHOLE_CHUNKS), (b"/rows", WHOLE_ROWS), (b"/sized", WHOLE_SIZED), (b"/rows-late", WHOLE_ROWS), (b"/nothing", NOT_FOUND)] * 20
                self.at_once(server, pipeline, None, large)
                server.stop()

    at_once = WithoutDatabase.at_once


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
