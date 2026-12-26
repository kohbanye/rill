#!/usr/bin/env python3
"""Keeps a server busy for minutes or hours, and fails if a reply is wrong or late, or if descriptors or memory grow.
Build //tests/live/echo_server first, or //examples/notes for `--notes`, which needs PostgreSQL.

The load comes in rounds. After each one all clients leave, and the server is compared with itself: what it holds then does
not depend on the machine. It is one client process beside the server, so this says nothing of thousands of clients or of a
network.

@req REQ-REL-003
"""

import argparse
import contextlib
import json
import math
import os
import random
import secrets
import signal
import socket
import sys
import time
from collections import Counter
from pathlib import Path

from client import ROOT, BadResponse, Response, Server
from postgres import Postgres

ROUND_SECONDS = 10
WARM_UP = 2
LEAST_ROUNDS = WARM_UP + 8
CLIENTS = 16
SECONDS_BETWEEN_VISITS = 0.01
STALL_SECONDS = 8
SETTINGS = dict(HEAD_SECONDS=STALL_SECONDS, BODY_SECONDS=STALL_SECONDS, MAX_WAIT_SECONDS=60)
SECONDS_TO_LEAVE = 10
LATE = 1
MOST_LATE_ROUNDS = 3
LARGEST_BODY = 1 << 21
MOST_GROWTH = 2 * LARGEST_BODY // 1024
FAR_TOO_MUCH = 65536
BUCKETS = 40


class Failure(Exception):
    pass


def get(target):
    return b"GET %s HTTP/1.1\r\nHost: a\r\n\r\n" % target


def post(target, body):
    return b"POST %s HTTP/1.1\r\nHost: a\r\nContent-Type: application/json\r\nContent-Length: %d\r\n\r\n" % (target, len(body)) + body


def chunked(target, chunks):
    body = b"".join(b"%x\r\n%s\r\n" % (len(chunk), chunk) for chunk in chunks if chunk)
    return b"POST %s HTTP/1.1\r\nHost: a\r\nTransfer-Encoding: chunked\r\n\r\n" % target + body + b"0\r\n\r\n"


def refused(status):
    return Response(status, True, b"")


class Echo:
    """Each request has a target of its own, and the reply repeats it."""

    large = post(b"/large", bytes(LARGEST_BODY)), Response(200, False, b"POST /large\n" + bytes(LARGEST_BODY))
    unread = large[0]
    health = Response(200, False, b"GET /health\n")
    first = Response(200, False, b"GET /notes\n")

    def __init__(self, source):
        self.source = source
        self.asked = 0

    @contextlib.contextmanager
    def serving(self):
        server = Server(**SETTINGS)
        try:
            yield server
        finally:
            server.stop()

    def one(self):
        self.asked += 1
        target, kind = b"/%d" % self.asked, self.source.randrange(10)
        if kind < 7:
            return get(target), Response(200, False, b"GET %s\n" % target)
        body = self.source.randbytes(self.source.randrange(5000))
        cut = self.source.randrange(len(body) + 1)
        request = post(target, body) if kind % 2 else chunked(target, [body[:cut], body[cut:]])
        return request, Response(200, False, b"POST %s\n" % target + body)

    def requests(self):
        """What a client sends at once, and the replies in their order."""
        return [self.one() for _ in range(self.source.choice([1, 1, 1, 4]))]

    def is_right(self, response, wanted):
        return response == wanted

    def end_turn(self):
        pass

    def end(self):
        pass


class Notes:
    """Lists have all notes of earlier turns, and no others than those and the ones of this turn."""

    large = post(b"/large", bytes(LARGEST_BODY)), Response(404, False, b"")
    unread = get(b"/notes") * 2000
    health = Response(200, False, b"")
    first = Response(200, False, b"[]")

    def __init__(self, source):
        self.source = source
        self.asked = 0
        self.kept, self.sent = set(), set()

    @contextlib.contextmanager
    def serving(self):
        self.database = Postgres()
        try:
            password = secrets.token_hex(16)
            self.database.ask(
                "CREATE ROLE notes LOGIN PASSWORD '{}'".format(password), "CREATE TABLE note (text text NOT NULL)",
                "GRANT SELECT, INSERT ON note TO notes",
            )
            server = Server(
                ROOT / "bazel-bin/examples/notes/notes", DB_PORT=self.database.port, DB_USER="notes", DB_DATABASE="postgres",
                DB_PASSWORD=password, **SETTINGS,
            )
            try:
                yield server
            finally:
                server.stop()
        finally:
            self.database.remove()

    def requests(self):
        self.asked += 1
        if self.source.randrange(4):
            return [(get(b"/notes"), None)]
        text = "{} {}".format(self.asked, "x" * self.source.randrange(900))
        self.sent.add(text)
        return [(post(b"/notes", json.dumps({"text": text}).encode()), Response(204, False, b""))]

    def is_right(self, response, wanted):
        if wanted:
            return response == wanted
        if (response.status, response.closes) != (200, False):
            return False
        listed = [note["text"] for note in json.loads(response.body)]
        return len(listed) == len(set(listed)) and self.kept <= set(listed) <= self.kept | self.sent

    def end_turn(self):
        self.kept |= self.sent
        self.sent = set()
        if len(self.kept) > 100 - 2 * CLIENTS:
            self.end()

    def end(self):
        """Nothing that was answered with 204 may be missing in the table, which is empty afterwards."""
        gone = self.database.ask("WITH gone AS (DELETE FROM note RETURNING text) SELECT coalesce(json_agg(text), '[]') FROM gone")
        if sorted(json.loads(gone)) != sorted(self.kept):
            raise Failure("{} notes in the table, and {} were added".format(len(json.loads(gone)), len(self.kept)))
        self.kept = set()


def descriptors(server):
    return len(os.listdir("/proc/{}/fd".format(server.process.pid)))


def resident(server):
    """KiB of memory."""
    for line in Path("/proc/{}/status".format(server.process.pid)).read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise Failure("the server ended")


class Times:
    """How many replies took how long, to a sixteenth or so, in as little memory after hours as after minutes."""

    def __init__(self):
        self.counts = Counter()
        self.longest = 0

    def add(self, seconds):
        self.counts[math.floor(BUCKETS * math.log10(max(seconds, 1e-6)))] += 1
        self.longest = max(self.longest, seconds)

    def within(self, share):
        """The time in which this share of the replies came."""
        left = share * sum(self.counts.values())
        for bucket, count in sorted(self.counts.items()):
            left -= count
            if left <= 0:
                return min(self.longest, 10 ** ((bucket + 1) / BUCKETS))
        return self.longest

    def __str__(self):
        parts = [("p50", self.within(0.5)), ("p99", self.within(0.99)), ("p99.9", self.within(0.999)), ("longest", self.longest)]
        return ", ".join("{} {:.2f} ms".format(name, 1000 * seconds) for name, seconds in parts)


def check(found, wanted):
    if found != wanted:
        raise Failure("{} instead of {}".format(str(found)[:300], str(wanted)[:300]))


def check_ended(connection):
    check(connection.rest(most=1, ends_after=0), [])


def visit(server, load, source):
    """A client that comes for a moment. Some are wrong, and some leave in the middle. Only one of them sends a large body at a
    time, so that the most that the server needs at once is about the same in every round."""
    kind = source.randrange(6)
    if kind == 0:
        with server.connect() as connection:
            check(connection.ask(get(b"/health")), load.health)
            check_ended(connection)
    elif kind == 1:
        check(server.exchange(b"GET /\r\n\r\n", most=1, ends_after=None), [refused(400)])
    elif kind == 2:
        check(server.exchange(post(b"/", bytes(LARGEST_BODY + 1))[: -LARGEST_BODY - 1], most=1, ends_after=None), [refused(413)])
    elif kind == 3:
        whole = post(b"/notes", b"12345")
        check(server.exchange(whole[: source.randrange(1, len(whole))], most=1), [])
    elif kind == 4:
        request, wanted = load.large
        check(server.exchange(request, most=1, ends_after=1), [wanted])
    else:
        with server.connect() as connection:
            connection.send(get(b"/notes") * source.randrange(1, 50))


def turn(connections, load, times):
    """Every client asks before the first one reads. Returns how long the slowest reply took."""
    asked, longest = [], 0
    for connection in connections:
        requests = load.requests()
        connection.refuse_early_answers()
        started = time.monotonic()
        connection.send(b"".join(request for request, _ in requests))
        asked.append((connection, started, [wanted for _, wanted in requests]))
    for connection, started, answers in asked:
        for wanted in answers:
            response = connection.response()
            passed = time.monotonic() - started
            if response is None or not load.is_right(response, wanted):
                raise Failure("{} instead of {}".format(str(response)[:300], str(wanted)[:300]))
            times.add(passed)
            longest = max(longest, passed)
    load.end_turn()
    return longest


def round_of(server, load, source, times):
    """Clients that stay, some that visit and some that stall. Returns how long the slowest reply took."""
    ends = time.monotonic() + ROUND_SECONDS
    next_visit = longest = 0
    stalled = [server.connect() for _ in range(3)]
    connections = [server.connect() for _ in range(CLIENTS)]
    try:
        for connection, start in zip(stalled, (b"GET / HT", post(b"/", b"12345")[:-1], load.unread)):
            connection.socket.settimeout(1 if start is load.unread else connection.socket.gettimeout())
            with contextlib.suppress(socket.timeout):
                connection.send(start)
        while time.monotonic() < ends:
            longest = max(longest, turn(connections, load, times))
            if time.monotonic() >= next_visit:
                started = time.monotonic()
                visit(server, load, source)
                passed = time.monotonic() - started
                times.add(passed)
                longest = max(longest, passed)
                next_visit = time.monotonic() + SECONDS_BETWEEN_VISITS
        for connection in connections:
            check_ended(connection)
        for connection in stalled[:2]:
            check(connection.rest(most=1), [refused(408)])
    finally:
        for connection in stalled + connections:
            connection.socket.close()
    return longest


def wait_for_descriptors(server, before):
    deadline = time.monotonic() + SECONDS_TO_LEAVE
    while descriptors(server) > before:
        if time.monotonic() > deadline:
            raise Failure("{} descriptors are open without clients, and {} at the start".format(descriptors(server), before))
        time.sleep(0.05)


def check_growth(memory):
    """The most that it held in the last quarter of the rounds, against the first quarter after the warm-up. A server keeps the memory
    that it needed at once, and that grows by a largest body in the round, early or late, in which two of them first meet."""
    steady = memory[WARM_UP:]
    quarter = len(steady) // 4
    before, after = max(steady[:quarter]), max(steady[-quarter:])
    if after - before > MOST_GROWTH:
        raise Failure("memory grew from {} to {} KiB".format(before, after))


def soak(server, load, source, rounds, times):
    with server.connect() as connection:
        check(connection.ask(get(b"/notes")), load.first)
        check_ended(connection)
    before, memory, late = descriptors(server), [], 0
    for number in range(1, rounds + 1):
        longest = round_of(server, load, source, times)
        wait_for_descriptors(server, before)
        memory.append(resident(server))
        if memory[-1] - memory[0] > FAR_TOO_MUCH:
            raise Failure("memory grew from {} to {} KiB".format(memory[0], memory[-1]))
        late = late + 1 if longest > LATE else 0
        if late == MOST_LATE_ROUNDS:
            raise Failure("a client waited longer than {} s in each of the last {} rounds".format(LATE, late))
        if number % 6 == 0 or number == rounds:
            print("round {} of {}: {} KiB, {} descriptors, {}".format(number, rounds, memory[-1], before, times), flush=True)
    load.end()
    check_growth(memory)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=3)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--notes", action="store_true", help="examples/notes with PostgreSQL instead of the echo server")
    arguments = parser.parse_args()
    rounds = round(arguments.minutes * 60 / ROUND_SECONDS)
    if rounds < LEAST_ROUNDS:
        parser.error("at least {:.1f} minutes".format(LEAST_ROUNDS * ROUND_SECONDS / 60))
    source = random.Random(arguments.seed)
    load, times = (Notes if arguments.notes else Echo)(source), Times()
    with load.serving() as server:
        try:
            soak(server, load, source, rounds, times)
            if not server.is_running():
                raise Failure("the server ended")
        except (Failure, OSError, BadResponse) as error:
            state = "" if server.is_running() else ", and the server has ended"
            print("seed {}, after {} requests: {!r}{}".format(arguments.seed, load.asked, error, state))
            return 1
    print("seed {}: {} requests answered, {}".format(arguments.seed, load.asked, times))
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, signal.default_int_handler)
    sys.exit(main())
