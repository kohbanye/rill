"""A server of `examples/configured` in a process of its own, and a client that sends it any bytes."""

import os
import re
import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "bazel-bin/examples/configured/configured"
PATIENCE = 20
GREETING = b"Hello, world!\n"
GET = b"GET / HTTP/1.1\r\nHost: a\r\n\r\n"
STATUS = re.compile(rb"HTTP/1\.1 (\d{3}) [^\r\n]*\r\n")


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


class Server:
    def __init__(self, **settings):
        self.port = free_port()
        environment = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}
        environment.update({"RILL_" + name: str(value) for name, value in settings.items()}, RILL_PORT=str(self.port))
        self.process = subprocess.Popen([SERVER], env=environment, stdin=subprocess.DEVNULL)
        deadline = time.monotonic() + PATIENCE
        while True:
            try:
                self.connect().close()
                return
            except ConnectionRefusedError:
                if self.process.poll() is not None or time.monotonic() > deadline:
                    self.stop()
                    raise RuntimeError("the server does not listen")
                time.sleep(0.01)

    def connect(self):
        connection = socket.create_connection(("127.0.0.1", self.port), timeout=PATIENCE)
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        return connection

    def is_running(self):
        return self.process.poll() is None

    def stop(self):
        self.process.kill()
        self.process.wait()

    def exchange(self, *pieces, pause=0.0, ends=True):
        """All that the server writes until it closes the connection."""
        with self.connect() as connection:
            try:
                for piece in pieces:
                    connection.sendall(piece)
                    if pause:
                        time.sleep(pause)
                if ends:
                    connection.shutdown(socket.SHUT_WR)
            except OSError:
                pass
            return read_to_end(connection)


def read_to_end(connection):
    received = bytearray()
    while True:
        try:
            some = connection.recv(65536)
        except ConnectionResetError:
            some = b""
        if not some:
            return bytes(received)
        received += some


def responses(written, methods=()):
    """The status, fields and body of each response, where `methods` are those of the first requests."""
    found, at, methods = [], 0, list(methods)
    while at < len(written):
        status = STATUS.match(written, at)
        end = written.find(b"\r\n\r\n", at)
        if not status or end < 0:
            raise ValueError("not a response: {!r}".format(written[at : at + 200]))
        lines = written[status.end() : end].split(b"\r\n") if end > status.end() else []
        fields = dict(line.split(b": ", 1) for line in lines)
        at = end + 4
        if status[1].startswith(b"1"):
            continue
        method = methods.pop(0) if methods else b"GET"
        length = 0 if method == b"HEAD" else int(fields[b"Content-Length"])
        if at + length > len(written):
            raise ValueError("a response is cut off")
        found.append((int(status[1]), fields, written[at : at + length]))
        at += length
    return found
