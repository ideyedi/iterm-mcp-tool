"""Plain data types shared by the core library and its front ends."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

PromptState = Literal["editing", "running", "finished", "unknown"]
RunStatus = Literal["completed", "running", "waiting_for_input", "needs_approval", "awaiting_user", "blocked"]


class TerminalError(Exception):
    """Base class for errors the front ends report to the caller."""


class BackendUnavailable(TerminalError):
    pass


class SessionNotFound(TerminalError):
    pass


class Blocked(TerminalError):
    """A guard refused the action."""


class NeedsApproval(TerminalError):
    """The action waits for the user to allow an approve call."""


@dataclass
class SessionInfo:
    session_id: str
    name: str = ""
    owned: bool = False
    # The client that opened the session through this tool; empty for the user's own sessions.
    owner: str = ""
    cwd: str = ""
    hostname: str = ""
    username: str = ""
    job: str = ""
    command_line: str = ""
    alternate_screen: bool = False
    # Shell integration is loaded, so the prompt state can be trusted over the job name.
    integrated: bool = False
    window_id: str = ""
    tab_id: str = ""
    user_vars: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Output:
    text: str
    first_line: int
    next_line: int
    total_lines: int
    truncated: bool = False
    lost_lines: int = 0


@dataclass
class RunResult:
    status: RunStatus
    session_id: str
    exit_code: int | None = None
    duration_s: float = 0.0
    output: str = ""
    truncated: bool = False
    reason: str = ""
    context: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
