#!/usr/bin/env python3
"""Tests of the load generator, and a short run of measure.py. Build //tests/live/echo_server first.

They fail if a reply is wrong or missing, or if the generator hides that a server stood still. What they print of the speed of
the server decides nothing, since it depends on the machine.

@req REQ-NFR-001
"""

import atexit
import contextlib
import io
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import namedtuple
from pathlib import Path
from unittest import mock

import measure
import speed
from generator import Exchange, Generator, LoadFailure, echo, end_on_signals

from client import Server

EVERYWHERE = "0-4095"
PERIOD = 0.5
STOPPED = 0.1
PATIENCE = 60

Served = namedtuple("Served", "port process")


def in_session(session):
    """The processes of a session."""
    found = []
    for folder in Path("/proc").glob("[0-9]*"):
        try:
            if (folder / "stat").read_text().rsplit(")", 1)[1].split()[3] == str(session):
                found.append(int(folder.name))
        except OSError:
            continue
    return found


class VersionsTest(unittest.TestCase):
    """The scripts that build the servers of several commits and check them out, with a Bazel that only copies."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "rill")
        scripts = ("tests/load/build-versions.sh", "tests/load/unpack-versions.sh")
        texts = {name: (measure.ROOT / name).read_text() for name in scripts}
        texts.update({"tools/ci/install-rattle.sh": '#!/bin/sh\n[ "$FAIL" != install ]\n', "tools/ci/configure-bazel.sh": "#!/bin/sh\n"})
        texts["bin/bazel"] = """#!/bin/bash
[ "$FAIL" != time ] || exit 124
[ "$FAIL" != time-once ] || [ -e "$BUILDS.tried" ] || { touch "$BUILDS.tried"; exit 124; }
[ "$FAIL" != build ] || exit 1
echo "$(git rev-parse HEAD)" >> "$BUILDS"
for server in tests/live/echo_server examples/notes; do
  mkdir -p bazel-bin/$server
  [ "$FAIL$server" = copytests/live/echo_server ] || git rev-parse HEAD > bazel-bin/$server/${server##*/}
done
"""
        for name, text in texts.items():
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(text)
            file.chmod(0o755)
        self.git("init", "--quiet")
        self.commits = [self.commit(text) for text in ("one", "two", "three")]
        self.builds = Path(folder.name, "builds")

    def git(self, *arguments):
        return subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=a", "-c", "user.email=a@example.com", *arguments], cwd=self.root, check=True, capture_output=True, encoding="utf-8").stdout.strip()

    def commit(self, text):
        (self.root / "text").write_text(text)
        self.git("add", "--all")
        self.git("commit", "--quiet", "--message", text)
        return self.git("rev-parse", "HEAD")

    def build(self, *versions, baseline=None, fail=""):
        (self.root / "tests/load/baseline").write_text((baseline or self.commits[0]) + "\n")
        self.builds.write_text("")
        subprocess.run("rm -rf versions && git worktree prune", shell=True, cwd=self.root, check=True)
        environment = dict(os.environ, PATH="{}:{}".format(self.root / "bin", os.environ["PATH"]), FAIL=fail, BUILDS=str(self.builds), GIT_DIR="/none")
        done = subprocess.run(["tests/load/build-versions.sh", "servers.tar.gz", *versions], cwd=self.root, env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")
        return done.returncode, done.stdout, self.builds.read_text().split()

    def test_each_version_is_measured_with_its_own_servers(self):
        status, said, built = self.build("baseline", "HEAD^", "HEAD")
        self.assertEqual((status, built), (0, self.commits), said)
        self.assertEqual(self.build("baseline", "HEAD^", "HEAD")[2], [])
        subprocess.run("rm -rf versions built && git worktree prune && GIT_DIR=/none tests/load/unpack-versions.sh servers.tar.gz", shell=True, cwd=self.root, check=True, capture_output=True)
        for number, commit in enumerate(self.commits, 1):
            folder = self.root / "versions" / str(number)
            self.assertEqual(self.git("-C", str(folder), "rev-parse", "HEAD"), commit)
            for server in (measure.ECHO, measure.NOTES):
                self.assertEqual((folder / server).read_text().strip(), commit)

    def test_a_restored_version_that_is_not_whole_is_built_again(self):
        self.build("HEAD")
        folder = self.root / "built" / self.commits[2]
        for spoil in ((folder / measure.ECHO).unlink, lambda: (folder / measure.ECHO).write_text(""), (folder / "sha256").unlink, lambda: (folder / "sha256").write_text("")):
            spoil()
            self.assertEqual(self.build("HEAD")[::2], (0, [self.commits[2]]))

    def test_a_failure_is_not_taken_for_a_version(self):
        for fail in ("install", "build", "copy", "time"):
            for version in ("HEAD", "baseline"):
                with self.subTest(fail, version=version):
                    status, said, _ = self.build(version, fail=fail)
                    is_left_out = (fail, version) == ("time", "baseline")
                    self.assertEqual("is left out" in said, is_left_out, said)
                    if not is_left_out:
                        self.assertNotEqual(status, 0, said)
                    self.assertEqual([path.name for path in (self.root / "built").iterdir() if path.name not in ("order", "new")], [])

    def test_a_script_that_cannot_tell_the_variables_of_a_hook_stops(self):
        (self.root / "bin/git").write_text("#!/bin/sh\n[ \"$2\" != --local-env-vars ] || exit 128\necho git >> \"$BUILDS\"\n")
        (self.root / "bin/git").chmod(0o755)
        self.assertEqual(self.build("HEAD")[::2], (128, []))

    def test_a_baseline_that_takes_too_long_may_be_the_commit_before(self):
        status, said, built = self.build("baseline", "HEAD^", "HEAD", baseline=self.commits[1], fail="time-once")
        self.assertEqual((status, built), (0, self.commits[1:]), said)
        self.assertEqual((self.root / "built/order").read_text().split(), self.commits[1:])

    def test_the_baseline_is_a_commit_of_the_branch_in_full(self):
        self.git("tag", "--annotate", "--message=v1", "v1", self.commits[0])
        self.git("switch", "--quiet", "--create", "other", self.commits[0])
        other = self.commit("other")
        self.git("switch", "--quiet", "--detach", self.commits[2])
        for baseline in ("v1", self.git("rev-parse", "v1"), self.commits[0][:12], other, "HEAD"):
            status, said, built = self.build("baseline", "HEAD", baseline=baseline)
            self.assertEqual((status, built), (1, []), said)
            self.assertIn("::error::tests/load/baseline", said)


class LoadTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = Generator()
        cls.generator.__enter__()
        cls.addClassCleanup(cls.generator.__exit__)

    def setUp(self):
        self.serve(Server(self.generator.reference))

    def serve(self, server):
        self.server = server
        self.addCleanup(server.stop)
        atexit.register(server.stop)

    def load(self, exchange, connections=1, rate=1000, seconds=0.5):
        return self.generator.run(self.server, exchange, connections, rate, seconds, 0)

    def assert_refuses(self, exchange, reason):
        with self.assertRaisesRegex(LoadFailure, reason):
            self.load(exchange)

    def stop_now_and_then(self, is_over, stops):
        while not is_over.wait(PERIOD - STOPPED):
            self.server.process.send_signal(signal.SIGSTOP)
            since = time.monotonic()
            time.sleep(STOPPED)
            stops.append(time.monotonic() - since)
            self.server.process.send_signal(signal.SIGCONT)

    def test_latencies_count_the_requests_that_a_stopped_server_kept_waiting(self):
        """With one connection, only one request of each stop was sent already. That is too few for the 99th percentile."""
        most = self.load(echo(0), rate=0)["per_second"]
        if most < 10000:
            self.skipTest("this machine is too slow for enough requests")
        rate, seconds, stops, is_over = int(most / 10), 4, [], threading.Event()
        stopping = threading.Thread(target=self.stop_now_and_then, args=(is_over, stops))
        stopping.start()
        try:
            result = self.load(echo(0), rate=rate, seconds=seconds)
        finally:
            is_over.set()
            stopping.join()
        waits = [stop - request / rate for stop in stops[: int(seconds / PERIOD) - 1] for request in range(int(stop * rate))]
        expected = sorted(waits)[-rate * seconds // 100] * 1e6
        self.assertGreater(result["p99"], expected * 0.9)
        self.assertLess(result["p50"], expected / 2)

    def test_each_request_that_is_due_is_answered_or_counted_as_unsent(self):
        result = self.load(echo(100), connections=8, rate=2000, seconds=1)
        self.assertEqual((result["replies"], result["unsent"]), (2000, 0))
        result = self.load(echo(1000000), rate=100000, seconds=1)
        self.assertGreater(result["unsent"], 0)
        self.assertEqual(result["replies"] + result["unsent"], 100000)

    def test_a_wrong_reply_fails(self):
        request, body = echo(100)
        self.assert_refuses(Exchange(request, body[:-1] + b"y"), "a wrong reply")
        self.assert_refuses(Exchange(request, body[:-1]), "a wrong reply")
        self.assert_refuses(Exchange(request, body + b"x"), "a wrong reply")

    def reply_with(self, reply):
        """A server that gives each connection this reply once."""
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def answer():
            client = listener.accept()[0]
            self.addCleanup(client.close)
            client.recv(65536)
            client.sendall(reply)

        threading.Thread(target=answer, daemon=True).start()
        self.server = Served(listener.getsockname()[1], self.server.process)

    def test_replies_without_one_plain_length_fail(self):
        for fields in (
            b"", b"Content-Length: 6\r\nContent-Length: 7\r\n", b"Content-Length: 6junk\r\n", b"Content-Length: \r\n", b"Content-Length: 1234567890123\r\n",
            b"Content-Length: 6\r\nTransfer-Encoding: chunked\r\n", b"Content-Length: 6\r\n 7\r\n",
            b"Content-Length: 6\r\nContent-Length : 9\r\n", b"Content-Length: 6\r\nTransfer-Encoding : chunked\r\n",
            b"Content-Length: 6\r\nServer: a\nTransfer-Encoding: chunked\r\n",
        ):
            with self.subTest(fields=fields):
                self.reply_with(b"HTTP/1.1 200 OK\r\n" + fields + b"\r\nGET /\n")
                self.assert_refuses(echo(0, b"GET"), "a wrong reply")
        self.reply_with(b"HTTP/1.1 200 OK\r\n\r\n")
        self.assert_refuses(Exchange(echo(0, b"GET").request, b""), "a wrong reply")

    def test_the_busy_share_leaves_out_what_comes_after_the_run(self):
        result = self.load(echo(1000000), rate=100000, seconds=0.5)
        self.assertGreater(result["busy"], 0)
        self.assertLess(result["busy"], 1.05)

    def test_ending_the_script_ends_its_servers(self):
        """It needs no other servers in the session, which the script gets for itself."""
        script = subprocess.Popen(
            [sys.executable, Path(measure.__file__), "--only=echo", "--cores", EVERYWHERE, EVERYWHERE, EVERYWHERE], stdout=subprocess.PIPE,
            encoding="utf-8", start_new_session=True,
        )
        with script:
            try:
                while not script.stdout.readline().startswith("reference"):
                    self.assertIsNone(script.poll())
                self.assertGreater(len(in_session(script.pid)), 1)
                script.terminate()
                script.wait(PATIENCE)
                self.assertEqual(in_session(script.pid), [])
            finally:
                for process in in_session(script.pid):
                    os.kill(process, signal.SIGKILL)

    def test_a_server_that_ended_by_itself_fails(self):
        bench = measure.Bench(None, self.generator, measure.Cores(None, None, None))
        with self.assertRaisesRegex(LoadFailure, "ended by itself"):
            with bench.serving(self.generator.reference) as server:
                server.process.kill()
                server.process.wait()

    def test_only_what_is_due_within_the_run_is_asked(self):
        self.assertEqual(self.load(echo(0), rate=100, seconds=1.01)["replies"], 101)

    def test_another_status_fails(self):
        self.serve(Server())
        self.assert_refuses(Exchange(b"GET / HTTP/1.1\r\n\r\n", b""), "a wrong reply")

    def test_a_connection_that_the_server_closes_fails(self):
        self.serve(Server())
        self.assert_refuses(Exchange(b"GET / HTTP/1.1\r\nHost: a\r\nConnection: close\r\n\r\n", b"GET /\n"), "closed a connection|a connection failed")

    def test_missing_replies_fail(self):
        self.server.process.send_signal(signal.SIGSTOP)
        self.assert_refuses(echo(0), "replies are missing")

    def test_a_missed_target_is_told(self):
        def runs(most, waits):
            return [dict(case="notes, 10 rows", connections=16, server="a", per_second=most, rate=rate, p99=wait)
                    for rate, wait in [(0, None), (9000, 500), *((14400, wait) for wait in waits)]]

        for most, waits, is_met in (
            (18000, (90, 100, 900), True), (17999.999, (90, 90, 90), False), (20000, (90, 100.001, 100.001), False), (20000, (90, 90, None), False),
        ):
            self.assertEqual(measure.compare_with_targets(runs(most, waits)), is_met)
        cases = {(case.name, case.connections) for case in measure.ECHOES + measure.NOTE_CASES}
        self.assertLessEqual(set(measure.TARGETS), cases)

    def test_targets_are_for_one_checkout(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()) as said:
            measure.parsed(["--targets", ".", "."])
        self.assertIn("--targets takes one checkout", said.getvalue())

    def test_two_checkouts_may_be_compared_in_the_cases_with_a_target(self):
        options = measure.parsed(["--with-target", ".", "."])
        self.assertEqual({(case.name, case.connections) for case in options.echoes + options.notes}, set(measure.TARGETS))

    def test_the_last_version_is_compared_with_each_other_one(self):
        def measured(*values):
            """What each version serves at most. Of its three runs, one is far slower and one far faster."""
            runs = [dict(server="reference", case="echo, GET", connections=128, rate=0, per_second=1, p99=None)]
            for rate, factor in ((0, 1), (50, 7), (80, 2)):
                for server, value in zip("abc", values):
                    runs += [dict(server=server, case="echo, GET", connections=128, rate=rate, per_second=value * by, p99=rate and value * factor * by) for by in (1, 0.1, 9)]
            return dict(runs=runs, drift=0.01, steady=True, processor="x")

        def last_line(measurements, key, old):
            return list(speed.table(speed.by_case(measurements, key, old), ""))[-1]

        measurements = [measured(1000, 500, 1100), measured(2000, 1600, 1600), measured(1000, 1000, 1000)]
        for key, values in (("per_second", "1,000 to 2,000"), ("p99", "2,000 to 4,000")):
            line = "| echo, GET, 128 connections | 3 | 0 | {} | +0.0% | -10.0% to +5.0% | -20.0% |".format(values)
            self.assertEqual(last_line(measurements, key, "a"), line)
        self.assertIn("| +0.0% | +0.0% to +60.0% | +120.0% |", last_line(measurements, "per_second", "b"))
        measurements[1]["runs"][-1]["p99"] = None
        line = "| echo, GET, 128 connections | 3 | 1 | 2,000 to 2,000 | +5.0% | +2.5% to +7.5% | +10.0% |"
        self.assertEqual(last_line(measurements, "p99", "a"), line)
        self.assertEqual(last_line(measurements[1:2], "p99", "a"), "| echo, GET, 128 connections | 1 | 1 | | | | |")

        for values, warned in (((940, 940, 2000), 1), ((940, 2000, 2000), 0), ((950, 950, 950), 0), ((940, 100), 0), ((1000, 940, 1000, -100, -100), 0), ((940, 940, -940), 0)):
            with self.subTest(values), tempfile.TemporaryDirectory() as folder:
                files = [Path(folder, str(number)) for number in range(len(values))]
                for file, value in zip(files, values):
                    # A negative one is of a machine that wasn't steady.
                    file.write_text(json.dumps(dict(measured(1000, 1, abs(value)), steady=value > 0)))
                shown, warnings = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(warnings):
                    speed.main(files)
                self.assertEqual(shown.getvalue().count("**Slower:** echo, GET, 128 connections: -6.0%"), warned)
                self.assertEqual(warnings.getvalue().count("::warning title=Slower than a::"), warned)

    def test_versions_take_turns_at_being_first(self):
        bench = measure.Bench(mock.Mock(repeats=3), None, None)
        asked = []
        bench.run = lambda name, *_: asked.append(name) or dict(per_second=1, p50=1, p99=1, unsent=0, busy=1)
        with contextlib.redirect_stdout(io.StringIO()):
            bench.rounds(dict(a=1, b=2, c=3), measure.ECHOES[0], 0)
        self.assertEqual("".join(asked), "abcbcacab")

    def test_the_echo_server_answers_every_request(self):
        measure.main(["--only=echo", "--seconds=1", "--repeats=1", "--cores", EVERYWHERE, EVERYWHERE, EVERYWHERE])


if __name__ == "__main__":
    end_on_signals()
    unittest.main()
