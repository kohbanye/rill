#!/usr/bin/env python3
"""Runs `examples/configured` behind nginx and under systemd, with the settings that docs/deployment.md shows. Only ports, the paths
of the certificate and the name of the program differ. Build //examples/configured first.

The tests of systemd put a program into /usr/local/bin and start it as a service, so they run only in CI, where `sudo` asks for
no password and the machine is thrown away.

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
import tempfile
import time
import unittest
from pathlib import Path

from client import PATIENCE, ROOT, Server, is_date

CONFIGURED = ROOT / "bazel-bin/examples/configured/configured"
GUIDE = ROOT / "docs/deployment.md"
NAME = "example.com"
HELLO = b"Hello, world!\n"
LARGEST_BODY = 2 << 20
KILLS = 7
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
            client.sock = ssl.create_default_context(cafile=trusted).wrap_socket(client.sock, server_hostname=NAME)
        client.request(method, target, body)
        response = client.getresponse()
        return response.status, response.headers, response.read()


def answers_hello(port):
    try:
        status, _, body = answer(port)
    except (OSError, http.client.HTTPException):
        return False
    return (status, body) == (200, HELLO)


@unittest.skipUnless(shutil.which("nginx") or "CI" in os.environ, "there is no nginx")
class BehindNginx(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.certificate = self.folder / "certificate.pem"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes", "-days", "1", "-subj", "/CN=" + NAME,
             "-addext", "subjectAltName=DNS:" + NAME, "-keyout", self.folder / "key.pem", "-out", self.certificate],
            check=True, capture_output=True, timeout=PATIENCE,
        )
        self.server = Server(CONFIGURED)
        self.addCleanup(self.server.stop)
        self.port = free_port()
        self.start_nginx()

    def start_nginx(self):
        site = replaced(
            shown("nginx"),
            ("server 127.0.0.1:8080 ", "server 127.0.0.1:{} ".format(self.server.port)),
            ("listen 443 ssl;", "listen 127.0.0.1:{} ssl;".format(self.port)),
            ("/etc/ssl/example.com.pem", str(self.certificate)),
            ("/etc/ssl/private/example.com.key", str(self.folder / "key.pem")),
        )
        folders = "".join("{}_temp_path {}/{};\n".format(kind, self.folder, kind) for kind in ("client_body", "proxy", "fastcgi", "uwsgi", "scgi"))
        settings = self.folder / "nginx.conf"
        settings.write_text(
            "daemon off;\nworker_processes 2;\nerror_log stderr;\npid {0}/pid;\nevents {{}}\nhttp {{\naccess_log off;\n{1}{2}}}\n".format(
                self.folder, folders, site
            ),
            encoding="utf-8",
        )
        log = open(self.folder / "log", "wb")
        self.addCleanup(log.close)
        nginx = subprocess.Popen([shutil.which("nginx"), "-e", "stderr", "-p", self.folder, "-c", settings], stdin=subprocess.DEVNULL, stderr=log)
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

    def test_answers_over_tls(self):
        for _ in range(20):
            status, fields, body = self.ask()
            self.assertEqual((status, body), (200, HELLO))
            self.assertTrue(is_date(fields["Date"]))

    def test_takes_bodies_up_to_the_same_limit(self):
        self.assertEqual(self.ask("POST", "/", bytes(LARGEST_BODY))[0], 200)
        self.assertEqual(self.ask("POST", "/", bytes(LARGEST_BODY + 1))[0], 413)

    def test_passes_on_a_refusal(self):
        self.assertEqual(self.ask("GET", "/a%2Fb")[0], 400)

    def test_says_that_the_server_is_gone(self):
        self.server.stop()
        self.assertEqual(self.ask()[0], 502)


def sudo(*command, **options):
    return subprocess.run(["sudo", "-n", *map(str, command)], check=True, capture_output=True, encoding="utf-8", timeout=PATIENCE, **options).stdout


@unittest.skipUnless("CI" in os.environ, "only for a machine that is thrown away")
class UnderSystemd(unittest.TestCase):
    def setUp(self):
        self.name = "rill-test-" + secrets.token_hex(4)
        self.port = free_port()
        self.addCleanup(sudo, "rm", "-f", INSTALLED / self.name)
        sudo("install", "-m", "755", CONFIGURED, INSTALLED / self.name)

    def start(self, port):
        unit = replaced(
            shown("ini"),
            ("ExecStart=/usr/local/bin/configured\n", "ExecStart={}\n".format(INSTALLED / self.name)),
            ("RILL_PORT=8080", "RILL_PORT={}".format(port)),
        )
        file = SYSTEM / (self.name + ".service")
        self.addCleanup(sudo, "systemctl", "daemon-reload")
        self.addCleanup(sudo, "rm", "-f", file)
        self.addCleanup(subprocess.run, ["sudo", "-n", "systemctl", "stop", self.name], timeout=PATIENCE)
        sudo("tee", file, input=unit)
        checked = subprocess.run(["systemd-analyze", "verify", file], capture_output=True, encoding="utf-8", timeout=PATIENCE)
        self.assertNotIn(self.name, checked.stderr)
        sudo("systemctl", "daemon-reload")
        sudo("systemctl", "start", self.name)

    def state(self, name):
        return sudo("systemctl", "show", "--property", name, "--value", self.name).strip()

    def test_starts_again_however_often_it_is_killed(self):
        self.start(self.port)
        for _ in range(KILLS):
            wait_until(lambda: answers_hello(self.port), "an answer")
            before = self.state("MainPID")
            sudo("kill", "-" + str(int(signal.SIGKILL)), before)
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

    def test_stays_stopped_with_a_wrong_setting(self):
        self.start(0)
        wait_until(lambda: self.state("ActiveState") == "failed", "the end")
        time.sleep(3)
        self.assertEqual(
            [self.state(name) for name in ("ActiveState", "ExecMainStatus", "NRestarts")], ["failed", str(WRONG_SETTING), "0"]
        )


if __name__ == "__main__":
    unittest.main()
