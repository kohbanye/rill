#!/usr/bin/env python3
"""Runs `examples/configured` behind nginx and under systemd, with the settings that docs/deployment.md shows. Only the addresses
to listen on, the paths of the certificate and the name of the program differ. Build //examples/configured first.

With `--as-root`, it also puts a program into /usr/local/bin and starts it as a service, with `sudo`. Use that only on a machine that is
thrown away, as in CI. Outside GitHub Actions it is refused unless `--on-a-throwaway-machine` is given too. Without `--as-root`, the
tests of systemd are left out, and those of nginx too if there is none.

@req REQ-HTTP-015, REQ-NFR-003
"""

import contextlib
import http.client
import os
import re
import secrets
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from client import PATIENCE, ROOT, CleansUp, Server, is_date, uninterrupted

CONFIGURED = ROOT / "bazel-bin/examples/configured/configured"
GUIDE = ROOT / "docs/deployment.md"
NAME = "example.com"
HELLO = b"Hello, world!\n"
LARGEST_BODY = 2 << 20
KILLS = 7
AS_ROOT = "--as-root"
THROWAWAY = "--on-a-throwaway-machine"
REFUSAL = "{} changes the machine with sudo. Outside CI it needs {} too.".format(AS_ROOT, THROWAWAY)
WRONG_SETTING = 2
SYSTEM = Path("/run/systemd/system")
INSTALLED = Path("/usr/local/bin")


def shown(language):
    [block] = re.findall(r"^```{}\n(.*?)^```$".format(language), GUIDE.read_text(encoding="utf-8"), re.M | re.S)
    return block


def replaced(text, *changes):
    for old, new in changes:
        if text.count(old) != 1:
            raise AssertionError("docs/deployment.md should have {!r} once".format(old))
        text = text.replace(old, new)
    return text


def free_port():
    with socket.create_server(("127.0.0.1", 0)) as probe:
        return probe.getsockname()[1]


def wait_until(is_so, what):
    deadline = time.monotonic() + PATIENCE
    while not is_so():
        if time.monotonic() > deadline:
            raise AssertionError("{} not within {} s".format(what, PATIENCE))
        time.sleep(0.05)


def answer(port, method="GET", target="/", body=None, trusted=None):
    """The answer on a connection of its own, over TLS if there is a certificate to trust."""
    with contextlib.closing(http.client.HTTPConnection(NAME, port, timeout=PATIENCE)) as client:
        client.sock = socket.create_connection(("127.0.0.1", port), timeout=PATIENCE)
        if trusted:
            context = ssl.create_default_context(cafile=trusted)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            client.sock = context.wrap_socket(client.sock, server_hostname=NAME)
        client.request(method, target, body)
        response = client.getresponse()
        return response.status, response.headers, response.read()


def answers_hello(port):
    try:
        status, _, body = answer(port)
    except (OSError, http.client.HTTPException):
        return False
    return (status, body) == (200, HELLO)


@unittest.skipUnless(shutil.which("nginx") or AS_ROOT in sys.argv, "there is no nginx")
class BehindNginx(CleansUp):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.folder.chmod(0o711)
        self.certificate = self.folder / "certificate.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "1", "-subj", "/CN=" + NAME,
             "-addext", "subjectAltName=DNS:" + NAME, "-keyout", self.folder / "key.pem", "-out", self.certificate],
            check=True, capture_output=True, timeout=PATIENCE,
        )
        with uninterrupted():
            self.server = Server(CONFIGURED)
            self.is_up = True
            self.addCleanup(self.stop_server)
        self.port = free_port()
        self.start_nginx()

    def stop_server(self):
        with uninterrupted():
            if self.is_up:
                self.is_up = False
                self.assertTrue(self.server.stop(), "the server ended by itself")

    def start_nginx(self):
        site = replaced(
            shown("nginx"),
            ("server 127.0.0.1:8080 ", "server 127.0.0.1:{} ".format(self.server.port)),
            ("listen 443 ssl;", "listen 127.0.0.1:{} ssl;".format(self.port)),
            ("/etc/ssl/example.com.pem", self.certificate.name),
            ("/etc/ssl/private/example.com.key", "key.pem"),
        )
        folders = "".join("{0}_temp_path {0};\n".format(kind) for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
        settings = self.folder / "nginx.conf"
        settings.write_text(
            "daemon off;\nworker_processes 2;\nerror_log stderr;\npid pid;\nevents {}\nhttp {\n"
            "log_format statuses '$status $upstream_status';\naccess_log statuses statuses;\n" + folders + site + "}\n",
            encoding="utf-8",
        )
        log = open(self.folder / "log", "wb")
        self.addCleanup(log.close)
        with uninterrupted():
            nginx = subprocess.Popen(
                [shutil.which("nginx"), "-e", "stderr", "-p", self.folder, "-c", settings], stdin=subprocess.DEVNULL, stderr=log
            )
            self.addCleanup(nginx.wait, PATIENCE)
            self.addCleanup(nginx.terminate)
        wait_until(lambda: nginx.poll() is not None or self.accepts(), "nginx listens")
        self.assertIsNone(nginx.poll(), (self.folder / "log").read_text())

    def accepts(self):
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=PATIENCE).close()
        except ConnectionRefusedError:
            return False
        return True

    def ask(self, *request):
        return answer(self.port, *request, trusted=self.certificate)

    def assertStatuses(self, *wanted):
        """The status of each answer of nginx, and that of Rill's answer to the same request, or `-` if Rill wasn't asked."""
        statuses = self.folder / "statuses"
        wait_until(lambda: len(statuses.read_text().splitlines()) >= len(wanted), "a line in the log for each request")
        self.assertCountEqual(statuses.read_text().splitlines(), wanted)

    def test_answers_over_tls(self):
        for _ in range(20):
            status, fields, body = self.ask()
            self.assertEqual((status, body), (200, HELLO))
            self.assertTrue(is_date(fields["Date"]))

    def test_takes_bodies_up_to_the_same_limit(self):
        self.assertEqual(self.ask("POST", "/", bytes(LARGEST_BODY))[0], 200)
        self.assertEqual(self.ask("POST", "/", bytes(LARGEST_BODY + 1))[0], 413)
        self.assertStatuses("200 200", "413 -")
        too_long = b"POST / HTTP/1.1\r\nHost: a\r\nContent-Length: %d\r\n\r\n" % (LARGEST_BODY + 1)
        self.assertEqual([response.status for response in self.server.exchange(too_long, ends_after=None)], [413])

    def test_passes_on_a_refusal(self):
        self.assertEqual(self.ask("GET", "/a%2Fb")[0], 400)
        self.assertStatuses("400 400")

    def test_says_that_the_server_is_gone(self):
        self.stop_server()
        self.assertEqual(self.ask()[0], 502)


def may_be_root():
    return AS_ROOT in sys.argv and (THROWAWAY in sys.argv or os.environ.get("GITHUB_ACTIONS") == "true")


def sudo(*command, **options):
    """In a session of its own, so that Ctrl-C reaches only the test, which waits for the command and then cleans up."""
    if not may_be_root():
        raise PermissionError(REFUSAL)
    with uninterrupted():
        return subprocess.run(
            ["sudo", "-n", *map(str, command)],
            check=True, capture_output=True, encoding="utf-8", timeout=PATIENCE, start_new_session=True, **options,
        ).stdout


@unittest.skipUnless(may_be_root(), "needs " + AS_ROOT)
class UnderSystemd(CleansUp):
    def setUp(self):
        self.name = "rill-test-" + secrets.token_hex(4)
        self.port = free_port()
        self.addCleanup(sudo, "rm", "-f", INSTALLED / self.name)
        sudo("install", "-m", "755", CONFIGURED, INSTALLED / self.name)

    def write_unit(self, name, port, program):
        unit = replaced(
            shown("ini"),
            ("ExecStart=/usr/local/bin/configured\n", "ExecStart={}\n".format(INSTALLED / program)),
            ("RILL_PORT=8080", "RILL_PORT={}".format(port)),
        )
        file = SYSTEM / (name + ".service")
        self.addCleanup(lambda: self.assertEqual([self.state("LoadState"), self.state("ActiveState")], ["not-found", "inactive"]))
        self.addCleanup(sudo, "systemctl", "daemon-reload")
        self.addCleanup(sudo, "rm", "-f", file)
        sudo("tee", file, input=unit)
        verify = ["systemd-analyze", "verify", "--recursive-errors=no", file]
        checked = subprocess.run(verify, capture_output=True, encoding="utf-8", timeout=PATIENCE)
        self.assertEqual((checked.returncode, self.name in checked.stderr), (0, False), checked.stderr)
        sudo("systemctl", "daemon-reload")

    def start(self, port):
        self.write_unit(self.name, port, self.name)
        self.addCleanup(self.stop)
        sudo("systemctl", "start", self.name)

    def stop(self):
        sudo("systemctl", "stop", self.name)
        if self.state("ActiveState") == "failed":
            sudo("systemctl", "reset-failed", self.name)

    def state(self, name, unit=None):
        return sudo("systemctl", "show", "--property", name, "--value", unit or self.name).strip()

    def listens(self, unit):
        """Whether the unit's process has a socket of its own that listens on the port."""
        rows = [row.split() for row in Path("/proc/net/tcp").read_text(encoding="utf-8").splitlines()[1:]]
        address = "0100007F:{:04X}".format(self.port)
        listening = {"socket:[{}]".format(row[9]) for row in rows if (row[1], row[3]) == (address, "0A")}
        process = self.state("MainPID", unit)
        return process != "0" and any(name in sudo("ls", "-l", "/proc/{}/fd".format(process)) for name in listening)

    def test_starts_again_however_often_it_is_killed(self):
        self.start(self.port)
        for _ in range(KILLS):
            wait_until(lambda: answers_hello(self.port), "an answer")
            before = self.state("MainPID")
            self.assertNotEqual(before, "0")
            sudo("systemctl", "kill", "--kill-whom=main", "--signal=SIGKILL", self.name)
            wait_until(lambda: self.state("MainPID") not in ("0", before), "another process")
        wait_until(lambda: answers_hello(self.port), "an answer")
        self.assertEqual(self.state("NRestarts"), str(KILLS))

    def test_runs_as_the_page_says(self):
        self.start(self.port)
        wait_until(lambda: answers_hello(self.port), "an answer")
        process = Path("/proc", self.state("MainPID"))
        self.assertNotEqual(sudo("stat", "-c", "%u", process).strip(), "0")
        self.assertEqual(sudo("readlink", process / "fd/0").strip(), "/dev/null")
        self.assertRegex(sudo("readlink", process / "fd/1"), "^socket:")
        self.assertEqual(sudo("readlink", process / "fd/2"), sudo("readlink", process / "fd/1"))
        self.assertRegex(sudo("cat", process / "limits"), r"Max open files +4096 +4096 ")
        self.assertEqual(self.state("MemoryMax"), str(1 << 30))

    def test_stops_in_order(self):
        """systemd may forget how a unit ended as soon as it has stopped (systemd.unit(5)), so the unit writes it down itself.
        @req REQ-RT-013, REQ-IO-006"""
        extra, ended = SYSTEM / (self.name + ".service.d"), Path("/run", self.name + ".ended")
        self.addCleanup(sudo, "rm", "-rf", extra, ended)
        sudo("mkdir", "-p", extra)
        sudo("tee", extra / "ended.conf", input="[Service]\nExecStopPost=+/bin/sh -c 'echo $$EXIT_CODE $$EXIT_STATUS > {}'\n".format(ended))
        self.start(self.port)
        wait_until(lambda: answers_hello(self.port), "an answer")
        sudo("systemctl", "stop", self.name)
        self.assertEqual(sudo("cat", ended), "exited 0\n")

    def test_shares_a_port_between_processes(self):
        """@req REQ-RT-002"""
        template, plain = self.name + "@", self.name
        extra = SYSTEM / (template + ".service.d")
        self.addCleanup(sudo, "rm", "-rf", extra)
        sudo("mkdir", "-p", extra)
        sudo("tee", extra / "port.conf", input=replaced(shown("systemd"), ("User=rill\n", "User={}\n".format(plain))))
        self.name = template + "1"
        self.write_unit(template, self.port, plain)
        units = [template + number for number in "12"]
        for unit in units:
            self.addCleanup(sudo, "systemctl", "stop", unit)
            sudo("systemctl", "start", unit)
        wait_until(lambda: all(self.listens(unit) for unit in units), "a listener of each process")
        self.assertEqual([self.state("NRestarts", unit) for unit in units], ["0", "0"])
        for unit in units:
            for _ in range(50):
                self.assertTrue(answers_hello(self.port))
            if unit == units[0]:
                sudo("systemctl", "stop", unit)

    def test_stays_stopped_with_a_wrong_setting(self):
        self.start(0)
        wait_until(lambda: self.state("ActiveState") == "failed", "the end")
        time.sleep(3)
        self.assertEqual(
            [self.state(name) for name in ("ActiveState", "ExecMainStatus", "NRestarts")], ["failed", str(WRONG_SETTING), "0"]
        )


class Refuses(unittest.TestCase):
    def test_sudo_outside_ci(self):
        in_ci, elsewhere = {"GITHUB_ACTIONS": "true"}, {"GITHUB_ACTIONS": ""}
        for arguments, environment, may in (
            ([AS_ROOT], elsewhere, False), ([THROWAWAY], elsewhere, False), ([], in_ci, False),
            ([AS_ROOT], in_ci, True), ([AS_ROOT, THROWAWAY], elsewhere, True),
        ):
            with self.subTest(arguments=arguments, environment=environment), mock.patch.object(sys, "argv", arguments), \
                    mock.patch.dict(os.environ, environment), mock.patch.object(subprocess, "run") as run:
                if may:
                    sudo("true")
                else:
                    self.assertRaises(PermissionError, sudo, "true")
                self.assertEqual(run.called, may)


if __name__ == "__main__":
    if AS_ROOT in sys.argv and not may_be_root():
        sys.exit(REFUSAL)
    for number in (signal.SIGTERM, signal.SIGHUP):
        if signal.getsignal(number) != signal.SIG_IGN:
            signal.signal(number, signal.default_int_handler)
    unittest.main(argv=[argument for argument in sys.argv if argument not in (AS_ROOT, THROWAWAY)])
