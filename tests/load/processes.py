#!/usr/bin/env python3
"""Measures the throughput of one, two and four processes of a server on one port, each on a core of its own. Build
//tests/live/echo_server and //examples/notes first. docs/development.md says how to read the results.

@req REQ-NFR-002, REQ-RT-002
"""

import argparse
import contextlib
import json
import os
import secrets
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from generator import Generator, LoadFailure, echo, end_on_signals, on_cores
from measure import ECHO, MOST_DRIFT, NOTE, NOTES, get, listed, output_of, physical_cores

from client import ROOT, Server, uninterrupted
from postgres import Postgres

COUNTS = (1, 2, 4)
GENERATORS = 4
CONNECTIONS = 64
ROWS = 10
WARM_UP = 1
TIME_TO_CONNECT = 1


def run_all(generators, servers, exchange, seconds):
    """What the generators got in a second together. They measure during the same seconds."""
    start = time.monotonic_ns() + TIME_TO_CONNECT * 10**9
    with ThreadPoolExecutor(len(generators)) as pool:
        runs = [
            pool.submit(generator.run, servers[number % len(servers)], exchange, CONNECTIONS, 0, seconds, WARM_UP, start)
            for number, generator in enumerate(generators)
        ]
        return sum(run.result()["per_second"] for run in runs)


def references(cores, generators, options):
    """What the C server gets in a second on each of the cores, all at once. It tells whether the machine is steady."""
    with contextlib.ExitStack() as stack, ThreadPoolExecutor(len(cores)) as pool:
        servers = []
        for core in cores:
            with uninterrupted(), on_cores({core}):
                servers.append(Server(generators[0].reference))
                stack.callback(servers[-1].stop)
        rounds = []
        for _ in range(options.repeats):
            start = time.monotonic_ns() + TIME_TO_CONNECT * 10**9
            runs = [
                pool.submit(generator.run, server, echo(0, b"GET"), CONNECTIONS, 0, options.seconds, WARM_UP, start)
                for generator, server in zip(generators, servers)
            ]
            rounds.append([run.result()["per_second"] for run in runs])
        return [statistics.median(of_one) for of_one in zip(*rounds)]


def measure(name, program, settings, exchange, cores, generators, options):
    results = {count: [] for count in COUNTS}
    for turn in range(options.repeats):
        for count in COUNTS[:: -1 if turn % 2 else 1]:
            with contextlib.ExitStack() as stack:
                servers = []
                for core in cores[:count]:
                    port = servers[0].port if servers else None
                    with uninterrupted(), on_cores({core}):
                        servers.append(Server(program, port=port, REUSE_PORT=1, **settings))
                        stack.callback(servers[-1].stop)
                results[count].append(run_all(generators, servers, exchange, options.seconds))
                if not all(server.is_running() for server in servers):
                    raise LoadFailure("{} ended by itself".format(program))
    one = statistics.median(results[1])
    for count, runs in results.items():
        middle = statistics.median(runs)
        print(
            "{:16} {} processes {:>9.0f}/s ({:.0f}-{:.0f}), {:.2f} times one".format(name, count, middle, min(runs), max(runs), middle / one),
            flush=True,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seconds", type=float, default=3)
    parser.add_argument("--repeats", type=int, default=5)
    options = parser.parse_args()
    if options.repeats < 1 or not 0 < options.seconds <= 60:
        parser.error("it takes at least one run, of up to a minute")
    free = physical_cores()
    needed = max(COUNTS) + GENERATORS
    if len(free) < needed + 1:
        raise SystemExit("the servers and the generators need {} cores, and the database at least one more".format(needed))
    servers, generating, database_cores = free[: max(COUNTS)], free[max(COUNTS) : needed], set(free[needed : needed + 8])
    print("commit: {}".format(output_of("git", "-C", ROOT, "rev-parse", "HEAD")))
    print("cores: {}".format(json.dumps(dict(servers=servers, generators=generating, database=sorted(database_cores)))))
    print("load before: {}".format(os.getloadavg()), flush=True)
    with contextlib.ExitStack() as stack:
        generators = [stack.enter_context(Generator({core})) for core in generating]
        before = references(servers, generators, options)
        measure("echo, GET", ROOT / ECHO, {}, echo(0, b"GET"), servers, generators, options)
        with uninterrupted(), on_cores(database_cores):
            database = Postgres()
            stack.callback(database.remove)
        password = secrets.token_hex(16)
        database.ask(
            "CREATE ROLE notes LOGIN PASSWORD '{}'".format(password), "CREATE TABLE note (text text NOT NULL)", "GRANT SELECT, INSERT ON note TO notes",
            "INSERT INTO note SELECT '{}' FROM generate_series(1, {})".format(NOTE, ROWS), "VACUUM ANALYZE note",
        )
        settings = dict(DB_PORT=database.port, DB_USER="notes", DB_DATABASE="postgres", DB_PASSWORD=password)
        measure("notes, {} rows".format(ROWS), ROOT / NOTES, settings, get(b"/notes", listed(ROWS)), servers, generators, options)
        drift = max((after / earlier - 1 for after, earlier in zip(references(servers, generators, options), before)), key=abs)
    print("load after: {}".format(os.getloadavg()))
    is_steady = abs(drift) <= MOST_DRIFT
    print("the reference changed by up to {:+.1%} on a core meanwhile{}".format(drift, "" if is_steady else ": the machine was not steady, so measure again"))
    return 0 if is_steady else 1


if __name__ == "__main__":
    end_on_signals()
    try:
        sys.exit(main())
    except LoadFailure as failure:
        sys.exit("error: {}".format(failure))
