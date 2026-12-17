"""Guards that decide whether text may be typed into a session.

Every check is a pure function of the text, the session context and the
policy, so front ends and tests can call them without a terminal.
"""

from __future__ import annotations

import re
import shlex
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
    # Never typed, approved or not. Deleting files is left to the user. Matched against the
    # command as typed and with quotes and escapes removed, so r''m and \rm read as rm.
    deny_patterns: list[str] = field(
        default_factory=lambda: [
            # The program in command position or behind a wrapper (xargs, nohup, ...), any path.
            r"(^|[\s;&|(){}`])(\S*/)?(rm|rmdir|unlink|shred|srm)(?=$|[\s;&|)}`])",
            r"\bfind\b.*\s-(delete|(exec|execdir|ok|okdir)\s+(\S*/)?(rm|rmdir|unlink|shred)\b)",
            r"\bgit((\s+-\S+)(\s+[^-\s]\S*)?)*\s+clean\b",
            r"\bs3\s+rb\b|\bs3\s+sync\b.*\s--delete\b",
            r"\b(shutil\.rmtree|os\.(remove|unlink|rmdir|removedirs)|fs\.(rm|unlink|rmdir)(Sync)?|rimraf|FileUtils\.rm\w*)\b",
            r"\bmkfs(\.\w+)?\b",
            r"\bdd\s+.*\bof=/dev/",
            r":\(\)\s*\{.*\};\s*:",
        ]
    )
    # Typed only after the user confirms. Matched against each command of a chain with quotes
    # removed; global options may come before the subcommand.
    confirm_patterns: list[str] = field(
        default_factory=lambda: [
            r"^terraform(\s+-\S+)*\s+(apply|destroy|import|taint|untaint|force-unlock|refresh)\b",
            r"^terraform(\s+-\S+)*\s+(state\s+(rm|mv|push|replace-provider)|workspace\s+(new|delete|select))\b",
            r"^(kubectl|k)((\s+-\S+)(\s+[^-\s]\S*)?)*\s+(delete|drain|cordon|uncordon|replace|scale|autoscale|rollout|apply|create|patch|edit|label|annotate|set|run|expose|exec|attach|cp|taint|debug|port-forward|certificate|plugin)\b",
            r"^helm((\s+-\S+)(\s+[^-\s]\S*)?)*\s+(install|upgrade|uninstall|delete|rollback|plugin|repo)\b",
            r"^git\b.*\bpush\b.*(\s(-f|--force\S*|-d|--delete|--mirror|--prune)\b|\s\+\S|\s:\S)",
            r"^aws((\s+-\S+)(\s+[^-\s]\S*)?)*\s+[\w-]+\s+(delete|terminate|remove|put|update|modify|create|attach|detach|associate|disassociate|run|start|stop|reboot|restore|revoke|authorize|deregister|register|disable|enable|import|replace|reset|set|tag|untag|cancel|copy|invoke|send|publish|execute)[\w-]*",
            r"^aws((\s+-\S+)(\s+[^-\s]\S*)?)*\s+s3\s+(cp|mv|sync|mb)\b|^aws\b.*\bs3api\s+(put|delete|copy|create)",
            r"^(sudo|doas|su)\b",
        ]
    )
    # A match in the command or in the session context needs confirmation.
    protected_patterns: list[str] = field(
        default_factory=lambda: [r"(?i)(?<![a-z])prod(?![a-z])|production"]
    )
    # Commands that only read run without confirmation, protected target or not. Every command
    # of a chain has to match, with quotes removed and the program named without its path.
    # A command that expands words at run time ($, backticks, <( )), groups commands, runs in
    # the background or redirects into a file is never read-only.
    read_only_patterns: list[str] = field(
        default_factory=lambda: [
            r"^(ls|cat|head|tail|grep|egrep|fgrep|rg|find|pwd|cd|echo|which|whoami|date|df|du|ps|wc|stat|file|tree|basename|dirname|realpath)\b",
            r"^(sort|cut|tr|jq|yq|awk|sed|column|true|sleep|clear|history|type|id|hostname|uname)\b",
            r"^printenv\s+\w+$",
            r"^export\s+(AWS_PROFILE|AWS_REGION|AWS_DEFAULT_REGION|LANG|TZ)=\S*$",
            r"^git\s+(status|log|diff|show|rev-parse|ls-files|blame|shortlog|describe)\b",
            r"^git\s+branch(\s+(-a|-r|-v|-vv|--list|--show-current|--merged|--no-merged))*$",
            r"^git\s+remote(\s+(-v|show\s+\S+|get-url\s+\S+))?$",
            r"^(kubectl|k)((\s+(--context|--namespace|-n|--cluster|--user|--request-timeout)(=|\s+)\S+)|\s+(-A|--all-namespaces))*\s+(get|describe|logs|top|explain|version|api-resources|api-versions|cluster-info|auth\s+can-i|config\s+(get-contexts|current-context|use-context|view))\b",
            r"^(kubectx|kubens)(\s+(-c|--current|[A-Za-z0-9][\w:./@-]*))?$",
            r"^k9s\b.*\s--readonly\b",
            r"^helm((\s+(--kube-context|--namespace|-n)(=|\s+)\S+)|\s+(-A|--all-namespaces))*\s+(list|ls|status|get|history|template|show|version|search)\b",
            r"^terraform(\s+-chdir=\S+)?\s+(plan|show|validate|fmt|version|providers|output|graph|state\s+(list|show))\b",
            r"^terraform(\s+-chdir=\S+)?\s+init\b",
            r"^aws((\s+(--profile|--region|--output|--query)(=|\s+)\S+)|\s+(--no-cli-pager|--no-paginate))*\s+([\w-]+\s+(describe|list|get)[\w-]*|sso\s+(login|logout)|configure\s+list(-profiles)?|s3\s+ls|sts\s+get-caller-identity)\b",
        ]
    )
    # Reads whose output is a secret: they need confirmation, read-only or not, so the
    # agent does not pull credentials into its context on its own.
    secret_read_patterns: list[str] = field(
        default_factory=lambda: [
            r"\bget-secret-value\b|\bget-login-password\b|\bget-authorization-token\b",
            r"\bssm\b.*\bget-parameters?(-by-path)?\b.*(--with-decryption|--cli-input)",
            r"\bconfigure\s+(get|export-credentials)\b|\bsts\s+(assume-role\S*|get-session-token|get-federation-token)\b",
            r"(?i)^(kubectl|k)\b(?=.*\bsecrets?\b)(?=.*(\s-o|--output|--template))",
            r"(?i)^(kubectl|k)\b.*\bconfig\s+view\b.*--raw",
            r"^terraform\b.*\s(output\b.*\s-(raw|json)|show\b.*\s-json|state\s+pull)\b",
            r"(\.aws/|\.kube/|\.ssh/|\.docker/config|\.netrc|\.pgpass|\.git-credentials|\.env\b|\.pem\b|\.key\b|id_(rsa|ed25519|ecdsa|dsa))",
            r"\bvault\s+(kv\s+get|read)\b",
            r"^(env|printenv|set|export|declare\s+-x)$",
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
    # Tabs this server opened, when it shuts down (the client session ended): "idle_only" closes
    # those at a prompt with nothing pending, after saving their text to the state logs folder;
    # "keep_failed" also keeps tabs whose last command failed; "never" leaves them all.
    close_on_exit: Literal["idle_only", "keep_failed", "never"] = "idle_only"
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

    def _reads_only(self, parts: list[Part]) -> bool:
        for part in parts:
            if not part.plain or not part.words:
                return False
            if self._first(RUNS_OR_WRITES, part.text) or not self._first(self.read_only_patterns, part.text):
                return False
        return bool(parts)

    def _protected_context(self, info: SessionInfo) -> Decision | None:
        for key, value in self.context_of(info).items():
            if key != "job" and self._first(self.protected_patterns, value):
                return Decision("confirm", f"the session's {key} ({value}) is a protected target")
        return None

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
        if CONTROL.search(command):
            return Decision(
                "deny",
                "the command holds a line break, tab or control character; send one command per call, "
                "and keys with send_key",
            )
        parts = split_commands(command)
        if parts is None:
            return Decision("deny", "the command has unbalanced quotes")
        if any(p.history for p in parts):
            return Decision(
                "deny", "history expansion (!, ^old^new, r, fc) re-runs earlier commands the guard never saw"
            )
        if any(re.match(r"([A-Za-z_]\w*=\S*\s+)*['\"]?[$`]", p.raw) for p in parts):
            return Decision("deny", "the program name is built at run time, so the guard cannot tell what runs")
        unquoted = " ; ".join(p.text for p in parts)
        if self._first(self.deny_patterns, _for_deny(command)) or self._first(
            self.deny_patterns, _for_deny(unquoted)
        ):
            return Decision("deny", "the command matches a denied pattern (deleting files is left to the user)")
        if any(p.expands for p in parts) and re.search(r"(?i)rm|unlink|shred|delete|clean", command):
            return Decision("confirm", "the command builds words at run time near a deleting word")
        for part in parts:
            if self._first(self.confirm_patterns, part.text):
                return Decision("confirm", "the command changes state and needs the user's confirmation")
        for part in parts:
            if self._first(self.secret_read_patterns, part.text):
                return Decision("confirm", "the command prints secrets and needs the user's confirmation")
        if self._reads_only(parts):
            return ALLOW
        if self._first(self.protected_patterns, command) or self._first(self.protected_patterns, unquoted):
            return Decision("confirm", "the command names a protected target")
        return self._protected_context(info) or ALLOW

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
        if CONTROL.search(text):
            return Decision("deny", "the text holds a line break, tab or control character; send keys with send_key")
        # A REPL, an editor or a pager can run commands too, so the same words are guarded there.
        if self._first(self.deny_patterns, _for_deny(text)):
            return Decision("deny", "the text matches a denied pattern (deleting files is left to the user)")
        if self._first(CODE_EXEC, text):
            return Decision("confirm", "the text runs a command from inside the program")
        if self._first(self.protected_patterns, text):
            return Decision("confirm", "the text names a protected target")
        protected = self._protected_context(info)
        if protected:
            return Decision("confirm", f"{protected.reason}; typing into a program there needs confirmation")
        if not info.alternate_screen and not self.waiting_for_input(screen_tail):
            return Decision(
                "confirm",
                "the program is not waiting for input; typed-ahead text could answer a prompt that has not appeared yet",
            )
        return ALLOW

    def waiting_for_input(self, screen_tail: str) -> bool:
        last = _last_line(screen_tail)
        return bool(
            self._first(self.secret_prompt_patterns, last)
            or self._first(self.approval_prompt_patterns, screen_tail[-600:])
            or self._first(self.input_prompt_patterns, last)
        )


# Line breaks would submit more than one command; tabs complete words; others act as keys.
CONTROL = re.compile(r"[\x00-\x1f\x7f]")

# Read-only programs that can still run other programs or write files with these options.
RUNS_OR_WRITES = [
    r"^find\b.*\s-(exec|execdir|ok|okdir|delete|fprint\w*|fls)\b",
    r"^awk\b.*(\s-f\b|--file|\bsystem\s*\(|\bgetline\b|>|\|)",
    r"^sed\b.*(\s-[a-zA-Z]*[iI]|--in-place|(^|[^A-Za-z])[wWe]($|[^A-Za-z]))",
    r"^(sort|tree)\b.*(\s-o\b|--output)",
    r"^yq\b.*(\s-i\b|--inplace)",
    r"^rg\b.*--pre\b",
    r"^git\b.*(--output|--ext-diff|--textconv)",
    r"^helm\b.*--post-renderer",
    r"^terraform\b.*\s-(force-copy|migrate-state|from-module|plugin-dir)\b",
    r"^aws\b.*--cli-input",
    r"--kubeconfig|--exec-command",
]

# Ways to run a command from inside a REPL, an editor or a pager.
CODE_EXEC = [
    r"\b(os\.system|os\.popen|os\.exec\w*|subprocess|pty\.spawn|child_process|execSync|spawnSync|Runtime\.getRuntime)\b",
    r"\b(system|exec|eval|popen)\s*\(",
    r"^\s*:\s*!|^\s*!",  # vim :!cmd, less !cmd
    r"`",
]

# Variables that may prefix a read-only command; others (PATH, KUBECONFIG, GIT_*) change
# what the program runs.
SAFE_PREFIX_VARS = {
    "AWS_PROFILE",
    "AWS_REGION",
    "AWS_DEFAULT_REGION",
    "AWS_PAGER",
    "LANG",
    "LC_ALL",
    "TZ",
    "NO_COLOR",
    "TERM",
    "COLUMNS",
}

# Redirections that do not write a file.
HARMLESS_REDIRECTS = {"2>&1", "1>&2", ">&2", ">/dev/null", "1>/dev/null", "2>/dev/null", "&>/dev/null"}


@dataclass
class Part:
    """One command of a chain."""

    raw: str
    # Words with quotes and escapes removed, leading VAR=value words dropped, program by name.
    words: list[str]
    # Nothing in it runs or writes beyond the program itself.
    plain: bool
    # $, backticks or process substitution: words are built at run time.
    expands: bool
    history: bool

    @property
    def text(self) -> str:
        return " ".join(self.words)


def split_commands(command: str) -> list[Part] | None:
    """Split on unquoted ; | & && || and describe each command; None if quotes do not close."""
    chunks: list[tuple[str, set[str]]] = []
    cur: list[str] = []
    found: set[str] = set()
    quote = ""
    i, n = 0, len(command)
    while i < n:
        c = command[i]
        nxt = command[i + 1 : i + 2]
        if quote == "'":
            if c == "'":
                quote = ""
            cur.append(c)
            i += 1
            continue
        if c == "\\":
            cur.append(command[i : i + 2])
            i += 2
            continue
        if quote == '"':
            if c == '"':
                quote = ""
            elif c in "$`":
                found.add("expands")
            elif c == "!":
                found.add("history")
            cur.append(c)
            i += 1
            continue
        if c in "'\"":
            quote = c
        elif c in "$`":
            found.add("expands")
        elif c == "!" and nxt and nxt not in "=" and not nxt.isspace():
            found.add("history")
        elif c in "(){}":
            found.add("group")
        elif c == "<":
            found.add("expands" if nxt == "(" else "input")
        elif c == "&" and (nxt == ">" or (cur and cur[-1].endswith(">"))):
            pass  # part of a redirection: &> or >&
        elif c in ";|&":
            j = i
            while j < n and command[j] in ";|&":
                j += 1
            if command[i:j] == "&":
                found.add("background")
            chunks.append(("".join(cur), found))
            cur, found = [], set()
            i = j
            continue
        cur.append(c)
        i += 1
    if quote:
        return None
    chunks.append(("".join(cur), found))
    parts = []
    for raw, flags in chunks:
        raw = raw.strip()
        if not raw:
            continue
        try:
            words = shlex.split(raw)
        except ValueError:
            return None
        plain = not (flags & {"expands", "group", "background", "input"})
        while words and re.match(r"^[A-Za-z_]\w*=", words[0]):
            plain = plain and words[0].split("=", 1)[0] in SAFE_PREFIX_VARS
            words = words[1:]
        redirects = re.findall(r"[\d&]*>&?\s*\S*", _unquoted(raw))
        if any(re.sub(r"\s+", "", r) not in HARMLESS_REDIRECTS for r in redirects):
            plain = False
        words = [w for w in words if w not in HARMLESS_REDIRECTS]
        if words and "/" in words[0]:
            words[0] = words[0].rsplit("/", 1)[1]
        history = "history" in flags or bool(words and words[0] in ("r", "fc")) or raw.startswith("^")
        parts.append(Part(raw, words, plain, "expands" in flags, history))
    return parts


def _unquoted(text: str) -> str:
    """The text with quoted spans blanked out, for finding shell operators."""
    return re.sub(r"'[^']*'|\"(\\.|[^\"\\])*\"", "''", text)


def _for_deny(text: str) -> str:
    """Quotes and escapes removed so r''m and \\rm read as rm. Forgetting a resource in a
    Terraform state does not delete anything, so that subcommand is not read as rm."""
    text = re.sub(r"[\\'\"]", "", text)
    return re.sub(r"\bstate\s+rm\b", "state forget", text)


def _last_line(text: str) -> str:
    lines = [line for line in text.splitlines() if line.strip()]
    return lines[-1] if lines else ""
