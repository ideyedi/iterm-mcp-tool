"""Small state kept outside the terminal: sessions opened here and by which client, read cursors, audit log.

State lives in files so a later front end that starts a new process per call
(a CLI) sees the same ownership and cursors as a long-lived server.
"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .redact import redact

# ITERM_MCP_STATE_DIR moves it, for tests that must not touch the real tabs' records.
DEFAULT_STATE_DIR = Path(os.environ.get("ITERM_MCP_STATE_DIR") or "~/.local/state/iterm-mcp-tool").expanduser()
# audit.jsonl is renamed to audit.jsonl.1 (older ones shift up) once it passes this size.
AUDIT_MAX_BYTES = 5 * 1024 * 1024
AUDIT_KEEP = 3
# Entries older than this many days are removed; 0 keeps them until rotation drops the file.
AUDIT_KEEP_DAYS = 30
TS_FORMAT = "%Y-%m-%dT%H:%M:%S%z"


class StateStore:
    def __init__(
        self,
        state_dir: Path | None = None,
        audit_max_bytes: int = AUDIT_MAX_BYTES,
        audit_keep: int = AUDIT_KEEP,
        audit_keep_days: int = AUDIT_KEEP_DAYS,
    ) -> None:
        self.audit_keep_days = audit_keep_days
        self.audit_max_bytes = audit_max_bytes
        self.audit_keep = audit_keep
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

    def title(self, session_id: str) -> str:
        return str(self._load().get(session_id, {}).get("title", ""))

    def set_owned(
        self, session_id: str, owner: str = "", title: str = "", holder: dict[str, Any] | None = None
    ) -> None:
        """holder: the server process that opened it (pid, start time). Tabs opened by a
        short-lived process such as the CLI have none and are never tidied away."""
        data = self._load()
        record = data.setdefault(session_id, {})
        record.update(owned=True, owner=owner, title=title)
        if holder:
            record["holder"] = holder
        self._save(data)

    def records(self) -> dict[str, dict[str, Any]]:
        return self._load()

    def set_last_exit(self, session_id: str, code: int | None) -> None:
        data = self._load()
        data.setdefault(session_id, {})["last_exit"] = code
        self._save(data)

    def save_log(self, session_id: str, title: str, lines: list[str]) -> Path:
        """Keep a closed tab's text: redacted, readable only by the user, expired with the audit log."""
        logs = self.dir / "logs"
        logs.mkdir(mode=0o700, exist_ok=True)
        self._expire_logs(logs)
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", title).strip("-")[:40] or "session"
        path = logs / f"{time.strftime('%Y%m%d-%H%M%S')}-{slug}-{session_id[:8]}.log"
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(redact("\n".join(lines)) + "\n")
        return path

    def _expire_logs(self, logs: Path) -> None:
        if self.audit_keep_days <= 0:
            return
        cutoff = time.time() - self.audit_keep_days * 86400
        for file in logs.glob("*.log"):
            try:
                if file.stat().st_mtime < cutoff:
                    file.unlink()
            except OSError:
                pass

    def pending(self, session_id: str) -> dict[str, Any] | None:
        """Text typed for the user to submit: the line it is on and the text."""
        return self._load().get(session_id, {}).get("pending")

    def set_pending(self, session_id: str, pending: dict[str, Any] | None) -> None:
        data = self._load()
        data.setdefault(session_id, {})["pending"] = pending
        self._save(data)

    def request(self, session_id: str) -> dict[str, Any] | None:
        """The action that waits for an approve call: action, text, args, ts."""
        return self._load().get(session_id, {}).get("request")

    def set_request(self, session_id: str, request: dict[str, Any] | None) -> None:
        data = self._load()
        data.setdefault(session_id, {})["request"] = request
        self._save(data)

    def partial(self, session_id: str) -> str | None:
        """Text sent without Enter that is still on the input line."""
        return self._load().get(session_id, {}).get("partial")

    def set_partial(self, session_id: str, text: str | None) -> None:
        data = self._load()
        if data.get(session_id, {}).get("partial") == text:
            return
        data.setdefault(session_id, {})["partial"] = text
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
        entry = {"ts": time.strftime(TS_FORMAT), "action": action, "session_id": session_id}
        for key, value in fields.items():
            entry[key] = redact(value) if isinstance(value, str) else value
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        path = self.dir / "audit.jsonl"
        self._expire(path)
        self._rotate(path, len(line.encode()))
        with path.open("a") as fh:
            fh.write(line)

    def _expire(self, path: Path) -> None:
        """Once a day, drop entries older than audit_keep_days from the log and its rotated files."""
        if self.audit_keep_days <= 0:
            return
        marker = self.dir / "audit.expired"
        try:
            if marker.exists() and time.time() - marker.stat().st_mtime < 86400:
                return
            marker.touch()
            cutoff = datetime.now().astimezone() - timedelta(days=self.audit_keep_days)
            for file in self.dir.glob(f"{path.name}*"):
                lines = file.read_text().splitlines(keepends=True)
                kept = [line for line in lines if not _older(line, cutoff)]
                if not kept and file != path:
                    file.unlink()
                elif len(kept) != len(lines):
                    tmp = file.with_name(file.name + ".tmp")
                    tmp.write_text("".join(kept))
                    os.replace(tmp, file)
        except OSError:  # housekeeping must not block the entry being written
            pass

    def _rotate(self, path: Path, incoming: int) -> None:
        try:
            if path.stat().st_size + incoming <= self.audit_max_bytes:
                return
            # Oldest first, so each rename lands on a free name; the last one is dropped.
            for n in range(self.audit_keep, 0, -1):
                older = path.with_name(f"{path.name}.{n}")
                newer = path if n == 1 else path.with_name(f"{path.name}.{n - 1}")
                if newer.exists():
                    os.replace(newer, older)
            if self.audit_keep < 1:
                path.unlink(missing_ok=True)
        except OSError:  # another process rotated first, or the file is not there yet
            pass


def _older(line: str, cutoff: datetime) -> bool:
    try:
        return datetime.strptime(json.loads(line)["ts"], TS_FORMAT) < cutoff
    except (ValueError, KeyError, TypeError):  # keep what cannot be dated
        return False
