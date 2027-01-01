"""What a server has to do with the bytes that a client sends, by RFC 9112, RFC 9110 and docs/requirements.md.

It shares no code with rill-http, so the two can be compared. A line that the stream cuts off may be the start of a valid
one or not. It doesn't tell which: then `status` is None and `certain` is False.
"""

import ipaddress
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

TOKEN = rb"[!#$%&'*+\-.^_`|~0-9A-Za-z]+"
TEXT = rb"[\t \x21-\x7e\x80-\xff]*"
REQUEST_LINE = re.compile(rb"(%s) ([\x21-\x7e]+) HTTP/(\d)\.(\d)" % TOKEN)
FIELD_LINE = re.compile(rb"%s:%s" % (TOKEN, TEXT))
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
ELEMENT = re.compile(rb'(?:[^",]|"(?:[^"\\]|\\.)*(?:"|\\?\Z))+', re.DOTALL)
EXTENSIONS = re.compile(rb"(?:[\t ]*;[\t ]*%s(?:[\t ]*=[\t ]*(?:%s|%s))?)*" % (TOKEN, TOKEN, QUOTED))


CONTINUE = ()


@dataclass
class Expected:
    """The method, target and body of each request that is answered in turn, or CONTINUE for a `100 Continue` before it.
    Whether the last request ends the connection, and the status of a refusal that follows."""

    answered: List[Tuple[bytes, ...]] = field(default_factory=list)
    closes: bool = False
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


def options(values):
    """The elements of a list of tokens, which is split at each comma."""
    trimmed = (element.strip(b" \t") for value in values for element in value.split(b","))
    return [element.lower() for element in trimmed if element]


def elements(values):
    """The elements of a list that may hold quoted strings. One that is not closed goes on to the end of the last value."""
    trimmed = (element.strip(b" \t") for element in ELEMENT.findall(b", ".join(values)))
    return [element.lower() for element in trimmed if element]


def framing(named, is_http10):
    """The length of the body, or "chunked", and else the status that refuses the head."""
    lengths, codings = named(b"content-length"), named(b"transfer-encoding")
    if codings:
        listed = elements(codings)
        if is_http10 or lengths or not listed or listed[-1] != b"chunked" or b"chunked" in listed[:-1]:
            return None, 400
        return ("chunked", None) if len(listed) == 1 else (None, 501)
    if not all(re.fullmatch(rb"0*\d{1,19}", length) for length in lengths):
        return None, 400
    different = {int(length.lstrip(b"0") or b"0") for length in lengths}
    if any(length >= 2**63 for length in different):
        return None, 400
    if len(different) > 1:
        return None, 400
    return (different.pop() if different else 0), None


class CutOff(Exception):
    """The stream ends before the request does. `certain` says that its last bytes may go on to be valid."""

    def __init__(self, certain):
        self.certain = certain


class Refused(Exception):
    def __init__(self, status):
        self.status = status


def line_at(stream, at, form):
    """A line of this form without its end, and where the next one starts."""
    end = stream.find(b"\r\n", at)
    if end < 0:
        raise CutOff(certain=stream[at:] in (b"", b"\r"))
    line = form.fullmatch(stream, at, end)
    if not line:
        raise Refused(400)
    return line, end + 2


def fields_at(stream, at):
    """The fields up to the empty line that ends them, and what follows it."""
    fields = []
    while stream[at : at + 2] != b"\r\n":
        line, at = line_at(stream, at, FIELD_LINE)
        name, value = line[0].split(b":", 1)
        fields.append((name.lower(), value.strip(b" \t")))
    return fields, at + 2


def dechunk(stream, at, most):
    content = b""
    while True:
        size = SIZE.match(stream, at)
        if not size:
            raise Refused(400) if at < len(stream) else CutOff(certain=True)
        length = int(size[0], 16)
        if len(content) + length > most:
            raise Refused(413)
        _, at = line_at(stream, size.end(), EXTENSIONS)
        if length == 0:
            return content, fields_at(stream, at)[1]
        content += stream[at : at + length]
        end = stream[at + length : at + length + 2]
        if not b"\r\n".startswith(end):
            raise Refused(400)
        if len(end) < 2:
            raise CutOff(certain=True)
        at += length + 2


def request_at(stream, at, most_body, answered):
    """Adds what is answered to the request at `at`. Gives where the next one starts, and whether the connection ends before."""
    while stream[at : at + 2] == b"\r\n":
        at += 2
    line, at = line_at(stream, at, REQUEST_LINE)
    method, target, major, minor = line.groups()
    fields, at = fields_at(stream, at)

    def named(wanted):
        return [value for name, value in fields if name == wanted]

    is_http10 = (major, minor) == (b"1", b"0")
    hosts = named(b"host")
    if major != b"1":
        raise Refused(505)
    if len(hosts) > 1 or (not hosts and not is_http10) or not all(map(is_host, hosts)):
        raise Refused(400)
    length, status = framing(named, is_http10)
    if status:
        raise Refused(status)
    if method == b"TRACE" and length:
        raise Refused(400)
    if method == b"CONNECT":
        raise Refused(501)
    if not fits(method, target):
        raise Refused(400)
    if length != "chunked" and length > most_body:
        raise Refused(413)
    if length and not is_http10 and b"100-continue" in elements(named(b"expect")):
        answered.append(CONTINUE)
    if length == "chunked":
        body, at = dechunk(stream, at, most_body)
    elif at + length > len(stream):
        raise CutOff(certain=True)
    else:
        body, at = stream[at : at + length], at + length
    answered.append((method, target, body))
    return at, is_http10 or b"close" in options(named(b"connection"))


def expect(stream, most_body):
    """For a stream whose client ends its input after it, and which stays below all limits but that on bodies."""
    expected, at = Expected(), 0
    try:
        while not expected.closes and not EMPTY_LINES.fullmatch(stream, at):
            at, expected.closes = request_at(stream, at, most_body, expected.answered)
    except Refused as refused:
        expected.status = refused.status
    except CutOff as cut:
        expected.certain = cut.certain
    return expected
