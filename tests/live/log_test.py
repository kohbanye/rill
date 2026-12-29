#!/usr/bin/env python3
"""Tests the lines that a server writes about itself to standard error. Build //examples/configured first.

@req REQ-NFR-004
"""

import calendar
import errno
import fcntl
import json
import os
import resource
import select
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from client import CANNOT_LISTEN, MOST_WRONG_SECONDS, PATIENCE, ROOT, CleansUp, Response, Server, uninterrupted

CONFIGURED = ROOT / "bazel-bin/examples/configured/configured"
HELLO = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
ANSWER = Response(200, False, b"Hello, world!\n")
LAST_ANSWER = Response(200, True, b"Hello, world!\n")
WRONG_SETTING = 2
SMALL_PIPE = 4096
F_SETPIPE_SZ = 1031
MOST_DESCRIPTORS = 12
AT_ONCE = 0.5
LAST_WAIT = 1


class Reader:
    """Reads the lines of a server from a pipe, and checks what all of them have."""

    def __init__(self, file, since):
        self.file, self.rest, self.since = file, b"", since

    def line(self):
        deadline = time.monotonic() + PATIENCE
        while b"\n" not in self.rest:
            if not select.select([self.file], [], [], max(0, deadline - time.monotonic()))[0]:
                raise AssertionError("no line within {} s".format(PATIENCE))
            some = os.read(self.file, 65536)
            if not some:
                assert not self.rest, "a part of a line, {!r}".format(self.rest)
                return None
            self.rest += some
        line, _, self.rest = self.rest.partition(b"\n")
        return self.told_by(line)

    def told_by(self, line):
        told = json.loads(line)
        assert list(told)[:3] == ["time", "level", "msg"], told
        written = calendar.timegm(time.strptime(told.pop("time"), "%Y-%m-%dT%H:%M:%SZ"))
        assert self.since - MOST_WRONG_SECONDS <= written <= time.time() + MOST_WRONG_SECONDS, line
        return told

    def rest_of_lines(self):
        return list(iter(self.line, None))


def listening(server):
    return {"level": "INFO", "msg": "listening", "port": server.port}


def stopping(open_ones):
    return {"level": "INFO", "msg": "stopping", "open": open_ones}


def cut_short(why, open_ones):
    return {"level": "WARN", "msg": "stopped", "why": why, "open": open_ones}


ALL_DONE = {"level": "INFO", "msg": "stopped", "why": "all done"}
CANT_GO_ON = {"level": "ERROR", "msg": "stopped", "why": "can't go on"}


class LogTest(CleansUp):
    def setUp(self):
        self.begun = time.time()

    def pipe(self):
        reading, writing = os.pipe()
        self.addCleanup(self.close, reading)
        self.addCleanup(self.close, writing)
        return reading, writing

    @staticmethod
    def close(file):
        try:
            os.close(file)
        except OSError as error:
            if error.errno != errno.EBADF:
                raise

    def started(self, **settings):
        with uninterrupted():
            server = Server(CONFIGURED, **settings)
            self.addCleanup(server.stop)
        return server

    def logged(self, **settings):
        reading, writing = self.pipe()
        server = self.started(errors=writing, **dict({"LOG": "events"}, **settings))
        os.close(writing)
        return server, Reader(reading, self.begun)

    def connected(self, server):
        connection = server.connect()
        self.addCleanup(connection.socket.close)
        return connection

    def begins(self, reader, server):
        """Checks the first line. Before it comes one for each start that failed since another process took the port first."""
        line = reader.line()
        while line == CANT_GO_ON:
            line = reader.line()
        self.assertEqual(line, listening(server))

    def wait_until_asleep(self, server):
        """The server sleeps only in `epoll_wait`, before which it has asked once whether it can write."""
        deadline = time.monotonic() + PATIENCE
        while Path("/proc", str(server.process.pid), "stat").read_text().rpartition(")")[2].split()[0] != "S":
            self.assertLess(time.monotonic(), deadline, "the server doesn't wait")
            time.sleep(0.005)

    def stop(self, server, status=0):
        server.process.send_signal(signal.SIGTERM)
        self.assertEqual(server.process.wait(PATIENCE), status)

    def test_tells_when_it_listens_and_stops(self):
        server, reader = self.logged()
        self.begins(reader, server)
        client = self.connected(server)
        self.assertEqual(client.ask(HELLO), ANSWER)
        self.stop(server)
        self.assertEqual(reader.rest_of_lines(), [stopping(1), ALL_DONE])

    def test_writes_nothing_unless_told_to(self):
        for settings in ({}, {"LOG": "off"}):
            with self.subTest(settings=settings):
                reading, writing = self.pipe()
                server = self.started(errors=writing, **settings)
                os.close(writing)
                self.assertEqual(self.connected(server).ask(HELLO), ANSWER)
                self.stop(server)
                self.assertEqual(os.read(reading, 65536), b"")

    def test_tells_that_its_time_was_up(self):
        server, reader = self.logged(STOP_SECONDS=1)
        slow = self.connected(server)
        self.assertEqual(slow.ask(HELLO), ANSWER)
        slow.send(HELLO[:5])
        self.wait_for_input(server, slow)
        self.stop(server)
        self.begins(reader, server)
        self.assertEqual(reader.rest_of_lines(), [stopping(1), cut_short("time is up", 1)])

    def test_tells_of_a_second_signal(self):
        server, reader = self.logged()
        slow = self.connected(server)
        slow.send(HELLO[:5])
        self.wait_for_input(server, slow)
        server.process.send_signal(signal.SIGTERM)
        self.begins(reader, server)
        self.assertEqual(reader.line(), stopping(1))
        self.stop(server)
        self.assertEqual(reader.rest_of_lines(), [cut_short("second signal", 1)])

    def test_tells_that_it_cant_listen(self):
        first = self.started()
        reading, writing = self.pipe()
        environment = {"RILL_PORT": str(first.port), "RILL_LOG": "events"}
        ended = subprocess.run([CONFIGURED], env=environment, stderr=writing, timeout=PATIENCE)
        os.close(writing)
        self.assertEqual(ended.returncode, CANNOT_LISTEN)
        self.assertEqual(Reader(reading, self.begun).rest_of_lines(), [CANT_GO_ON])

    def test_tells_once_that_it_cant_accept(self):
        server, reader = self.logged(prepare=lambda: resource.setrlimit(resource.RLIMIT_NOFILE, (MOST_DESCRIPTORS, MOST_DESCRIPTORS)))
        self.begins(reader, server)
        clients = [self.connected(server) for _ in range(MOST_DESCRIPTORS)]
        self.assertEqual(reader.line(), {"level": "WARN", "msg": "can't accept", "errno": errno.EMFILE})
        self.assertEqual(clients[0].ask(HELLO), ANSWER)
        self.assertEqual(reader.rest, b"")
        self.assertFalse(select.select([reader.file], [], [], AT_ONCE)[0])

    def test_serves_without_a_standard_error(self):
        server = self.started(LOG="events", prepare=lambda: os.close(2))
        for _ in range(3):
            self.assertEqual(self.connected(server).ask(HELLO), ANSWER)
        self.stop(server)

    def test_waits_for_no_reader(self):
        """The pipe is full from the start and nobody reads it, so all that the lines may cost is the last wait."""
        reading, writing = self.pipe()
        fcntl.fcntl(writing, F_SETPIPE_SZ, SMALL_PIPE)
        os.write(writing, b"." * SMALL_PIPE)
        server = self.started(errors=writing, LOG="events")
        client = self.connected(server)
        for _ in range(20):
            asked = time.monotonic()
            self.assertEqual(client.ask(HELLO), ANSWER)
            self.assertLess(time.monotonic() - asked, AT_ONCE)
        client.socket.close()
        told = time.monotonic()
        self.stop(server)
        self.assertGreaterEqual(time.monotonic() - told, LAST_WAIT)
        self.assertLess(time.monotonic() - told, 5 * LAST_WAIT)
        self.assertEqual(os.read(reading, 2 * SMALL_PIPE), b"." * SMALL_PIPE)

    def test_writes_what_waited_once_there_is_room(self):
        reading, writing = self.pipe()
        fcntl.fcntl(writing, F_SETPIPE_SZ, SMALL_PIPE)
        os.write(writing, b"." * SMALL_PIPE)
        server = self.started(errors=writing, LOG="events")
        os.close(writing)
        self.assertEqual(self.connected(server).ask(HELLO), ANSWER)
        self.assertEqual(os.read(reading, SMALL_PIPE), b"." * SMALL_PIPE)
        self.begins(Reader(reading, self.begun), server)

    def test_goes_on_when_its_reader_goes_and_comes_back(self):
        """The line for the signal finds no reader. It isn't tried again before there is another, and both are written then."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "lines")
            os.mkfifo(path)
            reading = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            self.addCleanup(self.close, reading)
            writing = os.open(path, os.O_WRONLY)
            self.addCleanup(self.close, writing)
            server = self.started(errors=writing, LOG="events")
            os.close(writing)
            self.begins(Reader(reading, self.begun), server)
            os.close(reading)
            idle = self.connected(server)
            self.assertEqual(idle.ask(HELLO), ANSWER)
            slow = self.connected(server)
            slow.send(HELLO[:5])
            self.wait_for_input(server, slow)
            server.process.send_signal(signal.SIGTERM)
            deadline = time.monotonic() + PATIENCE
            while server.listens():
                self.assertLess(time.monotonic(), deadline, "the server still listens")
                time.sleep(0.005)
            self.wait_until_asleep(server)
            again = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
            self.addCleanup(self.close, again)
            reader = Reader(again, self.begun)
            idle.socket.close()
            slow.send(HELLO[5:10])
            self.wait_for_input(server, slow)
            time.sleep(AT_ONCE)
            self.assertRaises(BlockingIOError, os.read, again, 1)
            slow.send(HELLO[10:])
            self.assertEqual(slow.response(), LAST_ANSWER)
            slow.socket.close()
            self.assertEqual(server.process.wait(PATIENCE), 0)
            self.assertEqual(reader.rest_of_lines(), [stopping(2), ALL_DONE])

    def test_ends_in_order_without_its_reader(self):
        server, reader = self.logged()
        self.begins(reader, server)
        os.close(reader.file)
        self.assertEqual(self.connected(server).ask(HELLO), ANSWER)
        self.stop(server)

    def test_refuses_another_value(self):
        for value in ("requests", "on", "", "EVENTS", "events "):
            with self.subTest(value=value):
                ended = subprocess.run([CONFIGURED], env={"RILL_LOG": value}, stderr=subprocess.PIPE, timeout=PATIENCE)
                self.assertEqual((ended.returncode, ended.stderr), (WRONG_SETTING, b"RILL_LOG is neither events nor off\n"))

    def wait_for_input(self, server, connection):
        port, deadline = connection.socket.getsockname()[1], time.monotonic() + PATIENCE
        while server.held(port) != (0, 0):
            self.assertLess(time.monotonic(), deadline, "the server has not read what was sent")
            time.sleep(0.005)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
