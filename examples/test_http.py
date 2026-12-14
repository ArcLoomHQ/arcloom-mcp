import socket
import threading
import time
import unittest
from typing import Any

from mcp.server.fastmcp import FastMCP
import uvicorn

from arcloom import Profile
from arcloom.contracts import Reply, Task, ToolCall
from arcloom_mcp import http_plugin


class HTTPTests(unittest.TestCase):
    def test_real_streamable_http_tools_resource_prompt(self):
        server = FastMCP("fixture", stateless_http=True, json_response=True)
        calls = []

        @server.tool()
        def sum_items(values: list[int]) -> dict[str, Any]:
            calls.append(values)
            return {"total": sum(values)}

        @server.resource("demo://catalog/info")
        def info() -> str:
            return "shelf"

        @server.prompt()
        def guide() -> str:
            return "include evidence"

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            service = uvicorn.Server(uvicorn.Config(server.streamable_http_app(), log_level="error"))
            thread = threading.Thread(target=service.run, kwargs={"sockets": [sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if service.started:
                        break
                    time.sleep(0.02)
                self.assertTrue(service.started)
                plugin = http_plugin("remote", f"http://127.0.0.1:{port}/mcp", {"sum_items":"sum"},
                                     resources={"info":"demo://catalog/info"}, prompts={"guide":"guide"})
                class Check:
                    name = "check"
                    def step(inner, session, stage):
                        invalid = session.call_tool(ToolCall("sum", {"values":["a"]}))
                        self.assertEqual(invalid.failure.code, "invalid_arguments")
                        answer = session.call_tool(ToolCall("sum", {"values":[2, 3]}))
                        self.assertEqual(answer.result, {"total": 5})
                        self.assertIn("shelf", str(session.call_tool(ToolCall("info", {})).result))
                        self.assertIn("include evidence", str(session.call_tool(ToolCall("guide", {})).result))
                        return Reply("done")

                result = Profile("local", strategy=Check(), plugins=(plugin,)).build().run(Task("id", "test"))
                self.assertEqual((result.status, result.tool_calls, calls), ("completed", 3, [[2, 3]]))
            finally:
                service.should_exit = True
                thread.join(5)
                self.assertFalse(thread.is_alive())

    def test_reject_plaintext_remote(self):
        with self.assertRaises(ValueError):
            http_plugin("bad", "http://example.org/mcp", {"x":"x"})
