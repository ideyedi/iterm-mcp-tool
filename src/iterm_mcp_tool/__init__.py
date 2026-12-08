"""Guarded terminal control for agents: a core library and an MCP server over it."""

from .core import Policy, StateStore, TerminalService

__all__ = ["Policy", "StateStore", "TerminalService", "build_service"]


def build_service(**overrides):
    """A service wired to iTerm2 with the user's policy file."""
    from .core.iterm_backend import ITermBackend

    policy = overrides.pop("policy", None) or Policy.load()
    return TerminalService(backend=ITermBackend(policy.context_vars), policy=policy, **overrides)
