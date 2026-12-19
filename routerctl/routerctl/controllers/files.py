"""Files inside a sandbox. The server answers in text, which is passed on as it is (kind "text")."""
from __future__ import annotations

from ..errors import UsageError
from .context import Context
from .result import Controller, Result


class Files(Controller):
    def __init__(self, ctx: Context):
        self.ctx = ctx

    def read(self, path: str, *, sandbox: str | None = None, start_line: int | None = None,
             max_lines: int | None = None) -> Result:
        if start_line is not None and start_line < 1:
            raise UsageError("lines are numbered from 1")
        if max_lines is not None and max_lines < 1:
            raise UsageError("--max-lines must be at least 1")
        return Result.success("text", self.ctx.sandbox.read_file(path, sandbox=sandbox, start_line=start_line,
                                                                 max_lines=max_lines))

    def write(self, path: str, content: str, *, sandbox: str | None = None, overwrite: bool = False) -> Result:
        return Result.info(self.ctx.sandbox.write_file(path, content, sandbox=sandbox, overwrite=overwrite))

    def append(self, path: str, content: str, *, sandbox: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.append_file(path, content, sandbox=sandbox))

    def edit(self, path: str, old: str, new: str, *, replace_all: bool = False, dry_run: bool = False,
             sandbox: str | None = None) -> Result:
        """One find-and-replace. `old` must match exactly once unless `replace_all`. Returns the diff."""
        if not old:
            raise UsageError("the text to replace is empty")
        edit: dict[str, object] = {"old_text": old, "new_text": new}
        if replace_all:
            edit["replace_all"] = True
        return Result.success("text", self.ctx.sandbox.edit_file(path, [edit], sandbox=sandbox, dry_run=dry_run))

    def ls(self, path: str | None = None, *, sandbox: str | None = None, details: bool = False) -> Result:
        return Result.success("text", self.ctx.sandbox.list_directory(path, sandbox=sandbox, details=details))

    def tree(self, path: str | None = None, *, sandbox: str | None = None, max_depth: int | None = None) -> Result:
        return Result.success("text", self.ctx.sandbox.tree(path, sandbox=sandbox, max_depth=max_depth))

    def find(self, pattern: str, *, path: str | None = None, sandbox: str | None = None,
             max_results: int | None = None) -> Result:
        return Result.success("text", self.ctx.sandbox.find(pattern, path=path, sandbox=sandbox,
                                                            max_results=max_results))

    def grep(self, pattern: str, *, path: str | None = None, file_glob: str | None = None, regex: bool = False,
             case_sensitive: bool = False, max_matches: int | None = None, sandbox: str | None = None) -> Result:
        if not pattern:
            raise UsageError("there is nothing to search for")
        return Result.success("text", self.ctx.sandbox.grep(pattern, path=path, file_glob=file_glob, regex=regex,
                                                            case_sensitive=case_sensitive, max_matches=max_matches,
                                                            sandbox=sandbox))

    def stat(self, path: str, *, sandbox: str | None = None, include_hash: bool = False) -> Result:
        return Result.success("text", self.ctx.sandbox.file_info(path, sandbox=sandbox, include_hash=include_hash))

    def mkdir(self, path: str, *, sandbox: str | None = None) -> Result:
        return Result.info(self.ctx.sandbox.mkdir(path, sandbox=sandbox))

    def move(self, source: str, destination: str, *, sandbox: str | None = None, overwrite: bool = False) -> Result:
        return Result.info(self.ctx.sandbox.move(source, destination, sandbox=sandbox, overwrite=overwrite))

    def copy(self, source: str, destination: str, *, sandbox: str | None = None, overwrite: bool = False) -> Result:
        return Result.info(self.ctx.sandbox.copy(source, destination, sandbox=sandbox, overwrite=overwrite))

    def delete(self, path: str, *, sandbox: str | None = None, recursive: bool = False) -> Result:
        return Result.info(self.ctx.sandbox.delete(path, sandbox=sandbox, recursive=recursive))

    def transfer(self, source_path: str, destination_path: str, *, source_sandbox: str | None = None,
                 destination_sandbox: str | None = None, overwrite: bool = False) -> Result:
        """Copy between two sandboxes, or between the host and a sandbox ('host' is a valid name when the server
        enables it). A side left out is the default sandbox, exactly as the server treats it. The bytes move
        server-side, never through this machine."""
        return Result.info(self.ctx.sandbox.transfer(source_path, destination_path, source_sandbox=source_sandbox,
                                                     destination_sandbox=destination_sandbox, overwrite=overwrite))
