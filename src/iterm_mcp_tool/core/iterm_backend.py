"""iTerm2 implementation over its Python API (one websocket, kept open)."""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import iterm2

from .backend import CommandEvent
from .look import Look
from .models import BackendUnavailable, PromptState, SessionInfo, SessionNotFound

# Badge size and shell integration loading cannot be set on a single session, so tabs
# open with a profile of this tool's own. iTerm2 loads it from this folder; it inherits the default profile.
PROFILE = "iterm-mcp-tool"
PROFILE_PATH = Path("~/Library/Application Support/iTerm2/DynamicProfiles/iterm-mcp-tool.json").expanduser()
PROFILE_BODY = {
    "Profiles": [
        {
            "Name": PROFILE,
            "Guid": "8C2F6C0A-3D55-4B1E-9E0B-6A4D1F2B7C31",
            # Fractions of the session's width and height; the badge stays in the top right corner.
            "Badge Max Width": 0.14,
            "Badge Max Height": 0.05,
            "Badge Top Margin": 6,
            "Badge Right Margin": 8,
            # iTerm2 injects its bundled shell integration, so command ends and exit codes
            # arrive without anything installed in the user's shell files.
            "Load Shell Integration Automatically": True,
        }
    ]
}
# iTerm2 reloads the file a moment after it changes; the tag tells which version it has loaded.
PROFILE_BODY["Profiles"][0]["Tags"] = [
    "v-" + hashlib.sha1(json.dumps(PROFILE_BODY, sort_keys=True).encode()).hexdigest()[:10]
]
PROFILE_TAG = PROFILE_BODY["Profiles"][0]["Tags"][0]
PROFILE_LOAD_S = 3.0
# The badge sits behind the text, so it is drawn half transparent (0-255).
BADGE_ALPHA = 128

_UNAVAILABLE = (
    "cannot reach iTerm2. Start iTerm2, then enable Settings > General > Magic > "
    "'Enable Python API' and allow the Automation prompt"
)


class _Events:
    def __init__(self, monitor: Any) -> None:
        self._monitor = monitor

    async def get(self, timeout: float) -> CommandEvent | None:
        try:
            mode, value = await asyncio.wait_for(self._monitor.async_get(), timeout)
        except TimeoutError:
            return None
        if mode == iterm2.PromptMonitor.Mode.COMMAND_START:
            return ("start", str(value))
        if mode == iterm2.PromptMonitor.Mode.COMMAND_END:
            return ("end", int(value))
        return None


class _NoEvents:
    async def get(self, timeout: float) -> CommandEvent | None:
        await asyncio.sleep(timeout)
        return None


class ITermBackend:
    def __init__(self, context_vars: list[str] | None = None) -> None:
        self._context_vars = context_vars or []
        self._connection: Any = None
        self._app: Any = None
        self._lock = asyncio.Lock()

    async def _ready(self) -> Any:
        async with self._lock:
            if self._app is None:
                try:
                    self._connection = await iterm2.Connection.async_create()
                    self._app = await iterm2.async_get_app(self._connection)
                except Exception as exc:  # the package raises several unrelated types
                    self._connection = self._app = None
                    raise BackendUnavailable(f"{_UNAVAILABLE} ({type(exc).__name__}: {exc})") from exc
        return self._app

    async def _session(self, session_id: str) -> Any:
        app = await self._ready()
        session = app.get_session_by_id(session_id)
        if session is None:
            raise SessionNotFound(f"no session {session_id}; call list_sessions")
        return session

    async def _describe(self, session: Any, window_id: str = "", tab_id: str = "") -> SessionInfo:
        names = ["name", "path", "hostname", "username", "jobName", "commandLine", "showingAlternateScreen", "lastCommand"]
        user = [f"user.{name}" for name in self._context_vars]
        values = await asyncio.gather(
            *(session.async_get_variable(name) for name in names + user), return_exceptions=True
        )
        got = {
            name: ("" if isinstance(value, BaseException) or value is None else value)
            for name, value in zip(names + user, values)
        }
        return SessionInfo(
            session_id=session.session_id,
            name=str(got["name"]),
            cwd=str(got["path"]),
            hostname=str(got["hostname"]),
            username=str(got["username"]),
            job=str(got["jobName"]),
            command_line=str(got["commandLine"]),
            alternate_screen=bool(got["showingAlternateScreen"]),
            # Only shell integration reports commands, so any value means it is loaded.
            integrated=bool(got["lastCommand"]),
            window_id=window_id,
            tab_id=tab_id,
            user_vars={name: str(got[f"user.{name}"]) for name in self._context_vars if got[f"user.{name}"]},
        )

    async def list_sessions(self) -> list[SessionInfo]:
        app = await self._ready()
        found = [
            (session, window.window_id, tab.tab_id)
            for window in app.windows
            for tab in window.tabs
            for session in tab.all_sessions
        ]
        return list(await asyncio.gather(*(self._describe(*item) for item in found)))

    async def get_session(self, session_id: str) -> SessionInfo:
        return await self._describe(await self._session(session_id))

    async def _profile(self) -> str | None:
        """Name of this tool's profile once iTerm2 has loaded it, else None (the default profile is used)."""
        body = json.dumps(PROFILE_BODY, indent=2)
        try:
            if not PROFILE_PATH.is_file() or PROFILE_PATH.read_text() != body:
                PROFILE_PATH.parent.mkdir(parents=True, exist_ok=True)
                PROFILE_PATH.write_text(body)
            deadline = asyncio.get_running_loop().time() + PROFILE_LOAD_S
            while True:
                loaded = await iterm2.PartialProfile.async_query(
                    self._connection, properties=["Guid", "Name", "Tags"]
                )
                if any(p.name == PROFILE and PROFILE_TAG in (p.all_properties.get("Tags") or []) for p in loaded):
                    return PROFILE
                if asyncio.get_running_loop().time() >= deadline:
                    return None
                await asyncio.sleep(0.2)
        except Exception:  # the mark is cosmetic; never fail to open a session over it
            return None

    async def create_session(self, name: str, look: Look) -> SessionInfo:
        app = await self._ready()
        profile = await self._profile()
        window = app.current_window
        if window is None:
            window = await iterm2.Window.async_create(self._connection, profile=profile)
            if window is None:
                raise BackendUnavailable("iTerm2 did not create a window")
            tab = window.current_tab
            session = tab.current_session
        else:
            # Keep the user's tab in front; the new one opens behind it.
            tab = await window.async_create_tab(profile=profile, select=False)
            if tab is None:
                raise BackendUnavailable("iTerm2 did not create a tab")
            session = tab.current_session
        prefix = look.label.lower()
        title = f"{prefix}: {name}" if name else prefix
        await session.async_set_name(title)
        # Shells put the running command in the session name; the tab title is not theirs to change.
        await tab.async_set_title(title)
        mark = iterm2.LocalWriteOnlyProfile()
        mark.set_badge_text(look.label)
        mark.set_badge_color(iterm2.Color(*look.color, BADGE_ALPHA))
        mark.set_tab_color(iterm2.Color(*look.color))
        mark.set_use_tab_color(True)
        if look.icon:
            mark.set_icon_mode(iterm2.IconMode.CUSTOM)
            mark.set_custom_icon_path(str(Path(look.icon).expanduser()))
        await session.async_set_profile_properties(mark)
        info = await self._describe(session)
        info.name = title
        return info

    async def close_session(self, session_id: str) -> None:
        session = await self._session(session_id)
        await session.async_close(force=True)

    async def send_text(self, session_id: str, text: str) -> None:
        session = await self._session(session_id)
        await session.async_send_text(text, suppress_broadcast=True)

    async def cursor_line(self, session_id: str) -> int:
        session = await self._session(session_id)
        async with iterm2.Transaction(self._connection):
            info = await session.async_get_line_info()
            screen = await session.async_get_screen_contents()
        return info.overflow + info.scrollback_buffer_height + screen.cursor_coord.y

    async def read_lines(self, session_id: str, first: int, last: int) -> tuple[list[str], int]:
        session = await self._session(session_id)
        async with iterm2.Transaction(self._connection):
            info = await session.async_get_line_info()
            lost = max(0, info.overflow - first)
            start = max(first, info.overflow)
            count = last - start + 1
            raw = await session.async_get_contents(start, count) if count > 0 else []
        lines: list[str] = []
        joined = ""
        for line in raw:
            joined += line.string.replace("\x00", "")
            if line.hard_eol:
                lines.append(joined.rstrip())
                joined = ""
        if joined:
            lines.append(joined.rstrip())
        return lines, lost

    async def screen(self, session_id: str) -> list[str]:
        session = await self._session(session_id)
        contents = await session.async_get_screen_contents()
        return [
            contents.line(i).string.replace("\x00", "").rstrip() for i in range(contents.number_of_lines)
        ]

    async def prompt_state(self, session_id: str) -> PromptState:
        await self._session(session_id)
        try:
            prompt = await iterm2.async_get_last_prompt(self._connection, session_id)
        except Exception:  # no shell integration, or an iTerm2 too old to answer
            return "unknown"
        if prompt is None:
            return "unknown"
        name = prompt.state.name.lower()
        return name if name in ("editing", "running", "finished") else "unknown"  # type: ignore[return-value]

    @asynccontextmanager
    async def command_events(self, session_id: str) -> AsyncIterator[Any]:
        await self._session(session_id)
        modes = [iterm2.PromptMonitor.Mode.COMMAND_START, iterm2.PromptMonitor.Mode.COMMAND_END]
        try:
            monitor = iterm2.PromptMonitor(self._connection, session_id, modes)
            entered = await monitor.__aenter__()
        except Exception:  # prompt monitoring unsupported: fall back to polling
            yield _NoEvents()
            return
        try:
            yield _Events(entered)
        finally:
            await monitor.__aexit__(None, None, None)
