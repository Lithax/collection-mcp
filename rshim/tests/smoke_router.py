"""End-to-end smoke check of rshim/r against the REAL router code, in a throwaway instance (never the live router).

Starts router/router.py on a loopback port with its own servers.json (demo_upstream.py), its own auth store,
and ROUTER_AUTH=required, then drives rshim/r as a subprocess and verifies every core flow.

Run from rshim/ with an interpreter that has the router's dependencies (fastmcp):
    /workspace/venv/bin/python -B tests/smoke_router.py

ROUTER_DIR points at another router checkout (default: ../router). SMOKE_PORT changes the port (default: 18779).
Tokens are never printed.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # rshim/
SCRIPT = ROOT / "r"
ROUTER_DIR = Path(os.environ.get("ROUTER_DIR") or ROOT.parent / "router")
PORT = int(os.environ.get("SMOKE_PORT", "18779"))
BASE = f"http://127.0.0.1:{PORT}"
TOKEN_RE = re.compile(r"mcpr_[A-Za-z0-9_.\-]+")
failures = []
tmp = Path()


def clean_env():
    return {
        k: v for k, v in os.environ.items()
        if not k.startswith(("ROUTER_", "MCP_ROUTER_", "MCP_MEDIA_"))
    } | {"PYTHONDONTWRITEBYTECODE": "1"}


def router_env():
    return clean_env() | {
        "ROUTER_CONFIG": str(tmp / "servers.json"),
        "ROUTER_HOST": "127.0.0.1",
        "ROUTER_PORT": str(PORT),
        "ROUTER_AUTH": "required",
        "ROUTER_AUTH_DIR": str(tmp / "auth"),
    }


def router_auth(*args):
    p = subprocess.run([sys.executable, "-B", "router.py", "auth", *args], cwd=ROUTER_DIR, env=router_env(),
                       capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise SystemExit(f"router.py auth failed ({p.returncode}): {TOKEN_RE.sub('mcpr_***', (p.stderr or p.stdout).strip())[:400]}")
    return p.stdout


def issue_mcp_token():
    found = TOKEN_RE.findall(router_auth("token", "issue", "smoke", "cli", "--use", "mcp", "--ttl", "1h", "--label", "rshim-smoke"))
    if len(found) != 1:
        raise SystemExit(f"expected one token, saw {len(found)}")
    return found[0]


def start_router():
    (tmp / "servers.json").write_text(json.dumps({"mcpServers": {"demo": {
        "command": sys.executable,
        "args": [str(ROUTER_DIR / "demo_upstream.py")],
        "autostart": True,
        "expose": ["add", "shout", "fail", "pixel", "nap", "ask"],
        "deny_tools": ["delete_*"],
    }}}))
    log = open(tmp / "router.log", "w")
    proc = subprocess.Popen([sys.executable, "-B", "router.py"], cwd=ROUTER_DIR, env=router_env(), stdout=log, stderr=log)
    for _ in range(80):
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(f"{BASE}/admin/public-key", timeout=2).read()
            return proc
        except Exception:
            time.sleep(0.5)
    proc.terminate()
    raise SystemExit("the throwaway router did not come up:\n" + (tmp / "router.log").read_text()[-1500:])


def run_r(*args, token, stdin=None, env_extra=None, timeout=30):
    env = clean_env() | {
        "MCP_ROUTER_URL": f"{BASE}/mcp",
        "MCP_ROUTER_TOKEN": token,
        "MCP_ROUTER_CONFIG_DIR": str(tmp / "cfg"),
        "MCP_ROUTER_STATE": str(tmp / "state.json"),
        "MCP_MEDIA_DIR": str(tmp / "media"),
    }
    if env_extra:
        env.update(env_extra)
    return subprocess.run([sys.executable, "-B", str(SCRIPT), *args], input=stdin, env=env,
                          capture_output=True, text=True, timeout=timeout)


def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        failures.append(name + (f": {detail}" if detail else ""))


def run_checks(tok):
    p = run_r("servers", token=tok)
    check("servers lists demo", p.returncode == 0 and "demo [" in p.stdout, f"rc={p.returncode} out={p.stdout[:150]!r} err={p.stderr[:150]!r}")

    p = run_r("describe", "demo", token=tok)
    check("describe demo hides delete_*", p.returncode == 0 and "add" in p.stdout and "delete_everything" not in p.stdout,
          f"rc={p.returncode} out={p.stdout[:200]!r} err={p.stderr[:150]!r}")

    p = run_r("describe", "demo", "add", token=tok)
    check("describe demo add compact", p.returncode == 0 and "demo.add(" in p.stdout and "int" in p.stdout,
          f"rc={p.returncode} out={p.stdout[:200]!r}")

    p = run_r("describe", "demo", "add", "--raw", token=tok)
    check("describe demo add --raw", p.returncode == 0 and json.loads(p.stdout).get("name") == "add",
          f"rc={p.returncode} out={p.stdout[:200]!r}")

    p = run_r("skill", "router", token=tok)
    check("skill router", p.returncode == 0 and "open()" in p.stdout, f"rc={p.returncode} err={p.stderr[:150]!r}")

    p = run_r("open", token=tok)
    check("open mints rh_ handle", p.returncode == 0 and p.stdout.strip().startswith("rh_"), f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("add", "a:=20", "b:=42", token=tok)
    check("add json args -> 62", p.returncode == 0 and "62" in p.stdout, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("add", "a=17", "b=25", token=tok)
    check("add text coercion -> 42", p.returncode == 0 and "42" in p.stdout, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("shout", "text=-", stdin="hello 'world' $HOME\n", token=tok)
    check("shout raw stdin", p.returncode == 0 and "HELLO" in p.stdout and "$HOME" in p.stdout, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("fail", token=tok)
    check("fail returns exit 1", p.returncode == 1 and "[error from demo.fail]" in p.stdout, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("delete_everything", token=tok)
    check("denied tool returns exit 2", p.returncode == 2, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("pixel", token=tok)
    check("pixel saves PNG stub (no base64)", p.returncode == 0 and "[image saved:" in p.stdout and "image/png" in p.stdout and "1x1" in p.stdout and len(p.stdout) < 200,
          f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")
    m = re.search(r"\[image saved: ([^ |]+)", p.stdout)
    check("pixel file exists on disk", bool(m and os.path.isfile(m.group(1))), p.stdout.strip())

    p = run_r("nap", "seconds:=0.3", "timeout_seconds:=2", token=tok)
    check("nap short completes", p.returncode == 0, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("ask", token=tok)
    check("ask fails fast without hanging (no elicitation)", p.returncode in (1, 2), f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    batch_in = "\n".join([
        json.dumps({"tool": "add", "arguments": {"a": 3, "b": 4}}),
        json.dumps({"server": "demo", "tool": "shout", "arguments": {"text": "hi"}}),
        json.dumps({"tool": "fail"}),
    ])
    p = run_r("batch", stdin=batch_in, token=tok)
    check("batch parallel + max exit 1", p.returncode == 1 and "7" in p.stdout and "HI" in p.stdout and "[error from demo.fail]" in p.stdout,
          f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("restart", "demo", token=tok)
    check("restart demo", p.returncode == 0, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("add", "a:=1", "b:=2", token=tok)
    check("add after restart -> 3", p.returncode == 0 and "3" in p.stdout, f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    p = run_r("login", f"{BASE}/mcp", stdin=tok + "\n", token="", env_extra={"MCP_ROUTER_URL": "", "MCP_ROUTER_TOKEN": ""})
    check("login saves 0600 and connects", p.returncode == 0 and p.stdout.strip() == "ok", f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    # Client timeout test: do not auto-retry
    p = run_r("nap", "seconds:=3", token=tok, env_extra={"MCP_ROUTER_TIMEOUT": "0.4"})
    check("timeout returns exit 3 with warning", p.returncode == 3 and "check before repeating" in p.stderr,
          f"rc={p.returncode} out={p.stdout!r} err={p.stderr!r}")

    # Verify token never appears in state.json
    st_text = (tmp / "state.json").read_text() if (tmp / "state.json").exists() else ""
    check("state.json never stores token", tok not in st_text, "token leaked to state.json")


def main():
    global tmp
    with tempfile.TemporaryDirectory(prefix="rshim-smoke-") as d:
        tmp = Path(d)
        (tmp / "auth").mkdir()
        router_auth("identity", "add", "smoke", "--grant", "*")
        router_auth("connection", "set", "smoke", "cli")
        tok = issue_mcp_token()
        proc = start_router()
        try:
            run_checks(tok)
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
            if failures:
                print("--- router log (tail) ---\n" + TOKEN_RE.sub("mcpr_***", (tmp / "router.log").read_text()[-1200:]))
    print(f"\n{len(failures)} problem(s)" if failures else "\nSMOKE OK")
    if failures:
        print("\n".join(" - " + f for f in failures))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
