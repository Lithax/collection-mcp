"""Server assembly, HTTP transport, and the command line."""
from __future__ import annotations

import argparse
import hmac
import ipaddress
import json
import logging
import os
import sys
import threading
import time

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.exceptions import ToolError

from . import __version__, auth as authlib, defaults as dfl, shellcore as sc
from .config import SAMPLE_CONFIG, Config, add_cli_args, build_config, default_config_path, effective
from .errors import ConfigError, SbxError
from .manager import Manager
from .tools import Hub, register_defaults_tools, register_fs_tools, register_sandbox_tools, register_shell_tools

log = logging.getLogger("sandbox-mcp")


def instructions(cfg: Config) -> str:
    t = cfg.tools
    parts = ["Isolated sandboxes (containers / VMs) for running code and editing files safely."]
    if t.sandbox:
        parts.append("Create one with sandbox_create (network access is OFF unless requested and permitted; "
                     "resources are capped and sandboxes expire automatically); inspect with sandbox_list / "
                     "sandbox_info; delete with sandbox_destroy.")
    where = []
    if t.fs:
        where.append("file tools (read_file, write_file, edit_file, grep, ...)")
    if t.shell:
        where.append("run_command")
    if where:
        parts.append(f"{' and '.join(where).capitalize()} take a `sandbox` argument naming where to act"
                     + (f" (default: {t.default_sandbox!r})" if t.default_sandbox else "")
                     + ". Relative paths resolve against the sandbox's working directory"
                       f" ({cfg.sandbox.workdir} by default).")
    if t.fs:
        parts.append("File tools need python3 inside the sandbox image; run_command does not. Use transfer_files "
                     "to copy files or directories between the host and sandboxes. Secrets (.env, SSH keys) are hidden.")
    if cfg.mounts:
        parts.append("Some sandboxes have folders of the user's machine mapped in (see `mounts` in sandbox_info). "
                     "A 'rw' mapping is the user's real files: edits and deletions there are not disposable.")
    if t.shell:
        if cfg.shell_guest.session_enabled:
            parts.append("run_command keeps the working directory and exported environment between calls (per "
                         "`session`), so cd once instead of passing cwd every time.")
        else:
            parts.append("Every run_command is a fresh, stateless shell: cd/export do not persist, so pass cwd.")
        parts.append("Commands are classified first; if one is refused the reason is returned, so adjust the "
                     "approach rather than disguising the command. check_command dry-runs a command.")
    parts.append("To stop repeating yourself, call set_defaults once: input={\"sandbox\": NAME} fills the `sandbox` "
                 "argument (and other options) whenever you omit it; output={\"status\": false, \"json\": "
                 "\"compact\"} trims what results contain. Arguments you pass explicitly always win; "
                 "show_defaults lists what is in effect."
                 + (" A sandbox you create becomes your default if you have none." if cfg.defaults.adopt_created else ""))
    return " ".join(parts)


class SbxMCP(FastMCP):
    """FastMCP that authenticates optional router assertions and fills omitted arguments from the caller's defaults.

    This happens in call_tool, before argument validation, because only here is the raw dict the model sent
    still available: afterwards "omitted" and "explicitly passed the default value" look the same, and tools
    would need a sentinel on every parameter to tell them apart. Tool signatures stay untouched."""

    def __init__(self, *args, store: dfl.DefaultsStore, server_cfg: Any = None, **kwargs):
        self._store = store
        self._server_cfg = server_cfg
        super().__init__(*args, **kwargs)

    def _req_ctx(self) -> Any:
        try:
            return self.get_context().request_context
        except Exception:  # noqa: BLE001
            return None

    def _session_defaults(self) -> dfl.SessionDefaults:
        try:
            key = self.get_context().session          # the MCP session this request belongs to
        except Exception:  # noqa: BLE001 - no request context (direct calls, tests): the shared fallback
            key = None
        return self._store.for_session(key)

    async def call_tool(self, name, arguments):
        try:
            caller = authlib.resolve_caller(self._req_ctx(), self._server_cfg) if self._server_cfg else authlib.LOCAL_CALLER
        except SbxError as e:
            raise ToolError(str(e)) from None

        if caller.authenticated:
            sd = (
                self._store.for_handle(caller.identity, caller.connection, caller.handle)
                if caller.handle
                else self._store.ephemeral()
            )
        else:
            sd = self._session_defaults()

        args = dict(arguments or {})
        tool = self._tool_manager.get_tool(name)
        if tool is not None:
            sd.fill(name, tool.parameters.get("properties", {}), args)
        # When authenticated with a handle, default `run_command` shell session to `caller.handle`
        # unless caller explicitly supplied `session` or saved a custom `session` in `set_defaults`.
        if caller.authenticated and caller.handle and name == "run_command" and "session" not in args:
            args["session"] = caller.handle
        with authlib.activate(caller), dfl.activate(sd):
            return await super().call_tool(name, args)


def build_server(cfg: Config) -> tuple[FastMCP, Hub]:
    audit = sc.Audit(cfg.audit.log_file or None)
    mgr = Manager(cfg, audit)
    hub = Hub(cfg, mgr, audit)
    mcp = SbxMCP(cfg.server.name, instructions=instructions(cfg), host=cfg.server.host, port=cfg.server.port,
                 store=hub.defaults, server_cfg=cfg.server)
    register_defaults_tools(mcp, hub)
    if cfg.tools.sandbox:
        register_sandbox_tools(mcp, hub)
    if cfg.tools.fs:
        register_fs_tools(mcp, hub)
    if cfg.tools.shell:
        register_shell_tools(mcp, hub)
    return mcp, hub


def start_reaper(mgr: Manager, interval: float = 30.0) -> threading.Thread:
    def loop() -> None:
        while True:
            time.sleep(interval)
            try:
                for n in mgr.reap_expired():
                    log.info("sandbox %s expired and was destroyed", n)
            except Exception:  # noqa: BLE001
                log.exception("reaper failed")
    t = threading.Thread(target=loop, name="sbx-reaper", daemon=True)
    t.start()
    return t


# ------------------------------------------------------------------------------ HTTP

class BearerAuth:
    """Minimal ASGI middleware: constant-time bearer token check on every HTTP request."""

    def __init__(self, app, token: str):
        self.app, self._expected = app, f"Bearer {token}".encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            supplied = dict(scope["headers"]).get(b"authorization", b"")
            if not hmac.compare_digest(supplied, self._expected):
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"text/plain"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": b"unauthorized"})
                return
        await self.app(scope, receive, send)


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def manifest_payload(cfg: Config) -> dict[str, Any]:
    """Optional /.well-known/mcp-manifest.json metadata describing this server's permission vocabulary."""
    return {
        "name": cfg.server.name,
        "version": __version__,
        "identity_assertion": {
            "header": "X-Router-Identity",
            "audience": cfg.server.router_audience or cfg.server.name,
            "required": bool(cfg.server.require_assertion),
            "configured": bool(authlib.load_public_key(cfg.server)),
        },
        "handles": {"supported": True, "header_claim": "handle"},
        "profiles": sorted(cfg.profiles),
        "mounts": {n: {"guest": m["guest"], "mode": m["mode"]} for n, m in sorted(cfg.mounts.items())},
        "limits": {
            "max_sandboxes": cfg.limits.max_sandboxes,
            "allow_outbound": cfg.limits.allow_outbound,
            "allow_ports": cfg.limits.allow_ports,
            "allow_mount_requests": cfg.limits.allow_mount_requests,
        },
        "identities": sorted(cfg.identities),
    }


def make_http_app(mcp: FastMCP, cfg: Config, *, token: str | None = None):
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    app = mcp.streamable_http_app()

    async def manifest_view(request):
        return JSONResponse(manifest_payload(cfg))

    app.router.routes.append(Route("/.well-known/mcp-manifest.json", manifest_view, methods=["GET"]))
    if token:
        app = BearerAuth(app, token)
    return app


def serve_http(mcp: FastMCP, cfg: Config) -> None:
    import uvicorn
    s = cfg.server
    token = None
    if s.no_auth:
        if not _is_loopback(s.host):
            raise ConfigError("--no-auth is only allowed on a loopback host")
        log.warning("HTTP without auth: any local process can create sandboxes and run commands through this server.")
    else:
        token = os.environ.get(s.auth_token_env, "")
        if len(token) < 16:
            raise ConfigError(f"set ${s.auth_token_env} to a secret of at least 16 characters "
                              "(e.g. `openssl rand -hex 24`), or use --no-auth on loopback")
    app = make_http_app(mcp, cfg, token=token)
    log.info("serving on http://%s:%d/mcp", s.host, s.port)
    uvicorn.run(app, host=s.host, port=s.port, log_level="warning")


# ------------------------------------------------------------------------------ doctor

def doctor(cfg: Config) -> int:
    mgr = Manager(cfg)
    print(f"sandbox-mcp {__version__}  state_dir={cfg.server.state_dir}  config={cfg.config_path or '(defaults)'}")
    print(f"running as uid {os.getuid()}" + ("  [WARNING: root; qemu/lxc/docker work best unprivileged]" if os.getuid() == 0 else ""))
    bad = 0
    for row in mgr.backends_info():
        if not row["enabled"]:
            print(f"  {row['backend']:7} disabled in config")
            continue
        mark = "ok  " if row["available"] else "FAIL"
        bad += not row["available"]
        print(f"  {row['backend']:7} {mark} {row['detail']}")
        print(f"          networks: {', '.join(row['networks'])}; ports on: {', '.join(row['ports_on']) or 'none'}")
        for c in row["caveats"]:
            print(f"          note: {c}")
    print(f"  default backend: {cfg.sandbox.backend}; default network: {cfg.sandbox.network}; "
          f"outbound allowed: {cfg.limits.allow_outbound}; ports allowed: {cfg.limits.allow_ports}")
    if cfg.mounts:
        attached = set(cfg.sandbox.mounts)
        print(f"  folder mappings (model may request: {cfg.limits.allow_mount_requests}):")
        for n, m in sorted(cfg.mounts.items()):
            ok = os.path.isdir(m["host"])
            bad += not ok
            print(f"    {'ok  ' if ok else 'FAIL'} {n}: {m['host']} -> {m['guest']} ({m['mode']})"
                  + ("  [attached to every new sandbox]" if n in attached else "")
                  + ("" if ok else "  <- host folder does not exist"))
    return 1 if bad else 0


# ------------------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="sandbox-mcp", description="MCP server for sandboxed environments "
                                 "(Docker / LXC / QEMU) with filesystem and shell tools.")
    add_cli_args(ap)
    args = ap.parse_args(argv)
    # stdout is the MCP channel in stdio mode: all logging goes to stderr.
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, stream=sys.stderr,
                        format="sandbox-mcp %(levelname)s: %(message)s")
    try:
        if args.init_config is not None:
            target = args.init_config or default_config_path()
            if os.path.exists(target):
                raise ConfigError(f"refusing to overwrite existing file: {target}")
            os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
            with open(target, "x", encoding="utf-8") as f:
                f.write(SAMPLE_CONFIG)
            print(f"wrote sample config to {target}")
            return 0
        cfg = build_config(args)
        if args.print_config:
            print(json.dumps(effective(cfg), indent=2, default=str))
            return 0
        if args.doctor:
            return doctor(cfg)
        if args.reap:
            gone = Manager(cfg).reap_expired()
            print("destroyed: " + (", ".join(gone) if gone else "nothing expired"))
            return 0
        mcp, hub = build_server(cfg)
        start_reaper(hub.mgr)
        log.info("backends=%s default=%s tools=%s transport=%s", [b for b in ("docker", "lxc", "qemu")
                 if cfg.backend_enabled(b)], cfg.sandbox.backend,
                 [g for g in ("sandbox", "fs", "shell") if getattr(cfg.tools, g)], cfg.server.transport)
        if cfg.server.transport == "stdio":
            mcp.run(transport="stdio")
        else:
            serve_http(mcp, cfg)
        return 0
    except ConfigError as e:
        print(f"sandbox-mcp: config error: {e}", file=sys.stderr)
        return 2
    except SbxError as e:
        print(f"sandbox-mcp: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
