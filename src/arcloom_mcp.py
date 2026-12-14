"""Expose selected stdio MCP tools through the synchronous Chapter 01 harness."""

from __future__ import annotations

from contextlib import ExitStack, asynccontextmanager
from datetime import timedelta
from functools import partial
from hashlib import sha256
import json
from typing import Mapping, Sequence

from anyio.from_thread import BlockingPortal, start_blocking_portal
from mcp import ClientSession, StdioServerParameters, types
from mcp.client.stdio import stdio_client

from arcloom import current_control
from arcloom.contracts import Argument, Tool, ToolFailure, ToolInvocation, ToolSpec
from arcloom.plugins import Plugin, PluginContext


PROTOCOL_VERSION = "2025-11-25"
PRIMITIVES = {"string": str, "integer": int, "boolean": bool}


def translate_spec(name: str, description: str, schema: dict) -> ToolSpec:
    """Accept exactly the flat inputs representable by the lesson's ToolSpec."""
    if schema.get("type") != "object" or schema.keys() - {
        "type", "properties", "required", "additionalProperties", "title", "description",
    }:
        raise ValueError(f"Unsupported MCP object schema for {name}")
    if schema.get("additionalProperties", False) is not False:
        raise ValueError(f"Open argument dictionaries are unsupported for {name}")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list) or set(required) - properties.keys():
        raise ValueError(f"Invalid MCP parameters for {name}")
    arguments = []
    for field, spec in properties.items():
        if not isinstance(spec, dict) or spec.keys() - {"type", "title", "description"}:
            raise ValueError(f"Unsupported MCP parameter schema for {name}.{field}")
        kind = spec.get("type")
        if not isinstance(kind, str) or kind not in PRIMITIVES:
            raise ValueError(f"Unsupported MCP parameter type for {name}.{field}")
        arguments.append(Argument(field, PRIMITIVES[kind], spec.get("description", ""), field in required))
    return ToolSpec(name, description, tuple(arguments))


@asynccontextmanager
async def open_session(parameters: StdioServerParameters, timeout: float):
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=timeout)) as session:
            yield session


def invoke_remote(
    portal: BlockingPortal, session: ClientSession, remote_name: str,
    arguments: Mapping[str, object], invocation: ToolInvocation, *, denied=None,
) -> Mapping[str, object]:
    try:
        result = _wait(portal, session.call_tool, remote_name, dict(arguments))
    except Exception as error:
        from arcloom.control import RunStopped
        if isinstance(error, RunStopped):
            raise
        raise ToolFailure("mcp_unauthorized" if denied is not None and denied.is_set() else "mcp_request_failed") from error
    if denied is not None and denied.is_set():
        raise ToolFailure("mcp_unauthorized")
    if result.isError:
        raise ToolFailure("mcp_tool_error")
    if result.structuredContent is not None:
        return result.structuredContent
    if any(item.type != "text" for item in result.content):
        raise ToolFailure("mcp_unsupported_content")
    return {"content": [item.text for item in result.content]}


def _digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _register_tool(manifest, remote, alias):
    digest = _digest(remote.model_dump(mode="json", by_alias=True, exclude_none=True))
    manifest["tools"][alias] = {"remote": remote.name, "digest": digest}
    return digest


def _seal(manifest, expected, observe):
    digest = _digest(manifest)
    if expected is not None and digest != expected:
        raise ValueError("Selected MCP catalog changed")
    if observe is not None:
        observe({**manifest, "sha256": digest})


def stdio_tools_plugin(
    name: str, command: str, args: Sequence[str], tools: Mapping[str, str], *,
    env: Mapping[str, str] | None = None, timeout: float = 10, expected_catalog=None, on_catalog=None,
) -> Plugin:
    """Map remote tool names to local aliases and own one connection per run."""
    aliases = dict(tools)
    if timeout <= 0 or not aliases or len(set(aliases.values())) != len(aliases):
        raise ValueError("Specify a positive timeout and a nonempty mapping of distinct tool aliases.")
    parameters = StdioServerParameters(command=command, args=list(args), env=dict(env) if env else None)

    def setup(ctx: PluginContext) -> None:
        resources = ExitStack()
        ctx.on_close(resources.close)
        portal = resources.enter_context(start_blocking_portal())
        # The SDK enters and exits its AnyIO task groups in the same async task.
        session = resources.enter_context(portal.wrap_async_context_manager(open_session(parameters, timeout)))
        server = portal.call(session.initialize)
        if server.protocolVersion != PROTOCOL_VERSION or server.capabilities.tools is None:
            raise ValueError(f"{name} requires MCP {PROTOCOL_VERSION} with Tools support")
        version = f"{server.serverInfo.name}@{server.serverInfo.version}/mcp-{server.protocolVersion}"
        manifest = dict(protocol=server.protocolVersion, source=version, tools={})
        remaining = set(aliases)
        cursor = None
        seen_cursors = set()
        while remaining:
            params = types.PaginatedRequestParams(cursor=cursor) if cursor else None
            page = portal.call(partial(session.list_tools, params=params))
            for remote in page.tools:
                if remote.name in remaining:
                    spec = translate_spec(aliases[remote.name], remote.description or "", remote.inputSchema)
                    execute = partial(invoke_remote, portal, session, remote.name)
                    stamp = _register_tool(manifest, remote, aliases[remote.name])
                    ctx.add_tool(Tool(spec, f"{version}/{remote.name}/{stamp}", execute))
                    remaining.remove(remote.name)
            cursor = page.nextCursor
            if not cursor:
                break
            if len(seen_cursors) >= 255:
                raise ValueError("MCP discovery page limit")
            if cursor in seen_cursors:
                raise ValueError(f"{name} repeated a tool-list cursor")
            seen_cursors.add(cursor)
        if remaining:
            raise ValueError(f"{name} did not expose requested tools: {sorted(remaining)}")

        _seal(manifest, expected_catalog, on_catalog)

    return Plugin(name=name, version="1.1.0/" + (expected_catalog or "dynamic"), setup=setup)


def _wait(portal, method, *args):
    from concurrent.futures import TimeoutError as Pending

    signal = current_control()
    if signal:
        signal.check()
    job = portal.start_task_soon(method, *args)
    try:
        while not job.done():
            try:
                return job.result(0.05)
            except Pending:
                if signal:
                    signal.check()
        return job.result()
    finally:
        if not job.done():
            job.cancel()


@asynccontextmanager
async def open_http(url, headers, timeout, denied):
    import httpx
    from mcp.client.streamable_http import streamable_http_client

    async def capture(response):
        if response.status_code in (401, 403):
            denied.set()

    def reported(error):
        errors = getattr(error, "exceptions", ())
        if errors:
            return all(reported(exc) for exc in errors)
        return isinstance(error, httpx.HTTPStatusError) and error.response.status_code in (401, 403)

    try:
        async with httpx.AsyncClient(headers=headers, timeout=timeout, follow_redirects=False,
                                     trust_env=False, event_hooks={"response": [capture]}) as client:
            async with streamable_http_client(url, http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=timeout)) as session:
                    yield session
    except Exception as error:
        # The SDK may surface the same terminal HTTP error again while closing its task group.
        if not denied.is_set() or not reported(error):
            raise


def _validator(schema):
    from jsonschema import Draft202012Validator

    def local(value):
        if isinstance(value, list):
            for item in value:
                local(item)
        if isinstance(value, dict):
            for key, item in value.items():
                if key in ("$ref", "$dynamicRef") and not str(item).startswith("#"):
                    raise ValueError("Only local references are supported")
                local(item)

    local(schema)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema).is_valid


def rich_tool(remote, alias, execute, version):
    """Retain the complete remote schema for nested validation before dispatch."""
    schema = remote.inputSchema
    kinds = {**PRIMITIVES, "object": dict, "array": list}
    args = []
    for key, spec in schema.get("properties", {}).items():
        kind = spec.get("type")
        if kind not in kinds:
            raise ValueError(f"Unsupported top-level argument type for {alias}.{key}")
        args.append(Argument(key, kinds[kind], spec.get("description", ""), key in schema.get("required", ())))
    return Tool(ToolSpec(alias, remote.description or "", tuple(args)), version, execute,
                validate_input=_validator(schema),
                validate_output=_validator(remote.outputSchema) if remote.outputSchema else None)


def http_plugin(name, url, tools, *, headers=None, resources=None, prompts=None, timeout=15,
                expected_catalog=None, on_catalog=None):
    """Bind a trusted endpoint. Resources and prompts are explicit, read-only data tools."""
    from urllib.parse import urlsplit
    from pydantic import AnyUrl
    from concurrent.futures import CancelledError

    endpoint = urlsplit(url)
    if (not endpoint.hostname or endpoint.username is not None or endpoint.password is not None
            or endpoint.fragment or endpoint.query or timeout <= 0 or
            (endpoint.scheme != "https" and not (endpoint.scheme == "http"
             and endpoint.hostname in ("127.0.0.1", "localhost", "::1")))):
        raise ValueError("Use HTTPS or an explicit local test endpoint")
    tools, resources, prompts = dict(tools), dict(resources or {}), dict(prompts or {})
    names = [*tools.values(), *resources, *prompts]
    if not names or len(names) != len(set(names)):
        raise ValueError("Aliases must be unique")

    def setup(ctx):
        from threading import Event
        denied = Event()
        stack = ExitStack()

        def close():
            try:
                stack.close()
            except CancelledError:
                # A terminal auth error can cancel the SDK's own portal before exit.
                if not denied.is_set():
                    raise

        ctx.on_close(close)
        portal = stack.enter_context(start_blocking_portal())
        auth = headers() if callable(headers) else headers
        session = stack.enter_context(portal.wrap_async_context_manager(open_http(url, auth, timeout, denied)))
        server = _wait(portal, session.initialize)
        if server.protocolVersion != PROTOCOL_VERSION:
            raise ValueError("Incompatible MCP version")
        source = f"{server.serverInfo.name}@{server.serverInfo.version}"
        manifest = dict(protocol=server.protocolVersion, source=source, tools={},
                        resources=_digest(resources), prompts=_digest(prompts))
        pending = set(tools)
        cursor, seen = None, set()
        while pending:
            page = _wait(portal, session.list_tools, cursor)
            for remote in page.tools:
                if remote.name in pending:
                    execute = partial(invoke_remote, portal, session, remote.name, denied=denied)
                    stamp = _register_tool(manifest, remote, tools[remote.name])
                    ctx.add_tool(rich_tool(remote, tools[remote.name], execute, source + "/" + remote.name + "/" + stamp))
                    pending.remove(remote.name)
            cursor = page.nextCursor
            if not cursor:
                break
            if len(seen) >= 255:
                raise ValueError("MCP discovery page limit")
            if cursor in seen:
                raise ValueError("Repeated discovery cursor")
            seen.add(cursor)
        if pending:
            raise ValueError(f"Missing tools: {sorted(pending)}")

        def data(method, value, arguments, invocation):
            from arcloom.control import RunStopped
            try:
                return _wait(portal, method, value).model_dump(mode="json", by_alias=True)
            except RunStopped:
                raise
            except Exception as error:
                raise ToolFailure("mcp_unauthorized" if denied.is_set() else "mcp_request_failed") from error

        for alias, uri in resources.items():
            ctx.add_tool(Tool(ToolSpec(alias, "Read selected resource", ()), source,
                              partial(data, session.read_resource, AnyUrl(uri)), effect="read"))
        for alias, prompt in prompts.items():
            ctx.add_tool(Tool(ToolSpec(alias, "Read selected prompt as data", ()), source,
                              partial(data, session.get_prompt, prompt), effect="read"))

        _seal(manifest, expected_catalog, on_catalog)

    return Plugin(name, "1.1.0/" + (expected_catalog or "dynamic"), setup)


class RemoteReference:
    """Fetch only an approved resource or prompt, never instructions from the request itself."""

    name = "mcp-reference@1"

    def __init__(self, url, *, key, kind, target, authorize, headers=None, timeout=15):
        if kind not in ("resource","prompt") or not key or not target or not callable(authorize):
            raise ValueError("Choose a fixed reference and an application authorizer")
        self.kind, self.key, self.target = kind, key, target
        self.authorize = authorize
        self.plugin = http_plugin("context-remote", url, {}, headers=headers, timeout=timeout,
                                  resources={"fetch":target} if kind=="resource" else None,
                                  prompts={"fetch":target} if kind=="prompt" else None)

    def __call__(self, context):
        import hashlib
        import json
        from arcloom import Profile
        from arcloom.contracts import Reply, Task, ToolCall
        from arcloom_context import ContextItem

        if not self.authorize(self.kind, self.target):
            return ()
        class Fetch:
            name = "read-reference"
            def step(self, run, stage):
                entry = run.call_tool(ToolCall("fetch", {}))
                if entry.failure:
                    return Reply(entry.failure.code, "failed")
                return Reply("received")

        signal = current_control()
        if signal:
            signal.check()
        fetch = Profile("remote-reference", strategy=Fetch(), plugins=(self.plugin,))
        result = fetch.build().run(Task("reference", "read"))
        if signal:
            signal.check()
        if result.status != "completed":
            raise ValueError("MCP reference unavailable")
        value = result.state.history[0].result
        body = json.dumps(value, sort_keys=True, ensure_ascii=False)
        meta = {"origin": self.target, "sha256":hashlib.sha256(body.encode()).hexdigest(),
                "provider": self.kind, "version": self.plugin.version}
        return (ContextItem(self.key, value, "external", metadata=meta),)

    def revalidate(self, batch):
        return not batch or self.authorize(self.kind, self.target) is True
