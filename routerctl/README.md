# routerctl

A command line for the MCP router and the sandbox server behind it: check a connection, run commands and edit files in
sandboxes, and administer identities and tokens. Standard library only, Python 3.10 or newer.

```
routerctl login                        # save the router's URL and a token you were given
routerctl status                       # who answers, what the token reaches, whether it may administer
routerctl sandbox ls                   # list sandboxes
routerctl exec --sandbox work -- make test
routerctl file read /workspace/app/main.py --max-lines 40
routerctl web                          # the same in a browser, on this machine
```

## Run it

From this folder, without installing anything:

```
python3 -m routerctl --help
```

Or install the `routerctl` command with `pip install .` (preferably into a virtual environment). That needs
`pyproject.toml`, which this repository's `**/*.toml` ignore rule keeps out of git: track it with
`git add -f routerctl/pyproject.toml` if you want installs from a clone.

## Settings

Where the router is and which token to use come from, highest first: an option, an environment variable, the saved
profile, the built-in default.

| Setting | Option | Environment | Default |
|---|---|---|---|
| Router | `--url` | `ROUTERCTL_URL` | `http://172.17.0.1:10443/mcp` (the router as seen from a Docker sandbox on its host) |
| Token | `--token-file PATH` | `ROUTERCTL_TOKEN`, `ROUTERCTL_TOKEN_FILE` | the profile's |
| Profile | `--profile NAME` | `ROUTERCTL_PROFILE` | the default profile |
| Chat handle | `--handle HANDLE` | `ROUTERCTL_HANDLE` | none |
| Sandbox server's name | `--sandbox-server NAME` | `ROUTERCTL_SANDBOX_SERVER` | `sandbox` |
| Network timeout | `--net-timeout SECONDS` | `ROUTERCTL_TIMEOUT` | 60 |
| Config file | `--config PATH` | `ROUTERCTL_CONFIG` | `~/.config/routerctl/config.json` |

**A token is never an option.** It would end up in shell history and in `ps`; `--token` is refused, and the refusal does
not repeat what you typed. Use `routerctl login` (type it, pipe it in, or point at a file with `--token-file`), or
`$ROUTERCTL_TOKEN`. The config file is created with mode 0600; with `--token-file` it stores only the path.

`routerctl config` shows what is in effect and the saved profiles, tokens masked, and needs no network.

A token has one use (`mcp` or `admin`), and the router takes each on one door only: an `mcp` token on its MCP endpoint
(sandboxes, files, tools), an `admin` token on its admin API. So keep one profile for each, and save the admin one with
`--admin`, which checks it on the admin API instead:

```
routerctl login                                   # an mcp token, checked on the MCP endpoint
routerctl login --name admin --admin              # an admin token, checked on the admin API
routerctl --profile admin admin identities
```

A token refused at `login` (HTTP 401) is usually expired or revoked, or was issued by another router. It can also be an
admin token, which the MCP endpoint refuses exactly like an expired one: `login` tries the admin API before it gives up,
says so when that accepts the token, and does not save it.

### Chat handles

A chat handle keeps one caller's defaults and shell sessions apart from other chats on the same connection:

```
export ROUTERCTL_HANDLE=$(routerctl handle open)
routerctl sandbox defaults --sandbox work --lean
routerctl exec -- ls          # runs in `work`, in this handle's own shell session
```

## Commands

Every command takes `--help`. `--json`, `--profile`, `--url`, `--handle` and the other options work before or after the
command.

| Area | Commands |
|---|---|
| Connection | `status`, `config`, `login`, `logout`, `use`, `handle open` |
| Router | `servers`, `tools SERVER`, `tool SERVER TOOL`, `skills [NAME [FILE]]`, `restart SERVER`, `call TOOL [NAME=VALUE ...]` |
| Sandboxes | `sandbox ls`, `show`, `create`, `start`, `stop`, `destroy`, `extend`, `edit`, `backends`, `images`, `pull`, `rmi`, `defaults` |
| Running commands | `exec`, `check`, `shell info`, `shell reset` |
| Files | `file read`, `write`, `append`, `edit`, `ls`, `tree`, `find`, `grep`, `stat`, `mkdir`, `mv`, `cp`, `rm`, `transfer` |
| Administration | `admin tree`, `admin identities`, `identity set`, `identity rm`, `connection set`, `profiles`, `profile set`, `tokens`, `token issue`, `token revoke`, `revocations`, `settings`, `setting set`, `servers`, `catalog`, `manifest`, `public-key` |

`call` reaches any tool the router can reach. `NAME=text` arguments are text; `NAME:=JSON` gives numbers, booleans, lists
and objects: `routerctl call run_command command='ls -la' timeout_seconds:=30`.

`exec` takes one quoted word as a shell command line (pipes and `&&` work) or several words, which are quoted so they
arrive as typed. Put `--` before the command so its own options are left alone:

```
routerctl exec --cwd /workspace/app -- 'git status --short | head'
routerctl exec --timeout 5m -- pytest -q
```

`sandbox edit` changes the limits of a sandbox that exists, inside the server's ceilings: `--cpus`, `--memory` (MiB),
`--pids` and `--ttl` (a new lifetime counted from now; `none` removes the time limit if the server allows that). docker
applies CPUs, memory and processes at once on a running sandbox and keeps them for the next start on a stopped one; qemu
applies them at the next start; lxc cannot change them (only `--ttl`). The answer says, field by field, what happened.
The disk, network, ports, folder mappings and image are fixed when a sandbox is created. It needs a sandbox server that
has the `sandbox_update` tool, so a sandbox server that was started before that tool existed must be restarted.

```
routerctl sandbox edit work --memory 2048 --cpus 2
routerctl sandbox edit work --ttl 8h
```

### Approvals

Some things (network access, extra mounts, risky commands) need a person to approve them. When standard input is a
terminal, routerctl shows the router's question and asks `Approve? [y/N]`; anything but `y` declines. There is no option
that approves by itself. When input is piped nobody can be asked, and the router refuses what needs approval and says so.
Control characters in the question are shown as `?`, so a command cannot redraw your screen.

### Tokens and administration

Administration needs a token issued with `--use admin`. A new token is printed once, alone on standard output, so it can be
captured; the router keeps only a record:

```
routerctl --profile admin admin token issue alice claude --ttl 30d --label laptop > alice.token
routerctl --profile admin admin tokens --active
routerctl --profile admin admin token revoke ID
```

`admin tree` shows the whole picture at once: every identity with its connections and, under each connection, the tokens
issued for it. A connection that only signed in (the worker, the bridge or the sign-in named it, such as `claude` or
`chatgpt`) is listed too, marked *not stored*, with when it was last seen. `admin catalog` lists every server with the
tools it offers, with no grants applied, so you can choose grants, aliases and expose patterns from it; a server the
router has not read yet shows no tools until you add `--load` (the router then starts a stopped server).

```
routerctl --profile admin admin tree
routerctl --profile admin admin catalog sandbox --load
```

### Token and sign-in lifetimes

An admin token can read and change the router's lifetimes: the same five settings as `python router.py auth settings`,
which the router's README describes.

```
routerctl --profile admin admin settings
routerctl --profile admin admin setting set max_ttl_days=90d default_ttl_days=14d
routerctl --profile admin admin setting set oauth_access_ttl_seconds=6h oauth_grant_days=60d
routerctl --profile admin admin setting set oauth_access_ttl_seconds=default      # back to the library's own value
```

A value is a number in the setting's own unit, a duration such as `90d` or `6h`, or `default`. A change is all or nothing.
`max_ttl_days` and `default_ttl_days` apply at once; the three `oauth_*` settings are read when the router starts, and the
command says so. Tokens that already exist keep their expiry.

## Web view

`routerctl web` starts a small server and opens its page in a browser. The page is a view on the same controllers as the
command line: the connection and its profiles, the router's servers and tools, sandboxes, a terminal, and files (browse,
view and edit, search, copy between sandboxes) and administration (Admin). The Router page picks a skill, and the server
and the tool of a call, from lists (a chosen tool shows what it needs and starts the arguments from that). Each sandbox
has an Edit button for its CPUs, memory, processes and lifetime; the dialog says what the sandbox's backend can change
at once.

The **Admin** page needs a profile whose token was issued with `--use admin`; with any other profile it says so and tells
you how to save one (`routerctl login --name admin --admin`, or paste the token into the Sign in form of the Connection page and tick *This is an admin token*; then pick that profile in the menu at the top). It has four
tabs: *Identities* (a tree: each identity with its connections and each connection with its tokens; add, edit, enable,
disable and remove them, issue and revoke tokens; a client that only signed in, such as Claude, is listed too, and saving
it creates its settings), *Profiles* (the router's tool profiles), *Lifetimes* (the five settings of
`routerctl admin settings`, with a note on the ones that need a restart) and *Servers and keys* (the servers, a server's
manifest, the public key, the revoked ids). The grant fields suggest the router's own tools (`routerctl admin catalog`);
a server the router has not started yet is read only when you press *Read them now*, and any pattern can still be typed.
A new token is shown once, in full, with a Copy button, and is gone from the page when you dismiss it. Removing an
identity and revoking a token ask first.

```
routerctl web                                 # http://127.0.0.1:8787/, and opens the page
routerctl --profile admin web --port 9000     # options before `web` apply to every request
routerctl web --no-open                       # only print the address
```

Leave the command running while you use the page; Ctrl-C stops it. The address it prints carries a key made for this run
(the page swaps it for a cookie), so keep it to yourself: the page can run commands in your sandboxes.

- **The token never reaches the browser.** The server holds it, and the browser only talks to `127.0.0.1`. The server
  listens on loopback only (another `--host` needs `--allow-remote`, and then something in front of it must authenticate)
  and checks the `Host` and `Origin` headers of every request.
- **Approvals are asked in the page.** What the router wants a person to approve (network access, risky commands) shows up
  as a dialog. Nothing is approved by itself, and a request nobody answers within 10 minutes is not approved.
- **No Node is needed to run it.** The built page is committed under `routerctl/views/web/static/`. Its source is in `web/`
  (Svelte 5, Tailwind 4, lucide), built with Node 22: `cd web && npm install && npm run build`; `npm test` runs its tests.

**On WSL2** routerctl opens the browser on Windows for you (`wslview`, else `explorer.exe`, else `powershell.exe`) and says
nothing about browsers it could not find. Windows reaches the server on `localhost` as long as WSL's localhost
forwarding is on, which it is by default. If no browser opens, routerctl says so: paste the printed address into Edge.

## Output and exit codes

Text is for people: the answer goes to standard output, so `$(routerctl ...)` and pipes get data and nothing else;
everything about the run (notes, warnings, errors) goes to standard error. `--json` prints exactly one JSON document on
standard output, errors included, and nothing on standard error:

```
{"ok": true, "kind": "sandboxes", "exit_code": 0, "data": [...]}
```

| Exit code | Meaning |
|---|---|
| 0 | fine |
| 1 | the router or a tool reported an error (including a command the sandbox refused to run) |
| 2 | bad usage or settings |
| 3 | the token was refused, or may not do this |
| 4 | the router could not be reached |

`exec` exits with the command's own status (124 when it timed out, 137 when it was killed, 128 + N for a signal), so it
works in shell scripts; that can overlap with the codes above, and `--json` tells them apart.

Output of a command arrives when the command ends; nothing is streamed while it runs.

## How it is built

Three layers, and nothing imports upward:

```
routerctl/models/        talk to the router: MCP over HTTP, the router's own tools, the sandbox tools, the /admin API
routerctl/controllers/   plain arguments in, a Result out; never print, never read the terminal
routerctl/views/cli/     the command line: parser, commands, renderers
routerctl/views/web/     the web view: a small server and the built page (its source is in web/)
```

A controller returns a `Result` (`ok`, `kind`, `data`, `message`, `hint`, `exit_code`, `notes`); `kind` says what `data`
is (the table is in `controllers/result.py`), so any view can lay it out. A web or terminal-UI view needs no change below
it: build `Controllers(settings, store, elicit=..., debug=...)`, call a controller, render the `Result`, and answer
`elicit` however that interface asks a person. To add a command to the command line, add a function to a `Registry` in
`views/cli/commands/` (see any of them); the parser, `--help` and the tests of every command's help pick it up.

## Tests

```
python3 -B -m unittest discover -s tests -t .
```

No dependencies and no real router: the tests start a fake one on 127.0.0.1 (`tests/fakes.py`) that speaks the router's
wire formats, including approvals and the admin API. The web server is tested the same way (`tests/test_web.py`); the
page's own tests need Node: `cd web && npm test`.

To check that the fake still matches the real thing, `tests/smoke_router.py` starts a throwaway copy of the router
(`../router/router.py`, with its own auth store and `ROUTER_AUTH=required`, on 127.0.0.1:18777), issues tokens with the
router's own command line and drives routerctl through the router and admin commands. It needs an interpreter that has
the router's requirements, and it never touches a running router. The sandbox commands are not covered, because a
throwaway router has no sandbox server behind it.

```
/workspace/venv/bin/python tests/smoke_router.py
```
