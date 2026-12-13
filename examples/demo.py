"""Run the local document profile with its search tool served over MCP."""

from dataclasses import replace
from pathlib import Path
import sys

from arcloom_mcp import stdio_tools_plugin
from arcloom_documents import DOCUMENT_INSTRUCTIONS, DOCUMENT_PROFILE, REQUIRE_CITATION
from arcloom.contracts import Task
from arcloom_jsonl import JsonlTrace


HERE = Path(__file__).resolve().parent


def document_connector():
    return stdio_tools_plugin(
        name="mcp-documents",
        command=sys.executable,
        args=(str(HERE / "server.py"),),
        tools={"search_policy": "search_documents"},
    )


def main() -> None:
    task = Task("mcp-returns", "Can I return unopened items?", DOCUMENT_INSTRUCTIONS)
    local = DOCUMENT_PROFILE.build().run(task)
    profile = replace(
        DOCUMENT_PROFILE, name="documents-mcp@1", tools=(), plugins=(document_connector(),),
        finish_checks=(REQUIRE_CITATION,),
    )
    trace = JsonlTrace(Path("results/traces"))
    remote = profile.build(trace).run(task)
    if remote.status != "completed" or remote.answer != local.answer:
        raise SystemExit(f"Expected {local.answer!r}; observed {remote.answer!r} ({remote.status}).")
    print(remote.answer)
    print(f"Trace: {trace.path_for(remote.run_id)}")


if __name__ == "__main__":
    main()
