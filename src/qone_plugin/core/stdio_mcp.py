"""Zero-dependency pure-Python stdlib MCP stdio JSON-RPC 2.0 server."""

from __future__ import annotations

import inspect
import json
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, TextIO, Union, get_args, get_origin, get_type_hints

DEFAULT_PROTOCOL_VERSION = "2024-11-05"


def _annotation_to_json_schema(annotation: Any) -> dict[str, Any]:
    """Convert a Python type annotation into a JSON Schema property dict."""
    if annotation is inspect.Parameter.empty or annotation is Any:
        return {}

    origin = get_origin(annotation)
    args = get_args(annotation)

    if origin is Union or origin is types.UnionType:
        non_none = [a for a in args if a is not type(None)]
        if len(non_none) == 1:
            return _annotation_to_json_schema(non_none[0])
        return {"anyOf": [_annotation_to_json_schema(a) for a in non_none]}

    if annotation is str:
        return {"type": "string"}
    if annotation is bool:
        return {"type": "boolean"}
    if annotation is int:
        return {"type": "integer"}
    if annotation is float:
        return {"type": "number"}
    if annotation is list or origin is list:
        schema: dict[str, Any] = {"type": "array"}
        if args:
            item_schema = _annotation_to_json_schema(args[0])
            if item_schema:
                schema["items"] = item_schema
        return schema
    if annotation is dict or origin is dict:
        return {"type": "object"}

    return {}


def _build_input_schema(fn: Callable[..., Any]) -> dict[str, Any]:
    """Build an MCP tool inputSchema from a function's signature and type hints."""
    sig = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}

    properties: dict[str, Any] = {}
    required: list[str] = []

    for param_name, param in sig.parameters.items():
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        annotation = hints.get(param_name, param.annotation)
        prop_schema = _annotation_to_json_schema(annotation)
        if param.default is not inspect.Parameter.empty and isinstance(
            param.default, (str, int, float, bool)
        ):
            prop_schema["default"] = param.default
        properties[param_name] = prop_schema
        if param.default is inspect.Parameter.empty:
            required.append(param_name)

    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
    }
    if required:
        schema["required"] = required
    return schema


def _format_tool_result(result: Any) -> dict[str, Any]:
    """Serialize a Python tool return value into an MCP CallToolResult."""
    if isinstance(result, str):
        text = result
    else:
        text = json.dumps(result, ensure_ascii=False, default=str)
    is_error = isinstance(result, dict) and result.get("ok") is False and "error" in result
    return {
        "content": [{"type": "text", "text": text}],
        "isError": is_error,
    }


@dataclass
class _RegisteredTool:
    name: str
    description: str
    input_schema: dict[str, Any]
    fn: Callable[..., Any]


class StdioMcpServer:
    """Pure-Python stdlib MCP server speaking newline-delimited JSON-RPC 2.0 over stdio."""

    def __init__(self, name: str, version: str = "0.1.0") -> None:
        self.name = name
        self.version = version
        self._registered: dict[str, _RegisteredTool] = {}
        self.tools: dict[str, Callable[..., Any]] = {}

    def tool(self, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """Register a tool callable with auto-generated JSON Schema."""

        def _decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            tool_name = name or fn.__name__
            description = inspect.getdoc(fn) or tool_name
            schema = _build_input_schema(fn)
            self._registered[tool_name] = _RegisteredTool(
                name=tool_name,
                description=description,
                input_schema=schema,
                fn=fn,
            )
            self.tools[tool_name] = fn
            return fn

        return _decorator

    def list_tool_specs(self) -> list[dict[str, Any]]:
        """Return MCP tool definitions for tools/list."""
        return [
            {
                "name": entry.name,
                "description": entry.description,
                "inputSchema": entry.input_schema,
            }
            for entry in self._registered.values()
        ]

    def handle_message(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process a single JSON-RPC 2.0 request or notification."""
        method = message.get("method")
        msg_id = message.get("id")
        is_notification = "id" not in message or msg_id is None

        if not isinstance(method, str):
            if is_notification:
                return None
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32600, "message": "Invalid Request: missing method."},
            }

        if method == "notifications/initialized" or method.startswith("notifications/"):
            return None

        if method == "initialize":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            client_proto = params.get("protocolVersion")
            proto_version = (
                client_proto
                if isinstance(client_proto, str) and client_proto.strip()
                else DEFAULT_PROTOCOL_VERSION
            )
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": proto_version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": self.name, "version": self.version},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

        if method == "tools/list":
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"tools": self.list_tool_specs()},
            }

        if method == "tools/call":
            params = message.get("params") if isinstance(message.get("params"), dict) else {}
            tool_name = params.get("name")
            arguments = params.get("arguments")
            if not isinstance(tool_name, str) or tool_name not in self._registered:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": -32602,
                        "message": f"Unknown tool: {tool_name!r}",
                    },
                }
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": "Tool arguments must be an object."},
                }
            entry = self._registered[tool_name]
            try:
                result = entry.fn(**arguments)
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": _format_tool_result(result),
                }
            except TypeError as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32602, "message": f"Invalid tool arguments: {exc}"},
                }
            except Exception as exc:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {
                        "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}],
                        "isError": True,
                    },
                }

        if is_notification:
            return None

        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32601, "message": f"Method not found: {method}"},
        }

    def run_stdio(
        self,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
    ) -> None:
        """Serve JSON-RPC 2.0 requests line-by-line until EOF."""
        in_stream = stdin if stdin is not None else sys.stdin
        out_stream = stdout if stdout is not None else sys.stdout
        for raw_line in in_stream:
            line = raw_line.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except json.JSONDecodeError as exc:
                err_resp = {
                    "jsonrpc": "2.0",
                    "id": None,
                    "error": {"code": -32700, "message": f"Parse error: {exc}"},
                }
                out_stream.write(json.dumps(err_resp, ensure_ascii=False) + "\n")
                out_stream.flush()
                continue

            if not isinstance(message, dict):
                continue

            response = self.handle_message(message)
            if response is not None:
                out_stream.write(json.dumps(response, ensure_ascii=False) + "\n")
                out_stream.flush()

    def run(self) -> None:
        """Start the stdio MCP transport."""
        self.run_stdio()
