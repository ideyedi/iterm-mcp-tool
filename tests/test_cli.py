from iterm_mcp_tool.cli import run
from iterm_mcp_tool.core import Policy, StateStore, TerminalService

from .fake import FakeBackend, Script
from .test_service import FAST


def make(tmp_path, confirm=None):
    backend = FakeBackend()
    store = StateStore(tmp_path)
    store.set_owned("s1", "cli")
    kwargs = {"confirm": confirm} if confirm else {}
    svc = TerminalService(backend, Policy(unconfirmed="deny"), store, timing=FAST, **kwargs)
    return svc, backend


async def test_run_prints_output_and_exits_with_its_code(tmp_path, capsys):
    svc, backend = make(tmp_path)
    backend.scripts["make test"] = Script(["FAILED x"], exit_code=2)
    assert await run(["run", "s1", "make test", "--timeout", "1"], svc) == 2
    assert capsys.readouterr().out.strip() == "FAILED x"


async def test_unconfirmed_change_is_refused_without_a_terminal(tmp_path, capsys):
    svc, backend = make(tmp_path)
    assert await run(["run", "s1", "terraform apply"], svc) == 3
    assert "cannot ask" in capsys.readouterr().err and backend.sent == []


async def test_sessions_of_other_clients_are_read_only(tmp_path, capsys):
    svc, backend = make(tmp_path)
    svc.store.set_owned("s1", "claude-code")
    assert await run(["--json", "run", "s1", "ls"], svc) == 3
    assert '"blocked"' in capsys.readouterr().out
