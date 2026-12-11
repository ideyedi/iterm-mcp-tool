"""Command-line front end: the same service and guards, one call per process.

Ownership and read cursors live in the state directory, so a tab opened here can be
driven by later invocations. Confirmation is asked on the controlling terminal only;
without one (a script, an agent's shell) anything that needs it is refused.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import termios
from typing import Any

from . import build_service
from .core import TerminalError, TerminalService
from .core.models import RunResult

CLIENT = "cli"


async def _ask_on_tty(message: str) -> bool | None:
    """Ask on /dev/tty so piped stdin (yes | ...) cannot answer."""
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(f"\n{message}\n\nType this into the terminal? [y/N] ")
            tty.flush()
            # Drop anything typed before the question was shown, so an answer sent ahead
            # (by an agent typing into this terminal) cannot answer it.
            termios.tcflush(tty.fileno(), termios.TCIFLUSH)
            return tty.readline().strip().lower() in ("y", "yes")
    except (OSError, termios.error):
        return None


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="iterm-tool", description="Guarded iTerm2 control from the shell.")
    parser.add_argument("--json", action="store_true", help="print results as JSON")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="list sessions")

    p = sub.add_parser("open", help="open a tab for this tool")
    p.add_argument("name", nargs="?", default="")

    p = sub.add_parser("run", help="run a shell command and wait for it")
    p.add_argument("session")
    p.add_argument("text", help="the command, quoted as one argument")
    p.add_argument("--timeout", type=float, default=30)
    p.add_argument("--max-lines", type=int, default=200)

    p = sub.add_parser("read", help="read new output")
    p.add_argument("session")
    p.add_argument("--all", action="store_true", help="the last lines instead of what is new")
    p.add_argument("--max-lines", type=int, default=200)
    p.add_argument("--pattern")

    p = sub.add_parser("wait", help="wait for the command to end, quiet output or a pattern")
    p.add_argument("session")
    p.add_argument("--until", choices=["command_end", "idle", "pattern"], default="command_end")
    p.add_argument("--pattern")
    p.add_argument("--timeout", type=float, default=60)

    p = sub.add_parser("send", help="type text into the running program")
    p.add_argument("session")
    p.add_argument("text")
    p.add_argument("--no-enter", action="store_true")

    p = sub.add_parser("key", help="send one key (ctrl-c, enter, q, ...)")
    p.add_argument("session")
    p.add_argument("key")

    p = sub.add_parser("close", help="close a tab this tool opened")
    p.add_argument("session")
    p.add_argument("--force", action="store_true", help="also kill a running program")
    return parser


async def _dispatch(args: argparse.Namespace, svc: TerminalService) -> Any:
    if args.command == "list":
        return {"sessions": [s.to_dict() for s in await svc.list_sessions()]}
    if args.command == "open":
        return (await svc.open_session(args.name)).to_dict()
    if args.command == "run":
        return await svc.run_command(args.session, args.text, args.timeout, args.max_lines)
    if args.command == "read":
        return await svc.read_output(args.session, not args.all, args.max_lines, args.pattern)
    if args.command == "wait":
        return await svc.wait_for(args.session, args.until, args.pattern, args.timeout)
    if args.command == "send":
        return await svc.send_input(args.session, args.text, not args.no_enter)
    if args.command == "key":
        return await svc.send_key(args.session, args.key)
    return await svc.close_session(args.session, args.force)


def _print(result: Any, as_json: bool) -> int:
    """Print a result and return the process exit code."""
    if isinstance(result, RunResult):
        data = result.to_dict()
    else:
        data = result
    if as_json:
        print(json.dumps(data, ensure_ascii=False, indent=2))
    elif "sessions" in data:
        for s in data["sessions"]:
            mark = "*" if s["owned"] else " "
            print(f"{mark} {s['session_id']}  {s['name']:<32.32}  {s['job']:<10.10}  {s['cwd']}")
    else:
        if data.get("output"):
            print(data["output"])
        status = data.get("status")
        if status and status != "completed":
            print(f"[{status}] {data.get('reason', '')}".rstrip(), file=sys.stderr)
        elif "session_id" in data and "output" not in data:
            print(data["session_id"])
    status = data.get("status") if isinstance(data, dict) else None
    if status == "blocked":
        return 3
    if status in ("running", "waiting_for_input", "needs_approval", "awaiting_user"):
        return 4
    code = data.get("exit_code") if isinstance(data, dict) else None
    return code if isinstance(code, int) and 0 <= code < 256 else 0


async def run(argv: list[str], svc: TerminalService | None = None) -> int:
    args = _parser().parse_args(argv)
    if svc is None:
        svc = build_service(confirm=_ask_on_tty)
        # Without a terminal to ask on, nothing that needs confirmation goes through.
        svc.policy.unconfirmed = "deny"
    svc.client = CLIENT
    try:
        result = await _dispatch(args, svc)
    except TerminalError as exc:
        result = {"status": "blocked", "reason": str(exc)}
    return _print(result, args.json)


def main() -> None:
    sys.exit(asyncio.run(run(sys.argv[1:])))


if __name__ == "__main__":
    main()
