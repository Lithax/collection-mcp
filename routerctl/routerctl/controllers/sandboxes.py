"""Sandbox lifecycle: list, create, start, stop, destroy, images, and the chat handle's defaults."""
from __future__ import annotations

import re

from ..errors import UsageError
from .context import Context
from .result import Controller, Result

_ENV = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", re.S)


def parse_env(pairs: list[str] | None) -> dict[str, str]:
    """["A=1", "B=two words"] -> {"A": "1", "B": "two words"}."""
    out: dict[str, str] = {}
    for pair in pairs or []:
        m = _ENV.fullmatch(pair)
        if not m:
            raise UsageError(f"not an environment setting: {pair!r}", hint="write NAME=value")
        out[m.group(1)] = m.group(2)
    return out


class Sandboxes(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    def list(self, *, running_only: bool = False) -> Result:
        boxes = self.ctx.sandbox.list()
        if running_only:
            boxes = [b for b in boxes if b.running]
        return Result.success("sandboxes", boxes)

    def show(self, name: str | None = None) -> Result:
        return Result.success("sandboxes", [self.ctx.sandbox.info(name)])

    def create(self, name: str | None = None, *, image: str | None = None, backend: str | None = None,
               cpus: float | None = None, memory_mb: int | None = None, disk_mb: int | None = None,
               pids: int | None = None, network: str | None = None, ports: list[str] | None = None,
               profile: str | None = None, env: list[str] | None = None, ttl_seconds: int | None = None,
               workdir: str | None = None, mounts: list[str] | None = None, start: bool | None = None) -> Result:
        """Network, ports and extra mounts may need a human to approve; the view's elicit callback answers."""
        box = self.ctx.sandbox.create(name=name, image=image, backend=backend, cpus=cpus, memory_mb=memory_mb,
                                      disk_mb=disk_mb, pids=pids, network=network, ports=ports, profile=profile,
                                      env=parse_env(env), ttl_seconds=ttl_seconds, workdir=workdir, mounts=mounts,
                                      start=start)
        return Result.success("sandboxes", [box], message=f"created sandbox {box.name}")

    def start(self, name: str | None = None) -> Result:
        box = self.ctx.sandbox.start(name)
        return Result.success("sandboxes", [box], message=f"started {box.name}")

    def stop(self, name: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.stop(name))

    def destroy(self, name: str) -> Result:
        """Always explicit: there is no default sandbox to destroy."""
        if not name:
            raise UsageError("say which sandbox to destroy")
        return Result.info(self.ctx.sandbox.destroy(name))

    def extend(self, seconds: int, name: str | None = None) -> Result:
        if seconds <= 0:
            raise UsageError("the extension must be more than zero seconds")
        return Result.info(self.ctx.sandbox.extend(seconds, name))

    def update(self, name: str | None = None, *, cpus: float | None = None, memory_mb: int | None = None,
               pids: int | None = None, ttl_seconds: int | None = None) -> Result:
        """Change cpus, memory, pids and/or the lifetime of a sandbox that exists (ttl_seconds=0: no time limit).

        The server checks its own ceilings. docker applies the limits at once, qemu at the next start, lxc cannot: the
        result says which, field by field."""
        values = {"cpus": cpus, "memory_mb": memory_mb, "pids": pids, "ttl_seconds": ttl_seconds}
        if all(v is None for v in values.values()):
            raise UsageError("nothing to change", hint="give cpus, memory_mb, pids and/or ttl_seconds")
        for key, value in values.items():
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise UsageError(f"{key} must be a number")
            if key != "cpus" and value != int(value):
                raise UsageError(f"{key} must be a whole number")
            if (key == "ttl_seconds" and value < 0) or (key != "ttl_seconds" and value <= 0):
                raise UsageError(f"{key} must be more than zero" if key != "ttl_seconds"
                                 else "ttl_seconds must not be negative (0 means no time limit)")
        box = self.ctx.sandbox.update(name, cpus=None if cpus is None else float(cpus),
                                      memory_mb=None if memory_mb is None else int(memory_mb),
                                      pids=None if pids is None else int(pids),
                                      ttl_seconds=None if ttl_seconds is None else int(ttl_seconds))
        applied = box.extra.get("applied")
        done = ", ".join(f"{k} {v}" for k, v in applied.items()) if isinstance(applied, dict) and applied else ""
        notes = (str(box.extra["note"]),) if box.extra.get("note") else ()
        return Result.success("sandboxes", [box], message=f"updated {box.name}" + (f" ({done})" if done else ""),
                              notes=notes)

    def backends(self) -> Result:
        return Result.success("backends", self.ctx.sandbox.backends())

    def images(self, backend: str | None = None) -> Result:
        return Result.success("backends", self.ctx.sandbox.images(backend))

    def pull_image(self, image: str, backend: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.pull_image(image, backend))

    def remove_image(self, image: str, backend: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.remove_image(image, backend))

    # -- the chat handle's defaults (they need a handle, or the router refuses to store anything)
    def set_defaults(self, *, sandbox: str | None = None, lean: bool = False) -> Result:
        if not (sandbox or lean):
            raise UsageError("nothing to set", hint="give --sandbox NAME and/or --lean")
        self._need_handle()
        return Result.info(self.ctx.sandbox.set_defaults(sandbox=sandbox, lean=lean))

    def show_defaults(self) -> Result:
        self._need_handle()
        return Result.info(self.ctx.sandbox.show_defaults())

    def _need_handle(self) -> None:
        if not self.ctx.settings.handle:
            raise UsageError("defaults belong to a chat handle and none is set",
                             hint="run: routerctl handle open   then: export ROUTERCTL_HANDLE=<the handle>")
