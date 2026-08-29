"""DNS packet build/parse against canned bytes — no sockets involved.

Plus one live query against 1.1.1.1, gated behind WATCHDOG_NET_TESTS=1.
"""

import struct
import unittest

from tests.helpers import canned_dns_response, requires_net
from watchdog.checks import dns


class TestBuildQuery(unittest.TestCase):
    def test_header_layout(self):
        q = dns.build_query("example.com", query_id=0xABCD)
        rid, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", q[:12])
        self.assertEqual(rid, 0xABCD)
        self.assertEqual(flags, 0x0100)  # RD set, everything else clear
        self.assertEqual((qd, an, ns, ar), (1, 0, 0, 0))

    def test_qname_label_encoding(self):
        q = dns.build_query("www.example.co.uk", query_id=1)
        # after 12-byte header: 3 www 7 example 2 co 2 uk 00
        self.assertEqual(q[12], 3)
        self.assertEqual(q[13:16], b"www")
        self.assertEqual(q[16], 7)
        self.assertTrue(q.endswith(b"\x00" + struct.pack("!HH", dns.TYPE_A, dns.CLASS_IN)))

    def test_trailing_dot_stripped(self):
        self.assertEqual(dns.build_query("example.com.", 1), dns.build_query("example.com", 1))


class TestParseResponse(unittest.TestCase):
    def test_single_a_record(self):
        resp = canned_dns_response(query_id=0x1234, ips=("93.184.216.34",))
        rcode, answers = dns.parse_response(resp, 0x1234)
        self.assertEqual(rcode, 0)
        self.assertEqual(answers, ["93.184.216.34"])

    def test_multiple_a_records(self):
        ips = ("1.2.3.4", "5.6.7.8", "99.100.101.102")
        rcode, answers = dns.parse_response(canned_dns_response(ips=ips), 0x1234)
        self.assertEqual(answers, list(ips))

    def test_nxdomain(self):
        resp = canned_dns_response(rcode=3, ips=(), ancount=0)
        rcode, answers = dns.parse_response(resp, 0x1234)
        self.assertEqual(rcode, 3)
        self.assertEqual(answers, [])

    def test_id_mismatch_rejected(self):
        resp = canned_dns_response(query_id=0x9999)
        with self.assertRaises(ValueError):
            dns.parse_response(resp, 0x1234)

    def test_query_echoed_back_is_not_a_response(self):
        # same packet as a query: QR bit clear -> must raise, not "0 answers"
        q = dns.build_query("example.com", query_id=0x1234)
        with self.assertRaises(ValueError):
            dns.parse_response(q, 0x1234)

    def test_truncated_packet_rejected(self):
        resp = canned_dns_response()
        with self.assertRaises(ValueError):
            dns.parse_response(resp[:10], 0x1234)

    def test_cname_chain_answer_skipped_not_misread(self):
        # An answer with a CNAME (type 5) then an A record: only the A comes back.
        # CNAME rdata "\x03foo\x00" is exactly 5 bytes, matching its RDLENGTH.
        cname = b"\xc0\x0c" + struct.pack("!HHIH", 5, 1, 300, 5) + b"\x03foo\x00"
        a = b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, 300, 4) + bytes([1, 2, 3, 4])
        header = struct.pack("!HHHHHH", 0x1234, 0x8180, 1, 2, 0, 0)
        qname = b"\x07example\x03com\x00" + struct.pack("!HH", 1, 1)
        rcode, answers = dns.parse_response(header + qname + cname + a, 0x1234)
        self.assertEqual(answers, ["1.2.3.4"])


class TestLiveDNS(unittest.TestCase):
    @requires_net
    def test_cloudflare_resolves_example(self):
        result = dns.check("example.com", 5.0, resolver="1.1.1.1")
        self.assertEqual(result.state, "up", result.detail)

    @requires_net
    def test_nxdomain_is_down(self):
        result = dns.check("definitely-not-a-real-zone-9x7q.example", 5.0, resolver="1.1.1.1")
        self.assertEqual(result.state, "down")
        self.assertIn("NXDOMAIN", result.detail)


if __name__ == "__main__":
    unittest.main()
