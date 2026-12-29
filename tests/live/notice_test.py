#!/usr/bin/env python3
"""Tests of `examples/notice` as its clients see it. Build //examples/notice first.

@req REQ-HTTP-026, REQ-WEB-010, REQ-WEB-013, REQ-WEB-015, REQ-WEB-024, REQ-NFR-004, REQ-NFR-007
"""

import contextlib
import http.client
import json
import os
import re
import secrets
import signal
import socket
import struct
import subprocess
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from client import LONGEST_CONNECTION, PATIENCE, ROOT, Server, first_response

NOTICE = ROOT / "bazel-bin/examples/notice/notice"
FIRST = "Nothing to announce."
PAGE = "https://notices.example"
MOST_CONTENT = 4096
LONG = 4000
MOST_UNSENT = 65536
JSON = {"Content-Type": "application/json"}
NOT_SENT = 'Bearer realm="notice"'
NOT_VALID = 'Bearer realm="notice", error="invalid_token"'
SENT_NOTICE = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
OTHERS = {"responses": {"default": {}}}
DOCUMENT = {
    "openapi": "3.2.0",
    "info": {"title": "Notice", "version": "1"},
    "paths": {
        "/notice": {
            "get": OTHERS,
            "put": {"requestBody": {"content": {"application/json": {"schema": SENT_NOTICE}}, "required": True}, **OTHERS},
        },
        "/openapi.json": {"get": OTHERS},
    },
}


def content(text):
    return json.dumps({"text": text}).encode()


class NoticeTest(unittest.TestCase):
    def setUp(self):
        self.token = secrets.token_hex(16)

    @contextlib.contextmanager
    def serving(self, **settings):
        with mock.patch.dict(os.environ, NOTICE_TOKEN=self.token):
            server = Server(NOTICE, **settings)
        try:
            yield server
            self.assertTrue(server.is_running())
        finally:
            server.stop()

    def client(self, server):
        return contextlib.closing(http.client.HTTPConnection("127.0.0.1", server.port, timeout=PATIENCE))

    def ask(self, client, method, target, body=None, fields=()):
        client.request(method, target, body, dict(fields))
        response = client.getresponse()
        return response.status, response.headers, response.read()

    def put(self, client, text, authorization=None):
        fields = dict(JSON, Authorization=authorization or "Bearer " + self.token)
        return self.ask(client, "PUT", "/notice", content(text), fields)[0]

    def assert_shows(self, client, text):
        status, fields, body = self.ask(client, "GET", "/notice")
        self.assertEqual((status, fields["Content-Type"], json.loads(body)), (200, "application/json", {"text": text}))

    def test_shows_what_the_editor_put(self):
        with self.serving() as server, self.client(server) as editor, self.client(server) as reader:
            self.assert_shows(reader, FIRST)
            for text in ("Closed on Monday", "", "it's \"quoted\" \\ \n\x01", "日本語 🦀"):
                self.assertEqual(self.put(editor, text), 204)
                self.assert_shows(reader, text)
            for spelling in ("bearer ", "BEARER   "):
                self.assertEqual(self.put(editor, spelling, spelling + self.token), 204)
                self.assert_shows(reader, spelling)
        with self.serving() as server, self.client(server) as reader:
            self.assert_shows(reader, FIRST)

    def test_refuses_all_but_the_editor(self):
        with self.serving() as server, self.client(server) as client:
            for case, sent, challenge in (
                ("nothing", [], NOT_SENT),
                ("another scheme", ["Basic " + self.token], NOT_SENT),
                ("twice", ["Bearer " + self.token] * 2, NOT_SENT),
                ("no token", ["Bearer"], NOT_SENT),
                ("no space", ["Bearer" + self.token], NOT_SENT),
                ("a longer scheme", ["BearerX " + self.token], NOT_SENT),
                ("one byte less", ["Bearer " + self.token[:-1]], NOT_VALID),
                ("one byte more", ["Bearer " + self.token + "0"], NOT_VALID),
                ("another last byte", ["Bearer " + self.token[:-1] + "g"], NOT_VALID),
                ("another first byte", ["Bearer g" + self.token[1:]], NOT_VALID),
            ):
                with self.subTest(case):
                    body = content("mine")
                    client.putrequest("PUT", "/notice")
                    client.putheader("Content-Type", "application/json")
                    client.putheader("Content-Length", str(len(body)))
                    for value in sent:
                        client.putheader("Authorization", value)
                    client.endheaders(body)
                    response = client.getresponse()
                    self.assertEqual((response.status, response.read()), (401, b""))
                    self.assertEqual(response.headers.get_all("WWW-Authenticate"), [challenge])
                    self.assert_shows(client, FIRST)

    def test_keeps_the_notice_when_it_cannot_read_a_new_one(self):
        editor = dict(JSON, Authorization="Bearer " + self.token)
        with self.serving() as server, self.client(server) as client:
            for body, fields, status in (
                (b'{"text": ', editor, 400),
                (b'{"text": 1}', editor, 422),
                (b"{}", editor, 422),
                (content("new"), dict(editor, **{"Content-Type": "text/plain"}), 415),
                (content("new"), dict(editor, **{"Content-Range": "bytes 0-14/30"}), 400),
                (content("x" * MOST_CONTENT), editor, 413),
            ):
                with self.subTest(status=status, body=body[:20]):
                    self.assertEqual(self.ask(client, "PUT", "/notice", body, fields)[0], status)
                    self.assert_shows(client, FIRST)
            longest = "x" * (MOST_CONTENT - len(content("")))
            self.assertEqual(self.put(client, longest), 204)
            self.assert_shows(client, longest)

    def test_shows_whole_notices_while_several_editors_change_them(self):
        texts = [str(name) * 1000 for name in range(4)]

        def edit(server, text):
            with self.client(server) as client:
                for _ in range(25):
                    self.assertEqual(self.put(client, text), 204)
                    self.assertIn(json.loads(self.ask(client, "GET", "/notice")[2])["text"], texts)

        with ThreadPoolExecutor(4) as editors, self.serving() as server:
            for done in [editors.submit(edit, server, text) for text in texts]:
                done.result()

    def test_lets_the_pages_of_one_origin_in(self):
        allowed, preflight = "Access-Control-Allow-Origin", {"Access-Control-Request-Method": "PUT"}
        with self.serving() as server, self.client(server) as browser:
            for origin, sees in ((PAGE, PAGE), ("https://evil.example", None), (PAGE + ".evil.example", None), ("null", None)):
                with self.subTest(origin=origin):
                    status, fields, _ = self.ask(browser, "GET", "/notice", fields={"Origin": origin})
                    self.assertEqual((status, fields[allowed], fields["Vary"]), (200, sees, "Origin"))
                    status, fields, _ = self.ask(browser, "PUT", "/notice", content("mine"), dict(JSON, Origin=origin))
                    self.assertEqual((status, fields[allowed]), (401, sees))
                    status, fields, _ = self.ask(browser, "OPTIONS", "/notice", fields=dict(preflight, Origin=origin))
                    self.assertEqual((status, fields[allowed]), (204, sees))
                    self.assertEqual(fields["Access-Control-Allow-Methods"], sees and "PUT")
                    self.assertEqual(fields["Access-Control-Allow-Headers"], sees and "Authorization, Content-Type")
                    self.assertIsNone(fields["Access-Control-Allow-Credentials"])

    def counted(self, client):
        status, fields, body = self.ask(client, "GET", "/metrics")
        self.assertEqual((status, fields.get_content_type(), fields.get_param("version")), (200, "text/plain", "0.0.4"))
        found = re.findall(r'^rill_http_responses_total\{code="(.)xx"\} (\d+)$', body.decode(), re.MULTILINE)
        return {digit: int(number) for digit, number in found}

    def test_counts_its_replies(self):
        with self.serving() as server, self.client(server) as client:
            before = self.counted(client)
            for _ in range(3):
                self.assert_shows(client, FIRST)
            self.assertEqual(self.put(client, "mine", "Bearer x"), 401)
            self.assertEqual(self.put(client, "x" * MOST_CONTENT), 413)
            self.assertEqual(self.ask(client, "GET", "/nowhere")[0], 404)
            after = self.counted(client)
            self.assertEqual(before.keys(), {"2", "3", "4", "5"})
            self.assertEqual({digit: after[digit] - before[digit] for digit in after}, {"2": 3, "3": 0, "4": 3, "5": 0})

    def calls(self, server):
        with self.client(server) as client:
            return sum(self.counted(client).values())

    def looks(self, server, port):
        """How often the server has called the application, and what the kernel holds for the client at this port, each time that this
        is seen. Ends with the connection."""
        deadline = time.monotonic() + LONGEST_CONNECTION
        while held := server.held(port):
            self.assertLess(time.monotonic(), deadline)
            calls = self.calls(server)
            if server.held(port) == held:
                yield calls, held
            time.sleep(0.05)

    def requests_left(self, server, length, waits):
        """A client sends many requests and reads nothing. It resets its connection, or if the server `waits` so many seconds, it lets
        them pass. Returns how many requests the server had read by then and never gave to the application."""
        request = b"GET /notice HTTP/1.1\r\nHost: a\r\nA: %s\r\n\r\n" % (b"a" * length)
        started = time.monotonic()
        with server.connect() as connection:
            connection.send(request)
            while not first_response(connection.received, b"GET"):
                some = connection.socket.recv(65536)
                self.assertTrue(some, connection.received)
                self.assertLess(time.monotonic(), started + PATIENCE)
                connection.received += some
            size = len(connection.received)
        before, sent, was_reset, started = self.calls(server), 0, False, time.monotonic()
        with server.connect() as stalled:
            stalled.socket.setblocking(False)
            with contextlib.suppress(BlockingIOError):
                while time.monotonic() < started + PATIENCE:
                    sent += stalled.socket.send((request * 1000)[sent % len(request) :])
            last, alike = None, 0
            for look in self.looks(server, stalled.socket.getsockname()[1]):
                if alike >= 5 and look[1] == last[1]:
                    self.assertEqual(look, last)
                last, alike = look, alike + 1 if look == last else 1
                if not waits and alike == 5:
                    stalled.socket.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
                    stalled.socket.close()
                    was_reset = True
            if waits:
                self.assertGreaterEqual(time.monotonic() - started, waits)
            else:
                self.assertTrue(was_reset)
            for _ in range(PATIENCE * 20):
                if server.sockets() == 1:
                    break
                time.sleep(0.05)
            self.assertEqual(server.sockets(), 1)
        if not last:
            return 0
        calls, (written, unread) = last
        if (calls - before) * size <= written:
            return 0
        self.assertLess((calls - before) * size, written + MOST_UNSENT + size)
        self.assertEqual(self.calls(server), calls)
        return (sent - unread) // len(request) - (calls - before)

    def assert_leaves_requests(self, server, waits=0):
        """The replies are long, so the server has far more requests from one read than it answers before it waits for room. Where it stands
        then depends on the length of the requests and on the kernel, so this tries some lengths."""
        with self.client(server) as client:
            self.assertEqual(self.put(client, "x" * LONG), 204)
        self.assertTrue(any(self.requests_left(server, length, waits) > 0 for length in range(0, 100, 5)))

    def test_gives_no_request_to_the_application_after_a_reset(self):
        with self.serving() as server:
            self.assert_leaves_requests(server)

    def test_gives_no_request_to_the_application_once_the_time_is_up(self):
        with self.serving(MAX_WAIT_SECONDS=1, LINGER_SECONDS=1) as server:
            self.assert_leaves_requests(server, waits=1)

    def test_describes_itself(self):
        with self.serving() as server, self.client(server) as client:
            status, fields, body = self.ask(client, "GET", "/openapi.json")
            self.assertEqual((status, fields["Content-Type"]), (200, "application/json"))
            self.assertEqual(body, json.dumps(DOCUMENT, separators=(",", ":")).encode())

    def test_does_not_start_with_a_wrong_setting(self):
        for settings, told in (
            ({}, "not set: NOTICE_TOKEN\n"),
            ({"NOTICE_TOKEN": self.token[:31]}, "not 32 to 256 letters, digits and -._~+/: NOTICE_TOKEN\n"),
            ({"NOTICE_TOKEN": self.token * 8 + "0"}, "not 32 to 256 letters, digits and -._~+/: NOTICE_TOKEN\n"),
            ({"NOTICE_TOKEN": self.token + " "}, "not 32 to 256 letters, digits and -._~+/: NOTICE_TOKEN\n"),
            ({"NOTICE_TOKEN": self.token, "RILL_PORT": "none"}, "not 1 to 19 decimal digits: RILL_PORT\n"),
        ):
            with self.subTest(told=told):
                others = {name: value for name, value in os.environ.items() if not name.startswith(("RILL_", "NOTICE_"))}
                done = subprocess.run([NOTICE], env=dict(others, **settings), capture_output=True, encoding="utf-8", timeout=PATIENCE)
                self.assertEqual((done.returncode, done.stdout, done.stderr), (2, "", told))


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
