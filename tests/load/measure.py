#!/usr/bin/env python3
"""Measures the throughput and latency of the servers in one checkout of this repository, or in up to three to compare them. In each,
build //tests/live/echo_server and //examples/notes first. docs/development.md says how to read the results.

@req REQ-NFR-001
"""

import argparse
import contextlib
import hashlib
import json
import os
import platform
import re
import secrets
import statistics
import subprocess
import sys
import time
from collections import namedtuple
from pathlib import Path

from generator import COMPILE, Exchange, Generator, LoadFailure, echo, end_on_signals, on_cores

from client import ROOT, Server, uninterrupted
from postgres import Postgres, programs

ECHO = "bazel-bin/tests/live/echo_server/echo_server"
NOTES = "bazel-bin/examples/notes/notes"
WARM_UP = 1
SHARES_OF_MOST = (0.5, 0.8)
MOSTLY = 0.98
MOST_DRIFT = 0.05
ENOUGH_REPEATS = 5
NOTE = "x" * 100

# As a hook of Git has them, they would have each command here and in load_test.py use the repository of the hook.
for name in subprocess.run(["git", "rev-parse", "--local-env-vars"], check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout.split():
    os.environ.pop(name, None)

Case = namedtuple("Case", "name exchange connections rows", defaults=(None,))
Cores = namedtuple("Cores", "server generator database")
Target = namedtuple("Target", "per_second p99", defaults=(None,))

ECHOES = [Case("echo, GET", echo(0, b"GET"), connections) for connections in (1, 16, 128, 900)] + [
    Case("echo, POST {} B".format(size), echo(size), connections)
    for size, connections in ((1024, 128), (16384, 16), (65536, 16), (1000000, 16))
]


def get(path, body):
    return Exchange(b"GET " + path + b" HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n", body)


def listed(rows):
    return json.dumps([{"text": NOTE}] * rows, separators=(",", ":")).encode()


NOTE_CASES = [Case("notes, no database", get(b"/health", b""), 128, 0)] + [
    Case("notes, {} rows".format(rows), get(b"/notes", listed(rows)), connections, rows) for rows in (0, 10, 100) for connections in (1, 16, 128)
]

# By case and connections, for one core and the machine that docs/development.md names. `p99` is in us, at the last share of the most.
TARGETS = {
    ("echo, GET", 128): Target(100000, 100),
    ("echo, POST 65536 B", 16): Target(15000),
    ("notes, 10 rows", 16): Target(18000, 100),
}


def physical_cores():
    """One processor of each core that this process may use."""
    allowed = os.sched_getaffinity(0)
    siblings = {Path("/sys/devices/system/cpu/cpu{}/topology/thread_siblings_list".format(cpu)).read_text() for cpu in allowed}
    return sorted(min(processors(group.strip()) & allowed) for group in siblings)


def processors(text):
    """The processors in a list such as 2,8-11."""
    ranges = [part.split("-") for part in text.split(",")]
    return {cpu for part in ranges for cpu in range(int(part[0]), int(part[-1]) + 1)}


def chosen_cores(given):
    if given:
        cores = Cores(*(processors(group) & os.sched_getaffinity(0) for group in given))
        if not all(cores):
            raise SystemExit("--cores {}: a list has no processor that this process may use".format(" ".join(given)))
        return cores
    free = physical_cores()
    if len(free) < 3:
        raise SystemExit("the server, the generator and the database need a core each; --cores can make them share")
    return Cores({free[0]}, {free[1]}, set(free[2:6]))


def output_of(*command):
    return subprocess.run(command, capture_output=True, encoding="utf-8", check=True).stdout.strip()


def line_of(path, pattern):
    found = re.search(pattern, Path(path).read_text(), re.M) if Path(path).exists() else None
    return found[1] if found else "unknown"


class Checkout:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.commit = output_of("git", "-C", self.folder, "rev-parse", "HEAD")
        self.name = self.commit[:9]

    def record(self, used):
        return {
            "commit": self.commit,
            "changed": output_of("git", "-C", self.folder, "status", "--porcelain", "--untracked-files=no").splitlines(),
            "programs": {name: hashlib.sha256((self.folder / name).read_bytes()).hexdigest() for name in used},
        }


def conditions(options, cores, checkouts):
    return {
        "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "command": sys.argv,
        "seconds": options.seconds,
        "repeats": options.repeats,
        "checkouts": [checkout.record([ECHO] * bool(options.echoes) + [NOTES] * bool(options.notes)) for checkout in checkouts],
        "compiler": [output_of("cc", "--version").splitlines()[0], *COMPILE],
        "processor": line_of("/proc/cpuinfo", r"^model name\s*: (.*)"),
        "governor": line_of("/sys/devices/system/cpu/cpu{}/cpufreq/scaling_governor".format(min(cores.server)), r"(.*)"),
        "kernel": platform.release(),
        "cores": {name: sorted(value) for name, value in cores._asdict().items()},
        "postgresql": output_of(programs() / "postgres", "--version") + ", tests/live/postgres.py" if options.notes else None,
        "load_before": os.getloadavg(),
    }


class Bench:
    def __init__(self, options, generator, cores):
        self.options = options
        self.generator = generator
        self.cores = cores
        self.runs = []

    @contextlib.contextmanager
    def serving(self, program, **settings):
        server = None
        try:
            with uninterrupted(), on_cores(self.cores.server):
                server = Server(program, **settings)
            yield server
        except BaseException:
            if server:
                server.stop()
            raise
        if not server.stop():
            raise LoadFailure("{} ended by itself".format(program))

    def run(self, name, server, case, rate):
        result = self.generator.run(server, case.exchange, case.connections, rate, self.options.seconds, WARM_UP)
        if not rate or result["unsent"]:
            result.update(dict.fromkeys(("p50", "p99", "p999", "longest"), None))
        self.runs.append(dict(result, server=name, case=case.name, connections=case.connections, rate=rate))
        return result

    def rounds(self, servers, case, rate):
        """The runs of each server. They take turns, and turns at being first, so that a slow spell of the machine meets all."""
        results = {name: [] for name in servers}
        for turn in range(self.options.repeats):
            first = turn % len(servers)
            for name in [*servers][first:] + [*servers][:first]:
                results[name].append(self.run(name, servers[name], case, rate))
        for name, runs in results.items():
            print(row(name, case, rate, runs), flush=True)
        *others, newest = results
        for name in others:
            print("  {} against {}: {}".format(newest, name, comparison(rate, results[name], results[newest])), flush=True)
        return {name: statistics.median(run["per_second"] for run in runs) for name, runs in results.items()}

    def measure(self, servers, case, reference=None):
        limit = self.rounds({"reference": reference}, case, 0)["reference"] if reference else None
        most = self.rounds(servers, case, 0)
        if limit:
            print("  " + ", ".join("{} does {:.0%} of the reference".format(name, value / limit) for name, value in most.items()))
        for share in SHARES_OF_MOST:
            self.rounds(servers, case, max(1, round(min(most.values()) * share)))

    def check_reference(self, reference):
        return self.rounds({"reference": reference}, ECHOES[2], 0)["reference"]


def missed(target, runs):
    """What the medians of a server's runs of one case miss of its target."""
    most = statistics.median(run["per_second"] for run in runs if not run["rate"])
    waits = [run["p99"] for run in runs if run["rate"] == max(run["rate"] for run in runs)]
    if most < target.per_second:
        yield "{}/s, where {}/s are the least".format(most, target.per_second)
    if target.p99 and None in waits:
        yield "it does not keep up"
    elif target.p99 and statistics.median(waits) > target.p99:
        yield "a p99 of {} us, where {} us are the most".format(statistics.median(waits), target.p99)


def compare_with_targets(runs):
    """Whether each server meets the target of each case that has one."""
    groups = {}
    for run in runs:
        target = TARGETS.get((run["case"], run["connections"]))
        if target and run["server"] != "reference":
            groups.setdefault((run["server"], run["case"], run["connections"]), (target, []))[1].append(run)
    is_met = True
    for (server, case, connections), (target, of_case) in groups.items():
        reasons = list(missed(target, of_case))
        is_met = is_met and not reasons
        print("{} {}, {} connections: {}".format(server, case, connections, "MISSES its target: " + ", ".join(reasons) if reasons else "meets its target"))
    return is_met


def spread(runs, key):
    values = [run[key] for run in runs]
    return "{:.0f} ({:.0f}-{:.0f})".format(statistics.median(values), min(values), max(values))


def row(name, case, rate, runs):
    text = "{:11} {:20} {:4} conn. {:>9} | {:>24}/s | busy {:4.0%}".format(
        name, case.name, case.connections, "{}/s".format(rate) if rate else "most", spread(runs, "per_second"),
        statistics.median(run["busy"] for run in runs),
    )
    if not rate:
        return text
    if any(run["unsent"] for run in runs):
        return text + " | does not keep up"
    in_time = min(run["on_time"] / max(run["replies"], 1) for run in runs)
    return text + " | " + ", ".join("{} {} us".format(title, spread(runs, key)) for title, key in (("p50", "p50"), ("p99", "p99"), ("p99.9", "p999"))) + (
        " | {:.0%} answered before the end".format(in_time) if in_time < MOSTLY else ""
    )


def comparison(rate, first, second):
    """Calls the servers different only if there are enough runs, and none of the one is within the range of the other's."""
    if any(run["unsent"] for run in first + second):
        return "not compared"
    parts = []
    for key in ("p50", "p99") if rate else ("per_second",):
        before, after = [run[key] for run in first], [run[key] for run in second]
        is_apart = len(first) >= ENOUGH_REPEATS and (max(before) < min(after) or max(after) < min(before))
        change = statistics.median(after) / max(statistics.median(before), 0.1) - 1
        parts.append("{} {:+.1%} {}".format(key, change, "(differs)" if is_apart else "(no difference shown)"))
    return ", ".join(parts)


def named(checkouts):
    names = [checkout.name for checkout in checkouts]
    return names if len(set(names)) == len(names) else ["{}#{}".format(name, i + 1) for i, name in enumerate(names)]


def measure_echo(bench, checkouts, cases):
    with contextlib.ExitStack() as stack:
        reference = stack.enter_context(bench.serving(bench.generator.reference))
        servers = {
            name: stack.enter_context(bench.serving(checkout.folder / ECHO)) for name, checkout in zip(named(checkouts), checkouts)
        }
        for case in cases:
            bench.measure(servers, case, reference)


def measure_notes(bench, checkouts, cases):
    with uninterrupted(), on_cores(bench.cores.database):
        database = Postgres()
    with contextlib.ExitStack() as stack:
        stack.callback(database.remove)
        password = secrets.token_hex(16)
        database.ask(
            "CREATE ROLE notes LOGIN PASSWORD '{}'".format(password), "CREATE TABLE note (text text NOT NULL)", "GRANT SELECT, INSERT ON note TO notes"
        )
        settings = dict(DB_PORT=database.port, DB_USER="notes", DB_DATABASE="postgres", DB_PASSWORD=password)
        servers = {
            name: stack.enter_context(bench.serving(checkout.folder / NOTES, **settings)) for name, checkout in zip(named(checkouts), checkouts)
        }
        for case in cases:
            database.ask(
                "TRUNCATE note", "INSERT INTO note SELECT '{}' FROM generate_series(1, {})".format(NOTE, case.rows), "VACUUM ANALYZE note"
            )
            bench.measure(servers, case)


def parsed(arguments):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("checkouts", nargs="*", default=[ROOT], help="up to three checkouts, by default this one")
    parser.add_argument("--seconds", type=float, default=3, help="the length of a run, after a warm-up of {} s".format(WARM_UP))
    parser.add_argument("--repeats", type=int, default=ENOUGH_REPEATS)
    parser.add_argument("--only", default="", metavar="TEXT", help="only cases with TEXT in their name, such as echo or '100 rows'")
    parser.add_argument("--targets", action="store_true", help="only cases with a target, of one checkout, and fail if one is missed")
    parser.add_argument("--with-target", action="store_true", help="only cases with a target, whether it is met or not")
    parser.add_argument("--cores", nargs=3, metavar=("SERVER", "GENERATOR", "DATABASE"), help="lists of processors, such as 2 4 8-11")
    parser.add_argument("--output", type=argparse.FileType("x"), help="a new file for the conditions and all runs, as JSON")
    options = parser.parse_args(arguments)
    if len(options.checkouts) > 3 or options.repeats < 1 or not 0 < options.seconds <= 60:
        parser.error("it takes up to three checkouts, and at least one run, of up to a minute")
    if options.targets and len(options.checkouts) > 1:
        parser.error("--targets takes one checkout, since several are measured at the rate of the slowest one")
    options.echoes = [case for case in ECHOES if options.only in case.name]
    options.notes = [case for case in NOTE_CASES if options.only in case.name]
    if options.targets or options.with_target:
        options.echoes, options.notes = ([case for case in cases if (case.name, case.connections) in TARGETS] for cases in (options.echoes, options.notes))
    if not options.echoes and not options.notes:
        parser.error("no case {}has {!r} in its name".format("with a target " if options.targets or options.with_target else "", options.only))
    return options


def main(arguments=None):
    options = parsed(arguments)
    cores = chosen_cores(options.cores)
    checkouts = [Checkout(folder) for folder in options.checkouts]
    under = conditions(options, cores, checkouts)
    for name, value in under.items():
        print("{}: {}".format(name, json.dumps(value)), flush=True)
    with Generator(cores.generator) as generator:
        bench = Bench(options, generator, cores)
        with bench.serving(generator.reference) as reference:
            before = bench.check_reference(reference)
            if options.echoes:
                measure_echo(bench, checkouts, options.echoes)
            if options.notes:
                measure_notes(bench, checkouts, options.notes)
            drift = bench.check_reference(reference) / before - 1
    is_steady = abs(drift) <= MOST_DRIFT
    under.update(load_after=os.getloadavg(), drift=drift, steady=is_steady)
    if options.output:
        with options.output as file:
            json.dump(dict(under, runs=bench.runs), file, indent=1)
    print("the reference changed by {:+.1%} meanwhile{}".format(drift, "" if is_steady else ": the machine was not steady, so measure again"))
    is_met = not options.targets or compare_with_targets(bench.runs)
    return 0 if is_steady and is_met else 1


if __name__ == "__main__":
    end_on_signals()
    try:
        sys.exit(main())
    except LoadFailure as failure:
        sys.exit("error: {}".format(failure))
