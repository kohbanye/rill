#!/usr/bin/env python3
"""Tests of `Session::read_alone` with a PostgreSQL server. Build //tests/reader first.

The proofs take the server at its word. These tests are of what it really answers to BEGIN, a SELECT and COMMIT that are sent together.

@req REQ-DB-005, REQ-DB-006
"""

import os
import secrets
import subprocess
import unittest

from client import ROOT
from postgres import Postgres

READER = ROOT / "bazel-bin/tests/reader/reader"
WAIT = 10
PATIENCE = 60


class ReadAloneTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE reader LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP SCHEMA public CASCADE", "CREATE SCHEMA public", "GRANT USAGE ON SCHEMA public TO reader",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, UPDATE ON TABLES TO reader",
            "CREATE TABLE second (text text NOT NULL)", "INSERT INTO second VALUES ('a'), ('b')",
        )

    def assert_read(self, expected):
        environment = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}
        wanted = dict(PORT=self.database.port, USER="reader", DATABASE="postgres", PASSWORD=self.password, WAIT_SECONDS=WAIT)
        environment.update({"RILL_DB_" + name: str(value) for name, value in wanted.items()})
        done = subprocess.run([READER], env=environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=PATIENCE)
        self.assertEqual((done.returncode, done.stdout.decode(), done.stderr), (0, "".join(line + "\n" for line in expected), b""))

    def test_rows(self):
        self.database.ask("CREATE TABLE first (text text NOT NULL)")
        self.assert_read(["shown", "shown a b", "shown"])

    def test_refused_select_leaves_a_session_that_can_read(self):
        self.database.ask("CREATE VIEW first AS SELECT (1 / (count(*) - 2))::text AS text FROM second")
        self.assert_read(["refused 22012", "shown a b", "refused 22012"])

    def test_refused_select_that_cannot_be_parsed(self):
        self.assert_read(["refused 42P01", "shown a b", "refused 42P01"])

    def test_function_that_writes(self):
        self.database.ask(
            "CREATE FUNCTION writes() RETURNS text LANGUAGE sql VOLATILE AS 'UPDATE second SET text = text RETURNING text'",
            "CREATE VIEW first AS SELECT writes() AS text",
        )
        self.assert_read(["refused 25006", "shown a b", "refused 25006"])

    def test_level(self):
        self.database.ask("CREATE VIEW first AS SELECT current_setting('transaction_isolation') || ',' || current_setting('transaction_read_only') AS text")
        self.assert_read(["shown serializable,on", "shown a b", "shown serializable,on"])


if __name__ == "__main__":
    unittest.main()
