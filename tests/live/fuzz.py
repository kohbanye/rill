#!/usr/bin/env python3
"""Sends random and damaged requests to a running server, and compares the answers with `reference.py`.

The server is `echo_server`, so its answers show what it took for a request. For each stream, it has to answer the requests
that are whole and valid, each once and in order, and no others. Then it closes the connection, after a refusal if one is
due. It has to do the same when the stream comes in pieces. The client ends its input at once after a whole stream.
After one in pieces it waits for the last answer, or for the end if the server has to close, and if all requests were
whole, it asks for one more on the same connection. If the stream ends in the middle of a line, `reference.py` doesn't
tell whether a refusal is due, and the server may do either.

Most requests have a target of their own, so that a swapped or repeated answer shows. Between requests with the same
answer, as damage makes some, and HEAD, whose answer shows nothing, only the number of answers counts.
The pieces are what the client writes; TCP may join them.

It only sees what comes over TCP: nothing guides it to new branches of the parser, and all input stays far below the
limits on heads.

@req REQ-HTTP-012
"""

import argparse
import random
import sys

from client import BadResponse, Response, Server
from reference import CONTINUE, expect

MOST_BODY = 64
REFUSED = Response(400, True, b"")
PROBE = b"GET /probe HTTP/1.1\r\nHost: a\r\n\r\n"
GET = b"GET /inner HTTP/1.1\r\nHost: a\r\n\r\n"
METHODS = [b"GET", b"POST", b"HEAD", b"OPTIONS", b"DELETE", b"get", b"CONNECT", b"TRACE", b"M-SEARCH"]
TARGETS = [
    b"/", b"/a/b?c=d", b"/%41", b"/a/../b", b"/%2e%2E/a", b"/a%2Fb", b"/%", b"/%4", b"*", b"a", b"//a", b"/?a?/%20",
    b"http://a", b"http://a/b", b"HTTP://a:80?b", b"http://", b"https://a/", b"http://u@a/", b"/a#b", b"/\"", b"a:80",
    b"http://[::1]/", b"/...", b"/.", b"/a;b=c",
]
VERSIONS = [
    b"HTTP/1.0", b"HTTP/1.0", b"HTTP/1.2", b"HTTP/1.2", b"HTTP/2.0", b"HTTP/0.9", b"http/1.1", b"HTTP/1.10", b"HTTP/11",
]
HOSTS = [
    b"a", b"a:80", b"", b"1.2.3.4", b"[::1]", b"[::1]:80", b"[1:2:3:4:5:6:7::]", b"[1:2:3:4:5:6:1.2.3.4]", b"[::1.2.3.04]",
    b"[1::2::3]", b"[v1.a]", b"[::1", b"a b", b"a,b", b"a/b", b":80", b"a:b", b"%41", b"%4", b"a:", b"[fe80::1%25a]",
]
LENGTHS = [b"0", b"5", b"05", b"+5", b"-1", b"5, 5", b"5,5", b"0x5", b"", b"5 5", b"64", b"65", b"9223372036854775808", b"5\t"]
CODINGS = [
    b"chunked", b"Chunked", b"chunked, chunked", b"gzip, chunked", b"chunked, gzip", b"identity", b"", b", chunked ,",
    b"chunked;a=b", b"xchunked", b"\tchunked\t", b"chunked\x0b", b"\"chunked\"",
    b"gzip;a=\"b, chunked\"", b"gzip;a=\"b, chunked", b"gzip;a=\"b, chunked, c\", chunked", b"gzip;a=\"\\\", chunked", b"c\", chunked",
]
NAMES = {
    b"Host": HOSTS, b"Content-Length": LENGTHS, b"Transfer-Encoding": CODINGS,
    b"Connection": [b"close", b"keep-alive", b"a, Close", b"closed", b"close;a", b"a=\"b, close, c\""],
    b"Expect": [
        b"100-continue", b"100-Continue, a", b"200", b"a=\"b, 100-continue, c\"", b"a=\"b,c\", 100-continue", b"a=\"b",
        b"a=\"\\\", 100-continue, \"", b"c\", 100-continue",
    ],
    b"X": [b"", b"a", b"a: b", b"\xff", b"a\x00", b"a\x7f", b"a\rb", b"a\nb", b"a\r\n b"],
}
EXTENSIONS = [b""] * 8 + [b";a", b" ; a = b", b";a=\"b\\\"\r\"", b";a=\"\\\"c\"", b";", b" ", b";a=", b";a b", b";a=b;c"]
SPLICES = [
    b"\r\n", b"\r", b"\n", b"\r\n\r\n", b"0\r\n\r\n", b" ", b"\t", b"\x00", b":", b"\xff", b"\x0b", b"\x85", b"\r\n ", GET,
    b"Transfer-Encoding: chunked\r\n", b"Content-Length: 5\r\n", b"Host: b\r\n",
]


def spelled(random, name):
    form = random.randrange(20)
    if form < 14:
        return name + b": "
    if form < 18:
        return random.choice([name.lower() + b":", name.upper() + b":\t "])
    return random.choice([name + b" : ", b" " + name + b": ", name + b"\x0b: "])


def chunked(random):
    body = b""
    for _ in range(random.randrange(4)):
        data = random.choice([b"a", b"hello", b"0\r\n\r\n", GET, bytes(random.randrange(1, 40))])
        size = random.choice([b"%x", b"%X", b"0%x"]) % len(data)
        body += size + random.choice(EXTENSIONS) + b"\r\n" + data + random.choice([b"\r\n"] * 30 + [b"\n", b"ab", b"\r\r", b""])
    trailers = random.choice([b""] * 6 + [b"A: b\r\n", b"Content-Length: 5\r\n", b"A : b\r\n"])
    return body + random.choice([b"0", b"0", b"00"]) + random.choice(EXTENSIONS) + b"\r\n" + trailers + b"\r\n"


def request(random, number):
    def usual(first, others, odds=10):
        return random.choice(others) if random.randrange(odds) == 0 else first

    fields, body = [], b""
    if random.randrange(20):
        fields.append((b"Host", usual(b"a", HOSTS)))
    kind = random.randrange(5)
    if kind == 1:
        body = random.choice([b"hello", b"", GET, b"\r\n", b"0\r\n\r\n"])
        fields.append((b"Content-Length", usual(b"%d" % len(body), LENGTHS)))
    elif kind == 2:
        body = chunked(random)
        fields.append((b"Transfer-Encoding", usual(b"chunked", CODINGS)))
    while random.randrange(3) == 0:
        name = random.choice(list(NAMES))
        fields.append((name, random.choice(NAMES[name])))
    random.shuffle(fields)
    lines = b"".join(spelled(random, name) + value + usual(b"\r\n", [b"\n", b" \r\n", b"\r\r\n"], 60) for name, value in fields)
    line = usual(b"POST", METHODS) + b" " + usual(b"/%d" % number, TARGETS) + b" " + usual(b"HTTP/1.1", VERSIONS, 5) + b"\r\n"
    return usual(b"", [b"\r\n", b"\r\n\r\n", b"\n", b" "], 12) + line + lines + b"\r\n" + body


def damage(random, stream):
    stream = bytearray(stream)
    for _ in range(random.randrange(1, 4)):
        at, to = sorted(random.randrange(len(stream) + 1) for _ in range(2))
        to = min(to, at + random.choice([1, 2, 20]))
        kind = random.randrange(5)
        if kind == 0:
            del stream[at:to]
        elif kind == 1:
            stream[at:at] = stream[at:to]
        elif kind == 2:
            stream[at:at] = random.choice(SPLICES)
        elif kind == 3 and at < len(stream):
            stream[at] = random.randrange(256)
        elif kind == 4 and at < len(stream):
            stream[at] ^= 1 << random.randrange(8)
    return bytes(stream)


def stream_of(random):
    stream = b"".join(request(random, number) for number in range(random.randrange(1, 5)))
    if random.randrange(2):
        stream = damage(random, stream)
    if random.randrange(10) == 0:
        stream = stream[: random.randrange(len(stream) + 1)]
    return stream


def in_pieces(random, stream):
    if len(stream) < 2:
        return [stream]
    cuts = sorted(random.randrange(1, len(stream)) for _ in range(random.randrange(1, 6)))
    return [stream[start:end] for start, end in zip([0, *cuts], [*cuts, len(stream)]) if start < end]


def fault(server, stream, pieces):
    """What the server does wrong with a stream, or None."""
    expected = expect(stream, MOST_BODY)
    methods = [answered[0] for answered in expected.answered if answered != CONTINUE]
    wanted = []
    for answered in expected.answered:
        if answered == CONTINUE:
            wanted.append(Response(100, False, b""))
        else:
            method, target, body = answered
            wanted.append(Response(200, False, b"" if method == b"HEAD" else method + b" " + target + b"\n" + body))
    if expected.closes:
        wanted[-1] = wanted[-1]._replace(closes=True)
    if expected.status:
        wanted.append(REFUSED._replace(status=expected.status))
    allowed = [wanted] if expected.certain else [wanted, wanted + [REFUSED]]
    whole = server.exchange(stream, methods=methods, most=len(wanted) + 1)
    if whole not in allowed:
        return "{} instead of {}".format(whole, " or ".join(map(str, allowed)))

    last = None if expected.closes or expected.status else len(wanted)
    is_complete = expect(stream + PROBE, MOST_BODY).answered == expected.answered + [(b"GET", b"/probe", b"")]
    then, answer = (PROBE, [Response(200, False, b"GET /probe\n")]) if is_complete else (b"", [])
    found = server.exchange(*pieces, methods=methods, most=len(wanted) + 2, pause=0.0005, ends_after=last, then=then)
    if found != whole + answer:
        return "{} instead of {} when it came in pieces".format(found, whole + answer)
    return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--streams", type=int, default=5000)
    arguments = parser.parse_args()
    server = Server(MAX_BODY=MOST_BODY)
    served, refused, stream = 0, 0, b""
    try:
        for number in range(arguments.streams):
            source = random.Random("{}/{}".format(arguments.seed, number))
            stream = stream_of(source)
            pieces = in_pieces(source, stream)
            try:
                found = fault(server, stream, pieces)
            except (OSError, BadResponse) as error:
                found = repr(error)
            if not found and not server.is_running():
                found = "the server ended"
            if found:
                print("seed {}, stream {}: {}\n{!r}".format(arguments.seed, number, found, stream))
                return 1
            expected = expect(stream, MOST_BODY)
            served += sum(answered != CONTINUE for answered in expected.answered)
            refused += expected.status is not None
    finally:
        ran = server.ends_well()
    if not ran:
        print("seed {}: the server ended or stopped answering after the last stream\n{!r}".format(arguments.seed, stream))
        return 1
    print("seed {}: {} streams, {} requests answered, {} surely refused".format(arguments.seed, arguments.streams, served, refused))
    return 0


if __name__ == "__main__":
    sys.exit(main())
