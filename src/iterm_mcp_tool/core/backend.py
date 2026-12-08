"""The terminal operations the service needs; one implementation per terminal."""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from typing import Literal, Protocol

from .look import Look
from .models import PromptState, SessionInfo

CommandEvent = tuple[Literal["start", "end"], str | int]


class CommandEvents(Protocol):
    async def get(self, timeout: float) -> CommandEvent | None:
        """Next shell-integration event, or None when the timeout passes."""
        ...


class TerminalBackend(Protocol):
    async def list_sessions(self) -> list[SessionInfo]: ...

    async def get_session(self, session_id: str) -> SessionInfo:
        """Raise SessionNotFound when the session is gone."""
        ...

    async def create_session(self, name: str, look: Look) -> SessionInfo: ...

    async def close_session(self, session_id: str) -> None:
        """Close without asking, even when a program is running."""
        ...

    async def send_text(self, session_id: str, text: str) -> None: ...

    async def cursor_line(self, session_id: str) -> int:
        """Absolute number of the line the cursor is on (counts lines lost to overflow)."""
        ...

    async def read_lines(self, session_id: str, first: int, last: int) -> tuple[list[str], int]:
        """Lines first..last inclusive with soft wraps joined, and how many were already lost."""
        ...

    async def screen(self, session_id: str) -> list[str]:
        """The visible screen, for full-screen programs."""
        ...

    async def prompt_state(self, session_id: str) -> PromptState: ...

    def command_events(self, session_id: str) -> AbstractAsyncContextManager[CommandEvents]: ...
