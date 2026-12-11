import pytest

from iterm_mcp_tool.core import Policy, StateStore, TerminalService, Timing
from iterm_mcp_tool.core.look import look_for
from iterm_mcp_tool.core.models import Blocked, NeedsApproval

from .fake import FakeBackend, Script

FAST = Timing(poll_s=0.01, settle_s=0.03, stall_s=0.08, integration_grace_s=0.03, after_input_s=0.01)


def make(tmp_path, backend=None, owned=True, confirm=None, **policy):
    backend = backend or FakeBackend()
    store = StateStore(tmp_path)
    if owned:
        store.set_owned("s1")
    kwargs = {"confirm": confirm} if confirm else {}
    return TerminalService(backend, Policy(**policy), store, timing=FAST, **kwargs), backend


async def yes(_message):
    return True


async def no(_message):
    return False


async def cannot_ask(_message):
    return None


async def test_run_returns_exit_code_and_output(tmp_path):
    svc, backend = make(tmp_path)
    backend.scripts["make test"] = Script(["line 1", "FAILED x"], exit_code=2)
    result = await svc.run_command("s1", "make test", timeout_s=1)
    assert (result.status, result.exit_code, result.output) == ("completed", 2, "line 1\nFAILED x")


async def test_run_without_shell_integration_has_no_exit_code(tmp_path):
    svc, backend = make(tmp_path, FakeBackend(integration=False))
    backend.scripts["echo hi"] = Script(["hi"])
    result = await svc.run_command("s1", "echo hi", timeout_s=1)
    assert (result.status, result.exit_code, result.output) == ("completed", None, "hi")


async def test_unowned_session_is_read_only(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    result = await svc.run_command("s1", "ls")
    assert result.status == "blocked" and "read-only" in result.reason
    assert backend.sent == []
    assert (await svc.read_output("s1"))["output"]


async def test_deleting_is_never_typed(tmp_path):
    svc, backend = make(tmp_path, confirm=yes)
    for command in ["rm -rf /", "rm notes.txt", "ls && rm -r build", "sudo rm x", "find . -name '*.log' -delete", "git clean -fd"]:
        result = await svc.run_command("s1", command)
        assert result.status == "blocked", command
    assert backend.sent == []
    assert (await svc.run_command("s1", "terraform state list", timeout_s=1)).status == "completed"


async def test_state_changing_command_needs_confirmation(tmp_path):
    svc, backend = make(tmp_path, confirm=no)
    declined = await svc.run_command("s1", "terraform apply")
    assert declined.status == "blocked" and "declined" in declined.reason and backend.sent == []
    svc, backend = make(tmp_path, confirm=yes)
    assert (await svc.run_command("s1", "terraform apply", timeout_s=1)).status == "completed"


async def test_without_a_way_to_ask_the_command_is_typed_for_the_user(tmp_path):
    svc, backend = make(tmp_path, unconfirmed="type_only")
    result = await svc.run_command("s1", "terraform apply")
    assert result.status == "awaiting_user" and "press Enter" in result.reason
    assert backend.sent == ["terraform apply"]  # no newline: the user submits it
    svc, backend = make(tmp_path, unconfirmed="deny")
    result = await svc.run_command("s1", "terraform apply")
    assert result.status == "blocked" and "cannot ask" in result.reason and backend.sent == []


async def test_without_a_way_to_ask_the_action_waits_for_an_approve_call(tmp_path):
    svc, backend = make(tmp_path)
    backend.scripts["terraform apply"] = Script(["Plan: 1 to add"], asks="  Enter a value: ", job="terraform")
    result = await svc.run_command("s1", "terraform apply", timeout_s=1)
    assert result.status == "needs_approval" and backend.sent == []
    with pytest.raises(Blocked, match="nothing is waiting"):
        await svc.approve("s1", "terraform destroy")
    assert (await svc.approve("s1", "terraform apply")).status == "waiting_for_input"
    with pytest.raises(Blocked, match="nothing is waiting"):  # one approval, one run
        await svc.approve("s1", "terraform apply")
    with pytest.raises(NeedsApproval):
        await svc.send_input("s1", "yes")
    await svc.approve("s1", "yes")
    assert backend.sent == ["terraform apply\n", "yes\n"]
    for command in ["rm -rf build"]:
        assert (await svc.run_command("s1", command)).status == "blocked"  # never offered for approval


async def test_protected_context_guards_writes_but_not_reads(tmp_path):
    backend = FakeBackend(user_vars={"kube_context": "eks-prod-main"})
    svc, backend = make(tmp_path, backend, confirm=no)
    blocked = await svc.run_command("s1", "make deploy")
    assert blocked.status == "blocked" and "kube_context" in blocked.reason
    assert blocked.context["kube_context"] == "eks-prod-main"
    assert (await svc.run_command("s1", "kubectl get pods", timeout_s=1)).status == "completed"


async def test_protected_word_does_not_match_inside_other_words(tmp_path):
    svc, _ = make(tmp_path, confirm=no)
    assert (await svc.run_command("s1", "./build products", timeout_s=1)).status == "completed"
    assert (await svc.run_command("s1", "./deploy shop-prod")).status == "blocked"


async def test_reading_a_protected_target_needs_no_confirmation(tmp_path):
    svc, _ = make(tmp_path, confirm=no)
    for command in [
        "export AWS_PROFILE=shop-prod",
        "aws sso login --profile shop-prod",
        "AWS_PROFILE=shop-prod terraform plan -lock=false | grep -c prod",
        "k9s --context shop-prod --readonly",
        "terraform init -reconfigure && terraform plan -out=prod.tfplan",
        "kubectl --context shop-prod get pods 2>&1 | sort",
        "aws --profile shop-prod --region ap-northeast-2 eks describe-cluster --name shop-prod",
        "terraform -chdir=live/prod plan",
    ]:
        assert (await svc.run_command("s1", command, timeout_s=1)).status == "completed", command
    for command in ["echo x > prod.conf", "echo $(./deploy shop-prod)", "ls prod; ./deploy shop-prod"]:
        assert (await svc.run_command("s1", command)).status == "blocked", command


async def test_approval_prompt_is_answered_only_with_the_users_confirmation(tmp_path):
    svc, backend = make(tmp_path, confirm=yes)
    backend.scripts["terraform apply"] = Script(["Plan: 1 to add"], asks="  Enter a value: ", job="terraform")
    result = await svc.run_command("s1", "terraform apply", timeout_s=1)
    assert result.status == "waiting_for_input" and "Enter a value" in result.output
    svc.confirm = no
    with pytest.raises(Blocked, match="approval prompt.*declined"):
        await svc.send_input("s1", "yes")
    assert backend.sent == ["terraform apply\n"]
    svc.confirm, svc.policy.unconfirmed = cannot_ask, "type_only"
    typed = await svc.send_input("s1", "yes")
    assert typed["status"] == "awaiting_user" and backend.sent[-1] == "yes"
    svc.confirm = yes  # a later approval does not submit what was left for the user
    with pytest.raises(Blocked, match="waiting for the user's Enter"):
        await svc.send_key("s1", "enter")
    with pytest.raises(Blocked, match="waiting for the user's Enter"):
        await svc.send_input("s1", "")
    assert backend.sent[-1] == "yes"
    assert (await svc.send_key("s1", "ctrl-c"))["sent"] == "ctrl-c"


async def test_secret_prompt_gets_no_input(tmp_path):
    svc, backend = make(tmp_path, approval_prompts="allow")
    backend.scripts["sudo -v"] = Script(asks="Password:", job="sudo")
    svc.confirm = yes
    await svc.run_command("s1", "sudo -v", timeout_s=1)
    with pytest.raises(Blocked, match="secret"):
        await svc.send_input("s1", "hunter2hunter2")


async def test_repl_input_is_typed(tmp_path):
    svc, backend = make(tmp_path)
    backend.scripts["python3"] = Script(asks=">>> ", job="python3")
    assert (await svc.run_command("s1", "python3", timeout_s=1)).status == "waiting_for_input"
    await svc.send_input("s1", "1 + 1")
    assert backend.sent[-1] == "1 + 1\n"


async def test_busy_session_refuses_a_new_command(tmp_path):
    svc, backend = make(tmp_path)
    backend.info.job, backend.state = "sleep", "running"
    result = await svc.run_command("s1", "ls")
    assert result.status == "blocked" and "busy" in result.reason


async def test_stale_prompt_state_does_not_hide_a_running_job(tmp_path):
    svc, backend = make(tmp_path, FakeBackend(integration=False))
    backend.info.job, backend.state = "k9s", "editing"
    assert (await svc.run_command("s1", "ls")).status == "blocked"
    assert not (await svc.wait_for("s1", timeout_s=0.1))["met"]
    backend.info.job = "zsh"
    assert (await svc.wait_for("s1", timeout_s=0.5))["met"]


async def test_read_output_returns_only_new_lines_and_redacts(tmp_path):
    svc, backend = make(tmp_path)
    await svc.read_output("s1")
    backend.lines[-1:] = ["AWS_SECRET_ACCESS_KEY=abcdefghijklmnop1234", "id AKIAABCDEFGHIJKLMNOP", "$ "]
    out = (await svc.read_output("s1"))["output"]
    assert "welcome" not in out
    assert "abcdefghijklmnop1234" not in out and "AKIAABCDEFGHIJKLMNOP" not in out
    assert out.count("[REDACTED]") == 2


async def test_long_output_keeps_head_and_tail(tmp_path):
    svc, backend = make(tmp_path)
    backend.scripts["seq"] = Script([f"row {i}" for i in range(100)])
    result = await svc.run_command("s1", "seq", timeout_s=1, max_lines=20)
    lines = result.output.splitlines()
    assert result.truncated and lines[0] == "row 0" and lines[-1] == "row 99"
    assert "80 lines omitted" in result.output and len(lines) == 21


async def test_wait_for_pattern_and_timeout(tmp_path):
    svc, backend = make(tmp_path)
    await svc.read_output("s1")
    backend.lines[-1:] = ["Apply complete!", "$ "]
    hit = await svc.wait_for("s1", until="pattern", pattern="Apply complete", timeout_s=1)
    assert hit["met"] and "Apply complete!" in hit["output"]
    miss = await svc.wait_for("s1", until="pattern", pattern="never", timeout_s=0.1)
    assert not miss["met"]


async def test_open_session_marks_ownership_and_audits(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    info = await svc.open_session("work")
    assert info.owned and (await svc.list_sessions())[0].owned
    await svc.run_command("s1", "export TOKEN=supersecretvalue1", timeout_s=1)
    log = (tmp_path / "audit.jsonl").read_text()
    assert "open_session" in log and "supersecretvalue1" not in log


async def test_sessions_belong_to_the_client_that_opened_them(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    svc.client = "codex-mcp-client"
    assert (await svc.open_session("work")).owned and backend.look.label == "Codex"
    svc.client = "claude-code"
    assert not (await svc.list_sessions())[0].owned
    result = await svc.run_command("s1", "ls", timeout_s=1)
    assert result.status == "blocked" and "another client (codex-mcp-client)" in result.reason


@pytest.mark.parametrize("integration", [True, False])
async def test_pager_is_read_and_closed(tmp_path, integration):
    svc, backend = make(tmp_path, FakeBackend(integration=integration))
    backend.scripts["git log"] = Script(["commit abc", "commit def"], asks="(END)", job="less")
    result = await svc.run_command("s1", "git log", timeout_s=2)
    assert result.status == "completed" and "commit abc" in result.output and "pager" in result.reason
    assert backend.sent[-1] == "q" and backend.info.job == "zsh"


async def test_quiet_command_is_not_done_while_the_job_name_lags(tmp_path):
    svc, backend = make(tmp_path, FakeBackend(integration=False))
    # Still running, but the terminal has not noticed the new foreground job yet.
    backend.scripts["sleep 60"] = Script(asks="", job="zsh")
    assert (await svc.run_command("s1", "sleep 60", timeout_s=0.4)).status == "running"


async def test_lagging_job_name_does_not_block_an_integrated_session(tmp_path):
    svc, backend = make(tmp_path)
    backend.info.job = "sleep"  # the command ended, the terminal still reports its job
    assert (await svc.run_command("s1", "ls", timeout_s=1)).status == "completed"


async def test_open_session_turns_pagers_off(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    await svc.open_session("work")
    assert backend.sent == [" export PAGER=cat GIT_PAGER=cat MANPAGER=cat AWS_PAGER='' SYSTEMD_PAGER=''\n"]


async def test_close_only_own_idle_sessions(tmp_path):
    svc, backend = make(tmp_path, owned=False, write_unowned=True)
    with pytest.raises(Blocked, match="not opened by this tool"):
        await svc.close_session("s1")
    svc.store.set_owned("s1", "codex")
    svc.client = "claude-code"
    with pytest.raises(Blocked, match=r"another client \(codex\)"):
        await svc.close_session("s1")
    svc.client = "codex"
    backend.info.job, backend.state = "vim", "running"
    with pytest.raises(Blocked, match="running 'vim'"):
        await svc.close_session("s1")
    assert (await svc.close_session("s1", force=True))["closed"] and backend.closed
    assert svc.store.owner("s1") is None


def test_audit_log_rotates_and_drops_the_oldest(tmp_path):
    store = StateStore(tmp_path, audit_max_bytes=200, audit_keep=2)
    for n in range(30):
        store.audit("run_command", "s1", text=f"echo {n}")
    names = sorted(p.name for p in tmp_path.glob("audit.jsonl*"))
    assert names == ["audit.jsonl", "audit.jsonl.1", "audit.jsonl.2"]
    assert all(p.stat().st_size <= 200 for p in tmp_path.glob("audit.jsonl*"))
    assert "echo 29" in (tmp_path / "audit.jsonl").read_text()


def test_audit_entries_expire_after_keep_days(tmp_path):
    old = '{"ts": "2020-01-01T00:00:00+0900", "action": "run_command", "session_id": "s1"}\n'
    (tmp_path / "audit.jsonl").write_text(old)
    (tmp_path / "audit.jsonl.1").write_text(old)
    StateStore(tmp_path, audit_keep_days=30).audit("run_command", "s1", text="echo new")
    assert not (tmp_path / "audit.jsonl.1").exists()
    log = (tmp_path / "audit.jsonl").read_text()
    assert "2020-01-01" not in log and "echo new" in log


def test_look_follows_client_name_and_overrides():
    assert look_for("claude-code").label == "Claude"
    assert look_for("claude-code").icon.endswith("assets/claude.png")
    assert look_for("some-new-agent").icon == ""
    assert look_for("some-new-agent").label == "some-new-agent"
    custom = look_for("gemini-cli", {"gemini": {"color": [1, 2, 3], "icon": "~/g.png"}})
    assert (custom.label, custom.color, custom.icon) == ("Gemini", (1, 2, 3), "~/g.png")
    with pytest.raises(ValueError):
        look_for("gemini-cli", {"gemini": {"colour": [1, 2, 3]}})


def test_policy_file_rejects_unknown_keys(tmp_path):
    path = tmp_path / "policy.toml"
    path.write_text('write_unowned = true\napproval_prompts = "confirm"\n')
    assert Policy.load(path).write_unowned
    path.write_text("write_unowned_typo = true\n")
    with pytest.raises(ValueError, match="unknown policy keys"):
        Policy.load(path)


async def test_a_line_cannot_be_built_in_pieces(tmp_path):
    svc, backend = make(tmp_path, confirm=no)
    with pytest.raises(Blocked, match="history"):  # "r" alone reruns the last command
        await svc.send_input("s1", "r", enter=False)
    # Pieces are judged as one line, so the second piece is refused.
    await svc.send_input("s1", "ls -l", enter=False)
    with pytest.raises(Blocked, match="denied pattern"):
        await svc.send_input("s1", " ; rm -rf x", enter=False)
    result = await svc.run_command("s1", "kubectl apply -f x.yaml")
    assert result.status == "blocked" and "appended" in result.reason
    await svc.send_key("s1", "ctrl-u")
    assert (await svc.run_command("s1", "echo ok", timeout_s=1)).status != "blocked"


async def test_history_and_completion_keys_are_refused_at_a_shell(tmp_path):
    svc, backend = make(tmp_path)
    for key in ["up", "down", "tab", "left"]:
        with pytest.raises(Blocked, match="run_command"):
            await svc.send_key("s1", key)
    assert backend.sent == []


async def test_enter_submits_the_line_it_was_given(tmp_path):
    backend = FakeBackend(user_vars={"kube_context": "shop-prod"})
    svc, backend = make(tmp_path, backend, confirm=cannot_ask)
    svc.store.set_partial("s1", "make deploy")  # as left by send_input(enter=False) after approval
    with pytest.raises(NeedsApproval, match="enter submits: make deploy"):
        await svc.send_key("s1", "enter")


async def test_an_approval_is_used_once_and_only_on_the_same_screen(tmp_path):
    svc, backend = make(tmp_path, confirm=cannot_ask)
    assert (await svc.run_command("s1", "terraform apply", timeout_s=1)).status == "needs_approval"
    backend.lines.append("something else on screen")
    with pytest.raises(Blocked, match="changed since"):
        await svc.approve("s1", "terraform apply")
    # A new call drops the waiting request.
    assert (await svc.run_command("s1", "terraform apply", timeout_s=1)).status == "needs_approval"
    await svc.run_command("s1", "echo hi", timeout_s=1)
    with pytest.raises(Blocked, match="nothing is waiting"):
        await svc.approve("s1", "terraform apply")


async def test_a_client_without_a_name_does_not_own_named_tabs(tmp_path):
    svc, _ = make(tmp_path, owned=False)
    svc.store.set_owned("s1", "codex")
    svc.client = ""
    with pytest.raises(Blocked, match="another client"):
        await svc.send_key("s1", "ctrl-c")
