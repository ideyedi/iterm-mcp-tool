"""Which server process opened a tab, so a tab can be tidied once that process is gone."""

from __future__ import annotations

import os
import subprocess


def _started(pid: int) -> str:
    """The process's start time as ps reports it; "" when there is no such process."""
    try:
        out = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            # Fixed, so servers started from shells with other locales or time zones agree.
            env={**os.environ, "LC_ALL": "C", "LANG": "C", "TZ": "UTC"},
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return " ".join(out.stdout.split())


def current() -> dict[str, object]:
    pid = os.getpid()
    return {"pid": pid, "started": _started(pid)}


def alive(holder: dict[str, object]) -> bool:
    """True while that very process runs. A reused pid has another start time.
    When the start time cannot be read the process is taken as alive."""
    pid = holder.get("pid")
    if not isinstance(pid, int) or not holder.get("started"):
        return True
    started = _started(pid)
    if not started:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except OSError:
            return True
        return True  # ps failed but the pid exists: do not guess
    return started == holder.get("started")
