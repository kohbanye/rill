#!/usr/bin/env python3
"""Keeps a server busy for minutes or hours, and fails if a reply is wrong, wrongly dated or late, or if descriptors or memory grow.
Build //tests/live/echo_server first, or //examples/notes for `--notes`, which needs PostgreSQL.

The load comes in rounds. After each one all clients leave, and the server is compared with itself: what it holds then does
not depend on the machine. It is one client process beside the server, so this says nothing of thousands of clients or of a
network.

@req REQ-REL-003, REQ-HTTP-020
"""

import argparse
import contextlib
import json
import math
import os
import random
import secrets
import select
import signal
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from client import PATIENCE, ROOT, BadResponse, Response, Server, check_date
from postgres import Postgres

ROUND_SECONDS = 10
WARM_UP = 2
LEAST_ROUNDS = WARM_UP + 8
CLIENTS = 16
MOST_NOTES = 100 - CLIENTS
SECONDS_BETWEEN_VISITS = 0.01
STALL_SECONDS = 8
SECONDS_TO_REFUSE = 10
SECONDS_TO_FILL = 30
SETTINGS = dict(HEAD_SECONDS=STALL_SECONDS, BODY_SECONDS=STALL_SECONDS, MAX_WAIT_SECONDS=60)
SECONDS_TO_LEAVE = 10
DATABASE_CONNECTIONS = 8
LEAST_SHARE_ADDED = 0.1
ROUNDS_BETWEEN_LOSSES = 6
SECONDS_TO_RECOVER = 10
LATE = 1
MOST_LATE_ROUNDS = 3
LARGEST_BODY = 1 << 21
MOST_GROWTH = 2 * LARGEST_BODY // 1024
FAR_TOO_MUCH = 65536
BUCKETS = 40
SESSIONS = "SELECT pid, coalesce(wait_event_type = 'Lock', false) FROM pg_stat_activity WHERE usename = 'notes'"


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
    connections, database_port = 0, None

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

    def last_logged(self):
        return ""

    def lose_database(self, is_restart):
        pass

    def is_losing(self):
        return False

    def begin_turn(self):
        pass

    def all_have_asked(self):
        pass

    def end(self, losses):
        pass

    def __str__(self):
        return "{} requests answered".format(self.asked)


class Notes:
    """Lists have all notes of earlier turns, and no others than those and the ones of this turn. Of two lists of a turn, one was
    made first, so the other has all that is in it.

    With several connections, the database may refuse to add a note while others are added. Then the note is in no list. One that is
    added alone is never refused, nor is any with one connection.

    Now and then the database ends all connections of the server, and once it restarts. Until the server has recovered, any request
    may be refused, and a note that was refused then may be in the table even so."""

    large = post(b"/large", bytes(LARGEST_BODY)), Response(404, False, b"")
    unread = get(b"/health") * 2000
    health = Response(200, False, b"")
    first = Response(200, False, b"[]")

    def __init__(self, source, connections):
        self.source = source
        self.connections = connections
        self.asked = self.added = self.added_then = self.refused = self.lost = self.losses = self.interrupted = 0
        self.kept, self.sent, self.unadded, self.unsure, self.lists = set(), set(), set(), set(), []
        self.is_lost, self.was_added, self.was_refused, self.loss, self.leaves_at = False, False, False, None, None
        self.held, self.asking = contextlib.ExitStack(), contextlib.ExitStack()

    @contextlib.contextmanager
    def serving(self):
        self.database = Postgres()
        self.database_port = int(self.database.port)
        try:
            password = secrets.token_hex(16)
            self.database.ask(
                "CREATE ROLE notes LOGIN PASSWORD '{}'".format(password), "CREATE TABLE note (text text NOT NULL)",
                "GRANT SELECT, INSERT ON note TO notes",
            )
            server = Server(
                ROOT / "bazel-bin/examples/notes/notes", DB_PORT=self.database.port, DB_USER="notes", DB_DATABASE="postgres",
                DB_PASSWORD=password, DB_CONNECTIONS=self.connections, **SETTINGS,
            )
            try:
                with ThreadPoolExecutor(1) as self.other:
                    yield server
            finally:
                server.stop()
        finally:
            self.held.close()
            self.asking.close()
            self.database.remove()

    def last_logged(self):
        return "\nThe database logged at last:\n" + self.database.last_logged(20000)

    def lose_database(self, is_restart):
        """Has the database leave the server in a second or so."""
        self.is_restart, self.leaves_at = is_restart, time.monotonic() + 1

    def is_losing(self):
        return self.leaves_at is not None

    def begin_turn(self):
        self.is_after_loss = self.loss is not None and self.loss.done()
        if self.is_after_loss:
            self.loss.result()
            if self.unsure:
                self.settle()

    def prepare_loss(self):
        """Empties the table, and keeps notes waiting in it. The database leaves once all clients have asked again. The session that
        ends the others stays open until the server has recovered, so that the time to close it is not taken for the server's."""
        self.empty()
        self.owner = self.asking.enter_context(self.database.session())
        self.held.enter_context(self.database.holding("LOCK TABLE note IN SHARE MODE"))
        self.is_lost = True

    def all_have_asked(self):
        if self.is_lost and not self.loss:
            self.losses += 1
            self.loss = self.other.submit(self.leave)

    def leave(self):
        """Ends the sessions of the server while notes wait to be added in them. Returns when the database could be used again."""
        adding, others = self.sessions()
        if self.is_restart:
            self.interrupted += len(adding)
            self.database.stop()
            self.held.close()
            self.database.start()
        else:
            surely = (len(adding) + 1) // 2
            self.interrupted += surely
            end_sessions(self.owner, adding[:surely])
            self.held.close()
            end_sessions(self.owner, adding[surely:] + others)
        return time.monotonic()

    def sessions(self):
        """Those in which a note waits to be added, of which there is at least one, and the others."""
        deadline = time.monotonic() + PATIENCE
        while True:
            found = {True: [], False: []}
            for line in self.owner.ask(SESSIONS).split():
                session, is_adding = line.split("|")
                found[is_adding == "t"].append(int(session))
            if found[True]:
                return found[True], found[False]
            if time.monotonic() > deadline:
                raise Failure("no note waits to be added")

    def recover(self, turn_ended):
        """Ends the time in which any request may be refused with the first turn that began after the loss, in which a note was added
        and no list was refused."""
        came_back = self.loss.result()
        if turn_ended > came_back + SECONDS_TO_RECOVER:
            raise Failure("not all is served again within {} s after the database came back".format(SECONDS_TO_RECOVER))
        if self.is_after_loss and self.lists and self.was_added and not self.was_refused:
            self.is_lost, self.loss, self.leaves_at = False, None, None
            self.asking.close()

    def requests(self):
        self.asked += 1
        is_first = self.is_lost and not self.loss and not self.sent
        is_list = not is_first and self.source.randrange(2 if self.is_lost else 4)
        if is_list or len(self.kept | self.unsure | self.sent) >= MOST_NOTES:
            return [(get(b"/notes"), None)]
        text = "{} {}".format(self.asked, "x" * self.source.randrange(900))
        self.sent.add(text)
        return [(post(b"/notes", json.dumps({"text": text}).encode()), text)]

    def is_right(self, response, wanted):
        if wanted is not None:
            return self.is_right_for_new(response, wanted)
        if self.is_lost and response == Response(503, False, b""):
            self.lost += 1
            self.was_refused = True
            return True
        if (response.status, response.closes) != (200, False):
            return False
        try:
            notes = json.loads(response.body.decode(), object_pairs_hook=tuple)
        except ValueError:
            return False
        if not isinstance(notes, list) or any(not isinstance(note, tuple) or [name for name, _ in note] != ["text"] for note in notes):
            return False
        listed = {text for ((_, text),) in notes}
        self.lists.append(listed)
        return len(listed) == len(notes) and self.kept <= listed <= self.kept | self.sent | self.unsure

    def is_right_for_new(self, response, text):
        if response == Response(204, False, b""):
            self.added += 1
            self.added_then += self.is_lost
            self.was_added = True
            return True
        if self.is_lost and response == Response(503, False, b""):
            self.lost += 1
            self.unsure.add(text)
            return True
        self.refused += 1
        self.unadded.add(text)
        return response == Response(503, False, b"") and self.connections > 1 and len(self.sent) > 1

    def end_turn(self):
        turn_ended, lists = time.monotonic(), sorted(self.lists, key=len)
        if not all(earlier <= later for earlier, later in zip(lists, lists[1:])):
            raise Failure("two lists of a turn each have a note that the other doesn't")
        if any(listed & self.unadded for listed in lists):
            raise Failure("a list has a note that the server refused to add")
        seen = self.unsure & lists[-1] if lists else set()
        self.unsure -= seen
        self.kept |= self.sent - self.unadded - self.unsure | seen
        is_back = self.loss and self.loss.done()
        if is_back:
            self.loss.result()
            self.settle()
            self.recover(turn_ended)
        self.sent, self.unadded, self.lists, self.was_added, self.was_refused = set(), set(), [], False, False
        if self.is_losing() and not self.is_lost and time.monotonic() > self.leaves_at:
            self.prepare_loss()
        elif len(self.kept) > MOST_NOTES - CLIENTS and (is_back or not self.is_lost):
            self.empty()

    def end(self, losses):
        self.empty()
        if self.losses != losses:
            raise Failure("the database was lost {} times instead of {}".format(self.losses, losses))
        added = self.added - self.added_then
        if added < LEAST_SHARE_ADDED * (added + self.refused):
            raise Failure("only {} notes were added, and {} were refused, while the database was there".format(added, self.refused))

    def __str__(self):
        text = (
            "{} requests answered, {} notes added, {} refused, "
            "database lost {} times with {} notes on their way, {} more requests refused then"
        )
        return text.format(self.asked, self.added, self.refused, self.losses, self.interrupted, self.lost)

    def table(self, notes):
        """Nothing that was answered with 204 may be missing in it, and nothing else may be there but what was refused while the database
        was lost."""
        texts = json.loads(self.database.ask("WITH found AS ({}) SELECT coalesce(json_agg(text), '[]') FROM found".format(notes)))
        if len(set(texts)) != len(texts) or not self.kept <= set(texts) <= self.kept | self.unsure:
            raise Failure("{} notes in the table, and {} were added".format(len(texts), len(self.kept)))
        return set(texts)

    def settle(self):
        """Once the sessions have ended, the table says which of the refused notes were added. All later lists must have those."""
        self.kept, self.unsure = self.table("SELECT text FROM note"), set()

    def empty(self):
        self.table("DELETE FROM note RETURNING text")
        self.kept, self.unsure = set(), set()


def end_sessions(owner, sessions):
    """Returns once they have ended."""
    these = "FROM pg_stat_activity WHERE usename = 'notes' AND pid = ANY ('{{{}}}')".format(",".join(map(str, sessions)))
    owner.ask("SELECT pg_terminate_backend(pid) " + these)
    deadline = time.monotonic() + PATIENCE
    while owner.ask("SELECT count(*) " + these) != "0":
        if time.monotonic() > deadline:
            raise Failure("a session of the database doesn't end")
        time.sleep(0.001)


def descriptors(server, database_port):
    """How many the server has open: those that are connected to the database, and all others."""
    lines = [line.split() for line in Path("/proc/net/tcp").read_text().splitlines()[1:]]
    to_database = {"socket:[{}]".format(fields[9]) for fields in lines if int(fields[2].split(":")[1], 16) == database_port}
    opened = []
    for file in Path("/proc/{}/fd".format(server.process.pid)).iterdir():
        with contextlib.suppress(FileNotFoundError):
            opened.append(os.readlink(file) in to_database)
    return sum(opened), len(opened) - sum(opened)


def resident(server):
    """KiB of memory."""
    for line in Path("/proc/{}/status".format(server.process.pid)).read_text().splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1])
    raise Failure("the server ended")


class Times:
    """How many replies took how long, to 6 % or so, in as little memory after hours as after minutes."""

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


class Dates:
    """The first and the last Date of the replies of the clients that stay."""

    def __init__(self):
        self.first = self.last = None

    def check(self, date, asked_at):
        check_date(date, asked_at, time.time())
        self.first, self.last = self.first or date, date

    def __str__(self):
        return "dated from {} to {}".format(self.first, self.last)


def check(found, wanted):
    if found != wanted:
        raise Failure("{} instead of {}".format(str(found)[:300], str(wanted)[:300]))


def check_ended(connection):
    check(connection.rest(most=1, ends_after=0), [])


def visit(server, load, source):
    """A client that comes for a moment. Some are wrong, and some leave in the middle. Only one of them sends a large body at a
    time, so that the most that the server needs at once is about the same in every round. Returns whether it got a reply."""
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
    return kind not in (3, 5)


def turn(connections, load, times, dates):
    """Every client asks before the first one reads. Returns how long the slowest reply took."""
    asked, longest, ready = {}, 0, select.poll()
    load.begin_turn()
    for connection in connections:
        requests = load.requests()
        connection.refuse_early_answers()
        started, asked_at = time.monotonic(), time.time()
        connection.send(b"".join(request for request, _ in requests))
        asked[connection.socket.fileno()] = connection, started, asked_at, [wanted for _, wanted in requests]
        ready.register(connection.socket, select.POLLIN)
    load.all_have_asked()
    while asked:
        came = ready.poll(1000 * PATIENCE)
        if not came:
            raise Failure("{} clients got no reply in {} s".format(len(asked), PATIENCE))
        for number, _ in came:
            connection, started, asked_at, answers = asked[number]
            while answers:
                wanted, response = answers.pop(0), connection.response()
                passed = time.monotonic() - started
                if response is None:
                    raise Failure("the server closed a connection instead of answering")
                if not load.is_right(response, wanted):
                    raise Failure("{} instead of {}".format(str(response)[:300], str(wanted)[:300]))
                dates.check(connection.date, asked_at)
                times.add(passed)
                longest = max(longest, passed)
                if not connection.received:
                    break
            if not answers:
                ready.unregister(number)
                del asked[number]
    load.end_turn()
    return longest


def waits_to_write(server):
    for file in Path("/proc/{}/fdinfo".format(server.process.pid)).iterdir():
        with contextlib.suppress(FileNotFoundError):
            for fields in map(str.split, file.read_text().splitlines()):
                if fields[0] == "tfd:" and int(fields[fields.index("events:") + 1], 16) & select.EPOLLOUT:
                    return True
    return False


class Unread:
    """A client that asks again and again and reads nothing, so that the server can't write the rest of a reply."""

    def __init__(self, server, request):
        self.server = server
        self.connection = server.connect()
        self.connection.socket.setblocking(False)
        self.fill(memoryview(request))

    def fill(self, request):
        """No other client is there yet, so if the server waits for room to write, it is for this one."""
        deadline, sent = time.monotonic() + SECONDS_TO_FILL, 0
        while not self.is_stalled():
            if time.monotonic() > deadline:
                raise Failure("the client that reads nothing did not hold up a reply")
            with contextlib.suppress(BlockingIOError):
                sent += self.connection.socket.send(request[sent % len(request) :])
            time.sleep(0.001)

    def is_stalled(self):
        return self.server.unsent_to(self.connection) > 0 and waits_to_write(self.server)


def check_stalled(connection, began, opened_at):
    """The server has refused the request of the client, or does so in time."""
    if time.monotonic() < began + STALL_SECONDS:
        raise Failure("a stalled request was refused early")
    refused_by = began + STALL_SECONDS + SECONDS_TO_REFUSE
    connection.socket.settimeout(max(0.1, refused_by - time.monotonic()))
    check(connection.rest(most=1), [refused(408)])
    check_date(connection.date, opened_at + STALL_SECONDS, time.time())
    if time.monotonic() > refused_by:
        raise Failure("a stalled request was refused more than {} s late".format(SECONDS_TO_REFUSE))


def round_of(server, load, source, times, dates):
    """Clients that stay, some that visit and some that stall. Returns how long the slowest reply took."""
    unread = Unread(server, load.unread)
    began, opened_at = time.monotonic(), time.time()
    next_visit = longest = 0
    stalled = [server.connect() for _ in range(2)]
    waiting = {connection.socket: connection for connection in stalled}
    connections = [server.connect() for _ in range(CLIENTS)]
    try:
        for connection, start in zip(stalled, (b"GET / HT", post(b"/", b"12345")[:-1])):
            connection.send(start)
        while time.monotonic() < began + ROUND_SECONDS or load.is_losing():
            longest = max(longest, turn(connections, load, times, dates))
            for answered in select.select(list(waiting), [], [], 0)[0]:
                check_stalled(waiting.pop(answered), began, opened_at)
            if time.monotonic() >= next_visit:
                started = time.monotonic()
                got_reply = visit(server, load, source)
                passed = time.monotonic() - started
                if got_reply:
                    times.add(passed)
                longest = max(longest, passed)
                next_visit = time.monotonic() + SECONDS_BETWEEN_VISITS
        for connection in connections:
            check_ended(connection)
        if not unread.is_stalled():
            raise Failure("the client that reads nothing no longer holds up a reply")
        for connection in waiting.values():
            check_stalled(connection, began, opened_at)
    finally:
        for connection in [unread.connection, *stalled, *connections]:
            connection.socket.close()
    return longest


def wait_for_descriptors(server, load, before):
    """Returns how many are open."""
    deadline = time.monotonic() + SECONDS_TO_LEAVE
    while True:
        to_database, others = descriptors(server, load.database_port)
        if to_database <= load.connections and others <= before:
            return to_database + others
        if time.monotonic() > deadline:
            text = "without clients, {} descriptors are open and {} connections to the database; {} and {} may be"
            raise Failure(text.format(others, to_database, before, load.connections))
        time.sleep(0.05)


def check_growth(memory):
    """The most that it held in the last quarter of the rounds, against the first quarter after the warm-up. A server keeps the memory
    that it needed at once, and that grows by a largest body in the round, early or late, in which two of them first meet."""
    steady = memory[WARM_UP:]
    quarter = len(steady) // 4
    before, after = max(steady[:quarter]), max(steady[-quarter:])
    if after - before > MOST_GROWTH:
        raise Failure("memory grew from {} to {} KiB".format(before, after))


def soak(server, load, source, rounds, times, dates):
    with server.connect() as connection:
        check(connection.ask(get(b"/notes")), load.first)
        check_ended(connection)
    (_, before), memory, late = descriptors(server, load.database_port), [], 0
    losses = {rounds // 2, *range(ROUNDS_BETWEEN_LOSSES, rounds + 1, ROUNDS_BETWEEN_LOSSES)}
    for number in range(1, rounds + 1):
        if number in losses:
            load.lose_database(is_restart=number == rounds // 2)
        longest = round_of(server, load, source, times, dates)
        opened = wait_for_descriptors(server, load, before)
        memory.append(resident(server))
        if memory[-1] - memory[0] > FAR_TOO_MUCH:
            raise Failure("memory grew from {} to {} KiB".format(memory[0], memory[-1]))
        late = late + 1 if longest > LATE else 0
        if late == MOST_LATE_ROUNDS:
            raise Failure("a client waited longer than {} s in each of the last {} rounds".format(LATE, late))
        if number % 6 == 0 or number == rounds:
            held = "{} KiB, {} descriptors".format(memory[-1], opened)
            print("round {} of {}: {}, {}, {}".format(number, rounds, held, load, times), flush=True)
    load.end(len(losses))
    check_growth(memory)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--minutes", type=float, default=3)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--notes", action="store_true", help="examples/notes with PostgreSQL instead of the echo server")
    parser.add_argument(
        "--connections", type=int, default=DATABASE_CONNECTIONS, help="to the database, with `--notes`. With 1, no note may be refused",
    )
    arguments = parser.parse_args()
    rounds = round(arguments.minutes * 60 / ROUND_SECONDS)
    if rounds < LEAST_ROUNDS:
        parser.error("at least {:.1f} minutes".format(LEAST_ROUNDS * ROUND_SECONDS / 60))
    source = random.Random(arguments.seed)
    load, times, dates = Notes(source, arguments.connections) if arguments.notes else Echo(source), Times(), Dates()
    with load.serving() as server:
        try:
            soak(server, load, source, rounds, times, dates)
            if not server.is_running():
                raise Failure("the server ended")
        except (Failure, OSError, BadResponse, RuntimeError, subprocess.SubprocessError) as error:
            state = "" if server.is_running() else ", and the server has ended"
            print("seed {}, after {} requests: {!r}{}{}".format(arguments.seed, load.asked, error, state, load.last_logged()))
            return 1
    print("seed {}: {}, {}, {}".format(arguments.seed, load, times, dates))
    return 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
        signal.signal(signal.SIGHUP, signal.default_int_handler)
    sys.exit(main())
