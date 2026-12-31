"""A PostgreSQL server of its own for a test, in a temporary directory, which nothing else uses."""

import atexit
import contextlib
import os
import re
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from client import uninterrupted

PATIENCE = 60
INSTALLED = Path("/usr/lib/postgresql")
# What shows that the database itself stood still. The errors of statements are left out, since a busy test can cause millions.
LOGGED = (
    "log_line_prefix=%m [%p] ", "log_min_messages=log", "log_checkpoints=on", "log_lock_waits=on", "log_min_duration_statement=1000",
)
SOCKET_FOLDER = re.compile(r"/[\w./ -]{1,88}", re.ASCII)


def programs():
    """The directory of `initdb`, `postgres` and `psql`. `POSTGRES_BIN` names it if they are at no usual place."""
    named = os.environ.get("POSTGRES_BIN")
    if named:
        return Path(named)
    found = shutil.which("initdb")
    if found:
        return Path(found).resolve().parent
    versions = [folder for folder in INSTALLED.glob("*/bin") if (folder / "initdb").exists()]
    if not versions:
        raise RuntimeError("there is no PostgreSQL; POSTGRES_BIN has to name the directory of initdb")
    return max(versions, key=lambda folder: float(folder.parent.name))


class Session:
    def __init__(self, process):
        self.process = process

    def ask(self, statement):
        """What `psql` prints for it."""
        watchdog = threading.Timer(PATIENCE, self.process.kill)
        watchdog.start()
        try:
            self.process.stdin.write("{};\n\\echo done\n".format(statement))
            self.process.stdin.flush()
            lines = []
            for line in self.process.stdout:
                if line == "done\n":
                    return "".join(lines).strip()
                lines.append(line)
        finally:
            watchdog.cancel()
        raise RuntimeError("{} failed".format(statement))


class Postgres:
    """It listens on 127.0.0.1, and takes passwords by SCRAM-SHA-256 only. They are made anew for each one, and given to
    programs in a way that other users can't see. Its owner asks it through a socket in its own directory, so never another
    server that has taken the port."""

    def __init__(self):
        self.programs = programs()
        self.folder = Path(tempfile.mkdtemp(prefix="rill-postgres-"))
        if not SOCKET_FOLDER.fullmatch(str(self.folder)):
            self.folder.rmdir()
            raise RuntimeError("{} is too long or has characters that can't be in the path of a socket; set TMPDIR".format(self.folder))
        self.process = self.reserved = None
        atexit.register(self.remove)
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
        password = secrets.token_hex(16)
        self.login = {"PGPASSWORD": password}
        try:
            self.run(
                "initdb", "--pgdata", self.folder / "data", "--username=owner", "--pwfile=/dev/stdin", "--auth=scram-sha-256",
                "--encoding=UTF8", "--no-locale", "--no-sync", given=password,
            )
            self.port = 0
            self.reserve()
            self.start()
        except BaseException:
            self.remove()
            raise

    def run(self, program, *arguments, given="", **more):
        done = subprocess.run(
            [self.programs / program, *arguments], env=dict(self.environment, **more), input=given, capture_output=True, encoding="utf-8",
            timeout=PATIENCE,
        )
        if done.returncode != 0:
            raise RuntimeError("{} failed: {}".format(program, done.stderr))
        return done.stdout

    def reserve(self):
        """Keeps the port, or any free one at first, from other programs. Nothing listens there."""
        self.reserved = socket.socket()
        self.reserved.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.reserved.bind(("127.0.0.1", self.port))
        self.reserved.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 0)
        self.port = self.reserved.getsockname()[1]

    def start(self):
        self.reserved.close()
        with open(self.folder / "log", "ab") as log:
            self.process = subprocess.Popen(
                [
                    self.programs / "postgres", "-D", self.folder / "data", "-p", str(self.port), "-c", "listen_addresses=127.0.0.1",
                    "-c", 'unix_socket_directories="{}"'.format(self.folder), "-c", "fsync=off",
                    *(word for setting in LOGGED for word in ("-c", setting)),
                ],
                env=self.environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            )
        deadline = time.monotonic() + PATIENCE
        while True:
            try:
                self.ask("SELECT 1")
                return
            except RuntimeError as error:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError("{}\n{}".format(error, self.last_logged(2000)))
            time.sleep(0.05)

    def last_logged(self, characters):
        return (self.folder / "log").read_text(errors="replace")[-characters:]

    def stop(self):
        """Ends all sessions and the server, as an operator would who doesn't wait for them."""
        self.process.send_signal(signal.SIGINT)
        try:
            self.process.wait(PATIENCE)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise
        self.reserve()

    def stop_with_one_last(self, last, others):
        """Stops, but the session with the process `last` keeps its locks until the `others` have ended. By itself PostgreSQL ends them in any order,
        so one that waits for a lock may get it."""
        try:
            os.kill(last, signal.SIGSTOP)
            self.process.send_signal(signal.SIGINT)
            deadline = time.monotonic() + PATIENCE
            while any(Path("/proc/{}".format(other)).exists() for other in others):
                if time.monotonic() > deadline:
                    raise RuntimeError("a session does not end\n" + self.last_logged(2000))
                time.sleep(0.01)
        finally:
            os.kill(last, signal.SIGCONT)
        self.stop()

    def remove(self):
        with uninterrupted():
            try:
                if self.process and self.process.poll() is None:
                    self.stop()
            finally:
                if self.reserved:
                    self.reserved.close()
                if self.folder.exists():
                    shutil.rmtree(self.folder)
                atexit.unregister(self.remove)

    def psql(self):
        return [
            "psql", "--no-psqlrc", "--quiet", "--tuples-only", "--no-align", "--set=ON_ERROR_STOP=1", "--host={}".format(self.folder),
            "--port={}".format(self.port), "--username=owner", "--dbname=postgres",
        ]

    def ask(self, *statements):
        """What `psql` prints for the statements, which its owner asks, each in a transaction of its own."""
        return self.run(*self.psql(), given="".join(statement + ";\n" for statement in statements), **self.login).strip()

    @contextlib.contextmanager
    def session(self):
        """One of its owner that stays connected, so that a statement takes no time to start a program."""
        program, *arguments = self.psql()
        process = subprocess.Popen(
            [self.programs / program, *arguments], env=dict(self.environment, **self.login), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, encoding="utf-8",
        )
        try:
            yield Session(process)
        finally:
            with uninterrupted():
                try:
                    process.communicate(timeout=PATIENCE)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()
                    raise

    @contextlib.contextmanager
    def holding(self, statement):
        """A transaction that has done the statement, and is rolled back at the end."""
        with self.session() as session:
            session.ask("BEGIN")
            session.ask(statement)
            yield
