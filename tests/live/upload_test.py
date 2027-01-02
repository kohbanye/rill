#!/usr/bin/env python3
"""Tests of bodies that a handler takes in pieces. Build //examples/upload and //tests/uploads_server first.

@req REQ-HTTP-010, REQ-HTTP-019, REQ-HTTP-023, REQ-WEB-003, REQ-WEB-007, REQ-WEB-011
"""

import time
import unittest

from client import PATIENCE, ROOT, CleansUp, Reset, Response, Server, uninterrupted

UPLOAD = ROOT / "bazel-bin/examples/upload/upload"
LIMITED = ROOT / "bazel-bin/tests/uploads_server/uploads_server"
MOST = 1 << 30
USUAL_LIMIT = 2 << 20
CONTINUE = Response(100, False, b"")
PAUSE = 0.1


def head(path, *fields):
    return b"\r\n".join((b"POST " + path + b" HTTP/1.1", b"Host: a", *fields, b"", b""))


def stated(size, path=b"/uploads", *fields):
    return head(path, b"Content-Length: %d" % size, *fields)


def chunked(path=b"/uploads", *fields):
    return head(path, b"Transfer-Encoding: chunked", *fields)


def chunk(content):
    return b"%x\r\n%s\r\n" % (len(content), content)


def counted(size):
    return Response(200, False, b'{"bytes":%d}' % size)


def refused(status):
    return Response(status, True, b"")


class UploadTest(CleansUp):
    def started(self, program, **settings):
        with uninterrupted():
            server = Server(program, **settings)
            self.addCleanup(server.stop)
        return server

    def connected(self, server):
        connection = server.connect()
        self.addCleanup(connection.socket.close)
        return connection

    def send_slowly(self, connection, *pieces):
        for piece in pieces:
            time.sleep(PAUSE)
            connection.send(piece)

    def assert_ends(self, connection):
        try:
            self.assertIsNone(connection.response())
        except Reset:
            self.assertEqual(connection.received, b"")

    def assert_serves(self, server):
        self.assertEqual(self.connected(server).ask(stated(3) + b"abc").status, 200)
        self.assertTrue(server.is_running())

    def wait_for_sockets(self, server, count):
        deadline = time.monotonic() + PATIENCE
        while server.sockets() != count:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.01)


class Example(UploadTest):
    def setUp(self):
        self.server = self.started(UPLOAD)

    def test_counts_a_body_with_a_stated_length(self):
        connection = self.connected(self.server)
        connection.send(stated(10))
        self.send_slowly(connection, b"abc", b"d", b"efghij")
        self.assertEqual(connection.response(), counted(10))

    def test_counts_a_chunked_body_wherever_it_is_cut(self):
        connection = self.connected(self.server)
        body = chunk(b"abc") + b"A;name=value\r\n0123456789\r\n" + chunk(b"\r\n0\r\n\r\n") + b"0\r\nTrailer: a\r\n\r\n"
        for cut in range(1, len(body)):
            connection.send(chunked() + body[:cut])
            time.sleep(0.002)
            connection.send(body[cut:])
            self.assertEqual(connection.response(), counted(20))

    def test_counts_a_body_above_the_usual_limit(self):
        connection, piece = self.connected(self.server), bytes(1 << 16)
        for begins, sends, ends in ((stated(64 * len(piece)), piece, b""), (chunked(), chunk(piece), b"0\r\n\r\n")):
            connection.send(begins)
            for _ in range(64):
                connection.send(sends)
            connection.send(ends)
            self.assertEqual(connection.response(), counted(64 * len(piece)))
        self.assertGreater(64 * len(piece), USUAL_LIMIT)

    def test_answers_several_requests_on_one_connection(self):
        connection = self.connected(self.server)
        connection.send(stated(3) + b"abc" + chunked() + chunk(b"defg") + b"0\r\n\r\n" + stated(0) + head(b"/uploads") + stated(5) + b"hi")
        for size in (3, 4, 0, 0):
            self.assertEqual(connection.response(), counted(size))
        connection.send(b"jkl")
        self.assertEqual(connection.response(), counted(5))
        self.assertEqual(connection.end(), [])

    def test_refuses_a_larger_body_by_its_stated_length(self):
        connection = self.connected(self.server)
        self.assertEqual(connection.ask(stated(MOST + 1)), refused(413))
        self.assert_ends(connection)
        connection = self.connected(self.server)
        self.assertEqual(connection.ask(stated(MOST + 1, b"/uploads", b"Expect: 100-continue")), refused(413))
        self.assert_serves(self.server)

    def test_refuses_malformed_chunks(self):
        for malformed in (b"zz\r\n", b"3\r\nabcd\r\n", b"3\nabc\n"):
            connection = self.connected(self.server)
            connection.send(chunked() + chunk(b"abc"))
            self.send_slowly(connection, malformed)
            self.assertEqual(connection.response(), refused(400))
            self.assert_ends(connection)
        self.assert_serves(self.server)

    def test_invites_the_body_that_a_client_holds_back(self):
        connection = self.connected(self.server)
        for begins, body in ((stated(3, b"/uploads", b"Expect: 100-continue"), b"abc"), (chunked(b"/uploads", b"Expect: 100-continue"), chunk(b"abc") + b"0\r\n\r\n")):
            self.assertEqual(connection.ask(begins), CONTINUE)
            self.assertEqual(connection.ask(body), counted(3))

    def test_outlives_clients_that_leave(self):
        sockets = self.server.sockets()
        for begins in (stated(100) + b"abc", chunked() + chunk(b"abc"), chunked() + b"5\r\nab"):
            connection = self.connected(self.server)
            connection.send(begins)
            self.wait_for_sockets(self.server, sockets + 1)
            time.sleep(PAUSE)
            connection.socket.close()
            self.wait_for_sockets(self.server, sockets)
        self.assert_serves(self.server)

    def test_answers_a_client_that_ends_its_input_after_the_body(self):
        for begins, body in ((stated(4), b"abcd"), (chunked(), chunk(b"abcd") + b"0\r\n\r\n")):
            connection = self.connected(self.server)
            connection.send(begins)
            self.send_slowly(connection, body[:2], body[2:])
            self.assertEqual(connection.end(), [counted(4)])

    def test_answers_others_while_a_client_sends_slowly(self):
        slow = self.connected(self.server)
        slow.send(stated(5))
        for piece in (b"a", b"b", b"c", b"d"):
            slow.send(piece)
            begun = time.monotonic()
            self.assertEqual(self.connected(self.server).ask(stated(3) + b"abc"), counted(3))
            self.assertLess(time.monotonic() - begun, 1)
        slow.send(b"e")
        self.assertEqual(slow.response(), counted(5))

    def test_answers_no_client_that_ends_its_input_within_the_body(self):
        connection = self.connected(self.server)
        connection.send(stated(100) + b"abc")
        self.assertEqual(connection.end(), [])
        self.assert_serves(self.server)


class Slow(UploadTest):
    def test_refuses_a_client_that_stops_within_the_body(self):
        server = self.started(UPLOAD, BODY_SECONDS=1)
        for begins in (stated(100) + b"abc", chunked() + chunk(b"abc")):
            connection = self.connected(server)
            begun = time.monotonic()
            self.assertEqual(connection.ask(begins), refused(408))
            self.assertLess(0.9, time.monotonic() - begun)
            self.assertLess(time.monotonic() - begun, 10)
            self.assert_ends(connection)
        self.assert_serves(server)


class Limited(UploadTest):
    def setUp(self):
        self.server = self.started(LIMITED)

    def test_refuses_a_chunked_body_above_the_limit_of_the_reader(self):
        connection = self.connected(self.server)
        connection.send(chunked(b"/small") + chunk(bytes(500)) + b"0\r\n\r\n")
        self.assertEqual(connection.response(), Response(200, False, b"500"))
        connection.send(chunked(b"/small") + chunk(bytes(400)))
        self.send_slowly(connection, chunk(bytes(101)))
        self.assertEqual(connection.response(), refused(413))
        self.assert_ends(connection)

    def test_sends_an_early_reply_and_closes(self):
        connection = self.connected(self.server)
        self.assertEqual(connection.ask(stated(5000) + bytes(1500)), refused(413))
        self.assert_ends(connection)
        connection = self.connected(self.server)
        connection.send(stated(1500) + bytes(1500) + stated(3) + b"abc")
        self.assertEqual(connection.response(), refused(413))
        self.assert_ends(connection)
        self.assert_serves(self.server)

    def test_gives_a_handler_its_time_anew_with_each_answer_about_the_body(self):
        """Each sleep takes 1.8 of the 3 seconds. Only after a `b` are there two without a read between them. The handler doesn't read to the end, so the
        connection closes."""
        for body, response in ((b"a", Response(200, True, b"rested")), (b"b", refused(503))):
            self.assertEqual(self.connected(self.server).ask(stated(len(body), b"/naps") + body), response)

    def test_gives_pieces_behind_an_access_control(self):
        """The handler replies after the first piece, and so the connection closes. Without the key no body is waited for, and a large one of which a part has come is not
        read to the end."""
        connection = self.connected(self.server)
        connection.send(stated(5000, b"/guarded", b"Authorization: Bearer key"))
        connection.send(b"a")
        self.assertEqual(connection.response(), Response(200, True, b"1"))
        connection = self.connected(self.server)
        self.assertEqual(connection.ask(stated(5000, b"/guarded", b"Authorization: Bearer lock")).status, 401)
        self.assert_ends(connection)
        connection = self.connected(self.server)
        self.assertEqual(connection.ask(stated(1000000, b"/guarded") + bytes(500000)).status, 401)
        self.assert_ends(connection)
        self.assert_serves(self.server)

    def test_sends_an_early_reply_without_inviting_the_body(self):
        connection = self.connected(self.server)
        response = connection.ask(stated(5000, b"/guarded", b"Authorization: Bearer lock", b"Expect: 100-continue"))
        self.assertEqual(response.status, 401)
        self.assert_ends(connection)
        self.assert_serves(self.server)

    def test_gets_the_body_whole_if_the_reader_lacks_the_route(self):
        connection = self.connected(self.server)
        for begins, body in ((stated(900, b"/forgotten"), bytes(900)), (chunked(b"/forgotten"), chunk(bytes(900)) + b"0\r\n\r\n")):
            connection.send(begins)
            self.send_slowly(connection, body[:500], body[500:])
            self.assertEqual(connection.response(), Response(200, False, b"900"))
        self.assertEqual(connection.ask(stated(USUAL_LIMIT + 1, b"/forgotten")), refused(413))
        self.assert_serves(self.server)


if __name__ == "__main__":
    unittest.main()
