"""Download an existing result to a verified local CSV using the installed MCP key."""
from __future__ import annotations

import argparse
import csv
import io
import http.client
import json
import os
from pathlib import Path
import re
import sys
import ssl
import tempfile
import urllib.request

URL = "https://dashboard.apinova.cn/business-mcp/mcp"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_FILE_BYTES = 128 * 1024 * 1024


class ExportError(Exception):
    pass


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ExportError("连接发生重定向，已停止导出。")


def connector(config_dir):
    connection = json.loads((config_dir / "mcp.json").read_text(encoding="utf-8"))["mcpServers"]["business-data"]
    authorization = connection["headers"]["Authorization"]
    if connection["url"] != URL or not isinstance(authorization, str) or not authorization.startswith("Bearer ") or any(c in authorization for c in "\r\n"):
        raise ExportError("连接配置不符合业务 MCP 接入合同。")
    context = ssl.create_default_context()
    # Some python.org macOS installs have no CA bundle until Install Certificates is run.
    if sys.platform == "darwin" and not context.get_ca_certs() and not os.getenv("SSL_CERT_FILE") and not os.getenv("SSL_CERT_DIR"):
        context.load_verify_locations(cafile="/etc/ssl/cert.pem")
    opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context))

    def call(name, arguments):
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}).encode()
        request = urllib.request.Request(URL, data=body, headers={"Authorization": authorization, "Content-Type": "application/json", "Accept": "application/json, text/event-stream"})
        with opener.open(request, timeout=90) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise ExportError("响应超出本地导出上限。")
        reply = json.loads(raw)
        if reply.get("id") != 1 or "error" in reply:
            raise ExportError("MCP 调用失败。")
        result = reply["result"]
        if result.get("isError"):
            raise ExportError("MCP 拒绝导出；请检查本人连接、结果有效期及权限。")
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            raise ExportError("MCP 返回格式不符合合同。")
        payload = dict(payload)
        if name == "export_query_csv":
            content = result["content"]
            if len(content) != 2 or any(item.get("type") != "text" for item in content) or json.loads(content[0]["text"]) != payload:
                raise ExportError("CSV 响应不完整。")
            payload["csv_text"] = content[1]["text"]
        return payload
    return call


def export(call, result_id, release, output):
    if not re.fullmatch(r"result_[0-9a-f]{32}", result_id) or not release:
        raise ExportError("需要有效的 result_id 和原查询 release。")
    if os.path.lexists(output):
        raise ExportError("目标已存在，请选择新文件名。")
    info = call("read_query_result", {"result_id": result_id, "offset": 0, "limit": 1})
    identity = {key: info[key] for key in ("result_id", "release", "domain", "snapshot_id", "data_through")}
    count, columns = info["row_count"], info["columns"]
    if info.get("status") != "passed" or identity["result_id"] != result_id or identity["release"] != release or type(count) is not int or count < 0 or not isinstance(columns, list) or not columns or any(not isinstance(c, str) for c in columns):
        raise ExportError("结果身份或结构不匹配。")
    fd, name = tempfile.mkstemp(prefix=".business-csv-", suffix=".part", dir=output.parent)
    temporary = Path(name)
    offset, size = 0, 0
    csv.field_size_limit(MAX_RESPONSE_BYTES)
    try:
        with os.fdopen(fd, "wb") as stream:
            while True:
                page = call("export_query_csv", {"result_id": result_id, "offset": offset, "limit": 500})
                if page.get("status") != "passed" or any(page.get(k) != v for k, v in identity.items()) or type(page.get("row_count")) is not int or page["row_count"] != count or type(page.get("offset")) is not int or page["offset"] != offset:
                    raise ExportError("CSV 分页身份、行数或偏移发生变化。")
                text = page["csv_text"]
                if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_RESPONSE_BYTES or (text and not text.endswith("\n")):
                    raise ExportError("CSV 分段被截断或超限。")
                rows = list(csv.reader(io.StringIO(text, newline=""), strict=True))
                if offset == 0:
                    if not rows or rows.pop(0) != columns:
                        raise ExportError("CSV 表头不匹配。")
                if any(len(row) != len(columns) for row in rows):
                    raise ExportError("CSV 列数不匹配。")
                end = offset + len(rows)
                next_offset = page.get("next_offset")
                if len(rows) > 500 or end > count or (end < count and (not rows or type(next_offset) is not int or next_offset != end or page.get("complete") is not False)) or (end == count and (next_offset is not None or page.get("complete") is not True)):
                    raise ExportError("CSV 缺页、偏移循环或行数不匹配。")
                raw = text.encode("utf-8")
                size += len(raw)
                if size > MAX_FILE_BYTES:
                    raise ExportError("CSV 超出本地文件上限。")
                stream.write(raw)
                if end == count:
                    break
                offset = end
            stream.flush()
            os.fsync(stream.fileno())
        # Publish without overwriting a file created while the download was running.
        os.link(temporary, output)
        return {"path": str(output), "result_id": result_id, "release": release, "row_count": count, "bytes": size}
    finally:
        temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config-dir", type=Path, default=Path.home() / ".workbuddy-ai")
    parser.add_argument("--result-id", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = export(connector(args.config_dir), args.result_id, args.release, args.output.expanduser().absolute())
    except ExportError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError, csv.Error, http.client.HTTPException):
        print("导出失败：连接、文件或返回格式异常；未交付完整文件。", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
