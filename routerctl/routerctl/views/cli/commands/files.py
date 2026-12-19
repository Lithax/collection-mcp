"""Files inside a sandbox."""
from __future__ import annotations

import argparse

from ....controllers import Controllers, Result
from ..args import add_sandbox, content_from, positive_int
from ..registry import Registry
from ..terminal import Terminal

COMMANDS = Registry()


def _read_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path")
    p.add_argument("--start-line", type=positive_int, metavar="N", help="first line to show (lines count from 1)")
    p.add_argument("--max-lines", type=positive_int, metavar="N", help="how many lines to show at most")
    add_sandbox(p)


@COMMANDS.add("file read", "print a text file", configure=_read_args,
              epilog="example:\n  routerctl file read /workspace/app/main.py --start-line 100 --max-lines 40")
def file_read(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.read(a.path, sandbox=a.sandbox, start_line=a.start_line, max_lines=a.max_lines)


def _content_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path", help="where to write it in the sandbox")
    p.add_argument("--text", metavar="TEXT", help="the content, as an argument")
    p.add_argument("--from", dest="local", metavar="PATH", help="the content of a file on this machine ('-' is standard input)")
    add_sandbox(p)


def _write_args(p: argparse.ArgumentParser) -> None:
    _content_args(p)
    p.add_argument("--overwrite", action="store_true", help="replace the file if it exists")


@COMMANDS.add(
    "file write", "write a text file in the sandbox", configure=_write_args,
    description="Write a UTF-8 text file. The content is --text, a local file given with --from, or standard input.",
    epilog="examples:\n  routerctl file write notes.md --text 'hello'\n  routerctl file write app.py --from ./app.py --overwrite")
def file_write(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.write(a.path, content_from(a.text, a.local, term), sandbox=a.sandbox, overwrite=a.overwrite)


@COMMANDS.add("file append", "append text to a file (created if missing)", configure=_content_args)
def file_append(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.append(a.path, content_from(a.text, a.local, term), sandbox=a.sandbox)


def _edit_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path")
    p.add_argument("--old", required=True, metavar="TEXT", help="the exact text to replace (it must occur once unless --all)")
    p.add_argument("--new", required=True, metavar="TEXT", help="what to put there (empty deletes the old text)")
    p.add_argument("--all", dest="replace_all", action="store_true", help="replace every occurrence")
    p.add_argument("--dry-run", action="store_true", help="show the change without making it")
    add_sandbox(p)


@COMMANDS.add("file edit", "replace text in a file and show the diff", configure=_edit_args)
def file_edit(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.edit(a.path, a.old, a.new, replace_all=a.replace_all, dry_run=a.dry_run, sandbox=a.sandbox)


def _ls_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path", nargs="?", help="a directory (default: the sandbox's working directory)")
    p.add_argument("-l", "--details", action="store_true", help="sizes and modification times")
    add_sandbox(p)


@COMMANDS.add("file ls", "list a directory", configure=_ls_args)
def file_ls(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.ls(a.path, sandbox=a.sandbox, details=a.details)


def _tree_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path", nargs="?", help="a directory (default: the sandbox's working directory)")
    p.add_argument("--depth", dest="max_depth", type=positive_int, metavar="N", help="how many levels to show")
    add_sandbox(p)


@COMMANDS.add("file tree", "show a directory as a tree", configure=_tree_args)
def file_tree(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.tree(a.path, sandbox=a.sandbox, max_depth=a.max_depth)


def _find_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("pattern", help="a glob such as '*.py', or part of a name")
    p.add_argument("--path", metavar="DIR", help="where to start")
    p.add_argument("--max-results", type=positive_int, metavar="N")
    add_sandbox(p)


@COMMANDS.add("file find", "find files and directories by name", configure=_find_args)
def file_find(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.find(a.pattern, path=a.path, sandbox=a.sandbox, max_results=a.max_results)


def _grep_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("pattern", help="text to look for")
    p.add_argument("--path", metavar="PATH", help="a file or directory (default: the working directory)")
    p.add_argument("--glob", dest="file_glob", metavar="GLOB", help="only files whose name matches, for example '*.py'")
    p.add_argument("--regex", action="store_true", help="the pattern is a regular expression")
    p.add_argument("--case-sensitive", action="store_true")
    p.add_argument("--max-matches", type=positive_int, metavar="N")
    add_sandbox(p)


@COMMANDS.add("file grep", "search file contents", configure=_grep_args,
              epilog="example:\n  routerctl file grep 'def main' --path src --glob '*.py'")
def file_grep(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.grep(a.pattern, path=a.path, file_glob=a.file_glob, regex=a.regex, case_sensitive=a.case_sensitive,
                          max_matches=a.max_matches, sandbox=a.sandbox)


def _stat_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path")
    p.add_argument("--hash", dest="include_hash", action="store_true", help="include the file's checksum")
    add_sandbox(p)


@COMMANDS.add("file stat", "show a file's size, type and times", configure=_stat_args)
def file_stat(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.stat(a.path, sandbox=a.sandbox, include_hash=a.include_hash)


def _path_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path")
    add_sandbox(p)


@COMMANDS.add("file mkdir", "create a directory (parents included)", configure=_path_args)
def file_mkdir(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.mkdir(a.path, sandbox=a.sandbox)


def _two_paths(p: argparse.ArgumentParser) -> None:
    p.add_argument("source")
    p.add_argument("destination")
    p.add_argument("--overwrite", action="store_true", help="replace the destination if it exists")
    add_sandbox(p)


@COMMANDS.add("file mv", "move or rename a file or directory", configure=_two_paths)
def file_mv(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.move(a.source, a.destination, sandbox=a.sandbox, overwrite=a.overwrite)


@COMMANDS.add("file cp", "copy a file or directory", configure=_two_paths)
def file_cp(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.copy(a.source, a.destination, sandbox=a.sandbox, overwrite=a.overwrite)


def _rm_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("path")
    p.add_argument("-r", "--recursive", action="store_true", help="delete a directory and what is in it")
    add_sandbox(p)


@COMMANDS.add("file rm", "delete a file or directory", configure=_rm_args)
def file_rm(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.delete(a.path, sandbox=a.sandbox, recursive=a.recursive)


def _transfer_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("source", help="a path to copy from (a file or a directory tree)")
    p.add_argument("destination", help="the full path to copy to (the source's name is not appended)")
    p.add_argument("--from-sandbox", metavar="NAME", help="where the source is: a sandbox, or 'host' where enabled")
    p.add_argument("--to-sandbox", metavar="NAME", help="where the destination is: a sandbox, or 'host' where enabled")
    p.add_argument("--overwrite", action="store_true")


@COMMANDS.add(
    "file transfer", "copy between two sandboxes, or the host and a sandbox", configure=_transfer_args,
    description="Copy a path between sandboxes (or the router host, where the server enables it). The bytes move on the\n"
                "server, never through this machine. A side you leave out is the default sandbox.",
    epilog="example:\n  routerctl file transfer /workspace/out.tar /workspace/in.tar --from-sandbox build --to-sandbox test")
def file_transfer(ctl: Controllers, a: argparse.Namespace, term: Terminal) -> Result:
    return ctl.files.transfer(a.source, a.destination, source_sandbox=a.from_sandbox, destination_sandbox=a.to_sandbox,
                              overwrite=a.overwrite)
