"""Standalone fire-and-forget router notice helper for sandbox-mcp.

Always silent no-op without ROUTER_NOTICE_TOKEN + (ROUTER_NOTICE_SOCKET or ROUTER_NOTICE_URL) + scope.
"""

from __future__ import annotations

import json
import os
import socket
import urllib.request
from http.client import HTTPConnection
from typing import Any


class _UnixHTTP(HTTPConnection):
    def __init__(self, socket_path: str, timeout: float = 0.5) -> None:
        super().__init__("localhost", timeout=timeout)
        self._socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        sock.connect(self._socket_path)
        self.sock = sock


def notify(
    text: str,
    scope: str | None = None,
    ttl: int = 600,
    key: str | None = None,
    source: str = "sandbox",
    timeout: float = 0.5,
) -> bool:
    try:
        token = os.environ.get("ROUTER_NOTICE_TOKEN", "").strip()
        sock_path = os.environ.get("ROUTER_NOTICE_SOCKET", "").strip()
        url = os.environ.get("ROUTER_NOTICE_URL", "").strip()
        if not token or not scope or not text or (not sock_path and not url):
            return False
        payload: dict[str, Any] = {"scope": scope, "text": text[:200], "ttl_s": ttl, "source": source}
        if key:
            payload["key"] = key
        raw = json.dumps(payload).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
            "Content-Length": str(len(raw)),
        }
        if sock_path:
            conn = _UnixHTTP(sock_path, timeout=timeout)
            try:
                conn.request("POST", "/notice", body=raw, headers=headers)
                resp = conn.getresponse()
                resp.read()
                return 200 <= resp.status < 300
            finally:
                conn.close()
        target = url.rstrip("/") + "/notice" if not url.rstrip("/").endswith("/notice") else url
        req = urllib.request.Request(target, data=raw, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except Exception:  # noqa: BLE001
        return False
