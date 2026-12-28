#!/usr/bin/env python3
"""Tests of what soak.py says of the replies of examples/notes while the database is lost, and of dates. They need no server.

@req REQ-REL-003, REQ-HTTP-020
"""

import contextlib
import io
import json
import random
import re
import socket
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import Future
from pathlib import Path
from unittest import mock

import client
import postgres
import soak

UNAVAILABLE = soak.Response(503, False, b"")
ADDED = soak.Response(204, False, b"")


class Database:
    """The table alone."""

    def __init__(self):
        self.rows, self.holding, self.session = [], mock.MagicMock(), mock.MagicMock()

    def ask(self, statement):
        rows = self.rows
        if "DELETE" in statement:
            self.rows = []
        return json.dumps(rows)


class NotesTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        clock = mock.patch.object(soak.time, "monotonic", lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)
        self.notes = soak.Notes(random.Random(1), 8)
        self.notes.database, self.notes.other = Database(), mock.Mock()
        self.loss = self.notes.other.submit.return_value = Future()

    def turn(self, *replies, stored=(), passed=0.01):
        """One in which each reply is that to a new note, or to a list if it is one or None, which is refused. The new notes whose
        numbers are in `stored` get into the table, as do those that the server says it has added."""
        self.notes.begin_turn()
        texts = {}
        for number, reply in enumerate(replies):
            if reply in (ADDED, UNAVAILABLE):
                texts[number] = "note {} {}".format(self.now, number)
                self.notes.sent.add(texts[number])
                if reply == ADDED or number in stored:
                    self.notes.database.rows.append(texts[number])
        self.notes.all_have_asked()
        self.now += passed
        for number, reply in enumerate(replies):
            if number in texts:
                self.assertTrue(self.notes.is_right(reply, texts[number]))
            elif reply is None:
                self.assertTrue(self.notes.is_right(UNAVAILABLE, None))
            else:
                self.assertTrue(self.is_right_list(reply))
        self.notes.end_turn()
        return list(texts.values())

    def is_right_list(self, texts):
        return self.notes.is_right(soak.Response(200, False, json.dumps([{"text": text} for text in texts]).encode()), None)

    def lose(self, **more):
        self.notes.lose_database(is_restart=False)
        self.now += 2
        self.turn([])
        self.assertTrue(self.notes.is_lost)
        return self.turn(UNAVAILABLE, None, **more)[0]

    def test_a_list_may_be_refused_only_while_the_database_is_lost(self):
        self.assertFalse(self.notes.is_right(UNAVAILABLE, None))
        self.lose()
        self.loss.set_result(self.now)
        self.now += 1
        self.turn([], ADDED)
        self.assertFalse(self.notes.is_losing())
        self.assertFalse(self.notes.is_right(UNAVAILABLE, None))

    def test_only_a_turn_with_a_right_list_and_a_new_note_shows_recovery(self):
        self.lose()
        self.loss.set_result(self.now)
        for replies, is_losing in (((None, [], ADDED), True), (([],), True), (([], ADDED), False)):
            listed = list(self.notes.database.rows)
            self.turn(*(listed if reply == [] else reply for reply in replies))
            self.assertEqual(self.notes.is_losing(), is_losing, replies)

    def test_a_server_that_no_longer_adds_notes_has_not_recovered(self):
        self.lose()
        self.loss.set_result(self.now)
        with self.assertRaisesRegex(soak.Failure, "within 10 s"):
            for _ in range(200):
                self.turn([], UNAVAILABLE, passed=0.1)
                self.assertTrue(self.notes.is_losing())
                self.assertLess(len(self.notes.unsure), soak.CLIENTS)

    def test_a_late_recovery_fails_even_if_the_turn_is_right(self):
        self.lose()
        self.loss.set_result(self.now)
        self.now += 0.01
        with self.assertRaisesRegex(soak.Failure, "within 10 s"):
            self.turn([], ADDED, passed=10)

    def test_a_note_that_was_refused_and_then_seen_has_to_stay(self):
        text = self.lose()
        self.turn([])
        self.turn([text])
        self.assertFalse(self.is_right_list([]))
        with self.assertRaisesRegex(soak.Failure, "0 notes in the table, and 1 were added"):
            self.notes.empty()

    def test_a_note_that_was_refused_but_is_in_the_table_has_to_be_listed(self):
        text = self.lose(stored=[0])
        self.notes.begin_turn()
        self.loss.set_result(self.now)
        self.assertTrue(self.is_right_list([]))
        self.notes.end_turn()
        self.assertFalse(self.is_right_list([]))
        self.assertTrue(self.is_right_list([text]))

    def test_the_first_turn_after_a_loss_already_has_to_list_it(self):
        text = self.lose(stored=[0])
        self.loss.set_result(self.now)
        self.now += 1
        self.notes.begin_turn()
        self.assertFalse(self.is_right_list([]))
        self.assertTrue(self.is_right_list([text]))

    def test_a_loss_that_ends_as_a_turn_begins_is_over_only_in_the_next(self):
        text = self.lose(stored=[0])
        ends_now = iter([False])
        with mock.patch.object(self.loss, "done", lambda: next(ends_now, True)):
            self.loss.set_result(self.now)
            self.turn([], ADDED)
            self.assertTrue(self.notes.is_losing())
            self.assertFalse(self.is_right_list([]))
            self.notes.lists = []
            self.turn(list(self.notes.kept), ADDED)
        self.assertIn(text, self.notes.kept)
        self.assertFalse(self.notes.is_losing())

    def test_only_the_time_to_read_the_table_after_the_turn_is_not_the_servers(self):
        for refused_turns, is_in_time in ((1, True), (3, False)):
            self.setUp()
            self.lose()
            self.loss.set_result(self.now)
            ask = self.notes.database.ask

            def ask_slowly(statement):
                self.now += 4
                return ask(statement)

            with self.subTest(refused_turns), mock.patch.object(self.notes.database, "ask", ask_slowly):
                with contextlib.nullcontext() if is_in_time else self.assertRaisesRegex(soak.Failure, "within 10 s"):
                    for _ in range(refused_turns):
                        self.turn([], None)
                    self.turn([], ADDED)
                    self.assertFalse(self.notes.is_losing())

    def test_the_time_to_read_the_table_after_a_late_turn_does_not_excuse_it(self):
        self.lose()
        self.loss.set_result(self.now)
        self.notes.begin_turn()
        ask = self.notes.database.ask

        def ask_slowly(statement):
            self.now += 5
            return ask(statement)

        with mock.patch.object(self.notes.database, "ask", ask_slowly), self.assertRaisesRegex(soak.Failure, "within 10 s"):
            self.turn([], ADDED, passed=12)

    def test_a_note_that_was_refused_and_is_not_in_the_table_may_not_be_listed(self):
        text = self.lose()
        self.assertTrue(self.is_right_list([text]))
        self.notes.lists = []
        self.loss.set_result(self.now)
        self.turn([])
        self.assertFalse(self.is_right_list([text]))

    def test_a_note_waits_to_be_added_when_the_database_leaves(self):
        for seed in range(50):
            self.setUp()
            self.notes.source.seed(seed)
            self.notes.lose_database(is_restart=True)
            self.notes.kept = {str(number) for number in range(soak.MOST_NOTES)}
            self.notes.database.rows = sorted(self.notes.kept)
            self.now += 2
            self.notes.end_turn()
            self.notes.database.holding.assert_called_once()
            self.notes.requests()
            self.assertEqual(len(self.notes.sent), 1)
            self.notes.other.submit.assert_not_called()
            self.notes.all_have_asked()
            self.notes.other.submit.assert_called_once()

    def test_half_of_the_waiting_notes_are_interrupted_before_they_can_be_added(self):
        done, there = [], {1: "t", 2: "f", 3: "t", 4: "t"}

        def ask(statement):
            if "terminate" in statement:
                ended = [int(number) for number in re.search("{(.*)}", statement)[1].split(",")]
                done.append(ended)
                for session in ended:
                    del there[session]
                return ""
            if "count" in statement:
                return "0"
            return "\n".join("{}|{}".format(*session) for session in there.items())

        self.notes.owner = mock.Mock(ask=ask)
        self.notes.held.callback(done.append, "unlocked")
        self.notes.is_restart = False
        self.notes.leave()
        self.assertEqual(done, [[1, 3], "unlocked", [4, 2]])
        self.assertEqual(self.notes.interrupted, 2)

    def test_the_session_that_ends_the_others_is_closed_only_between_rounds(self):
        close = self.notes.database.session.return_value.__exit__
        self.lose()
        self.loss.set_result(self.now)
        self.turn([], ADDED)
        self.assertFalse(self.notes.is_losing())
        close.assert_not_called()
        self.notes.lose_database(is_restart=False)
        close.assert_called_once()

    def test_all_is_cleaned_up_even_if_the_lock_is_not_released(self):
        with mock.patch.object(soak, "Postgres") as started, mock.patch.object(soak, "Server") as server:
            started.return_value.port = 1
            with self.assertRaisesRegex(RuntimeError, "hangs"), self.notes.serving():
                self.notes.lose_database(is_restart=False)
                self.notes.held.callback(mock.Mock(side_effect=RuntimeError("hangs")))
            server.return_value.stop.assert_called_once()
            started.return_value.session.return_value.__exit__.assert_called_once()
            started.return_value.remove.assert_called_once()

    def test_a_run_with_fewer_losses_than_were_due_fails(self):
        self.lose()
        with self.assertRaisesRegex(soak.Failure, "lost 1 times instead of 2"):
            self.notes.end(losses=2)

    def test_notes_added_during_a_loss_do_not_make_up_for_those_refused_without_one(self):
        self.notes.added, self.notes.refused = 5, 95
        self.lose()
        self.loss.set_result(self.now)
        self.turn(*[ADDED] * 20)
        self.turn([*self.notes.kept], *[ADDED] * 20)
        self.assertEqual(self.notes.added, 45)
        with self.assertRaisesRegex(soak.Failure, "only 5 notes were added, and 95 were refused"):
            self.notes.end(losses=1)

    def test_a_database_that_does_not_come_back_is_what_the_soak_reports(self):
        for ends_in_turn in (True, False):
            self.setUp()
            self.lose()
            unreachable = mock.patch.object(self.notes.database, "ask", side_effect=RuntimeError("no connection"))
            with self.subTest(ends_in_turn), unreachable, self.assertRaisesRegex(RuntimeError, "not started"):
                if ends_in_turn:
                    self.notes.begin_turn()
                self.loss.set_exception(RuntimeError("not started"))
                if ends_in_turn:
                    self.notes.end_turn()
                else:
                    self.notes.begin_turn()


class TurnTest(unittest.TestCase):
    def test_an_interim_response_is_reported_as_a_wrong_one(self):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            theirs.send(b"x")
            connection = mock.Mock(socket=ours, date=None, received=b"")
            connection.response.return_value = soak.Response(100, False, b"")
            with self.assertRaisesRegex(soak.Failure, "status=100"):
                soak.turn([connection], soak.Echo(random.Random(1)), soak.Times(), soak.Dates())


class SessionTest(unittest.TestCase):
    def test_a_psql_that_does_not_end_is_killed(self):
        with tempfile.TemporaryDirectory() as folder:
            psql = Path(folder, "psql")
            answer = "while read -r line; do [ \"$line\" != '\\echo done' ] || echo done; done"
            psql.write_text("#!/bin/bash\necho $$\n{}\nexec sleep 60\n".format(answer))
            psql.chmod(0o755)
            database = mock.Mock(programs=Path(folder), environment={}, login={}, psql=lambda: ["psql"])
            with mock.patch.object(postgres, "PATIENCE", 0.5), self.assertRaises(subprocess.TimeoutExpired):
                with postgres.Postgres.session(database) as session:
                    number = int(session.ask("SELECT 1"))
            self.assertFalse(Path("/proc", str(number)).exists())


class MainTest(unittest.TestCase):
    def test_a_failure_shows_what_the_database_logged(self):
        for error in (soak.Failure("made up"), RuntimeError("made up"), subprocess.TimeoutExpired("made up", 60)):
            said = io.StringIO()
            with (
                self.subTest(error), mock.patch.multiple(soak, soak=mock.Mock(side_effect=error), Server=mock.Mock()),
                mock.patch.object(soak, "Postgres") as postgres, mock.patch.object(soak.sys, "argv", ["soak.py", "--notes"]),
                contextlib.redirect_stdout(said),
            ):
                database = postgres.return_value
                database.port = 1
                database.last_logged.side_effect = lambda _: self.assertFalse(database.remove.called) or "it stood still"
                self.assertEqual(soak.main(), 1)
                self.assertRegex(said.getvalue(), r"(?s)made up.*it stood still")
                database.remove.assert_called_once()


def dated(seconds):
    return time.strftime(client.DATE, time.gmtime(seconds))


class StalledTest(unittest.TestCase):
    """The clock stands at 100 s, and the client connected at 90 s or as said."""

    def check(self, date=98, began=90, status=408):
        connection = mock.Mock(date=dated(date))
        connection.rest.return_value = [soak.refused(status)]
        with mock.patch.object(soak.time, "monotonic", lambda: 100.0), mock.patch.object(soak.time, "time", lambda: 100.0):
            soak.check_stalled(connection, began, began)

    def test_a_refusal_is_in_time_and_dated_when_it_was_made(self):
        self.check()
        for wrong in (dict(began=93), dict(began=81, date=95), dict(date=94), dict(date=104), dict(status=400)):
            with self.subTest(wrong), self.assertRaises((soak.Failure, client.BadResponse)):
                self.check(**wrong)


class DateTest(unittest.TestCase):
    def test_a_date_is_within_the_time_in_which_the_reply_was_made(self):
        for seconds in (988, 999, 1000, 1002):
            client.check_date(dated(seconds), 990, 1000)
        for seconds in (0, 985, 1006, 90000):
            with self.assertRaises(client.BadResponse):
                client.check_date(dated(seconds), 990, 1000)

    def test_a_date_may_have_spaces_around_it(self):
        ours, theirs = socket.socketpair()
        with ours, theirs, mock.patch.object(client.socket, "create_connection", return_value=ours):
            with mock.patch.object(ours.__class__, "setsockopt", create=True):
                connection = client.Connection(0)
            for after in ("", "Connection: keep-alive\r\n"):
                reply = "HTTP/1.1 204 No Content\r\nDate:\t {{}} \t\r\n{}\r\n".format(after)
                now = dated(time.time())
                theirs.sendall(reply.format(now).encode())
                self.assertEqual((connection.response(), connection.date), (ADDED, now))
                theirs.sendall(reply.format(dated(time.time() - 60)).encode())
                with self.assertRaises(client.BadResponse):
                    connection.response()
                connection.received.clear()


if __name__ == "__main__":
    unittest.main()
