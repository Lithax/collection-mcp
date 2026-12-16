---
name: sandbox
description: How to work in disposable Linux sandboxes via the router (sandbox_list, sandbox_create, set_defaults, run_command, file tools). Read before sandbox calls; if .collab/ exists or the task has multiple steps, load sandbox-collab first.
---

# Sandbox

Disposable Linux sandboxes (Docker/Podman, LXC, or QEMU) with filesystem and shell tools.

**Important:** If the project already has `.collab/`, or if the task takes more than one quick step or may need handoff, load `sandbox-collab` first (`read_skill("sandbox-collab")` or `skills/get`).

## Session Start

1. **Get a chat handle** (when behind an authenticated router): call `open()` once to get `handle="rh_..."`. Pass `handle` to `set_defaults`, `show_defaults`, `call(...)`, and direct tools so your defaults and default shell session stay isolated from other chats on the same connection. Without a handle, `set_defaults` refuses to store defaults. (Standalone without the router: pass explicit `sandbox` and `session`.)
2. **Reuse before creating:** call `sandbox_list()` first. Reuse a `running` sandbox belonging to your identity whose mounts match, or `call(server="sandbox", tool="sandbox_start", arguments={"name": ...})` if `stopped`. Destroy sandboxes you no longer need (`max_sandboxes` is enforced per identity and server).
3. **Create only if needed:** `sandbox_create(name="work", image="python:3.12-slim")`. Use `a-z`, `0-9`, `-`. File tools require `python3` in the image (`python:3.12-slim` has it; `debian:*-slim` does not). Pass `ttl_seconds=14400` if `expires_in_seconds` returns a number. Check `sandbox_backends` for your identity's ceilings, allowed profiles, and mounts.
4. **Set defaults once per handle:**
   `set_defaults(input={"sandbox": "work"}, output={"status": false, "labels": false, "json": "compact", "diff": "summary", "stats": false}, handle="rh_...")`

## Everyday Tools

- **Shell:** `run_command(command, cwd?, timeout_seconds?, session?, handle?)` — keeps `cwd` and exported env vars across calls per `session` (when authenticated with `handle`, omitted `session` defaults cleanly to your handle).
- **Files (relative to `/workspace` or mapped folders):** `read_file(path, start_line?, max_lines?)`, `read_multiple_files(paths)`, `write_file(path, content, overwrite?)`, `append_file(path, content)`, `edit_file(path, edits=[{old_text, new_text, replace_all?}])`, `grep(pattern, path=".", file_glob="*", regex?)`, `search_files(pattern, path=".")`, `list_directory(path=".")`, `directory_tree(path=".")`, `view_image(path)`, `transfer_files(...)`.
- **Lifecycle & Extras (via `call` or `expose`):** `sandbox_info`, `sandbox_start`, `sandbox_stop`, `sandbox_extend`, `sandbox_destroy(name)` (always explicit), `sandbox_backends`, `check_command`, `shell_info`, `reset_shell_session`, `image_list`/`pull`/`remove`, `move_path`, `copy_path`, `delete_path`, `create_directory`. Run `describe("sandbox", "<tool>")` before first use of an unfamiliar tool.

## Limits & Rules That Bite

- **20,000-char text cap:** page files (`start_line`, `max_lines=200`) and trim stdout (`| tail -40`). Images pass up to ~5 MB.
- **Foreground only:** `&`, `nohup`, and `setsid` need human approval and fail when clients cannot elicit. Run bounded foreground commands (`timeout_seconds` up to server/router max).
- **Static analysis:** never create and execute a script in the same `run_command`; use `write_file` then run it. Command names must be literal (never `$CMD arg`). Never disguise blocked commands; adjust approach instead.
- **Mounts & host ownership:** `rw` mounts are real host files; work directly inside `/workspace/<project>`, never in a separate copy. Sandbox runs as root in Docker unless configured otherwise — put Python venvs outside the mount (`/workspace/venv-<project>`), avoid writing caches into the mount (`PYTHONDONTWRITEBYTECODE=1`, `pytest -p no:cacheprovider`), stage explicit files with `git add` (never `git add -A`), and restore host ownership on root-owned files before stopping.
