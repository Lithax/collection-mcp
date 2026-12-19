"""Running commands in a sandbox."""
from __future__ import annotations

from ..errors import UsageError
from .context import Context
from .result import Controller, Result


class Commands(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    def run(self, command: str, *, sandbox: str | None = None, cwd: str | None = None, timeout: int | None = None,
            stdin: str | None = None, session: str | None = None) -> Result:
        """Run `command` in the sandbox. The Result's exit_code is the command's own, so a shell script can branch on it.

        A refused command (blocked, or it needed approval nobody could give) is a failed Result, not a non-zero exit."""
        if not command.strip():
            raise UsageError("there is no command to run")
        if timeout is not None and timeout <= 0:
            raise UsageError("the timeout must be more than zero seconds")
        res = self.ctx.sandbox.run(command, sandbox=sandbox, cwd=cwd, timeout_seconds=timeout, stdin=stdin,
                                   session=session, read_timeout=self.ctx.read_timeout(timeout))
        return Result.success("exec", res, exit_code=res.returncode)

    def check(self, command: str, *, cwd: str | None = None, sandbox: str | None = None) -> Result:
        """Dry run: would it run, need a human, or be blocked, and why. Nothing is executed."""
        if not command.strip():
            raise UsageError("there is no command to check")
        return Result.success("check", self.ctx.sandbox.check_command(command, cwd=cwd, sandbox=sandbox))

    def shell_info(self, sandbox: str | None = None) -> Result:
        return Result.success("check", self.ctx.sandbox.shell_info(sandbox))

    def reset_session(self, *, session: str | None = None, sandbox: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.reset_session(session=session, sandbox=sandbox))
