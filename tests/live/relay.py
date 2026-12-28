"""A relay between a server and its database that loses the connection at a message of the test's choice."""

import contextlib
import select
import socket
import threading

READY = b"Z\0\0\0\5"


class Relay:
    """Passes everything on to the database at `port`, until a server sends something with `last` in it, for the first time. It then ends that
    connection, before the database gets all of that, or if `passes_on`, once the database has answered it and is ready for more."""

    def __init__(self, port, last, passes_on=False):
        self.database = port
        self.last = last
        self.passes_on = passes_on
        self.has_cut = False
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with contextlib.suppress(OSError):
            self.listener.shutdown(socket.SHUT_RDWR)
        self.listener.close()

    def accept(self):
        with contextlib.suppress(OSError):
            while True:
                server, _ = self.listener.accept()
                threading.Thread(target=self.relay, args=(server,), daemon=True).start()

    def relay(self, server):
        with contextlib.suppress(OSError), server, socket.create_connection(("127.0.0.1", self.database)) as database:
            others = {server: database, database: server}
            sent = told = b""
            is_ending = False
            while True:
                for one in select.select(list(others), [], [])[0]:
                    data = one.recv(65536)
                    if not data:
                        return
                    if one is server:
                        sent = sent[-len(self.last):] + data
                        if self.last in sent and not self.has_cut:
                            self.has_cut = is_ending = True
                            if not self.passes_on:
                                return
                    elif is_ending:
                        told = told[-len(READY):] + data
                        if READY in told:
                            return
                        continue
                    others[one].sendall(data)
