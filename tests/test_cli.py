import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from rpclat import cli


def answering_transport(block=64):
    def transport(url, payload, timeout):
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": hex(block)}).encode("utf-8")

    return transport


def refusing_transport(url, payload, timeout):
    raise OSError("connection refused")


class CliTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.endpoints = Path(self.directory.name) / "endpoints.txt"
        self.endpoints.write_text("local http://127.0.0.1:8545\n", encoding="utf-8")

    def run_cli(self, *extra, transport=None):
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main([str(self.endpoints), *extra], transport=transport or answering_transport())
        return code, out.getvalue(), err.getvalue()

    def test_table_output(self):
        code, out, _ = self.run_cli("--samples", "2")
        self.assertEqual(code, 0)
        self.assertIn("local", out)
        self.assertIn("64", out)

    def test_json_output(self):
        code, out, _ = self.run_cli("--samples", "1", "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload[0]["endpoint"], "local")
        self.assertEqual(payload[0]["block"], 64)

    def test_failures_set_exit_code(self):
        code, out, _ = self.run_cli("--samples", "1", transport=refusing_transport)
        self.assertEqual(code, 1)
        self.assertIn("local", out)

    def test_zero_samples_is_rejected(self):
        code, _, err = self.run_cli("--samples", "0")
        self.assertEqual(code, 2)
        self.assertIn("--samples", err)

    def test_db_flag_writes_rows(self):
        db_path = Path(self.directory.name) / "runs.sqlite3"
        code, _, _ = self.run_cli("--samples", "2", "--db", str(db_path))
        self.assertEqual(code, 0)
        with sqlite3.connect(db_path) as connection:
            count = connection.execute("SELECT COUNT(*) FROM samples").fetchone()[0]
        self.assertEqual(count, 2)
