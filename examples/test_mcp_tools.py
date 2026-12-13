"""Integration tests for the optional official SDK environment."""

import unittest
from contextlib import asynccontextmanager
from dataclasses import replace
from unittest.mock import patch

import arcloom_mcp as mcp_stdio
from arcloom_documents import DOCUMENT_PROFILE, REQUIRE_CITATION
from arcloom_shipping import shipping_tool
from arcloom.contracts import Argument, Task
from demo import HERE, document_connector


class MCPToolsTests(unittest.TestCase):
    def test_real_stdio_tool_produces_local_evidence_and_closes(self):
        trace, closed = [], []
        original = mcp_stdio.open_session

        @asynccontextmanager
        async def track_session(*args):
            async with original(*args) as session:
                yield session
            closed.append(True)

        task = Task("returns", "Can I return unopened items?")
        local = DOCUMENT_PROFILE.build().run(task)
        profile = replace(
            DOCUMENT_PROFILE, tools=(shipping_tool(),), plugins=(document_connector(),),
            finish_checks=(REQUIRE_CITATION,),
        )
        with patch.object(mcp_stdio, "open_session", track_session):
            result = profile.build(trace.append).run(task)
        self.assertEqual(closed, [True])
        self.assertEqual((result.status, result.answer), ("completed", local.answer))
        self.assertEqual(result.state.history, local.state.history)
        tools = next(event.details["tools"] for event in trace if event.kind == "plugins_ready")
        self.assertIn("track_order", tools)
        self.assertIn("mcp-2025-11-25/search_policy", tools["search_documents"])

    def test_server_execution_error_becomes_a_harness_observation(self):
        profile = replace(DOCUMENT_PROFILE, tools=(), plugins=(document_connector(),))
        result = profile.build().run(Task("blank-query", ""))
        self.assertEqual(result.status, "failed")
        self.assertEqual(result.state.history[0].failure.code, "mcp_tool_error")
        self.assertFalse(result.state.history[0].failure.retryable)

    def test_setup_failure_closes_transport(self):
        import sys

        plugin = mcp_stdio.stdio_tools_plugin(
            "missing-tool", sys.executable, [str(HERE / "server.py")], {"absent": "absent"},
        )
        original = mcp_stdio.open_session
        closed = []

        @asynccontextmanager
        async def track_session(*args):
            async with original(*args) as session:
                yield session
            closed.append(True)

        with patch.object(mcp_stdio, "open_session", track_session):
            with self.assertRaisesRegex(ValueError, "absent"):
                replace(DOCUMENT_PROFILE, plugins=(plugin,)).build().run(Task("setup", "hello"))
        self.assertEqual(closed, [True])

    def test_translate_schema_preserves_simple_types_and_rejects_lossy_mappings(self):
        schema = {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer"}},
            "required": ["query"],
        }
        spec = mcp_stdio.translate_spec("search", "Search", schema)
        self.assertEqual(spec.arguments, (Argument("query", str, ""), Argument("limit", int, "", False)))
        schema["properties"]["limit"]["minimum"] = 1
        with self.assertRaisesRegex(ValueError, "search.limit"):
            mcp_stdio.translate_spec("search", "Search", schema)


if __name__ == "__main__":
    unittest.main()
