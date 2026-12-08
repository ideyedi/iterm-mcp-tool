"""Small state kept outside the terminal: sessions opened here and by which client, read cursors, audit log.

State lives in files so a later front end that starts a new process per call
(a CLI) sees the same ownership and cursors as a long-lived server.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

from .redact import redact

DEFAULT_STATE_DIR = Path("~/.local/state/iterm-mcp-tool").expanduser()


class StateStore:
    def __init__(self, state_dir: Path | None = None) -> None:
        self.dir = state_dir or DEFAULT_STATE_DIR
        self.dir.mkdir(parents=True, exist_ok=True)
        self._path = self.dir / "sessions.json"

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            return json.loads(self._path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        tmp = self._path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, self._path)

    def owner(self, session_id: str) -> str | None:
        """The client that opened the session, "" when it was not recorded, None when not opened here."""
        record = self._load().get(session_id, {})
        return str(record.get("owner", "")) if record.get("owned") else None

    def set_owned(self, session_id: str, owner: str = "") -> None:
        data = self._load()
        data.setdefault(session_id, {}).update(owned=True, owner=owner)
        self._save(data)

    def forget(self, session_id: str) -> None:
        data = self._load()
        if data.pop(session_id, None) is not None:
            self._save(data)

    def cursor(self, session_id: str) -> int | None:
        return self._load().get(session_id, {}).get("cursor")

    def set_cursor(self, session_id: str, line: int) -> None:
        data = self._load()
        data.setdefault(session_id, {})["cursor"] = line
        self._save(data)

    def prune(self, live_session_ids: set[str]) -> None:
        data = self._load()
        kept = {k: v for k, v in data.items() if k in live_session_ids}
        if kept != data:
            self._save(kept)

    def audit(self, action: str, session_id: str, **fields: Any) -> None:
        entry = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "action": action, "session_id": session_id}
        for key, value in fields.items():
            entry[key] = redact(value) if isinstance(value, str) else value
        with (self.dir / "audit.jsonl").open("a") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
