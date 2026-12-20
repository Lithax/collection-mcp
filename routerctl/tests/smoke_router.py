"""Opt-in end-to-end check of routerctl against the REAL router code, in a throwaway instance (never the live router).

It starts router/router.py on a loopback port with its own servers.json (the demo upstream), its own auth store
(ROUTER_AUTH_DIR in a temp folder) and ROUTER_AUTH=required, makes an identity and two tokens with the router's own
command line, then drives `python -m routerctl --json ...` as a subprocess and checks what comes back. The unit tests
run against a fake router; this is what tells you the fake still matches the real one.

It also starts `routerctl web` against that router and drives the operations of the Admin page over HTTP (port 18778,
SMOKE_WEB_PORT changes it).

Not covered: the sandbox commands and the Files and Terminal pages (a throwaway router has no sandbox server behind it).

Run it from routerctl/ with an interpreter that has the router's requirements (fastmcp):

    /workspace/venv/bin/python tests/smoke_router.py

ROUTER_DIR points at another router checkout (default: ../router). SMOKE_PORT changes the port (default 18777).
Tokens are never printed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # routerctl/
ROUTER_DIR = Path(os.environ.get("ROUTER_DIR") or ROOT.parent / "router")
PORT = int(os.environ.get("SMOKE_PORT", "18777"))
WEB_PORT = int(os.environ.get("SMOKE_WEB_PORT", str(PORT + 1)))
BASE = f"http://127.0.0.1:{PORT}"
TOKEN_RE = re.compile(r"mcpr_[A-Za-z0-9_.\-]+")

failures: list[str] = []
tmp = Path()


def clean_env() -> dict[str, str]:
    """The parent's environment minus anything that could point at a real router or a real routerctl config."""
    return {k: v for k, v in os.environ.items() if not k.startswith(("ROUTER_", "ROUTERCTL_"))} | {
        "PYTHONDONTWRITEBYTECODE": "1"}


def router_env() -> dict[str, str]:
    return clean_env() | {
        "ROUTER_CONFIG": str(tmp / "servers.json"), "ROUTER_HOST": "127.0.0.1", "ROUTER_PORT": str(PORT),
        "ROUTER_AUTH": "required", "ROUTER_AUTH_DIR": str(tmp / "auth")}


def router_auth(*args: str) -> str:
    p = subprocess.run([sys.executable, "-B", "router.py", "auth", *args], cwd=ROUTER_DIR, env=router_env(),
                       capture_output=True, text=True, timeout=60)
    if p.returncode:
        raise SystemExit(f"router.py auth {' '.join(args[:3])} failed ({p.returncode}): "
                         f"{TOKEN_RE.sub('mcpr_***', (p.stderr or p.stdout).strip())[:400]}")
    return p.stdout


def issue(use: str, label: str, connection: str = "cli") -> str:
    found = TOKEN_RE.findall(router_auth("token", "issue", "smoke", connection, "--use", use, "--ttl", "1h", "--label", label))
    if len(found) != 1:
        raise SystemExit(f"expected one token from `auth token issue --use {use}`, saw {len(found)}")
    return found[0]


def ctl(*args: str, token: str | None = None, url: str | None = None) -> tuple[int, dict]:
    """Run routerctl with --json; returns (process exit code, the one JSON document it printed)."""
    env = clean_env() | {"ROUTERCTL_URL": url or f"{BASE}/mcp", "ROUTERCTL_CONFIG": str(tmp / "ctl.json")}
    if token:
        env["ROUTERCTL_TOKEN"] = token
    p = subprocess.run([sys.executable, "-B", "-m", "routerctl", "--json", *args], cwd=ROOT, env=env,
                       capture_output=True, text=True, timeout=90)
    try:
        doc = json.loads(p.stdout)
    except ValueError:
        doc = {"ok": False, "kind": "unparseable", "message": f"stdout was not one JSON document: {p.stdout[:200]!r}"}
    if p.stderr.strip():
        failures.append(f"`--json` wrote to standard error ({' '.join(args[:3])}): {p.stderr.strip()[:200]!r}")
    return p.returncode, doc


def check(name: str, ok: bool, detail: str = "") -> None:
    print(("  ok    " if ok else "  FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""))
    if not ok:
        failures.append(name + (f": {detail}" if detail else ""))


def expect(name: str, got: tuple[int, dict], code: int = 0, kind: str | None = None) -> dict:
    rc, doc = got
    good = rc == code and doc.get("exit_code") == code and (doc.get("ok") is (code == 0)) and (kind is None or doc.get("kind") == kind)
    seen = f"exit {rc}, kind {doc.get('kind')}, {str(doc.get('message') or '')[:160]}"
    check(name, good, f"wanted exit {code}{' kind ' + kind if kind else ''}; got {seen}")
    return doc


def names(items) -> list[str]:
    return [i.get("name") for i in (items or []) if isinstance(i, dict)]


def start_router() -> subprocess.Popen:
    (tmp / "servers.json").write_text(json.dumps({"mcpServers": {"demo": {
        "command": sys.executable, "args": [str(ROUTER_DIR / "demo_upstream.py")], "autostart": True,
        "expose": ["add", "shout"], "deny_tools": ["delete_*"]}}}))
    log = open(tmp / "router.log", "w")
    proc = subprocess.Popen([sys.executable, "-B", "router.py"], cwd=ROUTER_DIR, env=router_env(), stdout=log, stderr=log)
    for _ in range(80):
        if proc.poll() is not None:
            break
        try:
            urllib.request.urlopen(f"{BASE}/admin/public-key", timeout=2).read()
            return proc
        except Exception:  # not up yet (a 401/403 would also be an answer, but this route needs no token)
            time.sleep(0.5)
    proc.terminate()
    raise SystemExit("the throwaway router did not come up:\n" + (tmp / "router.log").read_text()[-1500:])


def main() -> None:
    global tmp
    with tempfile.TemporaryDirectory(prefix="routerctl-smoke-") as d:
        tmp = Path(d)
        (tmp / "auth").mkdir()
        router_auth("identity", "add", "smoke", "--grant", "*")
        router_auth("connection", "set", "smoke", "cli")
        mcp, admin = issue("mcp", "smoke-mcp"), issue("admin", "smoke-admin")
        proc = start_router()
        try:
            run(mcp, admin)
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


def run(mcp: str, admin: str) -> None:
    print("connection and the router's own tools (token: use=mcp)")
    st = expect("status", ctl("status", token=mcp), kind="status")["data"]
    check("status lists the demo server", "demo" in names(st.get("servers")), str(st.get("servers"))[:200])
    check("status knows this token may not administer", st.get("admin") is False, f"admin={st.get('admin')}")
    check("servers", "demo" in names(expect("servers", ctl("servers", token=mcp), kind="servers")["data"]))
    tools = expect("tools demo", ctl("tools", "demo", token=mcp), kind="tools")["data"]
    check("tools demo has add and shout, not delete_*", {"add", "shout"} <= set(names(tools))
          and not any(n.startswith("delete_") for n in names(tools)), str(names(tools)))
    expect("tool demo add (schema)", ctl("tool", "demo", "add", token=mcp), kind="tool")
    out = expect("call add", ctl("call", "add", "a:=20", "b:=42", token=mcp))
    check("call add -> 62", "62" in json.dumps(out.get("data")), str(out.get("data"))[:200])
    expect("call of an unknown tool is an error (exit 1)", ctl("call", "no_such_tool", token=mcp), code=1)
    expect("restart demo", ctl("restart", "demo", token=mcp))
    check("call add still works after the restart", "3" in json.dumps(
        ctl("call", "add", "a:=1", "b:=2", token=mcp)[1].get("data")))
    handle = expect("handle open", ctl("handle", "open", token=mcp), kind="handle")["data"]
    check("handle looks like rh_...", isinstance(handle, str) and handle.startswith("rh_"), str(handle)[:30])
    listing = expect("skills (list)", ctl("skills", token=mcp), kind="skills")["data"]
    check("the router skill is listed", "router" in str(listing))
    guide = expect("skills router", ctl("skills", "router", token=mcp), kind="skills")["data"]
    on_disk = (ROUTER_DIR / "skills" / "router" / "SKILL.md").read_text(encoding="utf-8")
    check("skills router is the file", str(guide).strip() == on_disk.strip(), f"{len(str(guide))} vs {len(on_disk)} chars")

    print("refusals")
    expect("no token -> exit 3", ctl("status"), code=3)
    expect("a wrong token -> exit 3", ctl("status", token="mcpr_wrong"), code=3)
    expect("the router is not there -> exit 4", ctl("status", token=mcp, url="http://127.0.0.1:1/mcp"), code=4)
    expect("an mcp token on /admin -> exit 3", ctl("admin", "identities", token=mcp), code=3)

    print("administration (token: use=admin)")
    ids = expect("admin identities", ctl("admin", "identities", token=admin), kind="identities")["data"]
    check("identity 'smoke' with connection 'cli'", "smoke" in names(ids) and "cli" in json.dumps(ids), str(ids)[:300])
    expect("admin identity set smoke2", ctl("admin", "identity", "set", "smoke2", "--grant", "demo.add", token=admin))
    check("smoke2 holds the grant", "demo.add" in json.dumps(ctl("admin", "identities", token=admin)[1].get("data")))
    expect("admin connection set smoke2 phone", ctl("admin", "connection", "set", "smoke2", "phone", token=admin))
    expect("admin identity rm smoke2", ctl("admin", "identity", "rm", "smoke2", token=admin))
    check("smoke2 is gone", "smoke2" not in names(ctl("admin", "identities", token=admin)[1].get("data")))
    expect("admin profile set", ctl("admin", "profile", "set", "smokeprof", "--expose", "demo.add", token=admin))
    check("admin profiles lists it", "smokeprof" in names(expect("admin profiles", ctl("admin", "profiles", token=admin),
                                                                kind="profiles")["data"]))
    check("admin servers lists demo", "demo" in names(expect("admin servers", ctl("admin", "servers", token=admin),
                                                             kind="configured")["data"]))
    expect("admin manifest demo (none is fine)", ctl("admin", "manifest", "demo", token=admin))
    key = expect("admin public-key", ctl("admin", "public-key"), kind="key")["data"]
    check("public key is a PEM", "PUBLIC KEY" in str(key), str(key)[:40])

    print("a token's life (issue, use, revoke)")
    expect("admin connection set smoke extra", ctl("admin", "connection", "set", "smoke", "extra", token=admin))
    doc = expect("admin token issue", ctl("admin", "token", "issue", "smoke", "extra", "--ttl", "10m", "--label", "throwaway",
                                          token=admin), kind="token")
    data = doc.get("data") or {}
    new, rec = data.get("token", ""), data.get("record") or {}
    check("the issued token has the router's prefix", new.startswith("mcpr_"), "no mcpr_ token in data")
    check("its record says extra / mcp / throwaway", (rec.get("connection"), rec.get("use"), rec.get("label")) ==
          ("extra", "mcp", "throwaway"), str({k: rec.get(k) for k in ("connection", "use", "label")}))
    expect("the new token works", ctl("status", token=new), kind="status")
    listed = expect("admin tokens", ctl("admin", "tokens", token=admin), kind="tokens")["data"]
    check("admin tokens lists it by id", rec.get("id") in [t.get("id") for t in listed], str(rec.get("id")))
    expect("admin token revoke", ctl("admin", "token", "revoke", str(rec.get("id")), token=admin))
    expect("the revoked token is refused -> exit 3", ctl("status", token=new), code=3)
    check("admin revocations lists the id", rec.get("id") in str(expect(
        "admin revocations", ctl("admin", "revocations", token=admin), kind="revocations")["data"]))

    print("lifetimes (token: use=admin)")
    shown = expect("admin settings", ctl("admin", "settings", token=admin), kind="settings")["data"]
    by_key = {s.get("key"): s for s in shown if isinstance(s, dict)}
    check("the five editable lifetimes are listed", set(by_key) == {"max_ttl_days", "default_ttl_days", "oauth_access_ttl_seconds",
          "oauth_grant_days", "oauth_registration_days"}, str(sorted(by_key)))
    check("a fresh router allows 365 days and gives 30", (by_key.get("max_ttl_days", {}).get("value"),
          by_key.get("default_ttl_days", {}).get("value")) == (365, 30), str(shown)[:200])
    check("only the oauth_* ones need a restart", {k for k, s in by_key.items() if s.get("restart")} ==
          {k for k in by_key if k.startswith("oauth_")}, str({k: s.get("restart") for k, s in by_key.items()}))

    def lifetimes() -> dict:
        got = expect("admin settings", ctl("admin", "settings", token=admin), kind="settings")["data"]
        return {s.get("key"): s.get("value") for s in got if isinstance(s, dict)}

    expect("an mcp token may not read them -> exit 3", ctl("admin", "settings", token=mcp), code=3)
    expect("admin setting set max_ttl_days=90d default_ttl_days=14", ctl(
        "admin", "setting", "set", "max_ttl_days=90d", "default_ttl_days=14", token=admin), kind="settings")
    now = lifetimes()
    check("max 90 and default 14 are in effect", (now.get("max_ttl_days"), now.get("default_ttl_days")) == (90, 14), str(now))
    issued = expect("a token issued without --ttl", ctl("admin", "token", "issue", "smoke", "extra", token=admin), kind="token")
    days = (((issued.get("data") or {}).get("record") or {}).get("expires", 0) - time.time()) / 86400
    check("it lives the default 14 days", abs(days - 14) < 0.01, f"{days:.3f} days")
    expect("--ttl 120d is above the maximum -> exit 1", ctl(
        "admin", "token", "issue", "smoke", "extra", "--ttl", "120d", token=admin), code=1)
    expect("a default above the maximum is refused -> exit 1", ctl(
        "admin", "setting", "set", "default_ttl_days=200", token=admin), code=1)
    expect("an unknown key is refused -> exit 2", ctl(
        "admin", "setting", "set", "max_ttl_days=30d", "nope=1", token=admin), code=2)
    now = lifetimes()
    check("a refused change changed nothing", (now.get("max_ttl_days"), now.get("default_ttl_days")) == (90, 14), str(now))
    expect("oauth lifetimes are accepted (they apply after a restart)", ctl(
        "admin", "setting", "set", "oauth_access_ttl_seconds=6h", "oauth_grant_days=60d", token=admin), kind="settings")
    now = lifetimes()
    check("6h is 21600 seconds and 60d is 60 days", (now.get("oauth_access_ttl_seconds"), now.get("oauth_grant_days")) ==
          (21600, 60), str(now))
    expect("'default' puts every one back", ctl(
        "admin", "setting", "set", "max_ttl_days=default", "default_ttl_days=default", "oauth_access_ttl_seconds=default",
        "oauth_grant_days=default", token=admin), kind="settings")
    now = lifetimes()
    check("back to 365 and 30, the oauth ones unset", (now.get("max_ttl_days"), now.get("default_ttl_days"),
          now.get("oauth_access_ttl_seconds"), now.get("oauth_grant_days")) == (365, 30, None, None), str(now))

    print("login (the router takes each token on one door)")

    def keep(name: str, token: str) -> str:
        path = tmp / name
        path.write_text(token + "\n", encoding="utf-8")
        path.chmod(0o600)
        return str(path)

    mcp_file, admin_file, wrong_file = keep("mcp.token", mcp), keep("admin.token", admin), keep("wrong.token", "mcpr_wrong")
    expect("login with an mcp token", ctl("login", "--name", "tools", "--token-file", mcp_file), kind="message")
    doc = expect("login with an admin token, without --admin -> exit 3", ctl(
        "login", "--name", "oops", "--token-file", admin_file), code=3)
    check("...it is called an admin token", "admin token" in str(doc.get("message")), str(doc.get("message"))[:160])
    check("...and `--admin` is what the hint offers", "--admin" in str(doc.get("hint")), str(doc.get("hint"))[:160])
    saved = json.loads((tmp / "ctl.json").read_text(encoding="utf-8")).get("profiles", {})
    check("...and nothing was saved under that name", "oops" not in saved, str(sorted(saved)))
    expect("login --admin with an admin token", ctl("login", "--name", "adm", "--admin", "--token-file", admin_file), kind="message")
    expect("login --admin with an mcp token -> exit 3", ctl(
        "login", "--name", "adm2", "--admin", "--token-file", mcp_file), code=3)
    doc = expect("login with a wrong token -> exit 3", ctl("login", "--name", "bad", "--token-file", wrong_file), code=3)
    check("...it is not called an admin token", "admin token" not in str(doc.get("message")), str(doc.get("message"))[:160])
    expect("the saved admin profile runs admin commands", ctl("--profile", "adm", "admin", "identities"), kind="identities")
    expect("the saved mcp profile runs the router's tools", ctl("--profile", "tools", "status"), kind="status")
    web_view()


def web_view() -> None:
    """`routerctl web` against the real router: the page is served, and the operations of the Admin page work."""
    print("web view (routerctl web, profile adm = the admin token saved above, profile tools = the mcp token)")
    env = clean_env() | {"ROUTERCTL_CONFIG": str(tmp / "ctl.json")}
    proc = subprocess.Popen([sys.executable, "-B", "-m", "routerctl", "--profile", "adm", "web", "--no-open", "--port",
                             str(WEB_PORT)], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        key = None
        while key is None:
            line = proc.stdout.readline()
            if not line:
                break
            found = re.search(r"[?&]key=([A-Za-z0-9_\-]+)", line)
            key = found.group(1) if found else None
        check("the web server starts and prints its address", key is not None)
        if key is None:
            return

        def fetch(method: str, path: str, body: dict | None = None, cookie: bool = True) -> tuple[int, bytes]:
            headers = {"Cookie": f"routerctl_key={key}"} if cookie else {}
            if body is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(f"http://127.0.0.1:{WEB_PORT}{path}", method=method, headers=headers,
                                         data=json.dumps(body).encode() if body is not None else None)
            try:
                with urllib.request.urlopen(req, timeout=60) as res:
                    return res.status, res.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()

        def op(name: str, args: dict | None = None, profile: str | None = None) -> dict:
            body: dict = {"op": name, "args": args or {}}
            if profile:
                body["profile"] = profile
            status, data = fetch("POST", "/api/call", body)
            return json.loads(data) if status == 200 else {"ok": False, "message": f"HTTP {status}"}

        status, page = fetch("GET", "/")
        asset = re.search(rb'/assets/[^"\']+\.js', page)
        check("the page is served and names its script", status == 200 and asset is not None, f"HTTP {status}")
        if asset:
            check("the script is served", fetch("GET", asset.group(0).decode())[0] == 200)
        check("without the key the page is refused (401)", fetch("GET", "/", cookie=False)[0] == 401)

        ids = op("admin.identities")
        check("admin.identities lists the identity", ids.get("ok") is True and "smoke" in names(ids.get("data")), str(ids)[:200])
        issued = op("admin.issue_token", {"identity": "smoke", "connection": "web", "ttl_seconds": 3600, "label": "web"})
        secret = str((issued.get("data") or {}).get("token") or "")
        record = (issued.get("data") or {}).get("record") or {}
        check("a token issued in the page is shown once, with its record", issued.get("ok") is True and secret.startswith("mcpr_")
              and record.get("state") == "active", TOKEN_RE.sub("mcpr_***", str(issued))[:200])
        expect("...and it works on the router", ctl("status", token=secret), kind="status")
        listed = op("admin.tokens")
        check("the token list never contains the secret", secret not in json.dumps(listed))
        tid = record.get("id")
        check("the list carries the new token", tid in [t.get("id") for t in listed.get("data") or []], str(tid))
        check("revoking it works", op("admin.revoke_token", {"token_id": tid}).get("ok") is True)
        states = {t.get("id"): t.get("state") for t in op("admin.tokens").get("data") or []}
        check("...the list shows it revoked", states.get(tid) == "revoked", str(states.get(tid)))
        check("...the revoked ids include it", tid in json.dumps(op("admin.revocations")))
        check("...and the router refuses it", ctl("status", token=secret)[0] != 0)

        by_key = {s["key"]: s for s in op("admin.settings").get("data") or []}
        check("the lifetimes are listed with the restart flag", by_key.get("max_ttl_days", {}).get("value") == 365
              and by_key.get("oauth_grant_days", {}).get("restart") is True, str(by_key.get("max_ttl_days")))
        saved = op("admin.set_settings", {"changes": {"default_ttl_days": "14d"}})
        check("a lifetime is saved from a duration", saved.get("ok") is True, str(saved)[:200])
        by_key = {s["key"]: s for s in op("admin.settings").get("data") or []}
        check("...and reads back as 14 days", by_key.get("default_ttl_days", {}).get("value") == 14)
        op("admin.set_settings", {"changes": {"default_ttl_days": "default"}})
        by_key = {s["key"]: s for s in op("admin.settings").get("data") or []}
        check("...and 'default' puts it back to 30", by_key.get("default_ttl_days", {}).get("value") == 30)
        refused = op("admin.set_settings", {"changes": {"default_ttl_days": 9999}})
        check("a value the router refuses comes back as an error with its reason", refused.get("ok") is False
              and bool(refused.get("message")), str(refused)[:200])

        check("the configured servers include demo", "demo" in json.dumps(op("admin.servers").get("data")))
        check("a manifest answer is ok for a server that has none", op("admin.manifest", {"server": "demo"}).get("ok") is True)
        key_doc = op("admin.public_key")
        check("the public key is returned", key_doc.get("ok") is True and bool(key_doc.get("data")), str(key_doc)[:120])
        gate = op("admin.tokens", profile="tools")
        check("a profile with an mcp token is refused on the admin pages (the page explains it)", gate.get("ok") is False,
              str(gate)[:200])
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()


if __name__ == "__main__":
    main()
