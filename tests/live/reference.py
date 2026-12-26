"""What a server has to do with the bytes that a client sends, by RFC 9112, RFC 9110 and docs/requirements.md.

It shares no code with rill-http, so the two can be compared. It doesn't always tell a head or a chunked body that is not whole
yet from one that no more bytes can mend. If it can't, `status` is None and `certain` is False.
"""

import ipaddress
import re
from dataclasses import dataclass, field
from typing import List, Optional

TOKEN = rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+"
TEXT = rb"[\t \x21-\x7e\x80-\xff]*"
HEAD = re.compile(rb"(?:\r\n)*(%s) ([\x21-\x7e]+) HTTP/(\d)\.(\d)\r\n((?:%s:%s\r\n)*)\r\n" % (TOKEN, TOKEN, TEXT))
EMPTY_LINE = re.compile(rb"\A(?:\r\n)*")
EMPTY_LINES = re.compile(rb"(?:\r\n)*\r?")

HEX = rb"%[0-9A-Fa-f]{2}"
PCHAR = rb"(?:[A-Za-z0-9\-._~!$&'()*+,;=:@]|%s)" % HEX
ORIGIN = re.compile(rb"(/(?:%s|/)*)(?:\?(?:%s|[/?])*)?" % (PCHAR, PCHAR))
ABSOLUTE = re.compile(rb"http://([^/?]*)(.*)", re.IGNORECASE)
HIDDEN_SEPARATOR = re.compile(rb"%(?:2f|5c)", re.IGNORECASE)
NAME = re.compile(rb"((?:[A-Za-z0-9\-._~!$&'()*+,;=]|%s)+)(?::\d*)?" % HEX)
LITERAL = re.compile(rb"\[([^\]]*)\](?::\d*)?")
FUTURE = re.compile(rb"[vV][0-9A-Fa-f]+\.[A-Za-z0-9\-._~!$&'()*+,;=:]+")
IPV6 = re.compile(rb"[0-9A-Fa-f:.]+")

QUOTED = rb'"(?:[\t \x21\x23-\x5b\x5d-\x7e\x80-\xff]|\\[\t \x21-\x7e\x80-\xff])*"'
SIZE = re.compile(rb"[0-9A-Fa-f]+")
EXTENSIONS = re.compile(rb"(?:[\t ]*;[\t ]*%s(?:[\t ]*=[\t ]*(?:%s|%s))?)*\r\n" % (TOKEN, TOKEN, QUOTED))
TRAILERS = re.compile(rb"(?:%s:%s\r\n)*\r\n" % (TOKEN, TEXT))


@dataclass
class Expected:
    """The methods of the requests that are answered in turn, and what follows them."""

    methods: List[bytes] = field(default_factory=list)
    status: Optional[int] = None
    certain: bool = True


def is_host(value):
    if not value:
        return True
    literal = LITERAL.fullmatch(value)
    if not literal:
        return NAME.fullmatch(value) is not None
    if FUTURE.fullmatch(literal[1]):
        return True
    if not IPV6.fullmatch(literal[1]):
        return False
    try:
        ipaddress.IPv6Address(literal[1].decode())
    except ValueError:
        return False
    return True


def is_origin(target):
    origin = ORIGIN.fullmatch(target)
    if not origin or HIDDEN_SEPARATOR.search(origin[1]):
        return False
    segments = origin[1].lower().replace(b"%2e", b".").split(b"/")
    return b"." not in segments and b".." not in segments


def fits(method, target):
    if target == b"*":
        return method == b"OPTIONS"
    absolute = ABSOLUTE.fullmatch(target)
    if not absolute:
        return is_origin(target)
    authority, rest = absolute.groups()
    return authority != b"" and is_host(authority) and is_origin(rest if rest[:1] == b"/" else b"/" + rest)


def elements(values):
    trimmed = (element.strip(b" \t") for value in values for element in value.split(b","))
    return [element.lower() for element in trimmed if element]


def framing(named, is_http10):
    """The length of the body, or "chunked", and else the status that refuses the head."""
    lengths, codings = named(b"content-length"), named(b"transfer-encoding")
    if codings:
        listed = elements(codings)
        if is_http10 or lengths or not listed or listed[-1] != b"chunked" or b"chunked" in listed[:-1]:
            return None, 400
        return ("chunked", None) if len(listed) == 1 else (None, 501)
    if any(not re.fullmatch(rb"\d+", length) or int(length) >= 2**63 for length in lengths):
        return None, 400
    different = {int(length) for length in lengths}
    if len(different) > 1:
        return None, 400
    return (different.pop() if different else 0), None


def dechunk(stream, at, most):
    """Where a chunked body ends, else the status that refuses it, or neither."""
    content = 0
    while True:
        size = SIZE.match(stream, at)
        if not size:
            return None, None
        length = int(size[0], 16)
        if content + length > most:
            return None, 413
        extensions = EXTENSIONS.match(stream, size.end())
        if not extensions:
            return None, None
        at = extensions.end()
        if length == 0:
            trailers = TRAILERS.match(stream, at)
            return (trailers.end(), None) if trailers else (None, None)
        content += length
        if stream[at + length : at + length + 2] != b"\r\n":
            return None, None
        at += length + 2


def expect(stream, most_body):
    """For a stream whose client ends its input after it, and which stays below all limits but that on bodies."""
    expected, at = Expected(), 0
    while not EMPTY_LINES.fullmatch(stream, at):
        head = HEAD.match(stream, at)
        if not head:
            begun = EMPTY_LINE.sub(b"", stream[at:])
            expected.certain = b"\r\n\r\n" in begun
            expected.status = 400 if expected.certain else None
            return expected
        method, target, major, minor, lines = head.groups()
        fields = [line.split(b":", 1) for line in lines.split(b"\r\n")[:-1]]

        def named(wanted):
            return [value.strip(b" \t") for name, value in fields if name.lower() == wanted]

        is_http10 = (major, minor) == (b"1", b"0")
        hosts = named(b"host")
        length, fault = framing(named, is_http10)
        if major != b"1":
            expected.status = 505
        elif len(hosts) > 1 or (not hosts and not is_http10) or not all(map(is_host, hosts)):
            expected.status = 400
        elif fault:
            expected.status = fault
        elif method == b"CONNECT":
            expected.status = 501
        elif not fits(method, target):
            expected.status = 400
        elif length != "chunked" and length > most_body:
            expected.status = 413
        if expected.status:
            return expected
        if length == "chunked":
            end, expected.status = dechunk(stream, head.end(), most_body)
            if end is None:
                expected.certain = expected.status is not None
                return expected
        else:
            end = head.end() + length
            if end > len(stream):
                return expected
        expected.methods.append(method)
        if is_http10 or b"close" in elements(named(b"connection")):
            return expected
        at = end
    return expected
