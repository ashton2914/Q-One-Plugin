"""HTTP JSON-RPC 2.0 client for Q-One Desktop's built-in /mcp endpoint."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any

from qone_plugin.core.secrets import get_qone_mcp_api_key

DEFAULT_QONE_MCP_URL = "http://127.0.0.1:47891/mcp"
_UNSET = object()

HttpRequester = Callable[[str, dict[str, str], bytes, float], tuple[int, bytes]]


def _urllib_post(
    url: str,
    headers: dict[str, str],
    body: bytes,
    timeout_s: float,
) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            return int(resp.status), resp.read()
    except urllib.error.HTTPError as exc:
        err_body = exc.read() if exc.fp is not None else b""
        return int(exc.code), err_body


def _parse_mcp_result(result: dict[str, Any]) -> Any:
    """Extract and JSON-decode text content from an MCP tools/call result."""
    content = result.get("content")
    if isinstance(content, list) and content:
        first = content[0]
        if isinstance(first, dict) and isinstance(first.get("text"), str):
            text = first["text"]
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                return text
    return result


class QOneBridge:
    """JSON-RPC 2.0 client communicating with Q-One Desktop's /mcp HTTP endpoint."""

    def __init__(
        self,
        url: str | None = None,
        api_key: str | None | object = _UNSET,
        timeout_s: float = 15.0,
        requester: HttpRequester | None = None,
    ) -> None:
        raw_url = url if url is not None else os.environ.get("QONE_MCP_URL", "")
        self.url = raw_url.strip() or DEFAULT_QONE_MCP_URL
        if api_key is _UNSET:
            self._api_key = get_qone_mcp_api_key()
        else:
            self._api_key = api_key if isinstance(api_key, str) and api_key.strip() else None
        self.timeout_s = timeout_s
        self._requester = requester or _urllib_post

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def call_tool(self, tool_name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        """Invoke a Q-One Desktop MCP tool via JSON-RPC 2.0 over HTTP."""
        payload = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments or {},
            },
        }
        encoded = json.dumps(payload).encode("utf-8")
        try:
            status_code, raw_bytes = self._requester(
                self.url,
                self._headers(),
                encoded,
                self.timeout_s,
            )
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            return {
                "ok": False,
                "error": "qone_desktop_offline",
                "url": self.url,
                "message": (
                    f"Q-One Desktop MCP server is unreachable at {self.url} ({exc.__class__.__name__}). "
                    "Ensure Q-One Desktop is running with MCP enabled."
                ),
            }

        if status_code in (401, 403):
            return {
                "ok": False,
                "error": "qone_desktop_unauthorized",
                "status_code": status_code,
                "url": self.url,
                "message": "Q-One Desktop rejected the MCP request. Check QONE_MCP_API_KEY.",
            }

        if status_code >= 400:
            return {
                "ok": False,
                "error": "qone_desktop_http_error",
                "status_code": status_code,
                "url": self.url,
                "message": raw_bytes.decode("utf-8", errors="replace")[:500],
            }

        try:
            body = json.loads(raw_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return {
                "ok": False,
                "error": "qone_desktop_invalid_json",
                "url": self.url,
                "message": "Q-One Desktop returned a non-JSON response.",
            }

        if "error" in body:
            return {
                "ok": False,
                "error": "qone_mcp_rpc_error",
                "rpc_error": body["error"],
                "message": str(body["error"].get("message", "JSON-RPC error")),
            }

        result = body.get("result", {})
        is_error = bool(isinstance(result, dict) and result.get("isError", False))
        parsed = _parse_mcp_result(result) if isinstance(result, dict) else result
        if is_error:
            return {
                "ok": False,
                "error": "qone_mcp_tool_error",
                "data": parsed,
                "message": parsed if isinstance(parsed, str) else json.dumps(parsed),
            }

        return {
            "ok": True,
            "data": parsed,
        }

    def list_open_projects(self) -> dict[str, Any]:
        """List open projects in Q-One Desktop."""
        return self.call_tool("list_open_projects", {})

    def list_projects(self) -> dict[str, Any]:
        """Alias for list_open_projects()."""
        return self.list_open_projects()

    def get_project_overview(
        self,
        project_id: str | None = None,
        window_label: str | None = None,
    ) -> dict[str, Any]:
        """Get project overview including parts and drawing versions from Q-One Desktop."""
        args: dict[str, Any] = {}
        if project_id:
            args["projectId"] = project_id
        if window_label:
            args["windowLabel"] = window_label
        return self.call_tool("get_project_overview", args)

    def get_draft_workspace(
        self,
        drawing_id: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Get DraftWorkspace metadata, source files, and revision history for a Draft drawing."""
        args: dict[str, Any] = {"drawingId": drawing_id}
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("get_draft_workspace", args)

    def read_draft_source(
        self,
        drawing_id: str,
        path: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Read a UTF-8 parametric source file from a Draft drawing workspace."""
        args: dict[str, Any] = {"drawingId": drawing_id, "path": path}
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("read_draft_source", args)

    def write_draft_source(
        self,
        drawing_id: str,
        path: str,
        kind: str,
        content: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Create or update a UTF-8 parametric source file in a Draft drawing workspace."""
        args: dict[str, Any] = {
            "drawingId": drawing_id,
            "path": path,
            "kind": kind,
            "content": content,
        }
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("write_draft_source", args)

    def delete_draft_source(
        self,
        drawing_id: str,
        path: str,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Delete a source file from a Draft drawing workspace."""
        args: dict[str, Any] = {"drawingId": drawing_id, "path": path}
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("delete_draft_source", args)

    def export_draft_model3d(
        self,
        drawing_id: str,
        output_path: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Export a drawing's attached 3D model to a local file path."""
        args: dict[str, Any] = {"drawingId": drawing_id}
        if output_path:
            args["outputPath"] = output_path
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("export_draft_model3d", args)

    def clone_drawing_to_draft(
        self,
        source_drawing_id: str,
        version: str | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Clone an existing Official or Draft drawing into a new Draft copy."""
        args: dict[str, Any] = {"sourceDrawingId": source_drawing_id}
        if version:
            args["version"] = version
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("clone_drawing_to_draft", args)

    def list_drafts(
        self,
        project_id: str | None = None,
        window_label: str | None = None,
    ) -> dict[str, Any]:
        """List Draft drawings across open Q-One Desktop projects."""
        args: dict[str, Any] = {}
        if project_id:
            args["projectId"] = project_id
        if window_label:
            args["windowLabel"] = window_label
        return self.call_tool("list_drafts", args)

    def create_draft(
        self,
        project_id: str | None = None,
        part_id: str | None = None,
        version: str | None = None,
        filename: str | None = None,
        adapter_id: str | None = None,
        entry_path: str | None = None,
        actor: str = "ai",
    ) -> dict[str, Any]:
        """Create a new blank Draft drawing in Q-One Desktop."""
        args: dict[str, Any] = {"actor": actor}
        if project_id:
            args["projectId"] = project_id
        if part_id:
            args["partId"] = part_id
        if version:
            args["version"] = version
        if filename:
            args["filename"] = filename
        if adapter_id:
            args["adapterId"] = adapter_id
        if entry_path:
            args["entryPath"] = entry_path
        return self.call_tool("create_draft_drawing", args)

    def sync_sources_and_push_model(
        self,
        drawing_id: str,
        sources: list[dict[str, str]] | None = None,
        step_path: str | None = None,
        pdf_path: str | None = None,
        dxf_path: str | None = None,
        page_count: int | None = None,
        summary: str | None = None,
        actor: str = "ai",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Sync parametric source files and push 3D/2D artifacts to a Draft drawing."""
        written_sources = 0
        for src in sources or []:
            src_args: dict[str, Any] = {
                "drawingId": drawing_id,
                "path": src["path"],
                "kind": src.get("kind", "text"),
                "content": src["content"],
            }
            if project_id:
                src_args["projectId"] = project_id
            res = self.call_tool("write_draft_source", src_args)
            if not res.get("ok"):
                return res
            written_sources += 1

        model_res: dict[str, Any] | None = None
        if step_path:
            model_args: dict[str, Any] = {
                "drawingId": drawing_id,
                "filePath": step_path,
                "actor": actor,
            }
            if summary:
                model_args["summary"] = summary
            if project_id:
                model_args["projectId"] = project_id
            model_res = self.call_tool("update_draft_model3d", model_args)
            if not model_res.get("ok"):
                return model_res

        drawing2d_res: dict[str, Any] | None = None
        if pdf_path:
            d2_args: dict[str, Any] = {
                "drawingId": drawing_id,
                "pdfPath": pdf_path,
                "actor": actor,
            }
            if dxf_path:
                d2_args["dxfPath"] = dxf_path
            if page_count is not None:
                d2_args["pageCount"] = page_count
            if summary:
                d2_args["summary"] = summary
            if project_id:
                d2_args["projectId"] = project_id
            drawing2d_res = self.call_tool("update_draft_drawing2d", d2_args)
            if not drawing2d_res.get("ok"):
                return drawing2d_res

        return {
            "ok": True,
            "drawingId": drawing_id,
            "sourcesUpdated": written_sources,
            "model3d": model_res.get("data") if model_res else None,
            "drawing2d": drawing2d_res.get("data") if drawing2d_res else None,
        }

    def capture_viewport(
        self,
        drawing_id: str,
        mode: str = "3d",
        project_id: str | None = None,
    ) -> dict[str, Any]:
        """Capture a PNG screenshot of the live 3D or 2D viewport for a Draft drawing."""
        args: dict[str, Any] = {"drawingId": drawing_id, "mode": mode}
        if project_id:
            args["projectId"] = project_id
        return self.call_tool("capture_draft_viewport", args)
