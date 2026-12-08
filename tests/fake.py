"""An in-memory terminal that behaves enough like a shell for the service."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

from iterm_mcp_tool.core.models import SessionInfo, SessionNotFound

PROMPT = "$ "


@dataclass
class Script:
    output: list[str] = field(default_factory=list)
    exit_code: int = 0
    # When set the program does not exit; it prints this and waits.
    asks: str | None = None
    job: str = "prog"


class _Events:
    def __init__(self, queue: asyncio.Queue) -> None:
        self.queue = queue

    async def get(self, timeout: float):
        try:
            return await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None


class FakeBackend:
    def __init__(self, integration: bool = True, **info) -> None:
        self.integration = integration
        self.info = SessionInfo(session_id="s1", job="zsh", cwd="/tmp", integrated=integration, **info)
        self.lines = ["welcome", PROMPT]
        self.scripts: dict[str, Script] = {}
        self.sent: list[str] = []
        self.state = "editing" if integration else "unknown"
        self.queue: asyncio.Queue = asyncio.Queue()
        self.created = 0

    def _check(self, session_id: str) -> None:
        if session_id != self.info.session_id:
            raise SessionNotFound(session_id)

    async def list_sessions(self):
        return [SessionInfo(**self.info.__dict__)]

    async def get_session(self, session_id):
        self._check(session_id)
        return SessionInfo(**self.info.__dict__)

    async def create_session(self, name, look):
        self.created += 1
        self.look = look
        return SessionInfo(**self.info.__dict__)

    async def close_session(self, session_id):
        self._check(session_id)
        self.closed = True

    async def send_text(self, session_id, text):
        self._check(session_id)
        self.sent.append(text)
        if self.info.job == "less" and text == "q":
            self.info.job = "zsh"
            self.lines.append(PROMPT)
            if self.integration:
                self.state = "finished"
                self.queue.put_nowait(("end", 0))
            return
        typed = text.rstrip("\n")
        self.lines[-1] += typed
        if not text.endswith("\n"):
            return
        if self.info.job != "zsh":
            self.lines.append("")
            return
        script = self.scripts.get(typed, Script())
        if self.integration:
            self.queue.put_nowait(("start", typed))
        self.lines += script.output
        if script.asks is not None:
            self.info.job = script.job
            self.state = "running" if self.integration else "unknown"
            self.lines.append(script.asks)
            return
        self.lines.append(PROMPT)
        if self.integration:
            self.state = "finished"
            self.queue.put_nowait(("end", script.exit_code))

    async def cursor_line(self, session_id):
        self._check(session_id)
        return len(self.lines) - 1

    async def read_lines(self, session_id, first, last):
        self._check(session_id)
        return self.lines[max(0, first) : last + 1], 0

    async def screen(self, session_id):
        return self.lines[-24:]

    async def prompt_state(self, session_id):
        return self.state

    @asynccontextmanager
    async def command_events(self, session_id):
        yield _Events(self.queue)
