"""Shared helpers so tests never touch the network or a real Discord."""

import os
import struct
import sys
import unittest

# Network-dependent tests are opt-in: WATCHDOG_NET_TESTS=1 python -m unittest ...
NET = os.environ.get("WATCHDOG_NET_TESTS") == "1"
requires_net = unittest.skipIf(not NET, "set WATCHDOG_NET_TESTS=1 to run network tests")

# Make the package importable when running from the repo root anyway.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def canned_dns_response(
    query_id: int = 0x1234,
    name: str = "example.com",
    ips: tuple[str, ...] = ("93.184.216.34",),
    rcode: int = 0,
    ancount: int | None = None,
) -> bytes:
    """Build a byte-exact DNS response for tests (mirrors dns.build_query)."""
    flags = 0x8180 | rcode  # response + recursion available + given rcode
    n = len(ips) if ancount is None else ancount
    header = struct.pack("!HHHHHH", query_id, flags, 1, n, 0, 0)
    qname = b"".join(
        struct.pack("!B", len(lbl)) + lbl.encode() for lbl in name.split(".")
    ) + b"\x00"
    question = qname + struct.pack("!HH", 1, 1)
    answers = b""
    for ip in ips:
        octets = bytes(int(p) for p in ip.split("."))
        answers += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 300, 4) + octets
    return header + question + answers
