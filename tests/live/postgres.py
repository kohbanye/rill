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
    """It listens on 127.0.0.1, and takes passwords by SCRAM-SHA-256 only. They are made anew for each one."""

    def __init__(self):
        self.programs = programs()
        self.folder = Path(tempfile.mkdtemp(prefix="rill-postgres-"))
        self.password = secrets.token_hex(16)
        self.process = None
        self.environment = {name: value for name, value in os.environ.items() if not name.startswith("PG")}
        try:
            secret = self.folder / "password"
            secret.write_text(self.password)
            self.run(
                "initdb", "--pgdata", self.folder / "data", "--username=owner", "--pwfile", secret, "--auth=scram-sha-256",
                "--encoding=UTF8", "--no-locale", "--no-sync",
            )
            with socket.create_server(("127.0.0.1", 0)) as probe:
                self.port = probe.getsockname()[1]
            self.start()
        except BaseException:
            self.remove()
            raise

    def run(self, program, *arguments):
        done = subprocess.run(
            [self.programs / program, *arguments], env=self.environment, stdin=subprocess.DEVNULL, capture_output=True, text=True,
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
        """What `psql` prints for the statements, which its owner asks, one transaction for each."""
        asked = [word for statement in statements for word in ("--command", statement)]
        address = "host=127.0.0.1 port={} user=owner dbname=postgres password={}".format(self.port, self.password)
        return self.run("psql", "--no-psqlrc", "--quiet", "--tuples-only", "--no-align", "-v", "ON_ERROR_STOP=1", *asked, address).strip()
