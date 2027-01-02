#!/usr/bin/env python3
"""Tests of `RILL_DB_ISOLATION` with a PostgreSQL server. Build //tests/writer and //examples/notes first.

The proofs take the server at its word. These tests are of what it makes of the setting: two single statements that overlap, and no serial order explains.

@req REQ-DB-001, REQ-DB-006
"""

import os
import secrets
import subprocess
import time
import unittest

from client import ROOT, Server
from postgres import Postgres

WRITER = ROOT / "bazel-bin/tests/writer/writer"
NOTES = ROOT / "bazel-bin/examples/notes/notes"
LIST = b"GET /notes HTTP/1.1\r\nHost: a\r\n\r\n"
WAIT = 30
PATIENCE = 60
SERIALIZABLE = {"ISOLATION": "serializable"}
KEEPS_ONE_NAME = """CREATE FUNCTION keeps_one() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF EXISTS (SELECT FROM name) THEN RAISE EXCEPTION 'there is a name'; END IF;
  PERFORM pg_advisory_xact_lock_shared(1);
  RETURN NEW;
END $$"""
WAITING = "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"


class IsolationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.database = Postgres()
        cls.addClassCleanup(cls.database.remove)
        cls.password = secrets.token_hex(16)
        cls.database.ask("CREATE ROLE writer LOGIN PASSWORD '{}'".format(cls.password))

    def setUp(self):
        self.database.ask(
            "DROP SCHEMA public CASCADE", "CREATE SCHEMA public", "GRANT USAGE ON SCHEMA public TO writer",
            "ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT ON TABLES TO writer", "ALTER ROLE writer RESET ALL",
        )

    def settings(self, **more):
        wanted = dict(PORT=self.database.port, USER="writer", DATABASE="postgres", PASSWORD=self.password, WAIT_SECONDS=WAIT, **more)
        return {"DB_" + name: str(value) for name, value in wanted.items()}

    def written_by_two_at_once(self, **more):
        self.database.ask(
            "CREATE TABLE name (text text NOT NULL)", KEEPS_ONE_NAME, "CREATE TRIGGER one BEFORE INSERT ON name FOR EACH ROW EXECUTE FUNCTION keeps_one()"
        )
        environment = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}
        environment.update({"RILL_" + name: value for name, value in self.settings(**more).items()})
        with self.database.holding("SELECT pg_advisory_xact_lock(1)"):
            writers = [self.writer(environment) for _ in range(2)]
            self.wait_until_both_have_looked()
        told = sorted(writer.communicate(timeout=PATIENCE)[0].decode().strip() for writer in writers)
        self.assertEqual([writer.returncode for writer in writers], [0, 0])
        return told, self.database.ask("SELECT count(*) FROM name")

    def writer(self, environment):
        process = subprocess.Popen([WRITER], env=environment, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        return process

    def wait_until_both_have_looked(self):
        deadline = time.monotonic() + WAIT / 2
        while self.database.ask(WAITING) != "2":
            self.assertLess(time.monotonic(), deadline, "the writers don't wait for each other")
            time.sleep(0.05)

    def level_of_a_list(self, **more):
        self.database.ask("CREATE VIEW note AS SELECT current_setting('transaction_isolation') AS text")
        server = Server(NOTES, **self.settings(**more))
        self.addCleanup(server.stop)
        with server.connect() as connection:
            return connection.ask(LIST).body

    def test_without_it_both_writes_are_kept(self):
        self.assertEqual(self.written_by_two_at_once(), (["kept", "kept"], "2"))

    def test_with_it_one_of_two_writes_is_refused(self):
        self.assertEqual(self.written_by_two_at_once(**SERIALIZABLE), (["kept", "refused 40001"], "1"))

    def test_it_counts_more_than_the_setting_of_the_role(self):
        self.database.ask("ALTER ROLE writer SET default_transaction_isolation = 'repeatable read'")
        self.assertEqual(self.written_by_two_at_once(**SERIALIZABLE), (["kept", "refused 40001"], "1"))

    def test_a_server_without_it_reads_at_the_level_of_the_database(self):
        self.assertEqual(self.level_of_a_list(), b'[{"text":"read committed"}]')

    def test_a_server_with_it_reads_at_that_level(self):
        self.assertEqual(self.level_of_a_list(**SERIALIZABLE), b'[{"text":"serializable"}]')


if __name__ == "__main__":
    unittest.main()
