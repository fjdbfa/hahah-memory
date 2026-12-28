"""通过内存中的 HTTP 报文检查传输与协议层，不监听端口、不连接数据库。"""

import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from memory_server import SERVICE_NAME, VERSION
from memory_server.access import Principal
from memory_server.errors import Problem
from memory_server.http import Endpoints, MemoryHandler, RateLimiter


class RequestStream:
    """让标准库的请求解析和响应写入都经过字节流。"""

    def __init__(self, request):
        self.request = io.BytesIO(request)
        self.response = io.BytesIO()

    def makefile(self, mode, buffering):
        return self.request

    def sendall(self, data):
        self.response.write(data)

    def settimeout(self, seconds):
        self.timeout = seconds


class ProtocolTest(unittest.TestCase):
    """以合成身份和回显操作检查协议约定，不代替持久化测试。"""

    def setUp(self):
        self.calls = []
        self.writer = Principal("writer", {"role": "writer", "projects": ["demo"]})
        self.reader = Principal("reader", {"role": "reader", "projects": ["demo"]})

        def identify(token):
            if token == "writer":
                return self.writer
            if token == "reader":
                return self.reader
            raise Problem("凭据无效", 401)

        def dispatch(user, op, data):
            self.calls.append((user.name, op, data))
            if user.reader and op == "write":
                raise Problem("只读", 403)
            return {"ok": True, "duplicate": data.get("content") == "existing"}

        def notices(user, op, data, result):
            if data.get("project") == "demo":
                result["notifications"] = [{"seq": 3}]

        class Handler(MemoryHandler):
            api = Endpoints(Path.cwd, lambda: {"ok": True}, identify, dispatch, notices)

        self.handler = Handler

    def request(self, path, payload=None, token="writer"):
        body = json.dumps(payload).encode() if payload is not None else b""
        method = "POST" if payload is not None else "GET"
        headers = (
            f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
            f"Authorization: Bearer {token}\r\nContent-Length: {len(body)}\r\n\r\n"
        )
        stream = RequestStream(headers.encode() + body)
        self.handler(stream, ("127.0.0.1", 0), None)
        head, result = stream.response.getvalue().split(b"\r\n\r\n", 1)
        self.assertIn(b"Cache-Control: no-store", head)
        self.assertIn(f"Content-Length: {len(result)}".encode(), head)
        return int(head.split()[1]), json.loads(result) if result else None

    def rpc(self, method, params=None, token="writer"):
        req = {"jsonrpc": "2.0", "id": 0, "method": method, "params": params}
        status, data = self.request("/memory/mcp", req, token)
        self.assertEqual((status, data["jsonrpc"], data["id"]), (200, "2.0", 0))
        return data

    def test_handshake_and_notification(self):
        for requested, expected in [("2025-03-26", "2025-03-26"), ("unknown", "2025-11-25")]:
            result = self.rpc("initialize", {"protocolVersion": requested})["result"]
            self.assertEqual(result["serverInfo"], {"name": SERVICE_NAME, "version": VERSION})
            self.assertEqual(result["protocolVersion"], expected)
        self.assertEqual(self.rpc("ping")["result"], {})
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertEqual(self.request("/memory/mcp", notification), (202, None))
        self.assertFalse(self.calls)

    def test_tool_visibility(self):
        def names(role):
            return {t["name"] for t in self.rpc("tools/list", token=role)["result"]["tools"]}

        reader = names("reader")
        writer = names("writer")
        self.assertEqual(
            reader,
            {
                "memory_" + op
                for op in (
                    "changes",
                    "stats",
                    "projects",
                    "search",
                    "list",
                    "context",
                    "related",
                    "file_list",
                    "file_read",
                    "file_search",
                )
            },
        )
        self.assertTrue(reader < writer)
        self.assertIn("memory_write", writer)
        self.assertNotIn("memory_import", writer)
        self.assertFalse(self.calls)

    def test_invalid_calls_do_not_dispatch(self):
        self.assertEqual(self.rpc("unknown")["error"]["code"], -32601)
        self.assertEqual(self.rpc("tools/call", {"name": "memory_import"})["error"]["code"], -32602)
        result = self.rpc("tools/call", {"name": "memory_search", "arguments": {}})["result"]
        self.assertTrue(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["status"], 400)
        self.assertFalse(self.calls)

    def test_rest_and_mcp_dispatch(self):
        data = {"project": "demo", "content": "样例"}
        self.assertEqual(self.request("/memory/write", data)[0], 201)
        args = {"name": "memory_write", "arguments": data}
        result = self.rpc("tools/call", args)["result"]
        self.assertEqual(self.calls, [("writer", "write", data)] * 2)
        self.assertFalse(result["isError"])
        self.assertEqual(json.loads(result["content"][0]["text"])["notifications"], [{"seq": 3}])
        self.assertEqual(self.request("/memory/write", {"content": "existing"})[0], 200)
        denied = self.rpc("tools/call", args, token="reader")["result"]
        self.assertTrue(denied["isError"])
        self.assertEqual(json.loads(denied["content"][0]["text"])["status"], 403)

    def test_http_boundaries(self):
        self.assertEqual(self.request("/memory/health", token="")[0], 200)
        self.assertEqual(self.request("/memory/list", token="")[0], 401)
        self.assertEqual(self.request("/memory/write")[0], 405)
        self.assertEqual(self.request("/memory/list", {})[0], 405)
        self.assertEqual(self.request("/memory/backup?name=sample")[0], 403)
        self.assertEqual(self.request("/memory/write", [1])[0], 400)
        self.assertFalse(self.calls)
        self.assertEqual(self.request("/memory/list?limit=3&project=demo")[0], 200)
        self.assertEqual(self.calls, [("writer", "list", {"limit": "3", "project": "demo"})])

    def test_rate_limit_is_per_identity_and_expires(self):
        limiter = RateLimiter()
        with patch("memory_server.http.time.monotonic", return_value=100):
            for _ in range(300):
                limiter.check("writer")
            with self.assertRaises(Problem) as rejected:
                limiter.check("writer")
            self.assertEqual(rejected.exception.status, 429)
            limiter.check("reader")
        with patch("memory_server.http.time.monotonic", return_value=161):
            limiter.check("writer")


if __name__ == "__main__":
    unittest.main()
