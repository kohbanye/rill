"""A process of a server, by default `tests/live/echo_server`, and a client that sends it any bytes and reads its responses
strictly."""

import calendar
import contextlib
import errno
import functools
import os
import re
import select
import signal
import socket
import subprocess
import sys
import threading
import time
import unittest
from collections import namedtuple
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "bazel-bin/tests/live/echo_server/echo_server"
CANNOT_LISTEN = 1
PATIENCE = 60
LONGEST_CONNECTION = 180
ESTABLISHED = "01"
MOST_WRONG_SECONDS = 3
MOST_UNREAD = 1 << 24
GONE = (errno.EPIPE, errno.ECONNRESET, errno.ENOTCONN)
STATUS_LINE = re.compile(rb"HTTP/1\.1 (\d{3}) [\t \x21-\x7e]*")
FIELD = re.compile(rb"([!#$%&'*+\-.^_`|~0-9A-Za-z]+):[\t ]*((?:[\x21-\x7e](?:[\t \x21-\x7e]*[\x21-\x7e])?)?)[\t ]*")
DATE = "%a, %d %b %Y %H:%M:%S GMT"

Response = namedtuple("Response", "status closes body")


@contextlib.contextmanager
def uninterrupted():
    """Puts SIGINT, SIGTERM and SIGHUP off to the end, so that they can't leave a cleanup half done."""
    if threading.current_thread() is not threading.main_thread():
        yield
        return
    came = []
    before = {number: signal.signal(number, lambda *it: came.append(it[0])) for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)
        for number in came[:1]:
            signal.raise_signal(number)


class BadResponse(Exception):
    pass


class Reset(BadResponse):
    """The server may leave input unread after a response that closes, and only then may a reset follow."""


DATED = re.compile(rb"\r\ndate:[\t ]*([^\r]*?)[\t ]*\r", re.I)


def is_date(value):
    try:
        return datetime.strptime(value, DATE).strftime(DATE) == value
    except ValueError:
        return False


@functools.lru_cache(maxsize=16)
def seconds_of(date):
    return calendar.timegm(time.strptime(date, DATE))


def check_date(date, since, until):
    """Refuses the Date of a reply that was made between the two times, unless it says so, give or take `MOST_WRONG_SECONDS`."""
    if not since - MOST_WRONG_SECONDS <= seconds_of(date) <= until + MOST_WRONG_SECONDS:
        came = time.strftime(DATE, time.gmtime(until))
        raise BadResponse("dated {}, but it was made in the last {:.1f} s before {}".format(date, until - since, came))


def first_response(written, method):
    """The first response in `written`, to a request with this method, and its size; or None if it is not whole."""
    end = written.find(b"\r\n\r\n")
    if end < 0:
        return None
    line, *lines = bytes(written[:end]).split(b"\r\n")
    status = STATUS_LINE.fullmatch(line)
    fields = [FIELD.fullmatch(line) for line in lines]
    if not status or not all(fields):
        raise BadResponse("malformed head {!r}".format(bytes(written[:end])))
    named = {}
    for field in fields:
        named.setdefault(field[1].lower(), []).append(field[2])
    if any(len(values) > 1 for values in named.values()) or {b"transfer-encoding", b"upgrade"} & set(named):
        raise BadResponse("fields that the server never writes {!r}".format(lines))
    connection = named.get(b"connection", [b"keep-alive"])[0]
    if connection not in (b"close", b"keep-alive"):
        raise BadResponse("a Connection that the server never writes {!r}".format(lines))
    if b"date" in named and not is_date(named[b"date"][0].decode()):
        raise BadResponse("malformed Date {!r}".format(lines))
    status, size, stated = int(status[1]), end + 4, named.get(b"content-length", [None])[0]
    if (b"date" in named) != (status != 100):
        raise BadResponse("a Date that is missing, or on an interim response {!r}".format(lines))
    is_empty = status in (100, 204)
    if status not in (100, 200, 204) and not 400 <= status <= 599:
        raise BadResponse("unexpected status {}".format(status))
    if stated is not None and (is_empty or not re.fullmatch(rb"\d{1,9}", stated)):
        raise BadResponse("unusable Content-Length {!r}".format(lines))
    if stated is not None and (status, method, int(stated)) == (200, b"HEAD", 0):
        raise BadResponse("a length for content that the application may have left out {!r}".format(lines))
    if stated is None and not is_empty and method != b"HEAD":
        raise BadResponse("no Content-Length {!r}".format(lines))
    length = 0 if is_empty or method == b"HEAD" else int(stated)
    if len(written) < size + length:
        return None
    return Response(status, connection == b"close", bytes(written[size : size + length])), size + length


class Connection:
    def __init__(self, port):
        self.socket = socket.create_connection(("127.0.0.1", port), timeout=PATIENCE)
        self.socket.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.received = bytearray()
        self.deadline = time.monotonic() + LONGEST_CONNECTION
        self.was_reset = False
        self.opened, self.date = time.time(), None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.socket.close()

    def send(self, data):
        self.socket.sendall(data)

    def response(self, method=b"GET"):
        """The next response, which may be an interim one, or None if the server has closed the connection."""
        while True:
            found = first_response(self.received, method)
            if found:
                dated = DATED.search(self.received, 0, self.received.find(b"\r\n\r\n") + 2)
                if dated:
                    self.date = dated[1].decode()
                    check_date(self.date, self.opened, time.time())
                del self.received[: found[1]]
                return found[0]
            if len(self.received) > MOST_UNREAD or time.monotonic() > self.deadline:
                raise BadResponse("no end: {!r}".format(bytes(self.received[:200])))
            try:
                some = self.socket.recv(65536)
            except ConnectionResetError:
                raise Reset("reset after {!r}".format(bytes(self.received[:200])))
            if not some:
                if self.received:
                    raise BadResponse("cut off: {!r}".format(bytes(self.received[:200])))
                return None
            self.received += some

    def refuse_early_answers(self):
        arrived = select.poll()
        arrived.register(self.socket, select.POLLIN)
        if any(events == select.POLLIN for _, events in arrived.poll(0)):
            self.received += self.socket.recv(65536)
        if self.received:
            raise BadResponse("before its request: {!r}".format(bytes(self.received[:200])))

    def ask(self, request, method=b"GET"):
        self.refuse_early_answers()
        self.send(request)
        return self.response(method)

    def end(self):
        """The responses that come although no more were asked for."""
        return self.rest(ends_after=0)

    def rest(self, methods=(), most=10000, ends_after=None, then=b""):
        """All responses up to the end, where `methods` are those of the first requests. The client ends its input once it has
        read as many responses as `ends_after`, or if it has one more request, `then`, after the response to that."""
        methods, found = iter(methods), []
        method = next(methods, b"GET")
        while True:
            if len(found) == ends_after:
                try:
                    if then:
                        self.refuse_early_answers()
                        self.send(then)
                        ends_after, then = ends_after + 1, b""
                    else:
                        self.socket.shutdown(socket.SHUT_WR)
                except OSError as error:
                    if error.errno not in GONE:
                        raise
                    self.was_reset = True
            try:
                response = self.response(method)
            except Reset:
                if self.received:
                    raise
                self.was_reset, response = True, None
            if response is None:
                if self.was_reset and not (found and found[-1].closes):
                    raise Reset("reset after {}".format(found[-1:]))
                return found
            if found and found[-1].closes:
                raise BadResponse("{} after a response that closes".format(response))
            found.append(response)
            if len(found) > most:
                raise BadResponse("more than {} responses, first {}".format(most, found[:5]))
            if response.status != 100:
                method = next(methods, b"GET")


class CleansUp(unittest.TestCase):
    """Cleans up after an interrupted test too, which unittest itself doesn't."""

    def run(self, result=None):
        try:
            return super().run(result)
        finally:
            self.doCleanups()

    def doCleanups(self):
        with uninterrupted():
            return super().doCleanups()


class Server:
    def __init__(self, program=SERVER, port=None, errors=None, prepare=None, **settings):
        self.errors, self.prepare = errors, prepare
        self.program = program
        self.wanted_port = port
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}
        self.environment.update({"RILL_" + name: str(value) for name, value in settings.items()})
        for _ in range(5):
            if self.starts():
                return
        raise RuntimeError("the server can't listen, status {}".format(CANNOT_LISTEN))

    def starts(self):
        """Starts the server on the port that was asked for, or on one that was free, which another process may take first."""
        if self.wanted_port:
            self.port = self.wanted_port
        else:
            with socket.create_server(("127.0.0.1", 0)) as probe:
                self.port = probe.getsockname()[1]
        environment = dict(self.environment, RILL_PORT=str(self.port))
        self.process = subprocess.Popen([self.program], env=environment, stdin=subprocess.DEVNULL, stderr=self.errors, preexec_fn=self.prepare)
        deadline = time.monotonic() + PATIENCE
        try:
            while self.is_running() and time.monotonic() < deadline:
                if self.listens():
                    return True
                time.sleep(0.01)
        except BaseException:
            self.stop()
            raise
        status = self.process.poll()
        self.stop()
        if status != CANNOT_LISTEN:
            raise RuntimeError("the server does not listen, status {}".format(status))
        print("the server did not listen on port {}, status {}".format(self.port, status), file=sys.stderr)
        return False

    def unsent_to(self, connection):
        """How many bytes to a client the kernel holds because the client has no room for them."""
        ports = ":{:04X}".format(self.port), ":{:04X}".format(connection.socket.getsockname()[1])
        for row in map(str.split, Path("/proc/net/tcp").read_text().splitlines()[1:]):
            if row[1].endswith(ports[0]) and row[2].endswith(ports[1]):
                return int(row[4].split(":")[0], 16)
        return 0

    def held(self, port):
        """How many bytes the kernel holds of what the server wrote to the client with this port, and of what that sent. None once
        the server has ended the connection, or has lost it."""
        queues = {}
        for row in map(str.split, Path("/proc/net/tcp").read_text().splitlines()[1:]):
            if row[3] == ESTABLISHED:
                queues[tuple(int(address.split(":")[1], 16) for address in row[1:3])] = [int(size, 16) for size in row[4].split(":")]
        if (self.port, port) not in queues or (port, self.port) not in queues:
            return None
        (unsent, unread), (unsent_input, unread_answers) = queues[self.port, port], queues[port, self.port]
        return unsent + unread_answers, unsent_input + unread

    def listens(self):
        """Whether the socket that listens on the port is the server's own."""
        rows = [row.split() for row in Path("/proc/net/tcp").read_text().splitlines()[1:]]
        address = "0100007F:{:04X}".format(self.port)
        listening = {"socket:[{}]".format(row[9]) for row in rows if row[1] == address and row[3] == "0A"}
        try:
            return any(os.readlink(file) in listening for file in Path("/proc", str(self.process.pid), "fd").iterdir())
        except (FileNotFoundError, PermissionError):
            return False

    def sockets(self):
        """How many sockets the server has, with the one that listens."""
        count = 0
        for file in Path("/proc", str(self.process.pid), "fd").iterdir():
            with contextlib.suppress(FileNotFoundError):
                count += os.readlink(file).startswith("socket:")
        return count

    def waiting_sockets(self):
        """The descriptors of the server's sockets whose calls wait."""
        process = Path("/proc", str(self.process.pid))
        waiting = []
        for file in (process / "fd").iterdir():
            with contextlib.suppress(FileNotFoundError):
                if os.readlink(file).startswith("socket:"):
                    flags = re.search(r"^flags:\s*(\d+)$", (process / "fdinfo" / file.name).read_text(), re.M)
                    if not int(flags[1], 8) & os.O_NONBLOCK:
                        waiting.append(file.name)
        return waiting

    def connect(self):
        return Connection(self.port)

    def is_running(self):
        return self.process.poll() is None

    def stop(self):
        """Whether the server ran until now, and did not end by itself."""
        with uninterrupted():
            was_running = self.is_running()
            self.process.kill()
            return self.process.wait() == -signal.SIGKILL and was_running

    def ends_well(self):
        """Whether the server still answered a new client, and ran until it was stopped."""
        try:
            answers = self.exchange(b"GET / HTTP/1.1\r\nHost: a\r\n\r\n") == [Response(200, False, b"GET /\n")]
        except (OSError, BadResponse):
            answers = False
        finally:
            ran = self.stop()
        return ran and answers

    def exchange(self, *pieces, methods=(), most=10000, pause=0.0, ends_after=0, then=b""):
        """The responses to the pieces, until the server closes the connection."""
        with self.connect() as connection:
            try:
                for piece in pieces:
                    connection.send(piece)
                    if pause:
                        time.sleep(pause)
            except OSError as error:
                if error.errno not in GONE:
                    raise
                connection.was_reset = True
            return connection.rest(methods, most, ends_after, then)
