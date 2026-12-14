import socket
import threading
import time
import unittest
from typing import Any

from mcp.server.fastmcp import FastMCP
import uvicorn

from arcloom import Profile
from arcloom.contracts import Reply, Task, ToolCall
from arcloom_mcp import http_plugin, RemoteReference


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
                from arcloom.contracts import Context
                from arcloom_context import ContextPipeline
                allowed = {"guide"}
                ref = RemoteReference(f"http://127.0.0.1:{port}/mcp",key="external-guide", kind="prompt",
                                      target="guide",authorize=lambda kind,key: key in allowed)
                view = Context(Task("t","go","original"),(),())
                with ContextPipeline(limit=4096,reserve_output=128,providers=[ref]) as pipeline:
                    plan = pipeline.prepare(view,model=object(),run_id="g")
                    self.assertIn("include evidence",str(plan.context.references))
                    self.assertEqual(plan.context.task.instructions,"original")
                    allowed.clear()
                    self.assertFalse(plan.revalidate())
                    self.assertEqual(ref(view),())
                with self.assertRaisesRegex(ValueError,"Aliases"):
                    http_plugin("duplicate",f"http://127.0.0.1:{port}/mcp",{"a":"lookup","b":"lookup"})
            finally:
                service.should_exit = True
                thread.join(5)
                self.assertFalse(thread.is_alive())

    def test_expiry_reconnect_and_cancel_without_redispatch(self):
        # The lab credential changes between sessions. A stale request cannot enter the handler.
        import asyncio
        from arcloom import RunControl
        from starlette.responses import Response

        api = FastMCP("scope", stateless_http=True, json_response=True)
        called = []
        waiting = threading.Event()
        release = threading.Event()
        state = {"required": "initial", "selected": "initial"}

        @api.tool()
        async def observe(value: str) -> dict[str, Any]:
            called.append(value)
            if value == "wait":
                waiting.set()
                for _ in range(100):
                    if release.is_set():
                        break
                    await asyncio.sleep(.02)
            return {"read": value}

        app = api.streamable_http_app()

        async def secured(scope, receive, send):
            if scope["type"] == "http" and dict(scope["headers"]).get(b"x-fixture") != state["required"].encode():
                await Response("expired", status_code=403)(scope, receive, send)
                return
            await app(scope, receive, send)

        class One:
            name = "one"

            def step(self, session, stage):
                called_with = session.task.request
                if called_with == "expire":
                    state["required"] = "rotated"
                answer = session.call_tool(ToolCall("observe", {"value":called_with}))
                return Reply(answer.failure.code if answer.failure else answer.result["read"])

        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0))
            port = sock.getsockname()[1]
            service = uvicorn.Server(uvicorn.Config(secured, log_level="error"))
            thread = threading.Thread(target=service.run, kwargs={"sockets":[sock]}, daemon=True)
            thread.start()
            try:
                for _ in range(200):
                    if service.started:
                        break
                    time.sleep(.02)
                self.assertTrue(service.started)
                bridge = http_plugin("temporary", f"http://127.0.0.1:{port}/mcp", {"observe":"observe"},
                                     headers=lambda:{"X-Fixture":state["selected"]}, timeout=5)
                host = Profile("demo", strategy=One(), plugins=(bridge,)).build()
                stale = host.run(Task("stale","expire"))
                self.assertEqual(stale.answer, "mcp_unauthorized")
                self.assertFalse(called)
                state["selected"] = "rotated"
                self.assertEqual(host.run(Task("new","success")).answer, "success")
                control = RunControl()
                cancel = threading.Thread(target=lambda: (waiting.wait(5), control.cancel()), daemon=True)
                cancel.start()
                stopped = host.run(Task("wait","wait"), control=control)
                cancel.join(5)
                self.assertTrue(waiting.is_set())
                self.assertEqual(stopped.status,"cancelled")
                self.assertEqual(called,["success","wait"])
            finally:
                release.set()
                service.should_exit = True
                thread.join(6)
                self.assertFalse(thread.is_alive())

    def test_reject_plaintext_remote(self):
        with self.assertRaises(ValueError):
            http_plugin("bad", "http://example.org/mcp", {"x":"x"})
