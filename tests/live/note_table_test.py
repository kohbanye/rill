#!/usr/bin/env python3
"""Tests of `examples/note_table` with a PostgreSQL server. Build //examples/note_table first.

The proofs take the database at its word. These tests are of what its catalogue then says of one table or another.

@req REQ-DB-003, REQ-APP-003
"""

import os
import secrets
import socket
import subprocess
import unittest

from client import ROOT
from postgres import Postgres

NOTE_TABLE = ROOT / "bazel-bin/examples/note_table/note_table"
WAIT = 10
PATIENCE = 60
NOTE = "CREATE TABLE note (text text NOT NULL)"
AGREES = (0, b"")
NO_TABLE = (1, b"no such table\n")
MAY_BE_NULL = (1, b"column may be NULL: text\n")
NEEDS_VALUE = (1, b"column needs a value and is not in the schema: extra\n")
NO_SESSION = (3, b"no session with the database could be opened\n")


class NoteTableTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE reader LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP SCHEMA IF EXISTS public, other CASCADE", "CREATE SCHEMA public", "CREATE SCHEMA other",
            "GRANT USAGE ON SCHEMA public, other TO reader", "ALTER ROLE reader RESET search_path",
        )

    def checked(self, **settings):
        """The status of the program and what it says on standard error."""
        environment = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}
        wanted = dict(PORT=self.database.port, USER="reader", DATABASE="postgres", PASSWORD=self.password, WAIT_SECONDS=WAIT)
        environment.update({"RILL_DB_" + name: str(value) for name, value in dict(wanted, **settings).items()})
        done = subprocess.run([NOTE_TABLE], env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=PATIENCE)
        self.assertEqual(done.stdout, b"")
        return done.returncode, done.stderr

    def assert_told(self, expected, *statements):
        if statements:
            self.database.ask(*statements)
        self.assertEqual(self.checked(), expected)

    def test_no_table(self):
        self.assert_told(NO_TABLE)

    def test_table_of_notes(self):
        self.assert_told(AGREES, NOTE)

    def test_column_may_be_null(self):
        self.assert_told(MAY_BE_NULL, "CREATE TABLE note (text text)")

    def test_column_of_another_type(self):
        self.assert_told((1, b"column has type 20: text\n"), "CREATE TABLE note (text bigint NOT NULL)")

    def test_not_null_that_is_not_valid(self):
        self.assert_told(
            MAY_BE_NULL, "CREATE TABLE note (text text)", "ALTER TABLE note ADD CONSTRAINT filled NOT NULL text NOT VALID"
        )

    def test_extra_column_that_is_nullable(self):
        self.assert_told(AGREES, NOTE, "ALTER TABLE note ADD extra text")

    def test_extra_column_with_a_default(self):
        self.assert_told(AGREES, NOTE, "ALTER TABLE note ADD extra text NOT NULL DEFAULT 'a'")

    def test_extra_column_that_needs_a_value(self):
        self.assert_told(NEEDS_VALUE, NOTE, "ALTER TABLE note ADD extra text NOT NULL")

    def test_extra_column_of_a_domain_that_is_not_null(self):
        self.assert_told(NEEDS_VALUE, NOTE, "CREATE DOMAIN filled AS text NOT NULL", "ALTER TABLE note ADD extra filled")

    def test_extra_column_of_a_domain_with_a_default(self):
        self.assert_told(AGREES, NOTE, "CREATE DOMAIN preset AS text DEFAULT 'a'", "ALTER TABLE note ADD extra preset NOT NULL")

    def test_column_of_a_domain_over_text(self):
        self.assert_told(AGREES, "CREATE DOMAIN words AS text", "CREATE TABLE note (text words NOT NULL)")

    def test_column_that_is_always_generated(self):
        self.assert_told(
            (1, b"column is always generated: text\n"), "CREATE TABLE note (text text NOT NULL GENERATED ALWAYS AS ('a') STORED)"
        )

    def test_view(self):
        self.assert_told(NO_TABLE, "CREATE VIEW note AS SELECT 'a'::text AS text")

    def test_partitioned_table(self):
        self.assert_told(AGREES, NOTE + " PARTITION BY LIST (text)")

    def test_column_that_only_the_partition_keeps_from_null(self):
        self.assert_told(
            MAY_BE_NULL, "CREATE TABLE note (text text) PARTITION BY LIST (text)", "CREATE TABLE one (text text NOT NULL)",
            "ALTER TABLE note ATTACH PARTITION one DEFAULT"
        )

    def test_table_in_another_schema(self):
        self.assert_told(NO_TABLE, "CREATE TABLE other.note (text text NOT NULL)")
        self.assert_told(AGREES, "ALTER ROLE reader SET search_path = other")

    def test_nothing_listens(self):
        with socket.socket() as reserved:
            reserved.bind(("127.0.0.1", 0))
            self.assertEqual(self.checked(PORT=reserved.getsockname()[1]), NO_SESSION)

    def test_wrong_password(self):
        self.assertEqual(self.checked(PASSWORD=secrets.token_hex(16)), NO_SESSION)

    def test_catalogue_that_may_not_be_read(self):
        self.database.ask(NOTE, "REVOKE SELECT ON pg_catalog.pg_attribute FROM PUBLIC")
        try:
            self.assertEqual(self.checked(), (3, b"the database gave no answer\n"))
        finally:
            self.database.ask("GRANT SELECT ON pg_catalog.pg_attribute TO PUBLIC")
        self.assert_told(AGREES)

    def test_wrong_setting(self):
        self.assertEqual(self.checked(PORT=0), (2, b"not a value that it can have: RILL_DB_PORT\n"))


if __name__ == "__main__":
    unittest.main()
