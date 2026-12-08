"""How a session opened for a client is marked, so the user can tell whose tab it is."""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

Rgb = tuple[int, int, int]

NEUTRAL: Rgb = (128, 128, 128)
# Default tab icons drawn by tools/make_icons.py: the client's colour with two letters.
ASSETS = Path(__file__).parent.parent / "assets"


@dataclass(frozen=True)
class Look:
    label: str
    color: Rgb = NEUTRAL
    # Path to an image shown as the tab icon; empty leaves the icon alone, as does icon = "" in an override.
    icon: str = ""


# Matched as a substring of the client's lower-cased name, first match wins.
KNOWN: dict[str, Look] = {
    "claude": Look("Claude", (217, 119, 87)),  # #D97757 terracotta
    "gemini": Look("Gemini", (71, 150, 227)),  # #4796E3 blue end of the gradient
    "codex": Look("Codex", (16, 163, 127)),  # #10A37F OpenAI green
    "grok": Look("Grok", (0, 0, 0)),  # black
    "cursor": Look("Cursor", (247, 247, 244)),  # #F7F7F4 off-white
}


def look_for(client: str, overrides: dict[str, dict[str, Any]] | None = None) -> Look:
    """The look for a client name; overrides (same substring keys) are tried first."""
    name = client.lower()
    for key, values in (overrides or {}).items():
        if key.lower() in name:
            base = _known(name) or Look(client or "Agent")
            unknown = set(values) - {"label", "color", "icon"}
            if unknown:
                raise ValueError(f"unknown look keys for {key!r}: {sorted(unknown)}")
            color = tuple(values["color"]) if "color" in values else base.color
            if len(color) != 3 or not all(isinstance(c, int) and 0 <= c <= 255 for c in color):
                raise ValueError(f"look color for {key!r} must be three ints from 0 to 255")
            return Look(str(values.get("label", base.label)), color, str(values.get("icon", base.icon)))
    return _known(name) or Look(client or "Agent")


def _known(name: str) -> Look | None:
    for key, look in KNOWN.items():
        if key in name:
            icon = ASSETS / f"{key}.png"
            return replace(look, icon=str(icon)) if icon.is_file() else look
    return None
