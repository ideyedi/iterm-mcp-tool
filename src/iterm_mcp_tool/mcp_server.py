"""MCP front end: a thin layer that maps tools onto TerminalService."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp_types import ToolAnnotations
from pydantic import BaseModel, Field

from . import build_service
from .core import NeedsApproval, RunResult, TerminalError, TerminalService

INSTRUCTIONS = """\
Controls iTerm2 sessions by id. Call open_session once and run commands there, and close_session when the work is done; sessions the \
user opened are read-only. run_command waits for the command to end and returns its exit code \
and output. When it returns status 'running', call wait_for; when 'waiting_for_input', read the \
prompt and decide with the user; when 'needs_approval', call approve with the same session_id and text, which the app \
shows to the user; when 'awaiting_user', the text is typed but not sent, so ask the user to press \
Enter in that tab and then call wait_for. A 'blocked' result is final: tell the user what was refused \
and why, and do not retry it another way. Deleting files (rm) is always refused. Secrets are the user's to type; state-changing \
commands and answers to approval prompts go through only with the user's confirmation."""

server = MCPServer("iterm-mcp-tool", version="0.1.0", instructions=INSTRUCTIONS)

_request: ContextVar[Context | None] = ContextVar("request", default=None)
_service: TerminalService | None = None

READ = ToolAnnotations(read_only_hint=True)
WRITE = ToolAnnotations(read_only_hint=False, destructive_hint=True)
# Claude Code shows the permission prompt for such a tool on every call, in every permission mode.
ASK_EVERY_TIME = {"anthropic/requiresUserInteraction": True}


class _Confirm(BaseModel):
    approve: bool = Field(default=True, description="Type this into the terminal?")


async def _confirm(message: str) -> bool | None:
    ctx = _request.get()
    if ctx is None:
        return None
    try:
        result = await ctx.elicit(message, _Confirm)
    except Exception:  # the client cannot ask the user
        return None
    return result.action == "accept" and bool(result.data.approve)


def service() -> TerminalService:
    global _service
    if _service is None:
        _service = build_service(confirm=_confirm)
    return _service


def _client_name(ctx: Context) -> str:
    try:
        return ctx.request_context.session.client_params.client_info.name
    except Exception:  # no handshake info: the caller stays unnamed
        return ""


async def _call(ctx: Context, coro_factory: Any) -> Any:
    token = _request.set(ctx)
    try:
        service().client = _client_name(ctx)
        return await coro_factory()
    except NeedsApproval as exc:
        return {"status": "needs_approval", "reason": str(exc)}
    except TerminalError as exc:
        return {"status": "blocked", "reason": str(exc)}
    finally:
        _request.reset(token)


@server.tool(annotations=READ)
async def list_sessions(ctx: Context) -> Any:
    """List iTerm2 sessions with their id, working directory, host, running job and whether this tool owns them."""

    async def run() -> Any:
        return {"sessions": [s.to_dict() for s in await service().list_sessions()]}

    return await _call(ctx, run)


@server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False))
async def open_session(ctx: Context, name: str = "") -> Any:
    """Open a new tab marked with this client's name and colour. Commands can only be typed into sessions this client opened."""

    async def run() -> Any:
        return (await service().open_session(name)).to_dict()

    return await _call(ctx, run)


@server.tool(annotations=WRITE)
async def close_session(ctx: Context, session_id: str, force: bool = False) -> Any:
    """Close a tab this client opened. Refused while a program is running unless force is true, which kills it."""

    async def run() -> Any:
        return await service().close_session(session_id, force)

    return await _call(ctx, run)


@server.tool(annotations=WRITE)
async def run_command(
    ctx: Context,
    session_id: str,
    command: str,
    timeout_s: float = 30,
    max_lines: int = 200,
) -> Any:
    """Type a shell command and wait for it to end. Returns status, exit_code, output and the session context.

    The session must be idle at a shell prompt. Output keeps the head and the tail when longer than max_lines.
    """

    async def run() -> Any:
        return (await service().run_command(session_id, command, timeout_s, max_lines)).to_dict()

    return await _call(ctx, run)


@server.tool(annotations=WRITE, meta=ASK_EVERY_TIME)
async def approve(ctx: Context, session_id: str, text: str) -> Any:
    """Run the command or input that came back as 'needs_approval'. The app shows this call to the user to allow or deny.

    text must be exactly what was refused. Never call this for text the user has not seen in that refusal.
    """

    async def run() -> Any:
        result = await service().approve(session_id, text)
        return result.to_dict() if isinstance(result, RunResult) else result

    return await _call(ctx, run)


@server.tool(annotations=WRITE)
async def send_input(ctx: Context, session_id: str, text: str, enter: bool = True) -> Any:
    """Type text into the program running in the session, such as a REPL. Not for secrets or approval prompts."""

    async def run() -> Any:
        return await service().send_input(session_id, text, enter)

    return await _call(ctx, run)


@server.tool(annotations=WRITE)
async def send_key(ctx: Context, session_id: str, key: str) -> Any:
    """Send one key: ctrl-c, ctrl-d, ctrl-z, ctrl-l, ctrl-u, enter, esc, tab, space, backspace, up, down, left, right, q."""

    async def run() -> Any:
        return await service().send_key(session_id, key)

    return await _call(ctx, run)


@server.tool(annotations=READ)
async def read_output(
    ctx: Context,
    session_id: str,
    since_last_read: bool = True,
    max_lines: int = 200,
    pattern: str | None = None,
) -> Any:
    """Read output added since the last read (or the last max_lines lines). pattern keeps only matching lines.

    Full-screen programs return the visible screen instead.
    """

    async def run() -> Any:
        return await service().read_output(session_id, since_last_read, max_lines, pattern)

    return await _call(ctx, run)


@server.tool(annotations=READ)
async def wait_for(
    ctx: Context,
    session_id: str,
    until: Literal["command_end", "idle", "pattern"] = "command_end",
    pattern: str | None = None,
    timeout_s: float = 60,
    idle_s: float = 3,
    max_lines: int = 100,
) -> Any:
    """Wait until the running command ends, the output is quiet for idle_s, or a regex appears; then return new output."""

    async def run() -> Any:
        return await service().wait_for(session_id, until, pattern, timeout_s, idle_s, max_lines)

    return await _call(ctx, run)


def main() -> None:
    server.run("stdio")


if __name__ == "__main__":
    main()
