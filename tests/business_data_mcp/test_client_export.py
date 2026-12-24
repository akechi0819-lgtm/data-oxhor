"""Synthetic client-entry tests; no socket, production config or business data."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import subprocess
import sys
import unittest
from unittest.mock import patch
import urllib.error

from data_platform.query.service import _business_csv_row

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "business_data_mcp/client/business-data-query/scripts/export_csv.py"
spec = importlib.util.spec_from_file_location("csv_client", SCRIPT)
client = importlib.util.module_from_spec(spec)
spec.loader.exec_module(client)
RID = "result_" + "a" * 32
IDENTITY = dict(result_id=RID, release="daily-test", domain="training", snapshot_id="synthetic", data_through="2026-11-30")
COLUMNS = ["id", "zero", "missing", "amount", "note"]
ROW = ["00001", 0, None, "12.30", '逗号,引号"与\r\n换行']


def source(rows, chunk=500):
    def call(name, args):
        if name == "read_query_result":
            return dict(IDENTITY, status="passed", row_count=len(rows), columns=COLUMNS)
        offset = args["offset"]
        part = rows[offset:offset + chunk]
        end = offset + len(part)
        return dict(IDENTITY, status="passed", row_count=len(rows), offset=offset,
                    next_offset=end if end < len(rows) else None, complete=end == len(rows),
                    csv_text=(_business_csv_row(COLUMNS) if offset == 0 else "") + "".join(map(_business_csv_row, part)))
    return call


class ExportTests(unittest.TestCase):
    def test_zero_short_boundary_and_multichunk_preserve_exact_bytes(self):
        for count in (0, 1, 500, 501, 1302):
            with self.subTest(count=count), tempfile.TemporaryDirectory() as tmp:
                output = Path(tmp) / "out.csv"
                result = client.export(source([ROW] * count), RID, "daily-test", output)
                self.assertEqual(result["row_count"], count)
                self.assertEqual(output.read_bytes(), (_business_csv_row(COLUMNS) + _business_csv_row(ROW) * count).encode())
                self.assertEqual(list(Path(tmp).glob("*.part")), [])

    def test_bad_pages_never_publish(self):
        mutations = [
            lambda p: p.update(next_offset=0),
            lambda p: p.update(next_offset=3),
            lambda p: p.update(row_count=3),
            lambda p: p.update(result_id="result_" + "b" * 32),
            lambda p: p.update(release="daily-other"),
            lambda p: p.update(offset=1),
            lambda p: p.update(complete=True),
            lambda p: p.update(csv_text=p["csv_text"][:-1]),
            lambda p: p.update(csv_text='"unterminated\n'),
            lambda p: p.update(csv_text=_business_csv_row(COLUMNS)),
            lambda p: p.update(csv_text=p["csv_text"] + _business_csv_row(COLUMNS)),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate), tempfile.TemporaryDirectory() as tmp:
                original = source([ROW] * 2, chunk=1)
                def bad(name, args):
                    page = original(name, args)
                    if name == "export_query_csv":
                        mutate(page)
                    return page
                output = Path(tmp) / "out.csv"
                with self.assertRaises((client.ExportError, __import__('csv').Error)):
                    client.export(bad, RID, "daily-test", output)
                self.assertEqual(list(Path(tmp).iterdir()), [])

    def test_later_failure_size_limit_and_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "out.csv"
            original = source([ROW] * 2, chunk=1)
            def failing(name, args):
                if args.get("offset") == 1:
                    raise client.ExportError("revoked")
                return original(name, args)
            with self.assertRaises(client.ExportError):
                client.export(failing, RID, "daily-test", output)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            with patch.object(client, "MAX_FILE_BYTES", 1), self.assertRaises(client.ExportError):
                client.export(original, RID, "daily-test", output)
            output.write_text("existing")
            with self.assertRaises(client.ExportError):
                client.export(original, RID, "daily-test", output)
            self.assertEqual(output.read_text(), "existing")

    def test_installer_delivers_executable_entry(self):
        import business_data_mcp.client.install_workbuddy as installer
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / "package"
            (package / "business-data-query/scripts").mkdir(parents=True)
            (package / "business-data-query/scripts/export_csv.py").write_bytes(SCRIPT.read_bytes())
            skill = ROOT / "business_data_mcp/client/business-data-query/SKILL.md"
            (package / "business-data-query/SKILL.md").write_bytes(skill.read_bytes())
            (package / "connection.json").write_text(json.dumps({"mcpServers": {"business-data": {"url": client.URL, "headers": {"Authorization": "Bearer synthetic"}}}}))
            with patch.object(installer, "__file__", str(package / "install_workbuddy.py")):
                installer.install(root / "installed")
            installed = root / "installed/skills/business-data-query/scripts/export_csv.py"
            self.assertEqual(installed.read_bytes(), SCRIPT.read_bytes())
            (package / "connection.json").unlink()
            config = root / "installed/mcp.json"
            original = config.read_bytes() + b"  "
            config.write_bytes(original)
            installed.unlink()
            with patch.object(installer, "__file__", str(package / "install_workbuddy.py")):
                installer.install(root / "installed")
                with self.assertRaises(installer.InstallError):
                    installer.install(root / "unconfigured")
            self.assertEqual(config.read_bytes(), original)
            self.assertEqual(installed.read_bytes(), SCRIPT.read_bytes())
            help_result = subprocess.run([sys.executable, "-B", str(installed), "--help"], capture_output=True, text=True)
            self.assertEqual(help_result.returncode, 0)
            self.assertIn("--result-id", help_result.stdout)

    def test_macos_missing_python_ca_uses_verified_system_bundle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mcp.json").write_text(json.dumps({"mcpServers": {"business-data": {"url": client.URL, "headers": {"Authorization": "Bearer synthetic"}}}}))
            with patch.object(client.sys, "platform", "darwin"), patch.dict(client.os.environ, {}, clear=True), patch.object(client.ssl, "create_default_context") as create, patch.object(client.urllib.request, "build_opener"):
                context = create.return_value
                context.get_ca_certs.return_value = []
                client.connector(root)
                context.load_verify_locations.assert_called_once_with(cafile="/etc/ssl/cert.pem")
                context.reset_mock()
                context.get_ca_certs.return_value = [{}]
                client.connector(root)
                context.load_verify_locations.assert_not_called()

    def test_transport_rejects_redirect_truncation_oversize_and_error(self):
        with self.assertRaises(client.ExportError):
            client.NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid")
        responses = [b'{"id":1', b'x' * (client.MAX_RESPONSE_BYTES + 1),
                     json.dumps({"id": 1, "result": {"isError": True}}).encode(),
                     json.dumps({"id": 1, "result": {"structuredContent": {}, "content": []}}).encode()]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "mcp.json").write_text(json.dumps({"mcpServers": {"business-data": {"url": client.URL, "headers": {"Authorization": "Bearer synthetic"}}}}))
            for raw in responses:
                class Opener:
                    def open(self, request, timeout):
                        return io.BytesIO(raw)
                with patch.object(client.urllib.request, "build_opener", return_value=Opener()), self.assertRaises((client.ExportError, ValueError)):
                    client.connector(root)("export_query_csv", {})


class HTTPEntryTests(unittest.TestCase):
    def test_cli_through_actual_mcp_http_contract_and_key_isolation(self):
        from starlette.testclient import TestClient
        from business_data_mcp.keys import issue_key, revoke_key
        from business_data_mcp.server import create_app
        from business_data_mcp.query import BusinessDataMCPError

        class Worker:
            def __init__(self, *args, **kwargs):
                self.owned = False
            def query(self, **kwargs):
                self.owned = True
                return dict(IDENTITY, status="passed")
            def read_page(self, **args):
                if not self.owned or args["result_id"] != RID:
                    raise BusinessDataMCPError("RESULT_NOT_FOUND", "synthetic")
                return source([ROW] * 501)("read_query_result", args)
            def export_csv(self, **args):
                self.read_page(**args)
                return source([ROW] * 501)("export_query_csv", args)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keys = root / "keys.json"
            owner, other = issue_key(keys, "synthetic-owner"), issue_key(keys, "synthetic-other")
            app = create_app(root / "current", root / "results", keys, allowed_hosts=["testserver"], worker_factory=Worker)
            with TestClient(app) as http:
                revoke_after_first = False
                class Opener:
                    def open(self, request, timeout):
                        reply = http.post("/mcp", content=request.data, headers=dict(request.header_items()))
                        params = json.loads(request.data)["params"]
                        if revoke_after_first and params["name"] == "export_query_csv" and params["arguments"]["offset"] == 0:
                            revoke_key(keys, owner["key_id"])
                        if reply.status_code != 200:
                            raise urllib.error.HTTPError(client.URL, reply.status_code, "failed", {}, None)
                        return io.BytesIO(reply.content)
                def config(token):
                    (root / "mcp.json").write_text(json.dumps({"mcpServers": {"business-data": {"url": client.URL, "headers": {"Authorization": "Bearer " + token}}}}))
                with patch.object(client.urllib.request, "build_opener", return_value=Opener()), contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                    config(owner["token"])
                    call = client.connector(root)
                    call("query_data", {"domain": "training", "sql": "SELECT synthetic", "expected_release": "daily-test"})
                    args = ["--config-dir", str(root), "--result-id", RID, "--release", "daily-test", "--output", str(root / "out.csv")]
                    self.assertEqual(client.main(args), 0)
                    self.assertEqual((root / "out.csv").read_bytes(), (_business_csv_row(COLUMNS) + _business_csv_row(ROW) * 501).encode())
                    (root / "out.csv").unlink()
                    config(other["token"])
                    self.assertEqual(client.main(args), 1)
                    self.assertFalse((root / "out.csv").exists())
                    config(owner["token"])
                    wrong = list(args)
                    wrong[wrong.index(RID)] = "result_" + "b" * 32
                    self.assertEqual(client.main(wrong), 1)
                    revoke_after_first = True
                    self.assertEqual(client.main(args), 1)
                    self.assertFalse((root / "out.csv").exists())
                    self.assertEqual(list(root.glob(".business-csv-*")), [])
                    self.assertEqual(client.main(args), 1)
