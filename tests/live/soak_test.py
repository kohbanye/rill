#!/usr/bin/env python3
"""Tests of what soak.py says of the replies of examples/notes while the database is lost, and of dates. They need no server.

@req REQ-REL-003, REQ-HTTP-020
"""

import json
import random
import time
import unittest
from concurrent.futures import Future
from unittest import mock

import client
import soak

UNAVAILABLE = soak.Response(503, False, b"")
ADDED = soak.Response(204, False, b"")


class Database:
    """The table alone."""

    def __init__(self):
        self.rows = []

    def ask(self, statement):
        if "pg_stat_activity" in statement:
            return "1"
        rows, self.rows = self.rows, []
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

    def turn(self, *replies, passed=0.01):
        """One in which each reply is that to a new note, or to a list if it is one."""
        self.notes.begin_turn()
        texts = []
        for reply in replies:
            if reply in (ADDED, UNAVAILABLE):
                texts.append("note {}".format(self.now + len(texts)))
                self.notes.sent.add(texts[-1])
        self.notes.all_have_asked()
        self.now += passed
        new = iter(texts)
        for reply in replies:
            if reply in (ADDED, UNAVAILABLE):
                self.assertTrue(self.notes.is_right(reply, next(new)))
            elif reply is None:
                self.assertTrue(self.notes.is_right(UNAVAILABLE, None))
            else:
                self.assertTrue(self.is_right_list(reply))
        self.notes.end_turn()
        return texts

    def is_right_list(self, texts):
        return self.notes.is_right(soak.Response(200, False, json.dumps([{"text": text} for text in texts]).encode()), None)

    def lose(self):
        self.notes.lose_database(is_restart=False)
        self.now += 2
        self.turn([])
        self.assertTrue(self.notes.is_lost)
        return self.turn(UNAVAILABLE, None)[0]

    def test_a_list_may_be_refused_only_while_the_database_is_lost(self):
        self.assertFalse(self.notes.is_right(UNAVAILABLE, None))
        self.lose()
        self.loss.set_result(self.now)
        self.now += 1
        self.turn([])
        self.assertFalse(self.notes.is_losing())
        self.assertFalse(self.notes.is_right(UNAVAILABLE, None))

    def test_only_a_turn_that_began_after_the_loss_shows_recovery(self):
        self.lose()
        self.loss.set_result(self.now + 0.005)
        self.turn([])
        self.assertTrue(self.notes.is_losing())
        self.turn(None, [])
        self.assertTrue(self.notes.is_losing())
        self.turn([])
        self.assertFalse(self.notes.is_losing())

    def test_a_late_recovery_fails_even_if_the_turn_is_right(self):
        self.lose()
        self.loss.set_result(self.now)
        self.now += 0.01
        with self.assertRaisesRegex(soak.Failure, "within 10 s"):
            self.turn([], passed=10)

    def test_a_note_that_was_refused_and_then_seen_has_to_stay(self):
        text = self.lose()
        self.turn([])
        self.turn([text])
        self.assertFalse(self.is_right_list([]))
        with self.assertRaisesRegex(soak.Failure, "0 notes in the table, and 1 were added"):
            self.notes.empty()

    def test_a_note_that_was_refused_may_be_in_the_table_or_not(self):
        for is_there in (False, True):
            text = self.lose()
            self.notes.database.rows = [text] * is_there
            self.notes.empty()
            self.setUp()

    def test_notes_can_be_added_when_the_database_leaves(self):
        self.notes.lose_database(is_restart=True)
        self.notes.kept = {str(number) for number in range(soak.MOST_NOTES)}
        self.notes.database.rows = sorted(self.notes.kept)
        self.now += 2
        self.notes.end_turn()
        for _ in range(soak.CLIENTS):
            self.notes.requests()
        self.notes.other.submit.assert_not_called()
        self.notes.all_have_asked()
        self.notes.other.submit.assert_called_once()
        self.assertGreater(self.notes.interrupted, 0)

    def test_a_run_in_which_no_loss_met_a_new_note_fails(self):
        self.notes.losses, self.notes.added = 1, 1
        with self.assertRaisesRegex(soak.Failure, "no note was being added"):
            self.notes.end()


class DateTest(unittest.TestCase):
    def test_a_date_is_within_the_time_in_which_the_reply_was_made(self):
        now = time.time()

        def dated(seconds):
            return time.strftime(client.DATE, time.gmtime(now + seconds))

        for seconds in (-12, -1, 0, 2):
            client.check_date(dated(seconds), now - 10)
        for seconds in (-86400, -15, 6, 86400):
            with self.assertRaises(client.BadResponse):
                client.check_date(dated(seconds), now - 10)


if __name__ == "__main__":
    unittest.main()
