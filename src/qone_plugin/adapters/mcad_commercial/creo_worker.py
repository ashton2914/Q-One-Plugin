"""Optional persistent localhost HTTP COM worker for PTC Creo (P2).

Keeps a single COM STA thread with a warm ``pfcls.pfcAsyncConnection`` alive across
multiple tool calls to eliminate per-call subprocess startup and COM attach latency.
Strictly bound to ``127.0.0.1`` and protected by a per-instance ``X-QOne-Token``.
"""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from qone_plugin.adapters.mcad_commercial.creo_probe import probe_creo_environment

DEFAULT_WORKER_PORT = 18796
TOKEN_HEADER = "X-QOne-Token"


def worker_state_path() -> Path:
    return Path.home() / ".qone-plugin" / "creo-worker.json"


def _read_worker_state() -> dict[str, Any] | None:
    p = worker_state_path()
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_worker_state(state: dict[str, Any]) -> None:
    p = worker_state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2), encoding="utf-8")


def _remove_worker_state() -> None:
    try:
        worker_state_path().unlink(missing_ok=True)
    except OSError:
        pass


def _http_json(
    url: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    token: str | None = None,
    timeout_s: float = 5.0,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if token:
        headers[TOKEN_HEADER] = token
    body_bytes: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"ok": False, "error": "http_error", "message": raw[:500]}
        return exc.code, parsed


def worker_status(url: str | None = None, token: str | None = None) -> dict[str, Any]:
    """Check whether a local persistent Creo worker is alive and healthy."""
    state = _read_worker_state()
    target_url = (url or os.environ.get("QONE_CREO_WORKER_URL", "").strip() or (state or {}).get("url") or "").rstrip("/")
    if not target_url:
        return {"ok": True, "running": False, "url": None, "message": "No Creo worker configured or running."}
    try:
        status_code, data = _http_json(f"{target_url}/health", method="GET", token=token, timeout_s=2.0)
        if status_code == 200 and data.get("ok"):
            return {"ok": True, "running": True, "url": target_url, "health": data}
        return {"ok": True, "running": False, "url": target_url, "status_code": status_code}
    except (OSError, urllib.error.URLError, ValueError):
        return {"ok": True, "running": False, "url": target_url, "message": "Creo worker is not reachable."}


def send_worker_action(
    payload: dict[str, Any],
    timeout_s: float = 60.0,
) -> dict[str, Any] | None:
    """Attempt to dispatch an action to a running local Creo worker; return None if unavailable."""
    env_url = os.environ.get("QONE_CREO_WORKER_URL", "").strip()
    state = _read_worker_state()
    if env_url:
        base_url = env_url.rstrip("/")
        token = os.environ.get("QONE_CREO_WORKER_TOKEN") or ((state or {}).get("token") if state else None)
    elif state and state.get("url"):
        base_url = str(state["url"]).rstrip("/")
        token = state.get("token")
    else:
        return None

    try:
        status_code, data = _http_json(
            f"{base_url}/action",
            method="POST",
            payload=payload,
            token=token,
            timeout_s=timeout_s,
        )
        if status_code in (200, 400, 500) and isinstance(data, dict) and "ok" in data:
            return data
        return None
    except (OSError, urllib.error.URLError, ValueError):
        return None


def start_creo_worker(port: int = DEFAULT_WORKER_PORT, wait_s: float = 6.0) -> dict[str, Any]:
    """Start the detached localhost Creo worker process if not already running."""
    cur = worker_status()
    if cur.get("running"):
        return {"ok": True, "already_running": True, **cur}

    env_info = probe_creo_environment()
    if not env_info["supported_platform"]:
        return {"ok": False, "error": "unsupported_platform", "message": "Creo worker requires Windows."}
    if not env_info["pywin32_available"] or not env_info["creo_python"]:
        return {"ok": False, "error": "pywin32_unavailable", "message": "pywin32 is required to start the Creo worker."}

    token = secrets.token_urlsafe(24)
    sub_env = os.environ.copy()
    if env_info.get("pro_comm_msg_exe"):
        sub_env["PRO_COMM_MSG_EXE"] = str(env_info["pro_comm_msg_exe"])
    sub_env["QONE_CREO_WORKER_TOKEN"] = token

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)

    proc = subprocess.Popen(
        [str(env_info["creo_python"]), str(Path(__file__).resolve()), "--port", str(int(port))],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=sub_env,
        creationflags=creationflags,
    )

    deadline = time.monotonic() + float(wait_s)
    url = f"http://127.0.0.1:{int(port)}"
    while time.monotonic() < deadline:
        st = worker_status(url=url)
        if st.get("running"):
            return {"ok": True, "started": True, "pid": proc.pid, "url": url, "health": st.get("health")}
        time.sleep(0.2)

    return {
        "ok": False,
        "error": "worker_start_timeout",
        "pid": proc.pid,
        "url": url,
        "message": f"Creo worker process started (pid={proc.pid}) but did not answer /health within {wait_s}s.",
    }


def stop_creo_worker() -> dict[str, Any]:
    """Gracefully shut down the running local Creo worker and remove its state file."""
    state = _read_worker_state()
    if not state or not state.get("url"):
        return {"ok": True, "stopped": False, "message": "No running Creo worker recorded."}
    base_url = str(state["url"]).rstrip("/")
    token = state.get("token")
    try:
        status_code, data = _http_json(f"{base_url}/shutdown", method="POST", payload={}, token=token, timeout_s=3.0)
        _remove_worker_state()
        return {"ok": status_code == 200, "stopped": status_code == 200, "response": data}
    except (OSError, urllib.error.URLError, ValueError):
        _remove_worker_state()
        return {"ok": True, "stopped": False, "message": "Worker was unreachable; cleaned stale state file."}


class _CreoWorkerServer:
    """Single-threaded HTTP server bound strictly to 127.0.0.1."""

    def __init__(self, port: int, token: str, action_handler: Any = None) -> None:
        self.port = int(port)
        self.token = str(token)
        self._lock = threading.Lock()
        self._conn: Any = None
        self._action_handler = action_handler
        self._httpd: HTTPServer | None = None
        self._shutdown_requested = threading.Event()

    def _authorized(self, headers: Any) -> bool:
        provided = headers.get(TOKEN_HEADER, "")
        return bool(self.token) and secrets.compare_digest(str(provided), self.token)

    def _handle_action(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._action_handler is not None:
            return self._action_handler(payload)

        import pythoncom  # type: ignore[import-not-found]
        import win32com.client  # type: ignore[import-not-found]
        from qone_plugin.adapters.mcad_commercial.creo_bridge import (
            _connect_live,
            _dispatch_with_session,
        )

        with self._lock:
            pythoncom.CoInitialize()
            try:
                if self._conn is None:
                    self._conn = _connect_live(win32com.client, timeout_s=int(payload.get("connect_timeout_s", 10)))
                try:
                    session = self._conn.Session
                    return _dispatch_with_session(self._conn, session, win32com, payload)
                except Exception:
                    # One reconnect attempt on stale COM session
                    self._conn = _connect_live(win32com.client, timeout_s=int(payload.get("connect_timeout_s", 10)))
                    return _dispatch_with_session(self._conn, self._conn.Session, win32com, payload)
            except Exception as exc:
                self._conn = None
                return {"ok": False, "error": "creo_com_error", "message": str(exc)}
            finally:
                pythoncom.CoUninitialize()

    def build_httpd(self) -> HTTPServer:
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: dict[str, Any]) -> None:
                raw = json.dumps(body, default=str).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, _format: str, *_args: Any) -> None:  # silence stderr
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/health":
                    self._send(
                        200,
                        {
                            "ok": True,
                            "pid": os.getpid(),
                            "port": parent.port,
                            "connected": parent._conn is not None,
                        },
                    )
                    return
                self._send(404, {"ok": False, "error": "not_found"})

            def do_POST(self) -> None:  # noqa: N802
                if not parent._authorized(self.headers):
                    self._send(401, {"ok": False, "error": "unauthorized", "message": "Invalid X-QOne-Token."})
                    return

                length = int(self.headers.get("Content-Length", "0") or "0")
                raw = self.rfile.read(length) if length > 0 else b"{}"
                try:
                    payload = json.loads(raw.decode("utf-8")) if raw.strip() else {}
                except (ValueError, UnicodeDecodeError):
                    self._send(400, {"ok": False, "error": "invalid_json"})
                    return

                if self.path == "/shutdown":
                    parent._shutdown_requested.set()
                    if parent._conn is not None:
                        try:
                            parent._conn.Disconnect(1)
                        except Exception:
                            pass
                        parent._conn = None
                    self._send(200, {"ok": True, "shutting_down": True})
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return

                if self.path == "/action":
                    res = parent._handle_action(payload)
                    self._send(200, res)
                    return

                self._send(404, {"ok": False, "error": "not_found"})

        self._httpd = HTTPServer(("127.0.0.1", self.port), Handler)
        self.port = int(self._httpd.server_address[1])
        return self._httpd


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Q-One-Plugin localhost PTC Creo COM worker")
    parser.add_argument("--port", type=int, default=DEFAULT_WORKER_PORT)
    args = parser.parse_args()

    token = os.environ.get("QONE_CREO_WORKER_TOKEN") or secrets.token_urlsafe(24)
    worker = _CreoWorkerServer(port=args.port, token=token)
    httpd = worker.build_httpd()
    _write_worker_state(
        {
            "url": f"http://127.0.0.1:{worker.port}",
            "port": worker.port,
            "pid": os.getpid(),
            "token": token,
        }
    )
    try:
        httpd.serve_forever()
    finally:
        _remove_worker_state()
        httpd.server_close()
    return 0


__all__ = [
    "DEFAULT_WORKER_PORT",
    "TOKEN_HEADER",
    "_CreoWorkerServer",
    "send_worker_action",
    "start_creo_worker",
    "stop_creo_worker",
    "worker_state_path",
    "worker_status",
]

if __name__ == "__main__":
    raise SystemExit(main())
