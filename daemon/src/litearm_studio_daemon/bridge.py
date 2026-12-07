"""VR 桥的生命周期 —— 上位机启动时拉起, 退出时收尾 (issue #11)。

谁读这个文件: 改启动路径的人, 以及回答"为什么关掉窗口桥也跟着停了"的人。

**为什么由守护进程管, 而不是只改 deb 的启动脚本。** 同一个程序有四种起法 ——
源码 `python -m`, `pip install -e` 后的 entry point, `.deb` 的 PyInstaller 产物,
Windows 单文件 —— 只有前一种看得见仓库里的 shell 脚本。把这件事放在 Python 里,
四种形态走同一条路径, 单元测试也只替一层。

**边界。** 本模块只拉起/停止**已经装好的**桥, 不安装它、不猜机型、不改它的配置:
配置面是桥下发的 (`config.schema`), 页面按它渲染 (见前端 `VrConfigDialog`)。
桥起不来时如实说"桥不在线", 页面照旧可用 —— VR 通道本来就会自己重连。

**不抢串口。** VR 遥操时机械臂那条 USB CDC 归桥的 follow 服务独占。本模块对外
交出 :data:`NO_SUCH_PORT`, 由启动路径在本进程没被显式指定 `--port` 时使用 ——
与旧文档里那种"启动器传 `--port /dev/ttyDOES_NOT_EXIST`"是同一件事, 只是移进了
Python, 不再依赖某一种启动器。

**只停自己拉起的。** 启动前已经在跑的桥不归我们管 (可能是 systemd 开机自启、也可能
是现场手工起的), 退出时也不去停它。`LITEARM_KEEP_BRIDGE=1` / `--keep-bridge` 则让
本程序拉起的那一份也留下 —— 头显脱离界面继续遥操时用。
"""
from __future__ import annotations

import logging
import os
import shlex
import signal
import socket
import subprocess
import time
from typing import Any, Callable, List, Optional

from . import obs

log = logging.getLogger(__name__)

__all__ = [
    "BridgeManager",
    "CMD_ENV",
    "KEEP_ENV",
    "NO_SUCH_PORT",
    "UNIT",
    "keep_requested",
]

#: 让 daemon 不去连机械臂串口: VR 遥操时那条串口由桥的 follow 服务独占。
#: 名字本身就说明用意 —— 它不存在, 于是自动发现与打开都会如实失败, 不会碰任何真设备。
NO_SUCH_PORT = "/dev/ttyDOES_NOT_EXIST"

#: 桥的 systemd 用户级单元名。两种装法 (源码检出 / 一体包) 都叫这个名字, 所以它是
#: 稳定的契约; 单元指向哪份代码与配置不归这里管。
UNIT = "litearm-vr-bridge"

#: 显式指定启动命令 (排障 / 非 systemd 环境 / 单元被别的名字占用时)。给了它就不再
#: 走 systemd —— 显式的选择不做退让。
CMD_ENV = "LITEARM_VR_BRIDGE_CMD"

#: 退出时保留桥 (头显脱离界面继续遥操)。
KEEP_ENV = "LITEARM_KEEP_BRIDGE"

#: 桥起来后一定在听的 WebSocket 端口 (头显那条边)。命令式启动没有 systemd 可以问,
#: 只能看端口。**不把 zenoh 的 7447 算进来**: 同机的 `litearm-server` 默认也听它,
#: 拿它当判据会把别的服务当成桥, 于是本程序以为"桥已在线"而不去拉。
READY_PORTS = (8765,)

#: `systemctl` 这类短命令的等待上限。用户系统总线没起来时会立刻报错, 这里只是兜底。
_SYSTEMCTL_TIMEOUT_S = 6.0

#: 停桥时等它自己收掉受管进程 (follow/teleop) 的上限。systemd 单元自己写了
#: `TimeoutStopSec=30`, 但那是"由 systemd 收", 这里只是别再挂更久。
STOP_TIMEOUT_S = 10.0


def keep_requested(value: Optional[str] = None) -> bool:
    """`LITEARM_KEEP_BRIDGE=1/true/yes/on` 视为真。空值 / 未设 = 退出时停桥。"""
    text = (os.environ.get(KEEP_ENV, "") if value is None else value).strip().lower()
    return text in ("1", "true", "yes", "on")


def _port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.25) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


class BridgeManager:
    """拉起并收尾 `litearm-vr-bridge`。

    可注入的四个点 (`runner` / `popen` / `port_open` / `sleep`) 只为单元测试 ——
    生产路径一个参数都不传。
    """

    def __init__(
        self,
        *,
        command: Optional[str] = None,
        unit: str = UNIT,
        keep: bool = False,
        runner: Optional[Callable[..., Any]] = None,
        popen: Optional[Callable[..., Any]] = None,
        port_open: Optional[Callable[[int], bool]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._command = (command or "").strip() or None
        self._unit = unit
        self._keep = bool(keep)
        self._run = runner or subprocess.run
        self._popen = popen or subprocess.Popen
        self._port_open = port_open or _port_open
        self._sleep = sleep or time.sleep
        self._proc: Optional[Any] = None
        self._started_by_us = False
        #: `LoadState` 查一次就够: 一个进程的生命周期里单元不会被装上或卸掉。
        self._unit_loaded: Optional[bool] = None

    # ------------------------------------------------------------------ 探询
    @property
    def started_by_us(self) -> bool:
        return self._started_by_us

    def _systemctl(self, *args: str) -> Any:
        return self._run(["systemctl", "--user", *args],
                         capture_output=True, text=True,
                         timeout=_SYSTEMCTL_TIMEOUT_S)

    def _unit_is_loaded(self) -> bool:
        if self._unit_loaded is None:
            try:
                completed = self._systemctl("show", "-p", "LoadState", "--value",
                                            self._unit)
            except (OSError, subprocess.SubprocessError):
                self._unit_loaded = False
            else:
                self._unit_loaded = (
                    completed.returncode == 0
                    and (completed.stdout or "").strip() == "loaded"
                )
        return bool(self._unit_loaded)

    @property
    def available(self) -> bool:
        """这台机器上有没有可拉起的桥 (显式命令, 或已装的 systemd 单元)。"""
        return self._command is not None or self._unit_is_loaded()

    def _unit_active(self) -> bool:
        try:
            completed = self._systemctl("is-active", "--quiet", self._unit)
        except (OSError, subprocess.SubprocessError):
            return False
        return completed.returncode == 0

    def _any_ready_port(self) -> bool:
        return any(self._port_open(port) for port in READY_PORTS)

    def is_running(self) -> bool:
        if self._command is not None:
            # 命令式启动没有可查询的状态; 端口在听就算在跑。
            return self._any_ready_port()
        return self._unit_active()

    # ------------------------------------------------------------------ 起停
    def start(self) -> bool:
        """桥没在跑就拉起。返回"这次是不是我们拉起的"。"""
        if not self.available:
            log.info("VR 桥未安装 (没有 %s 单元, 也没设 %s), 本次由界面自行等待桥上线",
                     self._unit, CMD_ENV)
            return False
        if self.is_running():
            # 已在跑的不归我们管: 退出时也不去停它 (可能是开机自启或现场手工起的)。
            log.info("VR 桥已在运行, 复用它；本次退出不会停它")
            return False
        if self._command is not None:
            return self._start_command()
        return self._start_unit()

    def _start_command(self) -> bool:
        assert self._command is not None
        argv: List[str] = shlex.split(self._command)
        try:
            self._proc = self._popen(argv, start_new_session=True)
        except (OSError, ValueError) as exc:
            log.warning("拉起 VR 桥失败 (%s): %s", self._command, exc)
            obs.warning(obs.BRIDGE_START_FAILED,
                        body=f"拉起 VR 桥失败: {exc}",
                        fields={"mode": "command", "command": self._command})
            return False
        self._started_by_us = True
        log.info("已拉起 VR 桥: %s", self._command)
        obs.info(obs.BRIDGE_STARTED, body="已拉起 VR 桥",
                 fields={"mode": "command", "command": self._command})
        return True

    def _start_unit(self) -> bool:
        try:
            completed = self._systemctl("start", self._unit)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("启动 %s 失败: %s", self._unit, exc)
            obs.warning(obs.BRIDGE_START_FAILED,
                        body=f"启动 VR 桥服务失败: {exc}",
                        fields={"mode": "systemd", "unit": self._unit})
            return False
        if completed.returncode != 0:
            detail = ((completed.stderr or completed.stdout or "").strip()
                      or f"systemctl 返回 {completed.returncode}")
            log.warning("启动 %s 失败: %s", self._unit, detail)
            obs.warning(obs.BRIDGE_START_FAILED,
                        body=f"启动 VR 桥服务失败: {detail}",
                        fields={"mode": "systemd", "unit": self._unit,
                                "returncode": int(completed.returncode)})
            return False
        self._started_by_us = True
        log.info("已启动 VR 桥服务 %s", self._unit)
        obs.info(obs.BRIDGE_STARTED, body="已启动 VR 桥服务",
                 fields={"mode": "systemd", "unit": self._unit})
        return True

    def stop(self) -> None:
        """停掉**本次由本程序拉起**的桥。不是自己拉起的一律不动。"""
        if not self._started_by_us:
            return
        self._started_by_us = False
        if self._keep:
            log.info("%s 已设置, 退出后保留 VR 桥", KEEP_ENV)
            obs.info(obs.BRIDGE_KEPT, body="退出后保留 VR 桥",
                     fields={"mode": "command" if self._proc else "systemd"})
            return
        if self._proc is not None:
            self._stop_command()
            return
        try:
            completed = self._systemctl("stop", self._unit)
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("停止 %s 失败: %s", self._unit, exc)
            obs.warning(obs.BRIDGE_STOP_FAILED,
                        body=f"停止 VR 桥服务失败: {exc}",
                        fields={"mode": "systemd", "unit": self._unit})
            return
        if completed.returncode != 0:
            detail = ((completed.stderr or completed.stdout or "").strip()
                      or f"systemctl 返回 {completed.returncode}")
            log.warning("停止 %s 失败: %s", self._unit, detail)
            obs.warning(obs.BRIDGE_STOP_FAILED,
                        body=f"停止 VR 桥服务失败: {detail}",
                        fields={"mode": "systemd", "unit": self._unit,
                                "returncode": int(completed.returncode)})
            return
        log.info("已停止 VR 桥服务 %s", self._unit)
        obs.info(obs.BRIDGE_STOPPED, body="已停止 VR 桥服务",
                 fields={"mode": "systemd", "unit": self._unit})

    def _stop_command(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            if os.name == "posix":
                os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
            else:
                proc.terminate()
        except (OSError, ProcessLookupError):
            return
        try:
            proc.wait(timeout=STOP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            try:
                if os.name == "posix":
                    os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                else:
                    proc.kill()
            except (OSError, ProcessLookupError):
                pass
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                log.warning("VR 桥进程 %.0fs 内没有退出, 不再等它", STOP_TIMEOUT_S)
        log.info("已停止 VR 桥进程")
        obs.info(obs.BRIDGE_STOPPED, body="已停止 VR 桥进程", fields={"mode": "command"})
