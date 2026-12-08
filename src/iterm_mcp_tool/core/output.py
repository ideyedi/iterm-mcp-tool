"""Shape terminal output so it stays small."""

from __future__ import annotations

import re


def filter_lines(lines: list[str], pattern: str | None) -> list[str]:
    if not pattern:
        return lines
    rx = re.compile(pattern)
    return [line for line in lines if rx.search(line)]


def clip(lines: list[str], max_lines: int) -> tuple[list[str], bool]:
    """Keep the head and the tail; the tail gets the larger share."""
    if max_lines <= 0 or len(lines) <= max_lines:
        return lines, False
    head = max(1, max_lines // 4)
    tail = max_lines - head
    omitted = len(lines) - head - tail
    return [*lines[:head], f"... [{omitted} lines omitted] ...", *lines[-tail:]], True


def strip_trailing_blank(lines: list[str]) -> list[str]:
    end = len(lines)
    while end and not lines[end - 1].strip():
        end -= 1
    return lines[:end]
