"""VR 桥生命周期用例 —— issue #11 的两种归属与两种停法。

这里钉的是**判据**: 什么算"已在运行"、什么算"我们拉起的"、`--keep-bridge` 时停不停。
真去碰 systemd 的部分全部由注入的 runner 替掉 —— 单测不该重启这台机器上的服务。
"""
from __future__ import annotations

import subprocess

import pytest

from litearm_studio_daemon import bridge as bridge_mod
from litearm_studio_daemon.bridge import (
    BridgeManager,
    KEEP_ENV,
    NO_SUCH_PORT,
    UNIT,
    keep_requested,
)


class _Completed:
    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _Runner:
    """按 systemctl 子命令回答, 并记下每一次调用。"""

    def __init__(self, *, loaded: bool = True, active: bool = False,
                 start_rc: int = 0, stop_rc: int = 0) -> None:
        self.loaded = loaded
        self.active = active
        self.start_rc = start_rc
        self.stop_rc = stop_rc
        self.calls: list[list[str]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append(list(argv))
        verb = argv[2]
        if verb == "show":
            return _Completed(0 if self.loaded else 1,
                              "loaded\n" if self.loaded else "not-found\n")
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
    return BridgeManager(runner=runner, **kwargs)


# ------------------------------------------------------------------ 单元不存在

def test_unavailable_when_neither_unit_nor_command() -> None:
    runner = _Runner(loaded=False)
    manager = _manager(runner)
    assert manager.available is False
    assert manager.start() is False
    manager.stop()
    assert runner.verbs() == ["show"], "单元都没有, 不该去 start/stop"


# ------------------------------------------------------------------ systemd

def test_starts_the_unit_when_it_is_not_running() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)

    assert manager.start() is True
    assert manager.started_by_us is True
    assert runner.verbs() == ["show", "is-active", "start"]

    manager.stop()
    assert runner.verbs()[-1] == "stop"
    assert manager.started_by_us is False


def test_does_not_own_or_stop_a_bridge_that_was_already_running() -> None:
    """启动前已在跑 (systemd 自启 / 现场手工) ⇒ 不接管, 退出时也不停。"""
    runner = _Runner(loaded=True, active=True)
    manager = _manager(runner)

    assert manager.start() is False
    assert manager.started_by_us is False

    manager.stop()
    assert "stop" not in runner.verbs()


def test_keep_bridge_leaves_our_own_bridge_running() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner, keep=True)

    assert manager.start() is True
    manager.stop()
    assert "stop" not in runner.verbs()
    assert manager.started_by_us is False


def test_start_failure_is_reported_and_not_owned() -> None:
    runner = _Runner(loaded=True, active=False, start_rc=1)
    manager = _manager(runner)

    assert manager.start() is False
    assert manager.started_by_us is False
    manager.stop()
    assert "stop" not in runner.verbs()


def test_stop_failure_is_tolerated() -> None:
    runner = _Runner(loaded=True, active=False)
    manager = _manager(runner)
    manager.start()

    runner.stop_rc = 1
    manager.stop()  # 不抛: 退出路径上最不该做的事就是再掀一次桌子
    assert runner.verbs()[-1] == "stop"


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


def test_command_mode_starts_a_process_and_stops_its_group(monkeypatch) -> None:
    started: list[list[str]] = []
    proc = _Proc()

    def _popen(argv, **kwargs):
        started.append(list(argv))
        return proc

    signalled: list[tuple[int, int]] = []
    monkeypatch.setattr(bridge_mod.os, "getpgid", lambda pid: pid)
    monkeypatch.setattr(bridge_mod.os, "killpg",
                        lambda pgid, sig: signalled.append((pgid, sig)))

    port_up = {"value": False}
    manager = BridgeManager(
        command="some-bridge --flag",
        runner=_Runner(loaded=False),
        popen=_popen,
        port_open=lambda port: port_up["value"],
    )

    assert manager.available is True
    assert manager.start() is True
    assert started == [["some-bridge", "--flag"]]
    assert proc.alive is True

    port_up["value"] = True  # 桥已经在跑: 再 start 一次不该再拉一个
    manager2 = BridgeManager(
        command="some-bridge --flag", runner=_Runner(loaded=False), popen=_popen,
        port_open=lambda port: True)
    assert manager2.start() is False

    manager.stop()
    assert signalled and signalled[0][0] == proc.pid
    assert proc.alive is False


def test_command_mode_failure_does_not_claim_ownership() -> None:
    def _popen(argv, **kwargs):
        raise OSError("no such file")

    manager = BridgeManager(command="nope", runner=_Runner(loaded=False),
                            popen=_popen, port_open=lambda port: False)
    assert manager.start() is False
    assert manager.started_by_us is False


# ------------------------------------------------------------------ 环境变量

@pytest.mark.parametrize("value,expected", [
    ("1", True), ("true", True), ("YES", True), ("on", True),
    ("", False), ("0", False), ("no", False),
])
def test_keep_requested_reads_the_environment(monkeypatch, value, expected) -> None:
    monkeypatch.setenv(KEEP_ENV, value)
    assert keep_requested() is expected


def test_no_such_port_is_deliberately_nonexistent() -> None:
    """这个名字本身就是契约: 它不该指向任何真设备。"""
    assert NO_SUCH_PORT == "/dev/ttyDOES_NOT_EXIST"
    assert UNIT == "litearm-vr-bridge"
    assert subprocess.run(["test", "-e", NO_SUCH_PORT], check=False).returncode != 0
