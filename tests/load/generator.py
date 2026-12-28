"""Compiles the load generator and its reference server, and runs the generator."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

FOLDER = Path(__file__).resolve().parent
sys.path.insert(0, str(FOLDER.parent / "live"))
COMPILE = ["cc", "-O2", "-Wall", "-Wextra", "-std=gnu11"]

Exchange = namedtuple("Exchange", "request body")


class LoadFailure(Exception):
    pass


def end_on_signals():
    """Has SIGTERM and SIGHUP end this program as an exception does, so that it stops the servers that it started."""
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, lambda *it: sys.exit(128 + it[0]))


@contextlib.contextmanager
def on_cores(cores):
    """Runs what is started meanwhile on these cores, and nothing that is already running but this thread."""
    before = os.sched_getaffinity(0)
    os.sched_setaffinity(0, before if cores is None else cores)
    try:
        yield
    finally:
        os.sched_setaffinity(0, before)


def echo(size, method=b"POST"):
    """A request to tests/live/echo_server, and the body of its reply."""
    body = b"x" * size
    length = b"Content-Length: %d\r\n" % size if method == b"POST" else b""
    return Exchange(method + b" / HTTP/1.1\r\nHost: 127.0.0.1\r\n" + length + b"\r\n" + body, method + b" /\n" + body)


class Generator:
    def __init__(self, cores=None):
        self.cores = cores

    def __enter__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rill-load-")
        self.folder = Path(self.temporary.name)
        try:
            for name in ("load", "reference"):
                subprocess.run([*COMPILE, "-o", self.folder / name, FOLDER / (name + ".c")], check=True)
        except BaseException:
            self.temporary.cleanup()
            raise
        self.reference = self.folder / "reference"
        return self

    def __exit__(self, *_):
        self.temporary.cleanup()

    def run(self, server, exchange, connections, rate, seconds, warm_up, start=None):
        """What load.c measures, from `start` on if it is given, a reading of the monotonic clock in nanoseconds. Times are in microseconds. A wrong or missing reply is a LoadFailure."""
        for name, content in zip(("request", "body"), exchange):
            (self.folder / name).write_bytes(content)
        options = [server.port, self.folder / "request", self.folder / "body", connections, rate, seconds, warm_up, server.process.pid]
        if start is not None:
            options.append(start)
        with on_cores(self.cores):
            done = subprocess.run([self.folder / "load", *map(str, options)], capture_output=True, encoding="utf-8")
        if done.returncode != 0:
            raise LoadFailure(done.stderr.strip() or "the generator ended with status {}".format(done.returncode))
        return json.loads(done.stdout)
