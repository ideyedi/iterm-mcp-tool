"""Terminal operations with guards, bounded output and an audit trail.

This is the API front ends call. It knows nothing about MCP or argv.
"""

from __future__ import annotations

import asyncio
import re
import shlex
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal

from .backend import TerminalBackend
from .look import look_for
from .holder import alive as holder_alive
from .models import Blocked, NeedsApproval, RunResult, SessionInfo, SessionNotFound
from .output import clip, filter_lines, strip_trailing_blank
from .policy import Decision, Policy
from .redact import redact
from .store import StateStore

# True: the user approved. False: the user declined. None: this front end cannot ask.
Confirmer = Callable[[str], Awaitable[bool | None]]

KEYS = {
    "ctrl-c": "\x03",
    "ctrl-d": "\x04",
    "ctrl-z": "\x1a",
    "ctrl-l": "\x0c",
    "ctrl-u": "\x15",
    "enter": "\r",
    "esc": "\x1b",
    "tab": "\t",
    "space": " ",
    "backspace": "\x7f",
    "up": "\x1b[A",
    "down": "\x1b[B",
    "right": "\x1b[C",
    "left": "\x1b[D",
    "q": "q",
}

TAIL_LINES = 12
# How long an action waits for its approve call.
APPROVAL_TTL_S = 600
# Longest one tab may take to be checked, saved and closed when tidying.
TIDY_TAB_S = 3
# Keys that put text on the line, or move within it, in ways the guard does not follow.
LINE_EDIT_KEYS = {"up", "down", "left", "right", "tab"}
# The partial line after such a key.
UNKNOWN_LINE = "\x00unknown"
AWAITING = (
    "Ask the user to press Enter there to approve it, or Ctrl-U to discard it, "
    "and call wait_for once they have."
)


async def _refuse(_message: str) -> None:
    return None


@dataclass
class Timing:
    """Polling intervals; tests shrink them."""

    poll_s: float = 0.25
    # Without shell integration a command counts as done once the shell is
    # the foreground job again and the output stopped changing for this long.
    settle_s: float = 0.6
    # A running command with no new output for this long is checked for a prompt.
    stall_s: float = 2.0
    # How long to wait for shell integration to report the command started.
    integration_grace_s: float = 1.5
    after_input_s: float = 0.5
    # How long a new session gets to start its shell and draw a prompt.
    session_ready_s: float = 8.0


@dataclass
class TerminalService:
    backend: TerminalBackend
    policy: Policy = field(default_factory=Policy)
    store: StateStore = field(default_factory=StateStore)
    confirm: Confirmer = _refuse
    timing: Timing = field(default_factory=Timing)
    # Name of the calling client. Sessions belong to the client that opened them.
    client: str = ""
    # The long-lived server process this service runs in (pid, start time), recorded on the
    # tabs it opens so they can be tidied when it ends. None for short-lived front ends.
    holder: dict[str, Any] | None = None
    # (session, action, text) an approve call is carrying through the guards right now.
    _approved: tuple[str, str, str] | None = field(default=None, repr=False)

    # -- sessions --------------------------------------------------------

    async def list_sessions(self) -> list[SessionInfo]:
        sessions = await self.backend.list_sessions()
        self.store.prune({s.session_id for s in sessions})
        for session in sessions:
            self._mark(session)
        return sessions

    def _audit(self, action: str, session_id: str, **fields: Any) -> None:
        self.store.audit(action, session_id, client=self.client, **fields)

    def _mark(self, info: SessionInfo) -> SessionInfo:
        owner = self.store.owner(info.session_id)
        info.owner = owner or ""
        # The terminal reports whatever the shell last put in the name; ours is the one given at open.
        info.name = self.store.title(info.session_id) or info.name
        # A record without a client name predates per-client ownership. A caller without a
        # name owns only those, so a client that hides its name cannot take others' tabs.
        info.owned = owner is not None and (not owner or owner == self.client)
        return info

    async def open_session(self, name: str = "") -> SessionInfo:
        info = await self.backend.create_session(name, look_for(self.client, self.policy.looks))
        self.store.set_owned(info.session_id, self.client, info.name, self.holder)
        info = await self._until_shell_ready(info)
        if self.policy.session_env:
            # The leading space keeps the line out of shell history.
            pairs = " ".join(f"{k}={shlex.quote(v)}" for k, v in self.policy.session_env.items())
            await self.backend.send_text(info.session_id, f" export {pairs}\n")
            info = await self._until_shell_ready(info)
        self.store.set_cursor(info.session_id, await self.backend.cursor_line(info.session_id))
        self._audit("open_session", info.session_id, name=name)
        return self._mark(info)

    async def close_session(self, session_id: str, force: bool = False) -> dict[str, Any]:
        """Close a session this client opened. A running program is only killed with force."""
        info = await self._info(session_id)
        if not info.owned:
            # Never the user's tabs, whatever write_unowned says.
            reason = (
                f"this session was opened by another client ({info.owner}); only that client can close it"
                if info.owner
                else "this session was not opened by this tool; only sessions it opened can be closed"
            )
            self._audit("close_session", session_id, verdict="deny", reason=reason)
            raise Blocked(reason)
        if not force and self._busy(info, await self.backend.prompt_state(session_id)):
            raise Blocked(
                f"the session is running '{info.job}'; stop it first, or close with force "
                "if the user agrees to kill it"
            )
        self._audit("close_session", session_id, verdict="allow", force=force, job=info.job)
        await self.backend.close_session(session_id)
        self.store.forget(session_id)
        return {"session_id": session_id, "closed": True}

    async def close_finished(self, orphans: bool = False) -> list[dict[str, Any]]:
        """Close the tabs this server opened whose work is done, keeping their text in a log.

        orphans=False: tabs this process opened (it is shutting down). orphans=True: tabs whose
        opening server is gone without tidying up. Tabs without a recorded server (the CLI's,
        or from before this was recorded) are never touched.
        """
        if self.policy.close_on_exit == "never":
            return []
        closed = []
        for session_id, record in self.store.records().items():
            holder = record.get("holder")
            if not record.get("owned") or not holder:
                continue
            if orphans:
                if holder == self.holder or holder_alive(holder):
                    continue
            elif holder != self.holder:
                continue
            try:
                outcome = await asyncio.wait_for(self._close_if_finished(session_id, record), TIDY_TAB_S)
            except Exception as exc:  # one tab must not stop the others
                self.store.audit("auto_close", session_id, verdict="kept", reason=f"{type(exc).__name__}: {exc}")
                continue
            if outcome:
                closed.append(outcome)
        return closed

    async def _close_if_finished(self, session_id: str, record: dict[str, Any]) -> dict[str, Any] | None:
        try:
            info = await self.backend.get_session(session_id)
        except SessionNotFound:
            self.store.forget(session_id)
            return None
        title = record.get("title") or info.name
        keep = ""
        if self._busy(info, await self.backend.prompt_state(session_id)) or not self.policy.at_shell(info):
            # Not the local shell (ssh, a REPL) even if a remote prompt looks idle.
            keep = f"running '{info.job}'"
        elif record.get("pending") or record.get("request") or record.get("partial") is not None:
            keep = "text or an approval is waiting"
        elif self.policy.waiting_for_input(await self._tail(session_id)) and not await self._at_prompt(
            session_id, info
        ):
            keep = "waiting for input"
        elif self.policy.close_on_exit == "keep_failed" and record.get("last_exit") not in (None, 0):
            keep = f"last command failed ({record.get('last_exit')})"
        if keep:
            self.store.audit("auto_close", session_id, verdict="kept", reason=keep, title=title)
            return None
        end = await self.backend.cursor_line(session_id)
        lines, _ = await self.backend.read_lines(session_id, 0, end)
        log = self.store.save_log(session_id, title, strip_trailing_blank(lines))
        await self.backend.close_session(session_id)
        self.store.forget(session_id)
        self.store.audit("auto_close", session_id, verdict="closed", title=title, log=str(log))
        return {"session_id": session_id, "title": title, "log": str(log)}

    async def _at_prompt(self, session_id: str, info: SessionInfo) -> bool:
        """A shell prompt ending in > or : looks like an input prompt; integration tells them apart."""
        return info.integrated and await self.backend.prompt_state(session_id) in ("editing", "finished")

    async def _until_shell_ready(self, info: SessionInfo) -> SessionInfo:
        """Text typed before the shell starts is echoed raw and garbles the first command."""
        started = time.monotonic()
        last_end, stable_since = -1, started
        while (now := time.monotonic()) - started < self.timing.session_ready_s:
            end = await self.backend.cursor_line(info.session_id)
            if end != last_end:
                last_end, stable_since = end, now
            info = await self.backend.get_session(info.session_id)
            if self.policy.at_shell(info) and info.job != "login" and now - stable_since >= self.timing.settle_s:
                break
            await asyncio.sleep(self.timing.poll_s)
        return info

    async def _info(self, session_id: str) -> SessionInfo:
        return self._mark(await self.backend.get_session(session_id))

    # -- guards ----------------------------------------------------------

    async def _enforce(
        self,
        decision: Decision,
        action: str,
        session_id: str,
        text: str,
        args: dict[str, Any] | None = None,
    ) -> bool:
        """True: send the text. False: only type it, and the user submits it with Enter."""
        if decision.verdict == "confirm":
            if self._approved == (session_id, action, text):
                self._approved = None  # one approval, one use
                self._audit(action, session_id, text=text, verdict="confirm", approved="approve call")
                return True
            approved = await self.confirm(f"{decision.reason}\n\nsession: {session_id}\n{action}: {text}")
            self._audit(action, session_id, text=text, verdict="confirm", approved=approved)
            if approved:
                return True
            if approved is None and self.policy.unconfirmed == "type_only":
                return False
            if approved is None and self.policy.unconfirmed == "ask_tool":
                self.store.set_request(
                    session_id,
                    {
                        "action": action,
                        "text": text,
                        "args": args or {},
                        "ts": time.time(),
                        "screen": await self._screen_mark(session_id),
                    },
                )
                raise NeedsApproval(
                    f"{decision.reason}. Call approve with this session_id and exactly this text; "
                    "the app shows that call to the user, who allows or denies it"
                )
            if approved is None:
                raise Blocked(f"{decision.reason}; this client cannot ask the user to confirm it")
            raise Blocked(f"{decision.reason}; the user declined it")
        if decision.verdict == "deny":
            self._audit(action, session_id, text=text, verdict="deny", reason=decision.reason)
            raise Blocked(decision.reason)
        return True

    async def _screen_mark(self, session_id: str) -> str:
        """What an approval was given against: the job and the last line on screen."""
        info = await self.backend.get_session(session_id)
        last = [line for line in (await self._tail(session_id)).splitlines() if line.strip()]
        return f"{info.job}\n{last[-1].rstrip() if last else ''}"

    def _new_call(self, session_id: str) -> None:
        """Any call other than the approve replay drops a waiting approval request."""
        if self._approved is None and self.store.request(session_id):
            self.store.set_request(session_id, None)

    async def _type_for_user(self, session_id: str, text: str) -> None:
        await self.backend.send_text(session_id, text)
        line = await self.backend.cursor_line(session_id)
        self.store.set_pending(session_id, {"line": line, "text": text})

    async def _nothing_pending(self, session_id: str, info: SessionInfo) -> None:
        """Text left for the user to submit must not be submitted by a later call."""
        pending = self.store.pending(session_id)
        if not pending:
            return
        line = await self.backend.cursor_line(session_id)
        shown, _ = await self.backend.read_lines(session_id, line, line)
        if line == pending["line"] and shown and shown[-1].rstrip().endswith(pending["text"].rstrip()):
            raise Blocked(
                f"text typed earlier is still waiting for the user's Enter in the tab '{info.name}'; "
                "only the user submits it (ctrl-u discards it)"
            )
        self.store.set_pending(session_id, None)

    async def _tail(self, session_id: str, lines: int = TAIL_LINES) -> str:
        end = await self.backend.cursor_line(session_id)
        text, _ = await self.backend.read_lines(session_id, max(0, end - lines + 1), end)
        return "\n".join(text)

    # -- reading ---------------------------------------------------------

    async def _collect(
        self,
        session_id: str,
        first: int,
        last: int,
        max_lines: int,
        pattern: str | None = None,
    ) -> tuple[str, bool, int]:
        if last < first:
            return "", False, 0
        lines, lost = await self.backend.read_lines(session_id, first, last)
        lines = filter_lines(strip_trailing_blank(lines), pattern)
        lines, truncated = clip(lines, max_lines)
        return redact("\n".join(lines)), truncated, lost

    async def read_output(
        self,
        session_id: str,
        since_last_read: bool = True,
        max_lines: int = 200,
        pattern: str | None = None,
    ) -> dict[str, Any]:
        info = await self._info(session_id)
        decision = self.policy.check_read(info)
        if not decision.allowed:
            raise Blocked(decision.reason)
        if info.alternate_screen:
            screen = strip_trailing_blank(await self.backend.screen(session_id))
            return {
                "session_id": session_id,
                "mode": "screen",
                "output": redact("\n".join(screen)),
                "context": self.policy.context_of(info),
            }
        end = await self.backend.cursor_line(session_id)
        cursor = self.store.cursor(session_id) if since_last_read else None
        first = cursor if cursor is not None else max(0, end - max_lines + 1)
        text, truncated, lost = await self._collect(session_id, first, end, max_lines, pattern)
        self.store.set_cursor(session_id, end)
        return {
            "session_id": session_id,
            "mode": "lines",
            "output": text,
            "truncated": truncated,
            "lost_lines": lost,
            "state": await self.backend.prompt_state(session_id),
            "context": self.policy.context_of(info),
        }

    # -- writing ---------------------------------------------------------

    async def run_command(
        self,
        session_id: str,
        command: str,
        timeout_s: float = 30.0,
        max_lines: int = 200,
    ) -> RunResult:
        """Type a command at the shell prompt and wait until it ends or the timeout passes."""
        info = await self._info(session_id)
        context = self.policy.context_of(info)
        self._new_call(session_id)
        try:
            await self._enforce(self.policy.check_write(info), "run_command", session_id, command)
            if self.store.partial(session_id) is not None:
                raise Blocked(
                    "text sent with enter=False is still on the command line, and this command would "
                    "be appended to it; send ctrl-u first"
                )
            await self._nothing_pending(session_id, info)
            state = await self.backend.prompt_state(session_id)
            # A session without working shell integration can keep reporting a stale
            # "editing" prompt, so the foreground job has the final say.
            if self._busy(info, state):
                raise Blocked(
                    f"the session is busy running '{info.job}'; wait for it, "
                    "or use send_input / send_key to talk to that program"
                )
            decision = self.policy.check_command(command, info)
            submit = await self._enforce(
                decision, "run_command", session_id, command, {"timeout_s": timeout_s, "max_lines": max_lines}
            )
        except NeedsApproval as exc:
            return RunResult("needs_approval", session_id, reason=str(exc), context=context)
        except Blocked as exc:
            return RunResult("blocked", session_id, reason=str(exc), context=context)
        if not submit:
            self._audit("run_command", session_id, text=command, verdict="typed", context=context)
            await self._type_for_user(session_id, command)
            return RunResult(
                "awaiting_user",
                session_id,
                reason=f"{decision.reason}. The command is typed in the tab '{info.name}' but not run. "
                + AWAITING,
                context=context,
            )

        start_line = await self.backend.cursor_line(session_id)
        started = time.monotonic()
        self._audit("run_command", session_id, text=command, verdict="allow", context=context)
        async with self.backend.command_events(session_id) as events:
            await self.backend.send_text(session_id, command + "\n")
            status, exit_code, paged = await self._await_command(session_id, events, started, timeout_s)
        duration = round(time.monotonic() - started, 2)

        end = await self.backend.cursor_line(session_id)
        # The first line is the prompt with the echoed command; once the command
        # has ended the last line is the next prompt.
        last = end - 1 if status == "completed" else end
        text, truncated, _ = await self._collect(session_id, start_line + 1, last, max_lines)
        self.store.set_cursor(session_id, end)
        reason = ""
        if paged is not None:
            # A pager draws on the alternate screen, which leaves nothing in the scrollback.
            lines, truncated = clip(strip_trailing_blank(paged), max_lines)
            text = redact("\n".join(lines))
            reason = (
                "the output opened in a pager, which was closed after reading its first screen; "
                "for all of it run the command again piped to cat"
            )
        elif status == "running":
            reason = f"still running after {timeout_s:g}s; use wait_for or read_output"
        elif status == "waiting_for_input":
            reason = "the program stopped and appears to be waiting for input"
        if status == "completed":
            self.store.set_last_exit(session_id, exit_code)
        return RunResult(status, session_id, exit_code, duration, text, truncated, reason, context)

    async def _await_command(
        self,
        session_id: str,
        events: Any,
        started: float,
        timeout_s: float,
    ) -> tuple[Literal["completed", "running", "waiting_for_input"], int | None, list[str] | None]:
        t = self.timing
        paged: list[str] | None = None
        integrated = False
        last_end = -1
        last_change = started
        while (now := time.monotonic()) - started < timeout_s:
            event = await events.get(t.poll_s)
            if event:
                integrated = True
                if event[0] == "end":
                    await self._until_prompt_drawn(session_id)
                    return "completed", int(event[1]), paged
                continue
            end = await self.backend.cursor_line(session_id)
            if end != last_end:
                last_end, last_change = end, now
                continue
            quiet = now - last_change
            if paged is None and self.policy.quit_pagers and quiet >= t.settle_s:
                info = await self.backend.get_session(session_id)
                if info.job in self.policy.pagers:
                    paged = await self.backend.screen(session_id)
                    await self.backend.send_text(session_id, "q")
                    last_change = now
                    continue
            if not integrated and now - started >= t.integration_grace_s and quiet >= t.settle_s:
                if await self._back_at_prompt(session_id, end):
                    return "completed", None, paged
            if quiet >= t.stall_s:
                # Shell integration knows a command is running before the job name catches up.
                busy = self._busy(
                    await self.backend.get_session(session_id), await self.backend.prompt_state(session_id)
                )
                if busy and self.policy.waiting_for_input(await self._tail(session_id)):
                    return "waiting_for_input", None, paged
        return "running", None, paged

    def _busy(self, info: SessionInfo, state: str) -> bool:
        """Whether a program other than the shell prompt has the session."""
        if info.integrated:
            # The job name can trail by seconds in a tab that is not in front.
            return state == "running"
        # Without shell integration the prompt state is a stale "editing", so the job decides.
        return state == "running" or not self.policy.at_shell(info)

    async def _until_prompt_drawn(self, session_id: str) -> None:
        """The end of a command is reported before the next prompt is drawn; output is cut there."""
        deadline = time.monotonic() + self.timing.settle_s
        while time.monotonic() < deadline:
            if await self.backend.prompt_state(session_id) == "editing":
                return
            await asyncio.sleep(self.timing.poll_s / 5)

    async def _back_at_prompt(self, session_id: str, end: int) -> bool:
        """Whether a command has ended, judged without shell-integration events."""
        info = await self.backend.get_session(session_id)
        if self._busy(info, await self.backend.prompt_state(session_id)):
            return False
        if info.integrated:
            return True
        # iTerm2 can take seconds to notice a new foreground job in a tab that is not
        # in front, so the job alone is not proof. A prompt leaves text on the cursor's
        # line; a command that is still running leaves the cursor on an empty one.
        lines, _ = await self.backend.read_lines(session_id, end, end)
        return bool(lines and lines[-1].strip())

    async def send_input(
        self,
        session_id: str,
        text: str,
        enter: bool = True,
        max_lines: int = 100,
    ) -> dict[str, Any]:
        """Type text into whatever is running in the session (a REPL, a prompt)."""
        info = await self._info(session_id)
        self._new_call(session_id)
        await self._enforce(self.policy.check_write(info), "send_input", session_id, text)
        await self._nothing_pending(session_id, info)
        partial = self.store.partial(session_id)
        if partial == UNKNOWN_LINE:
            raise Blocked(
                "the line holds text recalled from history or completed with tab, which the guard "
                "has not seen; send ctrl-u first"
            )
        line = (partial or "") + text
        tail = await self._tail(session_id)
        # The guard judges the whole line built so far, so it cannot be assembled in pieces.
        decision = self.policy.check_input(line, tail, info)
        if not await self._enforce(decision, "send_input", session_id, text, {"enter": enter}):
            self._audit("send_input", session_id, text=text, verdict="typed")
            await self._type_for_user(session_id, text)
            return {
                "session_id": session_id,
                "status": "awaiting_user",
                "reason": f"{decision.reason}. The text is typed in the tab '{info.name}' but not sent. " + AWAITING,
            }
        self.store.set_partial(session_id, None if enter else line)
        start_line = await self.backend.cursor_line(session_id)
        self._audit("send_input", session_id, text=text, verdict="allow")
        await self.backend.send_text(session_id, text + ("\n" if enter else ""))
        await asyncio.sleep(self.timing.after_input_s)
        end = await self.backend.cursor_line(session_id)
        out, truncated, _ = await self._collect(session_id, start_line, end, max_lines)
        self.store.set_cursor(session_id, end)
        return {"session_id": session_id, "output": out, "truncated": truncated}

    async def approve(self, session_id: str, text: str) -> Any:
        """Carry out the action that needed confirmation. The front end shows this call to the user."""
        request = self.store.request(session_id)
        if not request or request["text"] != text or time.time() - request["ts"] > APPROVAL_TTL_S:
            raise Blocked(
                "nothing is waiting for approval in this session with exactly this text; "
                "make the original call first"
            )
        self.store.set_request(session_id, None)
        if request.get("screen") is not None and request["screen"] != await self._screen_mark(session_id):
            raise Blocked(
                "the session changed since this was asked (another prompt or program is on screen); "
                "make the original call again"
            )
        self._approved = (session_id, request["action"], text)
        try:
            if request["action"] == "run_command":
                return await self.run_command(session_id, text, **request["args"])
            if request["action"] == "send_input":
                return await self.send_input(session_id, text, **request["args"])
            return await self.send_key(session_id, text)
        finally:
            self._approved = None

    async def send_key(self, session_id: str, key: str) -> dict[str, Any]:
        name = key.strip().lower()
        if name not in KEYS:
            raise Blocked(f"unknown key '{key}'; use one of: {', '.join(sorted(KEYS))}")
        info = await self._info(session_id)
        self._new_call(session_id)
        await self._enforce(self.policy.check_write(info), "send_key", session_id, name)
        partial = self.store.partial(session_id)
        if name in {"ctrl-c", "ctrl-u"}:
            self.store.set_pending(session_id, None)
            partial = None
        else:
            await self._nothing_pending(session_id, info)
        if name in LINE_EDIT_KEYS and self.policy.at_shell(info):
            raise Blocked(
                f"{name} at a shell recalls, completes or edits a command the guard cannot check; "
                "run the whole command with run_command"
            )
        if name in LINE_EDIT_KEYS:
            # A REPL line edited this way is unknown; a full-screen program has no such line.
            partial = None if info.alternate_screen else UNKNOWN_LINE
        elif name == "backspace":
            partial = partial[:-1] if partial and partial != UNKNOWN_LINE else partial
        elif name in {"enter", "space"}:
            # Enter submits the line built so far or accepts a prompt's default answer;
            # space can do the same in a menu, and at a shell it extends the line.
            if partial == UNKNOWN_LINE:
                decision = Decision("confirm", "the line was recalled from history, which the guard has not seen")
            else:
                line = (partial or "") + (" " if name == "space" else "")
                decision = self.policy.check_input(line, await self._tail(session_id), info)
                if partial and decision.verdict == "confirm":
                    decision = Decision(decision.verdict, f"{decision.reason}; {name} submits: {partial}")
            if not await self._enforce(decision, "send_key", session_id, name):
                raise Blocked(f"{decision.reason}; the user has to press {name} in the tab '{info.name}'")
            at_shell_line = name == "space" and partial != UNKNOWN_LINE and self.policy.at_shell(info)
            partial = (partial or "") + " " if at_shell_line else None
        self.store.set_partial(session_id, partial)
        self._audit("send_key", session_id, text=name, verdict="allow")
        await self.backend.send_text(session_id, KEYS[name])
        await asyncio.sleep(self.timing.after_input_s)
        return {"session_id": session_id, "sent": name, "tail": redact(await self._tail(session_id, 5))}

    # -- waiting ---------------------------------------------------------

    async def wait_for(
        self,
        session_id: str,
        until: Literal["command_end", "idle", "pattern"] = "command_end",
        pattern: str | None = None,
        timeout_s: float = 60.0,
        idle_s: float = 3.0,
        max_lines: int = 100,
    ) -> dict[str, Any]:
        """Block until the running command ends, the output goes quiet, or a pattern shows up."""
        info = await self._info(session_id)
        decision = self.policy.check_read(info)
        if not decision.allowed:
            raise Blocked(decision.reason)
        if until == "pattern" and not pattern:
            raise Blocked("until='pattern' needs a pattern")
        rx = re.compile(pattern) if pattern else None
        from_line = self.store.cursor(session_id)
        if from_line is None:
            from_line = await self.backend.cursor_line(session_id)
        started = time.monotonic()
        last_end, last_change = -1, started
        met, exit_code = False, None
        async with self.backend.command_events(session_id) as events:
            while (now := time.monotonic()) - started < timeout_s:
                if until == "command_end":
                    if await self._back_at_prompt(session_id, await self.backend.cursor_line(session_id)):
                        met = True
                        break
                event = await events.get(self.timing.poll_s)
                if event and event[0] == "end" and until == "command_end":
                    met, exit_code = True, int(event[1])
                    break
                end = await self.backend.cursor_line(session_id)
                if end != last_end:
                    last_end, last_change = end, now
                    if rx:
                        lines, _ = await self.backend.read_lines(session_id, from_line, end)
                        if any(rx.search(line) for line in lines):
                            met = True
                            break
                elif until == "idle" and now - last_change >= idle_s:
                    met = True
                    break
        end = await self.backend.cursor_line(session_id)
        text, truncated, lost = await self._collect(session_id, from_line, end, max_lines)
        self.store.set_cursor(session_id, end)
        tail = await self._tail(session_id)
        return {
            "session_id": session_id,
            "met": met,
            "until": until,
            "exit_code": exit_code,
            "waited_s": round(time.monotonic() - started, 2),
            "waiting_for_input": self.policy.waiting_for_input(tail)
            and not self.policy.at_shell(await self.backend.get_session(session_id)),
            "output": text,
            "truncated": truncated,
            "lost_lines": lost,
        }
