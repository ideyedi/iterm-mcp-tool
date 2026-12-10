"""Guards that decide whether text may be typed into a session.

Every check is a pure function of the text, the session context and the
policy, so front ends and tests can call them without a terminal.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Literal

from .models import SessionInfo

Verdict = Literal["allow", "confirm", "deny"]

DEFAULT_POLICY_PATH = Path("~/.config/iterm-mcp-tool/policy.toml").expanduser()

SHELLS = {"zsh", "bash", "fish", "sh", "dash", "ksh", "tcsh", "login", "nu", "pwsh"}


@dataclass
class Decision:
    verdict: Verdict
    reason: str = ""

    @property
    def allowed(self) -> bool:
        return self.verdict == "allow"


ALLOW = Decision("allow")


@dataclass
class Policy:
    # Sessions this tool did not open are read-only unless this is on.
    write_unowned: bool = False
    # Reading sessions this tool did not open.
    read_unowned: bool = True
    # Never typed. Deleting files is left to the user.
    deny_patterns: list[str] = field(
        default_factory=lambda: [
            r"(^|[;&|(]\s*|\b(sudo|xargs|exec|command)\s+(-\S+\s+)*)(rm|rmdir|unlink|shred)\b",
            r"\bfind\b.*\s-(delete|exec\s+rm)\b",
            r"\bgit\s+clean\b",
            r"\bmkfs(\.\w+)?\b",
            r"\bdd\s+.*\bof=/dev/",
            r":\(\)\s*\{.*\};\s*:",
        ]
    )
    # Typed only after the user confirms.
    confirm_patterns: list[str] = field(
        default_factory=lambda: [
            r"\bterraform\s+(apply|destroy|import|state\s+(rm|mv|push))\b",
            r"\b(kubectl|k)\s+.*\b(delete|drain|cordon|replace|scale|rollout\s+(restart|undo))\b",
            r"\bhelm\s+(install|upgrade|uninstall|rollback|delete)\b",
            r"\bgit\s+push\b.*(--force|-f\b)",
            r"\baws\s+\S+\s+(delete|terminate|remove|put|update|modify|create)[\w-]*",
            r"\bsudo\b",
        ]
    )
    # A match in the command or in the session context needs confirmation.
    protected_patterns: list[str] = field(
        default_factory=lambda: [r"(?i)(?<![a-z])prod(?![a-z])|production"]
    )
    # Commands that only read run without confirmation, protected target or not.
    # Every part of a pipeline or && chain has to match, after leading VAR=value words.
    read_only_patterns: list[str] = field(
        default_factory=lambda: [
            r"^(ls|cat|head|tail|less|grep|rg|find|pwd|cd|echo|which|whoami|date|env|printenv|df|du|ps|top|wc|stat|file|tree)\b",
            r"^(sort|uniq|cut|tr|jq|yq|awk|column|true|sleep|clear|history|type|id|hostname|uname)\b",
            r"^sed\b(?!.*\s-i)",
            r"^(export|unset)\s+\w+(=\S*)?$",
            r"^git\s+(status|log|diff|show|branch|fetch|remote|rev-parse|ls-files)\b",
            r"^(kubectl|k)\s+(--?[\w-]+(=\S+|\s+[^-\s]\S*)?\s+)*(get|describe|logs|top|explain|version|api-resources|diff|auth\s+can-i|config\s+(get-contexts|current-context|view|use-context))\b",
            r"^(kubectx|kubens)\b",
            r"^k9s\b.*--readonly\b",
            r"^helm\s+(--?[\w-]+(=\S+|\s+[^-\s]\S*)?\s+)*(list|ls|status|get|history|template|show|diff|version)\b",
            r"^terraform\s+(-chdir=\S+\s+)?(plan|show|validate|fmt|version|providers|output|state\s+(list|show))\b",
            r"^terraform\s+(-chdir=\S+\s+)?init\b(?!.*-migrate-state)",
            r"^aws\s+(--?[\w-]+(=\S+|\s+[^-\s]\S*)?\s+)*[\w-]+\s+(describe|list|get)[\w-]*",
            r"^aws\s+(--?[\w-]+(=\S+|\s+[^-\s]\S*)?\s+)*(sso\s+(login|logout)|configure\s+list|s3\s+ls)\b",
        ]
    )
    # What to do with an answer to a yes/no approval prompt.
    approval_prompts: Verdict = "confirm"
    # When the client cannot show a confirmation: "ask_tool" has the caller repeat the text
    # through approve, a call the client shows to the user; "type_only" leaves the text
    # typed for the user to submit with Enter; "deny" refuses.
    unconfirmed: Literal["ask_tool", "type_only", "deny"] = "ask_tool"
    approval_prompt_patterns: list[str] = field(
        default_factory=lambda: [
            r"Enter a value:\s*$",
            r"Only 'yes' will be accepted",
            r"(?i)\(yes/no(/\[fingerprint\])?\)\??\s*$",
            r"(?i)[\[(]\s*y(es)?\s*/\s*n(o)?\s*[\])]\s*[:?]?\s*$",
            r"(?i)\b(are you sure|do you want to (continue|proceed|perform)|proceed\?|continue\?)",
        ]
    )
    # Nothing is ever typed at these.
    secret_prompt_patterns: list[str] = field(
        default_factory=lambda: [
            r"(?i)\b(pass(word|phrase)|passcode|secret|token|pin|otp|mfa code|verification code)\b[^\n]{0,40}:\s*$",
        ]
    )
    # A stalled command whose last line matches is reported as waiting.
    input_prompt_patterns: list[str] = field(
        default_factory=lambda: [r"[:?>]\s*$", r"(?i)press (any key|enter|return)"]
    )
    # Session context reported with results and matched by protected_patterns.
    context_vars: list[str] = field(
        default_factory=lambda: ["kube_context", "aws_profile", "git_branch"]
    )

    # Set in every session this tool opens, so commands print instead of opening a pager.
    session_env: dict[str, str] = field(
        default_factory=lambda: {
            "PAGER": "cat",
            "GIT_PAGER": "cat",
            "MANPAGER": "cat",
            "AWS_PAGER": "",
            "SYSTEMD_PAGER": "",
        }
    )
    # A command that still ends up in one of these is read and the pager is closed with q.
    pagers: list[str] = field(default_factory=lambda: ["less", "more", "most"])
    quit_pagers: bool = True
    # Audit log: size at which it rotates, rotated files kept, days entries are kept (0 = no limit).
    audit_max_mb: float = 5
    audit_keep_files: int = 3
    audit_keep_days: int = 30
    # How tabs are marked per client: [looks.<part of the client name>] label, color = [r, g, b], icon.
    looks: dict[str, dict] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path | None = None) -> Policy:
        path = path or DEFAULT_POLICY_PATH
        if not path.is_file():
            return cls()
        data = tomllib.loads(path.read_text())
        known = {f.name for f in fields(cls)}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown policy keys in {path}: {sorted(unknown)}")
        return cls(**data)

    # -- helpers ---------------------------------------------------------

    def context_of(self, info: SessionInfo) -> dict[str, str]:
        ctx = {"cwd": info.cwd, "hostname": info.hostname, "job": info.job}
        for name in self.context_vars:
            if info.user_vars.get(name):
                ctx[name] = info.user_vars[name]
        return {k: v for k, v in ctx.items() if v}

    @staticmethod
    def _first(patterns: list[str], text: str) -> str | None:
        for pattern in patterns:
            if re.search(pattern, text, re.M):
                return pattern
        return None

    def at_shell(self, info: SessionInfo) -> bool:
        return info.job.lstrip("-") in SHELLS

    def _reads_only(self, command: str) -> bool:
        if re.search(r"\$\(|`", command):  # a substitution can run anything
            return False
        parts = [part for part in re.split(r"\s*(?:&&|\|\||;|\|)\s*", command.strip()) if part]
        for part in parts:
            if re.search(r">(?!&|\s*/dev/null)", part):  # writes a file
                return False
            bare = re.sub(r"^(\w+=\S*\s+)+", "", part)
            if not self._first(self.read_only_patterns, bare):
                return False
        return bool(parts)

    # -- checks ----------------------------------------------------------

    def check_write(self, info: SessionInfo) -> Decision:
        if info.owned or self.write_unowned:
            return ALLOW
        if info.owner:
            return Decision(
                "deny",
                f"this session was opened by another client ({info.owner}), so it is read-only here; "
                "open a session and use that one",
            )
        return Decision(
            "deny",
            "this session was not opened by this tool, so it is read-only; "
            "open a session and use that one",
        )

    def check_read(self, info: SessionInfo) -> Decision:
        if info.owned or self.read_unowned:
            return ALLOW
        return Decision("deny", "reading sessions this tool did not open is disabled by policy")

    def check_command(self, command: str, info: SessionInfo) -> Decision:
        if self._first(self.deny_patterns, command):
            return Decision("deny", "the command matches a denied pattern")
        if self._first(self.confirm_patterns, command):
            return Decision("confirm", "the command changes state and needs the user's confirmation")
        if self._reads_only(command):
            return ALLOW
        if self._first(self.protected_patterns, command):
            return Decision("confirm", "the command names a protected target")
        for key, value in self.context_of(info).items():
            if key != "job" and self._first(self.protected_patterns, value):
                return Decision("confirm", f"the session's {key} ({value}) is a protected target")
        return ALLOW

    def check_input(self, text: str, screen_tail: str, info: SessionInfo) -> Decision:
        """Check text typed into a running program, given the lines above the cursor."""
        last = _last_line(screen_tail)
        if self._first(self.secret_prompt_patterns, last):
            return Decision("deny", "the session is asking for a secret; the user must type it")
        if self._first(self.approval_prompt_patterns, screen_tail[-600:]):
            if self.approval_prompts != "allow":
                return Decision(
                    self.approval_prompts,
                    "the session is waiting at an approval prompt, which only the user can approve",
                )
        if self.at_shell(info):
            return self.check_command(text, info)
        return ALLOW

    def waiting_for_input(self, screen_tail: str) -> bool:
        last = _last_line(screen_tail)
        return bool(
            self._first(self.secret_prompt_patterns, last)
            or self._first(self.approval_prompt_patterns, screen_tail[-600:])
            or self._first(self.input_prompt_patterns, last)
        )


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
