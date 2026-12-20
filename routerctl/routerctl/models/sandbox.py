"""Typed wrappers over the sandbox server's tools, reached through the router's `call`.

Every method takes plain values and returns plain data (dataclasses from types.py, parsed JSON, or the text the
server produced). Arguments that are None are not sent, so the server's own defaults (and the chat handle's
defaults, such as a default sandbox) apply.
"""
from __future__ import annotations

from typing import Any

from ..errors import RemoteError
from .mcp_http import ToolResult
from .router import RouterGateway
from .types import ExecResult, Sandbox, loads_json, parse_exec


class SandboxGateway:
    def __init__(self, router: RouterGateway, server: str = "sandbox"):
        self.router = router
        self.server = server

    # -- plumbing --------------------------------------------------------------------------------
    def _call(self, tool: str, args: dict[str, Any] | None = None, *, read_timeout: float | None = None) -> ToolResult:
        clean = {k: v for k, v in (args or {}).items() if v is not None}
        return self.router.call(tool, clean, server=self.server, read_timeout=read_timeout)

    def _text(self, tool: str, **args: Any) -> str:
        return self._call(tool, args).text

    def _json(self, tool: str, **args: Any) -> Any:
        return loads_json(self._call(tool, args).text, tool)

    # -- sandboxes -------------------------------------------------------------------------------
    def set_defaults(self, *, sandbox: str | None = None, lean: bool = False) -> str:
        """Remember a default sandbox and/or leaner output for this chat handle (the router needs a handle for it)."""
        args: dict[str, Any] = {}
        if sandbox:
            args["input"] = {"sandbox": sandbox}
        if lean:
            args["output"] = {"status": False, "labels": False, "json": "compact", "diff": "summary", "stats": False}
        return self._text("set_defaults", **args).strip()

    def show_defaults(self) -> str:
        return self._text("show_defaults").strip()

    def backends(self) -> Any:
        """The server's limits and defaults (max sandboxes, cpus, memory, network modes, folder mappings)."""
        return self._json("sandbox_backends")

    def list(self) -> list[Sandbox]:
        data = self._json("sandbox_list")
        if isinstance(data, dict):
            data = data.get("sandboxes", [])
        if not isinstance(data, list):
            raise RemoteError("sandbox_list: the reply was not a list")
        return [Sandbox.from_dict(d) for d in data]

    def info(self, name: str | None = None) -> Sandbox:
        return Sandbox.from_dict(self._json("sandbox_info", name=name))

    def create(self, *, name: str | None = None, image: str | None = None, backend: str | None = None,
               cpus: float | None = None, memory_mb: int | None = None, disk_mb: int | None = None,
               pids: int | None = None, network: str | None = None, ports: list[str] | None = None,
               profile: str | None = None, env: dict[str, str] | None = None, ttl_seconds: int | None = None,
               workdir: str | None = None, mounts: list[str] | None = None, start: bool | None = None) -> Sandbox:
        """Create a sandbox. Network, ports and extra mounts may need a human to approve (asked via elicitation)."""
        return Sandbox.from_dict(self._json(
            "sandbox_create", name=name, image=image, backend=backend, cpus=cpus, memory_mb=memory_mb,
            disk_mb=disk_mb, pids=pids, network=network, ports=ports or None, profile=profile, env=env or None,
            ttl_seconds=ttl_seconds, workdir=workdir, mounts=mounts or None, start=start))

    def start(self, name: str | None = None) -> Sandbox:
        return Sandbox.from_dict(self._json("sandbox_start", name=name))

    def stop(self, name: str | None = None) -> str:
        return self._text("sandbox_stop", name=name).strip()

    def destroy(self, name: str) -> str:
        return self._text("sandbox_destroy", name=name).strip()

    def extend(self, seconds: int, name: str | None = None) -> str:
        return self._text("sandbox_extend", seconds=seconds, name=name).strip()

    def update(self, name: str | None = None, *, cpus: float | None = None, memory_mb: int | None = None,
               pids: int | None = None, ttl_seconds: int | None = None) -> Sandbox:
        """Change the limits of a sandbox that exists. The answer is the sandbox as it is now; what happened to each
        field (live, saved for the next start, applied) is under `extra["applied"]`. ttl_seconds=0 means no limit."""
        return Sandbox.from_dict(self._json("sandbox_update", name=name, cpus=cpus, memory_mb=memory_mb, pids=pids,
                                            ttl_seconds=ttl_seconds))

    def images(self, backend: str | None = None) -> Any:
        return self._json("image_list", backend=backend)

    def pull_image(self, image: str, backend: str | None = None) -> str:
        return self._text("image_pull", image=image, backend=backend).strip()

    def remove_image(self, image: str, backend: str | None = None) -> str:
        return self._text("image_remove", image=image, backend=backend).strip()

    # -- commands --------------------------------------------------------------------------------
    def run(self, command: str, *, sandbox: str | None = None, cwd: str | None = None,
            timeout_seconds: int | None = None, stdin: str | None = None, session: str | None = None,
            read_timeout: float | None = None) -> ExecResult:
        """Run a shell command. A non-zero exit is a normal result; a refused command raises RemoteError."""
        res = self._call("run_command", {"command": command, "cwd": cwd, "timeout_seconds": timeout_seconds,
                                         "stdin": stdin, "sandbox": sandbox, "session": session},
                         read_timeout=read_timeout)
        return parse_exec(res.text)

    def check_command(self, command: str, *, cwd: str | None = None, sandbox: str | None = None) -> Any:
        """Dry run: would the command run, need approval or be blocked, and why."""
        return self._json("check_command", command=command, cwd=cwd, sandbox=sandbox)

    def shell_info(self, sandbox: str | None = None) -> Any:
        return self._json("shell_info", sandbox=sandbox)

    def reset_session(self, *, session: str | None = None, sandbox: str | None = None) -> str:
        return self._text("reset_shell_session", session=session, sandbox=sandbox).strip()

    def allowed_directories(self, sandbox: str | None = None) -> str:
        return self._text("list_allowed_directories", sandbox=sandbox)

    # -- files (the server answers in text, which is passed on as it is) -------------------------
    def read_file(self, path: str, *, sandbox: str | None = None, start_line: int | None = None,
                  max_lines: int | None = None) -> str:
        return self._text("read_file", path=path, sandbox=sandbox, start_line=start_line, max_lines=max_lines)

    def read_files(self, paths: list[str], *, sandbox: str | None = None) -> str:
        return self._text("read_multiple_files", paths=paths, sandbox=sandbox)

    def write_file(self, path: str, content: str, *, sandbox: str | None = None, overwrite: bool = False) -> str:
        return self._text("write_file", path=path, content=content, sandbox=sandbox,
                          overwrite=True if overwrite else None).strip()

    def append_file(self, path: str, content: str, *, sandbox: str | None = None) -> str:
        return self._text("append_file", path=path, content=content, sandbox=sandbox).strip()

    def edit_file(self, path: str, edits: list[dict[str, Any]], *, sandbox: str | None = None,
                  dry_run: bool = False) -> str:
        """`edits` are {"old_text", "new_text", "replace_all"?}; returns the diff the server made or would make."""
        return self._text("edit_file", path=path, edits=edits, sandbox=sandbox, dry_run=True if dry_run else None)

    def list_directory(self, path: str | None = None, *, sandbox: str | None = None, details: bool = False) -> str:
        return self._text("list_directory", path=path, sandbox=sandbox, details=True if details else None)

    def tree(self, path: str | None = None, *, sandbox: str | None = None, max_depth: int | None = None) -> str:
        return self._text("directory_tree", path=path, sandbox=sandbox, max_depth=max_depth)

    def find(self, pattern: str, *, path: str | None = None, sandbox: str | None = None,
             max_results: int | None = None) -> str:
        return self._text("search_files", pattern=pattern, path=path, sandbox=sandbox, max_results=max_results)

    def grep(self, pattern: str, *, path: str | None = None, file_glob: str | None = None, regex: bool = False,
             case_sensitive: bool = False, max_matches: int | None = None, sandbox: str | None = None) -> str:
        return self._text("grep", pattern=pattern, path=path, file_glob=file_glob,
                          regex=True if regex else None, case_sensitive=True if case_sensitive else None,
                          max_matches=max_matches, sandbox=sandbox)

    def file_info(self, path: str, *, sandbox: str | None = None, include_hash: bool = False) -> str:
        return self._text("file_info", path=path, sandbox=sandbox, include_hash=True if include_hash else None)

    def mkdir(self, path: str, *, sandbox: str | None = None) -> str:
        return self._text("create_directory", path=path, sandbox=sandbox).strip()

    def move(self, source: str, destination: str, *, sandbox: str | None = None, overwrite: bool = False) -> str:
        return self._text("move_path", source=source, destination=destination, sandbox=sandbox,
                          overwrite=True if overwrite else None).strip()

    def copy(self, source: str, destination: str, *, sandbox: str | None = None, overwrite: bool = False) -> str:
        return self._text("copy_path", source=source, destination=destination, sandbox=sandbox,
                          overwrite=True if overwrite else None).strip()

    def delete(self, path: str, *, sandbox: str | None = None, recursive: bool = False) -> str:
        return self._text("delete_path", path=path, sandbox=sandbox, recursive=True if recursive else None).strip()

    def transfer(self, source_path: str, destination_path: str, *, source_sandbox: str | None = None,
                 destination_sandbox: str | None = None, overwrite: bool = False) -> str:
        """Copy between two sandboxes (or the host, if the server enables it); the file never passes through us."""
        return self._text("transfer_files", source_path=source_path, destination_path=destination_path,
                          source_sandbox=source_sandbox, destination_sandbox=destination_sandbox,
                          overwrite=True if overwrite else None).strip()
