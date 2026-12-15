"""VR 桥生命周期用例 —— issue #11 的两种归属与两种停法, issue #21 的跨会话归属.

这里钉的是**判据**: 什么算"已在运行"、什么算"我们拉起的"、`--keep-bridge` 时停不停、
上一次会话留下的桥怎么认出来、systemd 的端口到底归谁。真去碰 systemd 的部分全部由
注入的 runner 替掉 —— 单测不该重启这台机器上的服务。

归属标记也写到 `tmp_path` 下 (见 `_private_state_dir`): 测试绝不能读到、更不能覆盖
跑测试的这台机器上真实的那一份。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from litearm_studio_daemon import bridge as bridge_mod
from litearm_studio_daemon.bridge import (
    BridgeManager,
    KEEP_ENV,
    NO_SUCH_PORT,
    UNIT,
    keep_requested,
)


@pytest.fixture(autouse=True)
def _private_state_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """每个用例一个空的归属标记目录, 不碰操作员真实的状态目录。"""
    state = tmp_path / "state"
    monkeypatch.setenv(bridge_mod.STATE_DIR_ENV, str(state))
    return state


class _Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Runner:
    """按 systemctl 子命令回答, 并记下每一次调用。

    `show` 要区分两种用法: `-p LoadState --value` (只问装没装) 与
    `-p ActiveState -p MainPID ...` (问属性, 输出 `KEY=value`)。issue #21 之后
    后者是判归属/判就绪的依据。
    """

    def __init__(self, *, loaded: bool = True, active: bool = False,
                 start_rc: int = 0, stop_rc: int = 0,
                 main_pid: int = 4242, invocation_id: str = "inv-1") -> None:
        self.loaded = loaded
        self.active = active
        self.start_rc = start_rc
        self.stop_rc = stop_rc
        self.main_pid = main_pid
        self.invocation_id = invocation_id
        self.calls: list[list[str]] = []
        self.call_kwargs: list[dict] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        self.call_kwargs.append(dict(kwargs))
        verb = argv[2]
        if verb == "show":
            names = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-p"]
            if "LoadState" in names:
                return _Completed(0 if self.loaded else 1,
                                  "loaded\n" if self.loaded else "not-found\n")
            values = {}
            for name in names:
                if name == "ActiveState":
                    values[name] = "active" if self.active else "inactive"
                elif name == "MainPID":
                    values[name] = str(self.main_pid if self.active else 0)
                elif name == "InvocationID":
                    values[name] = self.invocation_id if self.active else ""
                elif name == "LoadState":
                    values[name] = "loaded" if self.loaded else "not-found"
            return _Completed(0, "".join(f"{key}={value}\n"
                                         for key, value in values.items()))
        if verb == "is-active":
            return _Completed(0 if self.active else 3)
        if verb == "start":
            self.active = self.start_rc == 0
            return _Completed(self.start_rc, "", "" if self.start_rc == 0 else "boom")
        if verb == "stop":
            self.active = False
            return _Completed(self.stop_rc, "", "" if self.stop_rc == 0 else "boom")
        return _Completed(0)

    def verbs(self) -> list[str]:
        return [call[2] for call in self.calls]


def _manager(runner: _Runner, **kwargs) -> BridgeManager:
    # 单测不真去等 8765; 默认端口跟着 runner 的 active 走 (start 之后才打开),
    # 再现"启动前没人听、启动后单元在听"的顺序。
    kwargs.setdefault("port_open", lambda port: runner.active)
    kwargs.setdefault("sleep", lambda seconds: None)
    # 单元自己就是那个监听者 (端口归属判据的默认假定)。
    kwargs.setdefault("process_listens", lambda pid, port: True)
    kwargs.setdefault("process_identity", lambda pid: f"test:{pid}")
    # 命令式复用前会做 WebSocket 握手; 单测不真去连本机 8765 (那台机器上可能
    # 真有一份桥在跑, 会让用例随环境漂)。需要真实握手的用例自己覆盖。
    kwargs.setdefault("probe", lambda port: True)
    return BridgeManager(runner=runner, **kwargs)


def _seed_owner(manager: BridgeManager, **record) -> Path:
    """写一份"上一次会话留下"的归属标记 (绕过 manager 的写入路径, 模拟跨进程)."""
    path = manager.owner_file
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"version": bridge_mod._OWNER_VERSION,
                    "port": manager.port, **record}),
        encoding="utf-8",
    )
    return path


# ------------------------------------------------------------------ 单元不存在

def test_unavailable_when_neither_unit_nor_command() -> None:
    runner = _Runner(loaded=False)
    manager = _manager(runner)
    assert manager.available is False
    assert manager.start() is False
    assert manager.status is not None and manager.status.state == "not_installed"
    manager.stop()
    assert runner.verbs() == ["show"], "单元都没有, 不该去 start/stop"


# ------------------------------------------------------------------ systemd

def test_starts_the_unit_when_it_is_not_running() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)

    assert manager.start() is True
    assert manager.started_by_us is True
    assert manager.status is not None and manager.status.state == "ready"
    assert "start" in runner.verbs()

    manager.stop()
    assert runner.verbs()[-2:] == ["stop", "show"]
    assert manager.started_by_us is False
    assert not manager.owner_file.exists()


def test_boot_unit_stops_without_rpc_and_restarts_on_reopen():
    runner = _Runner(active=True)
    first = _manager(runner)
    assert first.start() and not first.started_by_us
    assert first.status.state == "reused"
    first.stop()  # 无 VR 通道或收尾 RPC 失败
    assert not runner.active
    second = _manager(runner)
    assert second.start() and second.started_by_us
    second.stop()
    assert [v for v in runner.verbs() if v in ("start", "stop")] == ["stop", "start", "stop"]


@pytest.mark.parametrize("reverse", [False, True])
def test_only_last_studio_releases_boot_unit(reverse):
    runner = _Runner(active=True)
    first, second = _manager(runner), _manager(runner)
    assert first.start() and second.start()
    if reverse:
        first, second = second, first
    assert not first.prepare_release()
    first.stop()
    assert runner.active
    assert second.prepare_release()
    second.stop()
    assert runner.verbs().count("stop") == 1


def test_replaced_boot_unit_is_spared_before_and_after_cleanup():
    for replace_before in (True, False):
        runner = _Runner(active=True)
        manager = _manager(runner)
        assert manager.start()
        if replace_before:
            runner.invocation_id = "replacement"
        assert manager.prepare_release() is not replace_before
        runner.invocation_id = "replacement"
        manager.stop()
        assert "stop" not in runner.verbs()


def test_keep_preserves_boot_unit():
    runner = _Runner(active=True)
    manager = _manager(runner, keep=True)
    assert manager.start()
    manager.stop()
    assert "stop" not in runner.verbs()


def test_command_reuse_never_controls_external_bridge():
    manager = _manager(_Runner(loaded=False), command="manual", port_open=lambda _: True)
    assert manager.start()
    assert not manager.prepare_release()
    manager.stop()


def test_keep_bridge_also_spares_the_reused_teleop() -> None:
    """`--keep-bridge` 是显式例外: 保留桥 = 也保留它正在跑的遥操 (头显继续用)."""
    runner = _Runner(loaded=True, active=True)
    manager = _manager(runner, keep=True)

    assert manager.start() is True
    assert manager.prepare_release() is False


def test_an_owned_bridge_does_not_use_the_reused_teleop_path() -> None:
    """本进程拉起的桥退出时整份停掉, 不需要再单独停遥操."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)

    assert manager.start() is True
    assert manager.started_by_us is True
    assert manager.prepare_release() is False


def test_a_bridge_owned_by_a_live_studio_is_not_released() -> None:
    """另一个仍在运行的 studio 管着这份桥: 退出时不能替它停遥操."""
    runner = _Runner(loaded=True, active=True)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242,
                owner_pid=9999, owner_identity="test:9999")

    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"
    assert manager.prepare_release() is False


def test_port_occupied_does_not_use_the_reused_teleop_path() -> None:
    """端口上是外人: 不知道它是不是桥, 不能拿它停遥操."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner, port_open=lambda port: True,
                       process_listens=lambda pid, port: False)

    assert manager.start() is False
    assert manager.status is not None and manager.status.state == "port_occupied"
    assert manager.prepare_release() is False


def test_keep_bridge_leaves_our_own_bridge_running() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner, keep=True)

    assert manager.start() is True
    manager.stop()
    assert "stop" not in runner.verbs()
    assert manager.started_by_us is False
    # 标记必须留下: 下一次会话还要认得出这份被保留的桥 (issue #21)。
    assert manager.owner_file.exists(), "被 keep 的桥要在下次会话里仍算我们的"


def test_start_failure_is_reported_and_not_owned() -> None:
    runner = _Runner(loaded=True, active=False, start_rc=1)
    manager = _manager(runner)

    assert manager.start() is False
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "start_failed"
    manager.stop()
    assert "stop" not in runner.verbs()


def test_stop_failure_is_tolerated() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    manager.start()

    runner.stop_rc = 1
    manager.stop()  # 不抛: 退出路径上最不该做的事就是再掀一次桌子
    assert runner.verbs()[-1] == "stop"
    # 停失败就把标记留着: 下一次会话还能认出这份桥并再试一次。
    assert manager.owner_file.exists()


# ------------------------------------------------------------------ 跨会话归属 (issue #21)

def test_adopts_a_unit_left_by_an_earlier_session() -> None:
    """上一次会话起过 unit 就记下了 InvocationID; 这次还在跑就该接管并在退出时停。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242)

    assert manager.start() is True
    assert manager.started_by_us is True
    assert manager.status is not None and manager.status.state == "adopted"

    manager.stop()
    assert "stop" in runner.verbs()
    assert not manager.owner_file.exists()


def test_does_not_adopt_a_unit_that_was_restarted_elsewhere() -> None:
    """InvocationID 对不上 ⇒ 现在跑的那一份不是我们拉起的, 不接管也不停。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-new")
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-old", main_pid=4242)

    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"
    assert not manager.owner_file.exists(), "对不上的标记要清掉, 免得以后误杀"

    manager.stop()
    assert "stop" not in runner.verbs()


def test_adopts_a_command_bridge_left_by_an_earlier_session(monkeypatch) -> None:
    """命令式桥没有 Popen 句柄: 按 PID + 进程指纹认出来, 退出时按进程组停掉。"""
    runner = _Runner(loaded=False)
    alive = {"value": True}
    signalled: list[tuple[int, int]] = []

    def _identity(pid: int):
        return "test:4242" if alive["value"] else None

    def _killpg(pgid: int, sig: int) -> None:
        signalled.append((pgid, sig))
        alive["value"] = False

    monkeypatch.setattr(bridge_mod.os, "killpg", _killpg)
    manager = BridgeManager(
        command="some-bridge",
        runner=runner,
        popen=lambda argv, **kwargs: (_ for _ in ()).throw(
            AssertionError("接管时不该再拉起第二份")),
        port_open=lambda port: True,
        probe=lambda port: True,
        sleep=lambda seconds: None,
        process_identity=_identity,
        process_listens=lambda pid, port: True,
    )
    _seed_owner(manager, mode="command", pid=4242, identity="test:4242",
                command="some-bridge")

    assert manager.start() is True
    assert manager.started_by_us is True
    assert manager.status is not None and manager.status.state == "adopted"

    manager.stop()
    assert signalled and signalled[0][0] == 4242
    assert not manager.owner_file.exists()


def test_adopted_command_bridge_with_a_non_websocket_port_keeps_the_serial() -> None:
    """接管后端口上答的不是 WebSocket: 同样不交串口 (issue #30 review)."""
    manager = BridgeManager(
        command="some-bridge", runner=_Runner(loaded=False),
        port_open=lambda port: True, probe=lambda port: False,
        sleep=lambda seconds: None,
        process_identity=lambda pid: f"test:{pid}",
        process_listens=lambda pid, port: True)
    _seed_owner(manager, mode="command", pid=4242, identity="test:4242",
                command="some-bridge")

    assert manager.start() is False
    assert manager.status is not None and manager.status.state == "port_occupied"


def test_does_not_adopt_a_bridge_owned_by_a_live_studio() -> None:
    """另一个 studio 还在用这条桥: 复用可以, 接管后停掉不行 (review #24)."""
    runner = _Runner(loaded=False)
    manager = _manager(runner, command="some-bridge",
                       port_open=lambda port: True)
    _seed_owner(manager, mode="command", pid=4242, identity="test:4242",
                command="some-bridge", owner_pid=9999,
                owner_identity="test:9999")
    before = manager.owner_file.read_text(encoding="utf-8")

    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"
    assert manager.owner_file.read_text(encoding="utf-8") == before, \
        "活着的 owner 的标记不能被覆盖"

    manager.stop()
    assert manager.owner_file.exists(), "不是我们的桥, 退出时不能清标记"


def test_owner_marker_records_the_writing_daemon() -> None:
    """标记要记下写它的 daemon, 下一次会话才知道 owner 是否还活着."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)

    assert manager.start() is True
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["owner_pid"] == os.getpid()
    assert record["owner_identity"] == f"test:{os.getpid()}"
    manager.stop()


def test_owner_is_live_checks_pid_and_identity(monkeypatch) -> None:
    """直接覆盖 live-owner 判据：指纹匹配、指纹不匹配、没有指纹时回落到 PID。"""
    manager = _manager(_Runner(loaded=False), command="some-bridge")
    live = {"owner_pid": os.getpid(), "owner_identity": f"test:{os.getpid()}"}
    assert manager._owner_is_live(live) is True
    assert manager._owner_is_live({**live, "owner_identity": "test:dead"}) is False

    # 旧标记没有 owner_identity：只能看 kill(pid, 0)。
    monkeypatch.setattr(bridge_mod, "_pid_alive", lambda pid: True)
    assert manager._owner_is_live({"owner_pid": os.getpid()}) is True
    monkeypatch.setattr(bridge_mod, "_pid_alive", lambda pid: False)
    assert manager._owner_is_live({"owner_pid": os.getpid()}) is False


def test_exit_only_clears_its_own_marker() -> None:
    """另一个 studio 接管后写下的标记，不能被本进程的退出路径删掉。"""
    manager = _manager(_Runner(loaded=False), command="some-bridge")
    _seed_owner(manager, mode="command", pid=4242, identity="test:4242",
                owner_pid=9999, owner_identity="test:9999")

    manager._clear_owner()
    assert manager.owner_file.exists(), "不是本进程写的标记不能清"

    manager._clear_owner(force=True)
    assert not manager.owner_file.exists()


def test_adoption_rewrites_the_owner_to_this_daemon() -> None:
    """接管后把 owner 改成当前进程，第二个 studio 不会同时接管同一条桥。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242)

    assert manager.start() is True
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["owner_pid"] == os.getpid()
    assert record["owner_identity"] == f"test:{os.getpid()}"
    assert record["invocation_id"] == "inv-1"
    manager.stop()


def test_adoption_is_not_committed_when_the_marker_write_fails(monkeypatch) -> None:
    """写标记失败不能算接管: 否则两个 studio 都会以为自己拥有同一条桥."""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242)
    before = manager.owner_file.read_text(encoding="utf-8")
    monkeypatch.setattr(manager, "_write_owner", lambda record: False)

    assert manager._adopt_left_over() is False
    assert manager.started_by_us is False
    assert manager.owner_file.read_text(encoding="utf-8") == before

    # 落到"别人的桥"分支: 可以复用, 但没有停止权。
    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"


_RACE_SCRIPT = r"""
import sys, time
from pathlib import Path
from litearm_studio_daemon.bridge import BridgeManager

manager = BridgeManager(command="some-bridge", port=8765,
                        state_dir=Path(sys.argv[1]))
print("ADOPTED" if manager._adopt_left_over() else "SKIPPED", flush=True)
time.sleep(float(sys.argv[2]))
"""


@pytest.mark.skipif(os.name != "posix", reason="file locking below is POSIX flock")
def test_two_processes_cannot_adopt_the_same_marker(tmp_path: Path) -> None:
    """两个进程同时读到同一份旧标记时, 只能有一个接管 (写成功才算)."""
    state = tmp_path / "race-state"
    manager = BridgeManager(command="some-bridge", port=8765, state_dir=state,
                            runner=_Runner(loaded=False))
    _seed_owner(manager, mode="command", pid=os.getpid(),
                identity=bridge_mod._process_identity(os.getpid()),
                command="some-bridge")

    env = dict(os.environ)
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[2] / "daemon" / "src")
    procs = [
        subprocess.Popen([sys.executable, "-c", _RACE_SCRIPT, str(state), "1.5"],
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, env=env)
        for _ in range(2)
    ]
    results = []
    for proc in procs:
        out, err = proc.communicate(timeout=30)
        assert proc.returncode == 0, err
        results.append(out.strip().splitlines()[-1])

    assert sorted(results) == ["ADOPTED", "SKIPPED"], results


def test_adopts_a_unit_marker_written_before_the_invocation_id_was_set() -> None:
    """`systemctl start` 早于 InvocationID 落定的标记，用 MainPID + 进程指纹认领。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id=None, main_pid=4242,
                main_pid_identity="test:4242")

    assert manager.start() is True
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["owner_pid"] == os.getpid()
    assert record["invocation_id"] == "inv-1"
    manager.stop()


def test_does_not_adopt_a_unit_marker_when_mainpid_moved() -> None:
    """没有 InvocationID 时，MainPID 对不上就不是我们拉起的那份单元。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=5252)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id=None, main_pid=4242,
                main_pid_identity="test:4242")

    assert manager._adopt_left_over() is False
    assert not manager.owner_file.exists()


def test_does_not_adopt_a_recycled_main_pid_with_a_different_start_time() -> None:
    """PID 会被复用: 没有 InvocationID 时必须比 MainPID 的进程启动指纹。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id=None, main_pid=4242,
                main_pid_identity="test:a-previous-process")

    assert manager._adopt_left_over() is False
    assert manager.started_by_us is False
    assert not manager.owner_file.exists(), "PID 复用的旧标记不能拿来接管"


def test_does_not_adopt_a_legacy_marker_without_a_process_identity() -> None:
    """旧版标记没有 MainPID 指纹: 无法确认是同一个进程, 不拿停止权。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id=None, main_pid=4242)

    assert manager._adopt_left_over() is False
    assert manager.started_by_us is False
    assert not manager.owner_file.exists()


def test_unit_owner_waits_for_the_invocation_id() -> None:
    """写标记前重试，避免留下 invocation_id=None 的不可接管标记。"""
    class _LateInvocation(_Runner):
        def __init__(self) -> None:
            super().__init__(loaded=True, active=True, invocation_id="", main_pid=4242)
            self.show_count = 0

        def __call__(self, argv, **kwargs):
            if argv[2] == "show":
                self.show_count += 1
                if self.show_count >= 3:
                    self.invocation_id = "inv-late"
            return super().__call__(argv, **kwargs)

    manager = _manager(_LateInvocation())
    manager._record_unit_owner()
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["invocation_id"] == "inv-late"


def test_ready_time_recording_keeps_the_original_invocation_id() -> None:
    """就绪后的补记不能把启动期间被别处重启的新 InvocationID 记成自己的."""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    manager._record_unit_owner()  # `_start_unit` 之后的那一次

    runner.invocation_id = "inv-2"  # 就绪前单元被别处重启
    manager._record_unit_owner()   # 就绪后的补记

    assert manager._own_record is not None
    assert manager._own_record["invocation_id"] == "inv-1"
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["invocation_id"] == "inv-1"


def test_adopted_unit_with_a_foreign_port_keeps_the_serial() -> None:
    """接管到的桥端口被外人占着时，start() 返回不可用，启动路径保留串口。"""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner, process_listens=lambda pid, port: False)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242)

    assert manager.start() is False
    assert manager.status is not None and manager.status.state == "port_occupied"


def test_each_port_keeps_its_own_marker(tmp_path) -> None:
    """改 --bridge-port 不能覆盖旧端口的标记, 否则旧桥既没停也记不住."""
    runner = _Runner(loaded=True, active=False)
    old_manager = BridgeManager(
        runner=_Runner(loaded=False), port=8766, state_dir=tmp_path,
        port_open=lambda port: False, sleep=lambda seconds: None,
        process_identity=lambda pid: f"test:{pid}")
    old = _seed_owner(old_manager, mode="command", pid=4242,
                      identity="test:4242")
    before = old.read_text(encoding="utf-8")

    manager = BridgeManager(
        runner=runner, port=8765, state_dir=tmp_path,
        port_open=lambda port: runner.active, sleep=lambda seconds: None,
        process_listens=lambda pid, port: True,
        process_identity=lambda pid: f"test:{pid}")

    assert manager.owner_file != old
    assert manager.start() is True
    assert old.read_text(encoding="utf-8") == before, \
        "新端口的启动不能碰旧端口的标记"
    assert manager.owner_file.exists()
    manager.stop()


@pytest.mark.skipif(not sys.platform.startswith("linux"),
                    reason="zombie detection reads /proc")
def test_zombie_pid_marker_is_treated_as_dead() -> None:
    """僵尸进程的 /proc 指纹读不到、但 kill(pid,0) 仍为真；不能把标记留成永久垃圾."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    try:
        deadline = time.monotonic() + 5.0
        while bridge_mod._linux_process_state(proc.pid) != "Z":
            if time.monotonic() >= deadline:
                pytest.skip("child did not become a zombie in time")
            time.sleep(0.01)

        manager = _manager(_Runner(loaded=False), command="some-bridge",
                           port_open=lambda port: True)
        _seed_owner(manager, mode="command", pid=proc.pid,
                    identity="test:dead")

        assert manager._adopt_left_over() is False
        assert not manager.owner_file.exists(), "僵尸进程的旧标记要清掉"
    finally:
        proc.wait()


def test_stop_does_not_stop_an_adopted_unit_restarted_elsewhere() -> None:
    """接管后单元被别处 restart: InvocationID 变了, 退出时不停止也不清标记."""
    runner = _Runner(loaded=True, active=True, invocation_id="inv-1", main_pid=4242)
    manager = _manager(runner)
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242)

    assert manager.start() is True
    assert manager.started_by_us is True

    runner.invocation_id = "inv-2"
    manager.stop()
    assert "stop" not in runner.verbs()
    assert manager.owner_file.exists(), \
        "核对不通过时连清理也跳过, 留给下一次会话按规则处理"


def test_exit_after_another_studio_replaced_the_unit_leaves_it_alone() -> None:
    """A 拉起单元 → 单元死掉 → B 拉起替代的一份并接管标记; A 退出不能停它."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    assert manager.start() is True, "A 先记下自己拉起的那一份 (inv-1)"

    # 单元被 B 换成新的一份: InvocationID 变了, 标记也已改写成 B
    runner.active = True
    runner.invocation_id = "inv-b"
    _seed_owner(manager, mode="systemd", invocation_id="inv-b", main_pid=4242,
                owner_pid=9999, owner_identity="test:9999")

    manager.stop()
    assert "stop" not in runner.verbs(), "B 拉起的那一份不是 A 能停的"
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["owner_pid"] == 9999, "B 的标记必须保留"
    assert record["invocation_id"] == "inv-b"


def test_exit_skips_stop_when_the_invocation_changed_under_our_marker() -> None:
    """标记还是自己的, 但单元已被别处替换 (新 InvocationID): 不停也不清标记."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    assert manager.start() is True

    runner.invocation_id = "inv-2"  # 别处 restart, 没写标记
    manager.stop()
    assert "stop" not in runner.verbs()
    assert manager.owner_file.exists()


def test_exit_skips_stop_when_the_invocation_cannot_be_read() -> None:
    """systemctl 读不出 InvocationID 时无法核对, 不能凭 `_started_by_us` 就 stop."""
    class _BlindAtStop(_Runner):
        blind = False

        def __call__(self, argv, **kwargs):
            if self.blind and argv[2] == "show":
                raise OSError("用户总线没了")
            return super().__call__(argv, **kwargs)

    runner = _BlindAtStop(loaded=True, active=False)
    manager = _manager(runner)
    assert manager.start() is True

    runner.blind = True
    manager.stop()
    assert "stop" not in runner.verbs()
    assert manager.owner_file.exists()


def test_wait_ready_does_not_trust_a_foreign_port_when_mainpid_is_unknown() -> None:
    """activating / MainPID=0 时端口有人答, 也不能宣布就绪 (issue #21 的残留竞态)."""
    runner = _Runner(loaded=True, active=True, main_pid=0)
    manager = _manager(runner, port_open=lambda port: True)

    assert manager._wait_ready(timeout_s=0.1) == "timeout"


def test_does_not_adopt_a_pid_that_now_belongs_to_another_process(monkeypatch) -> None:
    """PID 会被复用: 指纹对不上就当成别人的桥, 绝不按旧 PID 去杀。"""
    runner = _Runner(loaded=False)
    signalled: list[tuple[int, int]] = []
    monkeypatch.setattr(bridge_mod.os, "killpg",
                        lambda pgid, sig: signalled.append((pgid, sig)))

    manager = BridgeManager(
        command="some-bridge",
        runner=runner,
        popen=lambda argv, **kwargs: (_ for _ in ()).throw(
            AssertionError("端口有人答, 不该再拉起一份")),
        port_open=lambda port: True,
        probe=lambda port: True,
        sleep=lambda seconds: None,
        process_identity=lambda pid: "test:new",
        process_listens=lambda pid, port: True,
    )
    _seed_owner(manager, mode="command", pid=4242, identity="test:old",
                command="some-bridge")

    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"
    assert not manager.owner_file.exists()

    manager.stop()
    assert signalled == [], "不是我们的进程, 一个信号都不能发"


# ------------------------------------------------------------------ 端口归属 (issue #21)

def test_foreign_process_on_the_port_does_not_start_the_unit() -> None:
    """单元没在跑而端口有人答: 端口是外人的, 不要 start 单元 (那只会 EADDRINUSE)."""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner, port_open=lambda port: True,
                       process_listens=lambda pid, port: False)

    assert manager.start() is False
    assert "start" not in runner.verbs()
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "port_occupied"

    manager.stop()
    assert "stop" not in runner.verbs()


def test_unit_active_but_a_foreign_process_owns_the_port() -> None:
    """单元在跑、端口却不是它的 MainPID 在听 ⇒ port_occupied, 不能说成就绪."""
    runner = _Runner(loaded=True, active=True, main_pid=4242)
    manager = _manager(runner, process_listens=lambda pid, port: False)

    assert manager.start() is False
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "port_occupied"
    assert "start" not in runner.verbs()


def test_start_reports_port_occupied_when_the_unit_never_owns_the_port() -> None:
    """拉起后端口亮了但归外人: 快速失败并收掉这次拉起的单元, 不把崩溃循环说成就绪."""
    port_up = {"value": False}

    class _PortAfterStart(_Runner):
        def __call__(self, argv, **kwargs):
            if argv[2] == "start":
                port_up["value"] = True  # 端口亮了, 但不是这个单元在听
            return super().__call__(argv, **kwargs)

    runner = _PortAfterStart(loaded=True, active=False, main_pid=4242)
    manager = BridgeManager(
        runner=runner, port_open=lambda port: port_up["value"],
        sleep=lambda seconds: None, process_listens=lambda pid, port: False,
        process_identity=lambda pid: f"test:{pid}")

    assert manager.start() is False
    assert manager.status is not None and manager.status.state == "port_occupied"
    assert "stop" in runner.verbs(), "没就绪的单元要收掉, 别让它继续崩溃重启"
    assert manager.started_by_us is False
    assert not manager.owner_file.exists()


def test_readiness_requires_the_unit_main_pid_to_own_the_port() -> None:
    """systemd 路径的就绪判据是 MainPID 在听, 不只是"端口有人答" (issue #21)."""
    runner = _Runner(loaded=True, active=False, main_pid=4242)
    manager = _manager(runner)
    assert manager.start() is True
    assert manager.status is not None and manager.status.state == "ready"
    # `_wait_ready` 问过 MainPID; fake runner 的主动态让端口归属核对通过。
    assert any("MainPID" in call for call in runner.calls)


# ------------------------------------------------------------------ 显式命令

class _Proc:
    def __init__(self, pid: int = 4242) -> None:
        self.pid = pid
        self.alive = True

    def poll(self):
        return None if self.alive else 0

    def wait(self, timeout=None):
        self.alive = False
        return 0

    def terminate(self):
        self.alive = False

    def kill(self):
        self.alive = False


@pytest.mark.parametrize("owns_port,handshake", [(False, True), (True, False)])
def test_command_rejects_foreign_listener_after_spawn(monkeypatch, owns_port, handshake):
    proc = _Proc()
    ports = iter([False, True])
    manager = _manager(
        _Runner(loaded=False), command="some-bridge", popen=lambda *a, **kw: proc,
        port_open=lambda port: next(ports), probe=lambda port: handshake,
        process_listens=lambda pid, port: owns_port,
    )
    monkeypatch.setattr(bridge_mod.os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(bridge_mod.os, "killpg", lambda pid, sig: None, raising=False)
    assert manager.start() is False
    assert manager.status.state == "port_occupied"
    assert not proc.alive
    assert not manager.owner_file.exists()


@pytest.mark.skipif(os.name != "posix", reason="POSIX flock")
def test_failed_owner_lock_only_allows_reuse(monkeypatch):
    import fcntl

    def fail_lock(fd, operation):
        raise OSError("lock unavailable")

    manager = _manager(_Runner(loaded=False), command="some-bridge",
                       port_open=lambda port: True)
    marker = _seed_owner(manager, mode="command", pid=4242, identity="test:4242")
    original = marker.read_bytes()
    monkeypatch.setattr(fcntl, "flock", fail_lock)
    assert manager.start() is True
    assert manager.status.state == "reused"
    assert not manager.started_by_us
    assert manager._write_owner({"mode": "command"}) is False
    manager._clear_owner(force=True)
    manager.stop()
    assert marker.read_bytes() == original


def test_command_mode_starts_a_process_and_stops_its_group(monkeypatch) -> None:
    started: list[list[str]] = []
    proc = _Proc()
    port_up = {"value": False}

    def _popen(argv, **kwargs):
        started.append(list(argv))
        port_up["value"] = True  # 进程起来后端口就绪
        return proc

    signalled: list[tuple[int, int]] = []
    monkeypatch.setattr(bridge_mod.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(bridge_mod.os, "killpg",
                        lambda pgid, sig: signalled.append((pgid, sig)))

    manager = BridgeManager(
        command="some-bridge --flag",
        runner=_Runner(loaded=False),
        popen=_popen,
        port_open=lambda port: port_up["value"],
        process_listens=lambda pid, port: True, probe=lambda port: True,
        sleep=lambda seconds: None,
        process_identity=lambda pid: f"test:{pid}",
    )

    assert manager.available is True
    assert manager.start() is True
    assert manager.status is not None and manager.status.state == "ready"
    assert started == [["some-bridge", "--flag"]]
    assert proc.alive is True
    # 归属标记在等就绪之前就写下了: 等待期间崩溃, 下一次会话仍认得出它。
    record = json.loads(manager.owner_file.read_text(encoding="utf-8"))
    assert record["mode"] == "command"
    assert record["pid"] == proc.pid
    assert record["identity"] == f"test:{proc.pid}"

    manager.stop()
    assert signalled and signalled[0][0] == proc.pid
    assert proc.alive is False
    assert not manager.owner_file.exists()


def test_does_not_start_a_second_command_bridge_when_one_is_listening() -> None:
    """端口已经在答 (别人的桥): 复用, 不接管、不再拉一份。"""
    manager = BridgeManager(
        command="some-bridge", runner=_Runner(loaded=False),
        popen=lambda argv, **kwargs: (_ for _ in ()).throw(
            AssertionError("不该再拉起一份")),
        port_open=lambda port: True, probe=lambda port: True,
        sleep=lambda seconds: None,
        process_identity=lambda pid: f"test:{pid}")

    assert manager.start() is True
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "reused"


def test_command_mode_failure_does_not_claim_ownership() -> None:
    def _popen(argv, **kwargs):
        raise OSError("no such file")

    manager = BridgeManager(command="nope", runner=_Runner(loaded=False),
                            popen=_popen, port_open=lambda port: False,
                            sleep=lambda seconds: None)
    assert manager.start() is False
    assert manager.started_by_us is False


class _DummyTcpListener:
    """一个只会 accept 的 TCP 监听者: 端口有人答, 但它不是 VR 桥."""

    def __init__(self) -> None:
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            conn.close()

    def close(self) -> None:
        self._sock.close()
        self._thread.join(timeout=5)


class _WsServer:
    """最小 WebSocket 服务: 只完成握手, 给"复用真桥"的正例用."""

    def __init__(self) -> None:
        self._sock = socket.socket()
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = self._sock.getsockname()[1]
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        while True:
            try:
                conn, _ = self._sock.accept()
            except OSError:
                return
            with conn:
                conn.settimeout(5)
                request = b""
                while b"\r\n\r\n" not in request:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    request += chunk
                key = ""
                for line in request.decode("iso-8859-1", "replace").split("\r\n"):
                    name, sep, value = line.partition(":")
                    if sep and name.strip().lower() == "sec-websocket-key":
                        key = value.strip()
                accept = base64.b64encode(hashlib.sha1(
                    (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
                ).digest()).decode("ascii")
                conn.sendall((
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                ).encode("ascii"))

    def close(self) -> None:
        self._sock.close()
        self._thread.join(timeout=5)


def test_probe_websocket_accepts_a_real_handshake() -> None:
    server = _WsServer()
    try:
        assert bridge_mod._probe_websocket(server.port) is True
    finally:
        server.close()


def test_probe_websocket_rejects_a_dummy_tcp_listener() -> None:
    listener = _DummyTcpListener()
    try:
        assert bridge_mod._probe_websocket(listener.port) is False
    finally:
        listener.close()


def test_command_mode_does_not_reuse_a_dummy_tcp_listener() -> None:
    """端口有人答但不是桥: 不交串口, 报 port_occupied (issue #30 review)."""
    listener = _DummyTcpListener()
    try:
        manager = BridgeManager(
            command="some-bridge", runner=_Runner(loaded=False),
            popen=lambda argv, **kwargs: (_ for _ in ()).throw(
                AssertionError("端口被外人占着, 不该再拉起一份")),
            port=listener.port, sleep=lambda seconds: None,
            process_identity=lambda pid: f"test:{pid}")

        assert manager.start() is False
        assert manager.started_by_us is False
        assert manager.status is not None and manager.status.state == "port_occupied"
    finally:
        listener.close()


def test_command_mode_reuses_a_port_that_speaks_websocket() -> None:
    """握手成功才把端口当成已就绪的桥 (复用, 不接管、不停)."""
    server = _WsServer()
    try:
        manager = BridgeManager(
            command="some-bridge", runner=_Runner(loaded=False),
            popen=lambda argv, **kwargs: (_ for _ in ()).throw(
                AssertionError("端口上是桥, 不该再拉起一份")),
            port=server.port, sleep=lambda seconds: None,
            process_identity=lambda pid: f"test:{pid}")

        assert manager.start() is True
        assert manager.started_by_us is False
        assert manager.status is not None and manager.status.state == "reused"
    finally:
        server.close()


# ------------------------------------------------------------------ 就绪与超时

def test_start_fails_and_cleans_up_when_the_port_never_comes_up(monkeypatch) -> None:
    """拉起成功 ≠ 桥可用: 端口一直不就绪 ⇒ 收掉本次拉起的那份, 返回 False。"""
    runner = _Runner(loaded=True, active=False)
    monkeypatch.setattr(bridge_mod, "READY_TIMEOUT_S", 0.0)
    manager = BridgeManager(runner=runner, port_open=lambda port: False,
                            sleep=lambda seconds: None)

    assert manager.start() is False
    assert manager.started_by_us is False
    assert manager.status is not None and manager.status.state == "ready_timeout"
    assert "stop" in runner.verbs(), "没就绪的桥要收掉, 别让它继续占端口/串口"
    assert not manager.owner_file.exists()


def test_start_and_stop_allow_the_unit_its_full_stop_budget() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    manager.start()
    manager.stop()

    timeouts = {
        call[2]: kwargs.get("timeout")
        for call, kwargs in zip(runner.calls, runner.call_kwargs)
    }
    assert timeouts["start"] >= bridge_mod._SYSTEMCTL_ACTION_TIMEOUT_S
    assert timeouts["stop"] >= bridge_mod._SYSTEMCTL_ACTION_TIMEOUT_S


def test_readiness_uses_the_configured_port() -> None:
    seen: list[int] = []
    port_up = {"value": False}

    def _popen(argv, **kwargs):
        port_up["value"] = True  # 进程起来后端口才就绪
        return _Proc()

    manager = BridgeManager(
        command="some-bridge", runner=_Runner(loaded=False), port=9123,
        popen=_popen,
        port_open=lambda port: seen.append(port) or (port == 9123 and port_up["value"]),
        process_listens=lambda pid, port: True, probe=lambda port: True,
        sleep=lambda seconds: None,
        process_identity=lambda pid: f"test:{pid}")

    assert manager.port == 9123
    assert manager.start() is True
    assert 9123 in seen


def test_unit_lookup_retries_after_a_transient_failure() -> None:
    """一次 systemctl 临时失败不能被缓存成"桥没装"。"""
    calls = {"show": 0}

    class _Flaky(_Runner):
        def __call__(self, argv, **kwargs):
            if argv[2] == "show":
                calls["show"] += 1
                if calls["show"] == 1:
                    raise OSError("系统总线还没起来")
            return super().__call__(argv, **kwargs)

    manager = BridgeManager(runner=_Flaky(loaded=True),
                            port_open=lambda port: True,
                            sleep=lambda seconds: None)
    assert manager.available is False
    assert manager.available is True


# ------------------------------------------------------------------ 归属标记

def test_owner_file_lives_under_the_state_dir(tmp_path, monkeypatch) -> None:
    state = tmp_path / "explicit-state"
    monkeypatch.setenv(bridge_mod.STATE_DIR_ENV, str(state))
    manager = BridgeManager(runner=_Runner(loaded=False))
    assert manager.owner_file == state / f"bridge-owner-{manager.port}.json"


def test_corrupt_owner_file_is_ignored(tmp_path, monkeypatch) -> None:
    """状态文件坏掉不能让程序起不来: 当作没有标记, 继续正常启动。"""
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    manager.owner_file.parent.mkdir(parents=True, exist_ok=True)
    manager.owner_file.write_text("not json", encoding="utf-8")

    assert manager.start() is True
    assert manager.status is not None and manager.status.state == "ready"


# ------------------------------------------------------------------ 环境变量

@pytest.mark.parametrize("value,expected", [
    ("1", True), ("true", True), ("YES", True), ("on", True),
    ("", False), ("0", False), ("no", False),
])
def test_keep_requested_reads_the_environment(monkeypatch, value, expected) -> None:
    monkeypatch.setenv(KEEP_ENV, value)
    assert keep_requested(value) is expected


def test_no_such_port_is_deliberately_nonexistent() -> None:
    """这个名字本身就是契约: 它不该指向任何真设备。"""
    assert NO_SUCH_PORT == "/dev/ttyDOES_NOT_EXIST"
    assert UNIT == "litearm-vr-bridge"
    assert os.path.exists(NO_SUCH_PORT) is False, "NO_SUCH_PORT 不能指向真设备"


def test_boot_unit_preserves_replacement_owner_at_exit():
    runner = _Runner(active=True)
    manager = _manager(runner)
    assert manager.start()
    _seed_owner(manager, mode="systemd", invocation_id="inv-1", main_pid=4242,
                owner_pid=9999, owner_identity="test:9999")
    assert not manager.prepare_release()
    manager.stop()
    assert runner.active and manager.owner_file.exists()


def test_rpc_failure_does_not_bypass_final_unit_stop():
    from litearm_studio_daemon.server import _teardown
    from unittest.mock import Mock

    runner = _Runner(active=True)
    manager = _manager(runner)
    assert manager.start()
    vr = Mock()
    vr.stop_teleop_and_upstream.side_effect = TimeoutError()
    _teardown(None, Mock(), vr, release_teleop=manager.prepare_release())
    vr.stop_teleop_and_upstream.assert_called_once()
    manager.stop()
    assert not runner.active


def test_unit_still_running_after_stop_keeps_marker():
    class StillRunning(_Runner):
        def __call__(self, argv, **kwargs):
            result = super().__call__(argv, **kwargs)
            if argv[2] == "stop":
                self.active = True
            return result

    manager = _manager(StillRunning())
    assert manager.start()
    manager.stop()
    assert manager.owner_file.exists()


def test_reopen_retries_transient_unit_lookup():
    class BusStarting(_Runner):
        def __call__(self, argv, **kwargs):
            if not self.calls:
                self.calls.append(list(argv))
                raise OSError("user bus temporarily unavailable")
            return super().__call__(argv, **kwargs)

    runner = BusStarting()
    manager = _manager(runner)
    assert manager.start()
    assert runner.verbs().count("start") == 1
    manager.stop()


@pytest.mark.parametrize("foreign,timeout,expected", [
    (False, False, "ready"),
    (True, False, "port_occupied"),
    (False, True, "start_failed"),
])
def test_reopen_during_stop_rechecks_listener(monkeypatch, foreign, timeout, expected):
    if timeout:
        monkeypatch.setattr(bridge_mod, "_SHUTDOWN_BUDGET_S", 0.0)

    class Stopping(_Runner):
        stopping = True

        def __call__(self, argv, **kwargs):
            result = super().__call__(argv, **kwargs)
            if self.stopping and "ActiveState" in argv:
                result.stdout = result.stdout.replace("ActiveState=active",
                                                      "ActiveState=deactivating")
            return result

    runner = Stopping(active=True)

    def finish_stop(_seconds):
        runner.stopping = runner.active = False

    manager = _manager(runner, sleep=finish_stop,
                       port_open=lambda _: runner.active or foreign)
    assert manager.start() is (expected == "ready")
    assert runner.verbs().count("start") == int(expected == "ready")
    assert manager.status.state == expected
    manager.stop()
