"""DNS check — a tiny pure-stdlib DNS client.

Why hand-roll DNS instead of ``socket.getaddrinfo``? getaddrinfo always asks
the *system* resolver, which caches aggressively. When you change a record
and want to know "has it propagated to Cloudflare / Google yet?", you need to
query a *specific* recursive resolver directly. So this module builds the
12-byte DNS header and the question section by hand, sends one UDP datagram,
and parses the answer count and first A record out of the reply.

Wire format (RFC 1035, the bits we need):

  Header (12 bytes):
    ID(2) FLAGS(2) QDCOUNT(2) ANCOUNT(2) NSCOUNT(2) ARCOUNT(2)

  Question:
    NAME (labels: len + bytes, terminated by 0x00) TYPE(2) CLASS(2)

  Answer: starts after the question; NAME may use compression pointers
  (0b11xxxxxx followed by an offset into the message), which we skip over.
  Then TYPE(2) CLASS(2) TTL(4) RDLENGTH(2) RDATA(RDLENGTH).

Only A records (TYPE 1, IN class) are parsed — that is all an uptime check
needs. Everything else is a clean "down" with a reason.
"""

from __future__ import annotations

import ipaddress
import random
import socket
import struct
import time

from . import CheckResult

DNS_PORT = 53
TYPE_A = 1
CLASS_IN = 1
NOERROR = 0
# Bits 15-12 of FLAGS are the response code.
_RCODE_MASK = 0x000F


def build_query(name: str, query_id: int | None = None) -> bytes:
    """Serialise a DNS query for an A record of ``name``.

    FLAGS = 0x0100: recursion desired (RD=1), which is what every recursive
    resolver (1.1.1.1, 8.8.8.8) expects from a client.
    """
    if query_id is None:
        query_id = random.randint(0, 0xFFFF)
    header = struct.pack(
        "!HHHHHH", query_id, 0x0100, 1, 0, 0, 0  # ID  FLAGS  QD  AN  NS  AR
    )
    # Encode "www.example.com" as 3 www 7 example 3 com 0
    qname = b"".join(
        struct.pack("!B", len(label)) + label.encode("ascii")
        for label in name.strip(".").split(".")
    ) + b"\x00"
    question = qname + struct.pack("!HH", TYPE_A, CLASS_IN)
    return header + question


def parse_response(data: bytes, query_id: int) -> tuple[int, list[str]]:
    """Return (rcode, [ipv4, ...]) from a DNS response message.

    Raises ValueError on malformed or mismatched packets — a truncated reply
    or someone else's response must never be read as "resolved".
    """
    if len(data) < 12:
        raise ValueError("response shorter than header")
    rid, flags, qdcount, ancount = struct.unpack("!HHHH", data[:8])
    if rid != query_id:
        raise ValueError(f"transaction ID mismatch: {rid:#x} != {query_id:#x}")
    if not flags & 0x8000:  # QR bit: is this actually a response?
        raise ValueError("not a response (QR bit clear)")
    rcode = flags & _RCODE_MASK

    def skip_name(buf: bytes, pos: int) -> int:
        """Walk past an encoded NAME, following compression pointers (0b11)."""
        while True:
            if pos >= len(buf):
                raise ValueError("name runs off end of message")
            length = buf[pos]
            if length & 0xC0 == 0xC0:  # compression pointer: 2 bytes, done
                return pos + 2
            if length == 0:  # root label terminates the name
                return pos + 1
            pos += 1 + length

    # Skip the question section (QDCOUNT questions).
    pos = 12
    for _ in range(qdcount):
        pos = skip_name(data, pos)
        pos += 4  # TYPE + CLASS

    answers: list[str] = []
    for _ in range(ancount):
        pos = skip_name(data, pos)
        if pos + 10 > len(data):
            raise ValueError("truncated answer record")
        rtype, rclass, _ttl, rdlength = struct.unpack("!HHIH", data[pos : pos + 10])
        pos += 10
        rdata = data[pos : pos + rdlength]
        if len(rdata) != rdlength:
            raise ValueError("truncated RDATA")
        pos += rdlength
        if rtype == TYPE_A and rclass == CLASS_IN and rdlength == 4:
            answers.append(str(ipaddress.IPv4Address(rdata)))
    return rcode, answers


def check(target: str, timeout: float, resolver: str = "1.1.1.1") -> CheckResult:
    """Query ``resolver`` for an A record of ``target`` (the domain name).

    Up = NOERROR with at least one A record. NXDOMAIN, SERVFAIL, timeouts and
    malformed replies are all down, with the reason in ``detail``.
    """
    query = build_query(target)
    query_id = struct.unpack("!H", query[:2])[0]
    start = time.perf_counter()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout)
            sock.sendto(query, (resolver, DNS_PORT))
            data, _addr = sock.recvfrom(4096)
        latency_ms = (time.perf_counter() - start) * 1000.0
    except Exception as exc:
        latency_ms = (time.perf_counter() - start) * 1000.0
        return CheckResult("down", latency_ms, f"{type(exc).__name__}: {exc}")

    try:
        rcode, answers = parse_response(data, query_id)
    except ValueError as exc:
        return CheckResult("down", latency_ms, f"bad response from {resolver}: {exc}")

    if rcode != NOERROR:
        names = {2: "SERVFAIL", 3: "NXDOMAIN", 5: "REFUSED"}
        return CheckResult("down", latency_ms, f"{resolver}: {names.get(rcode, f'rcode {rcode}')}")
    if not answers:
        return CheckResult("down", latency_ms, f"{resolver}: NOERROR, no A record")
    return CheckResult("up", latency_ms, f"{resolver}: {', '.join(answers[:4])}")
