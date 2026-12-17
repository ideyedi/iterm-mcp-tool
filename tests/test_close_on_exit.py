import os
import subprocess
import sys

from iterm_mcp_tool.core import holder

from .fake import FakeBackend, Script
from .test_service import make

ME = {"pid": 111, "started": "a"}


def owned_by(svc, who):
    svc.store.set_owned("s1", "claude-code", "work", who)


async def test_an_idle_tab_closes_when_its_server_ends_and_its_text_is_kept(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    svc.holder = ME
    owned_by(svc, ME)
    backend.lines = ["welcome", "secret=hunter2", "$ "]
    closed = await svc.close_finished()
    assert backend.closed and [c["session_id"] for c in closed] == ["s1"]
    log = closed[0]["log"]
    assert oct(os.stat(log).st_mode & 0o777) == "0o600"
    assert "welcome" in open(log).read() and "hunter2" not in open(log).read()
    assert svc.store.owner("s1") is None


async def test_busy_waiting_or_pending_tabs_stay_open(tmp_path):
    for setup in ("running", "pending", "prompt", "ssh"):
        backend = FakeBackend()
        svc, backend = make(tmp_path / setup, backend, owned=False)
        svc.holder = ME
        owned_by(svc, ME)
        if setup == "running":
            backend.info.job, backend.state = "terraform", "running"
        elif setup == "pending":
            svc.store.set_pending("s1", {"line": 1, "text": "x"})
        elif setup == "prompt":
            backend.info.job, backend.state = "terraform", "running"
            backend.lines.append("Enter a value: ")
        else:  # a remote host with shell integration reports an idle prompt
            backend.info.job, backend.state = "ssh", "editing"
        assert await svc.close_finished() == [] and not getattr(backend, "closed", False), setup


async def test_keep_failed_keeps_a_tab_whose_last_command_failed(tmp_path):
    backend = FakeBackend()
    backend.scripts["false"] = Script(exit_code=1)
    svc, backend = make(tmp_path, backend, owned=False, close_on_exit="keep_failed")
    svc.holder = ME
    owned_by(svc, ME)
    svc.client = "claude-code"
    assert (await svc.run_command("s1", "false", timeout_s=1)).exit_code == 1
    assert await svc.close_finished() == []
    svc.policy.close_on_exit = "idle_only"
    assert len(await svc.close_finished()) == 1


async def test_never_leaves_everything(tmp_path):
    svc, backend = make(tmp_path, owned=False, close_on_exit="never")
    svc.holder = ME
    owned_by(svc, ME)
    assert await svc.close_finished() == []


async def test_other_live_servers_and_cli_tabs_are_never_touched(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    svc.holder = ME
    # Another live server (this test process) opened it.
    owned_by(svc, holder.current())
    assert await svc.close_finished() == [] and await svc.close_finished(orphans=True) == []
    # No holder: the CLI's tab, or one from before holders were recorded.
    svc.store.forget("s1")
    svc.store.set_owned("s1", "cli", "work")
    assert await svc.close_finished() == [] and await svc.close_finished(orphans=True) == []
    assert not getattr(backend, "closed", False)


async def test_tabs_of_a_dead_server_are_swept(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    svc.holder = ME
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    dead = {"pid": gone.pid, "started": holder._started(gone.pid)}
    gone.wait()
    owned_by(svc, dead)
    assert await svc.close_finished() == []  # not this server's
    assert len(await svc.close_finished(orphans=True)) == 1 and backend.closed


def test_a_reused_pid_is_not_the_same_process():
    me = holder.current()
    assert holder.alive(me)
    assert not holder.alive({"pid": me["pid"], "started": "Thu Jan  1 00:00:00 1970"})


def test_start_times_are_read_the_same_whatever_the_locale(monkeypatch):
    me = holder.current()
    monkeypatch.setenv("LC_ALL", "ko_KR.UTF-8")
    monkeypatch.setenv("TZ", "Asia/Seoul")
    assert holder.alive(me)


def test_a_holder_without_a_start_time_counts_as_alive():
    assert holder.alive({"pid": 999999, "started": ""})


async def test_one_failing_tab_does_not_stop_the_others(tmp_path):
    svc, backend = make(tmp_path, owned=False)
    svc.holder = ME
    owned_by(svc, ME)
    svc.store.set_owned("broken", "claude-code", "x", ME)

    real = backend.get_session

    async def get_session(session_id):
        if session_id == "broken":
            raise RuntimeError("boom")
        return await real(session_id)

    backend.get_session = get_session
    assert [c["session_id"] for c in await svc.close_finished()] == ["s1"]
