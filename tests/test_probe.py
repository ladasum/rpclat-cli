import json
import tempfile
import unittest
from pathlib import Path

from rpclat import probe


class ParseEndpointsTest(unittest.TestCase):
    def test_name_and_bare_url(self):
        text = "local http://127.0.0.1:8545\n# note\n\nhttp://127.0.0.1:8546\n"
        endpoints = probe.parse_endpoints(text)
        self.assertEqual([item.name for item in endpoints], ["local", "http://127.0.0.1:8546"])
        self.assertEqual(endpoints[1].url, "http://127.0.0.1:8546")

    def test_duplicate_name_is_rejected(self):
        with self.assertRaises(probe.EndpointError):
            probe.parse_endpoints("a http://127.0.0.1:8545\na http://127.0.0.1:8546\n")

    def test_empty_file_is_rejected(self):
        with self.assertRaises(probe.EndpointError):
            probe.parse_endpoints("\n# only comments\n")

    def test_bad_scheme_is_rejected(self):
        with self.assertRaises(probe.EndpointError):
            probe.parse_endpoints("a ftp://127.0.0.1:8545\n")


class DecodeBlockTest(unittest.TestCase):
    def test_hex_result(self):
        self.assertEqual(probe.decode_block("0x1f"), 31)

    def test_bad_result(self):
        self.assertIsNone(probe.decode_block("0xzz"))
        self.assertIsNone(probe.decode_block(None))


class ProbeOnceTest(unittest.TestCase):
    def endpoint(self):
        return probe.Endpoint("local", "http://127.0.0.1:8545")

    def test_success_records_block(self):
        def transport(url, payload, timeout):
            request = json.loads(payload)
            self.assertEqual(request["method"], "eth_blockNumber")
            return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": "0x20"}).encode("utf-8")

        sample = probe.probe_once(self.endpoint(), transport, 1.0, 1)
        self.assertTrue(sample.ok)
        self.assertEqual(sample.block, 32)

    def test_error_payload_is_kept(self):
        def transport(url, payload, timeout):
            return json.dumps({"jsonrpc": "2.0", "id": 1, "error": {"message": "rate limited"}}).encode("utf-8")

        sample = probe.probe_once(self.endpoint(), transport, 1.0, 1)
        self.assertFalse(sample.ok)
        self.assertIn("rate limited", sample.error)

    def test_transport_failure_is_kept(self):
        def transport(url, payload, timeout):
            raise OSError("connection refused")

        sample = probe.probe_once(self.endpoint(), transport, 1.0, 1)
        self.assertFalse(sample.ok)
        self.assertIn("connection refused", sample.error)


class SummarizeTest(unittest.TestCase):
    def test_freshness_follows_highest_block(self):
        samples = [
            probe.Sample("head", True, 10.0, block=100),
            probe.Sample("head", True, 20.0, block=100),
            probe.Sample("lag", True, 30.0, block=97),
            probe.Sample("lag", False, 5.0, error="timeout"),
        ]
        summaries = {item.endpoint: item for item in probe.summarize(samples)}
        self.assertEqual(summaries["head"].median_ms, 15.0)
        self.assertEqual(summaries["head"].freshness, 0)
        self.assertEqual(summaries["lag"].freshness, 3)
        self.assertEqual(summaries["lag"].fail_count, 1)

    def test_percentile_uses_sorted_values(self):
        self.assertEqual(probe.percentile([5.0, 1.0, 3.0, 2.0], 0.95), 5.0)


class FormatReportTest(unittest.TestCase):
    def test_failed_endpoint_shows_dashes(self):
        summaries = probe.summarize([probe.Sample("local", False, 4.0, error="timeout")])
        row = probe.format_report(summaries).splitlines()[2].split()
        self.assertEqual(row[0], "local")
        self.assertEqual(row[-2:], ["-", "-"])


class StoreTest(unittest.TestCase):
    def test_samples_are_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            connection = probe.open_store(Path(tmp) / "runs.sqlite3")
            try:
                saved = probe.save_samples(connection, "run-1", [probe.Sample("local", True, 12.5, block=7)])
                rows = connection.execute("SELECT endpoint, block FROM samples").fetchall()
            finally:
                connection.close()
        self.assertEqual(saved, 1)
        self.assertEqual(rows, [("local", 7)])
