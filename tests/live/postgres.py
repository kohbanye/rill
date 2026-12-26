"""A PostgreSQL server of its own for a test, in a temporary directory, which nothing else uses."""

import os
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import time
from pathlib import Path

PATIENCE = 60
INSTALLED = Path("/usr/lib/postgresql")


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


class Postgres:
    """It listens on 127.0.0.1, and takes passwords by SCRAM-SHA-256 only. They are made anew for each one, and given to
    programs in a way that other users can't see."""

    def __init__(self):
        self.programs = programs()
        self.folder = Path(tempfile.mkdtemp(prefix="rill-postgres-"))
        self.process = None
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
        password = secrets.token_hex(16)
        self.login = {"PGPASSWORD": password}
        try:
            self.run(
                "initdb", "--pgdata", self.folder / "data", "--username=owner", "--pwfile=/dev/stdin", "--auth=scram-sha-256",
                "--encoding=UTF8", "--no-locale", "--no-sync", given=password,
            )
            with socket.create_server(("127.0.0.1", 0)) as probe:
                self.port = probe.getsockname()[1]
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

    def start(self):
        with open(self.folder / "log", "ab") as log:
            self.process = subprocess.Popen(
                [
                    self.programs / "postgres", "-D", self.folder / "data", "-p", str(self.port), "-c", "listen_addresses=127.0.0.1",
                    "-c", "unix_socket_directories=", "-c", "fsync=off",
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
                    raise RuntimeError("{}\n{}".format(error, (self.folder / "log").read_text(errors="replace")[-2000:]))
            time.sleep(0.05)

    def stop(self):
        """Ends all sessions and the server, as an operator would who doesn't wait for them."""
        self.process.send_signal(signal.SIGINT)
        try:
            self.process.wait(PATIENCE)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
            raise

    def remove(self):
        try:
            if self.process and self.process.poll() is None:
                self.stop()
        finally:
            shutil.rmtree(self.folder)

    def ask(self, *statements):
        """What `psql` prints for the statements, which its owner asks, each in a transaction of its own."""
        address = "host=127.0.0.1 port={} user=owner dbname=postgres".format(self.port)
        return self.run(
            "psql", "--no-psqlrc", "--quiet", "--tuples-only", "--no-align", "--set=ON_ERROR_STOP=1", address,
            given="".join(statement + ";\n" for statement in statements), **self.login,
        ).strip()
