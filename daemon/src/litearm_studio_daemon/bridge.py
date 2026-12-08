"""VR 桥的生命周期 —— 上位机启动时拉起, 退出时收尾 (issue #11)。

谁读这个文件: 改启动路径的人, 以及回答"为什么关掉窗口桥也跟着停了"的人。

**为什么由守护进程管, 而不是只改 deb 的启动脚本。** 同一个程序有四种起法 ——
源码 `python -m`, `pip install -e` 后的 entry point, `.deb` 的 PyInstaller 产物,
Windows 单文件 —— 只有前一种看得见仓库里的 shell 脚本。把这件事放在 Python 里,
四种形态走同一条路径, 单元测试也只替一层。

**边界。** 本模块只拉起/停止**已经装好的**桥, 不安装它、不猜机型、不改它的配置:
配置面是桥下发的 (`config.schema`), 页面按它渲染 (见前端 `VrConfigDialog`)。
桥起不来时如实说"桥不在线"; 本次进程照常按普通模式连机械臂 (不把串口让出去),
页面照旧可用 —— VR 通道本来就会自己重连。

**不抢串口。** VR 遥操时机械臂那条 USB CDC 归桥的 follow 服务独占。本模块对外
交出 :data:`NO_SUCH_PORT`, 由启动路径在**桥确实可用**且本进程没被显式指定
`--port` 时使用 —— 与旧文档里那种"启动器传 `--port /dev/ttyDOES_NOT_EXIST`"是
同一件事, 只是移进了 Python, 不再依赖某一种启动器。桥没装/起不来时不交串口:
那时让出去只会得到一个"控制台和 VR 都不能用"的进程。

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
from dataclasses import asdict, dataclass
from typing import Any, Callable, List, Optional

from . import obs

log = logging.getLogger(__name__)

__all__ = [
    "BridgeManager",
    "BridgeStatus",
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

#: 桥默认在听的 WebSocket 端口 (头显那条边)。命令式启动没有 systemd 可以问,
#: 只能看端口。**不把 zenoh 的 7447 算进来**: 同机的 `litearm-server` 默认也听它,
#: 拿它当判据会把别的服务当成桥, 于是本程序以为"桥已在线"而不去拉。
#:
#: 这个默认值只是兜底: `BridgeManager(port=...)` (来自 `--bridge-port`) 优先,
#: 其次是桥自己也读的环境变量 `BRIDGE_PORT`。自定义端口时三处必须一致。
DEFAULT_READY_PORT = 8765

#: `systemctl` 这类短查询 (show / is-active) 的等待上限。用户系统总线没起来时会
#: 立刻报错, 这里只是兜底。
_SYSTEMCTL_TIMEOUT_S = 6.0

#: systemd 单元自己写了 `TimeoutStopSec=30`，收尾还要每臂 1.5s latch + 每受管进程
#: 最多 5s；6s 明显不够。命令式启动停进程走的是**同一份收尾逻辑**，所以两处共用
#: 这个预算，别再各写一个 45 让它们迟早漂开。
_SHUTDOWN_BUDGET_S = 45.0
_SYSTEMCTL_ACTION_TIMEOUT_S = _SHUTDOWN_BUDGET_S

#: 拉起桥之后等 WebSocket 端口就绪的上限。桥是常驻进程, 冷启动通常 1s 内。
READY_TIMEOUT_S = 15.0

#: 停命令式进程时等它收尾的上限。桥的 `close()` 与 systemd 那条路是同一份收尾逻辑:
#: 每臂 1.5s latch + 每个受管进程最多 5s, 而受管进程各自在独立 session 里 —— 主进程
#: 被强杀之后兜底杀不到它们。10s 不够走完, 给到与 `TimeoutStopSec=30` 同一个量级的
#: 45s; 真到超时才 SIGKILL 主进程。
STOP_TIMEOUT_S = _SHUTDOWN_BUDGET_S


@dataclass(frozen=True)
class BridgeStatus:
    """一次启动的结局 —— 经 `vr_conn` 交给页面, 让"桥不在线"能说出下一步。

    `state` 是稳定的机器可读名 (页面按它选文案与命令):

    * ``not_installed``: 本机既没有 unit, 也没给 `--bridge-cmd`;
    * ``reused``: 启动前已经在跑, 本次不接管;
    * ``ready``: 本次拉起并就绪;
    * ``start_failed``: systemd/Popen 启动失败;
    * ``ready_timeout``: 拉起了, 但在 `READY_TIMEOUT_S` 内端口未就绪, 已收掉;
    * ``not_managed`` / ``remote`` / ``console_owns_serial`` / ``fake`` /
      ``vr_disabled``: 本次启动没有桥管理器, 由 `__main__` 按启动形状填。
    """

    state: str
    mode: str = ""
    port: Optional[int] = None
    command: Optional[str] = None
    endpoint: Optional[str] = None

    def as_dict(self) -> dict:
        """JSON 安全的形状 (`None` 字段保留, 页面按 `state` 取用)。"""
        return asdict(self)


def _resolve_port(port: Optional[int]) -> int:
    """显式参数 > 环境变量 `BRIDGE_PORT` > 默认 8765。"""
    if port is not None:
        return int(port)
    raw = (os.environ.get("BRIDGE_PORT") or "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    return DEFAULT_READY_PORT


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
        port: Optional[int] = None,
        runner: Optional[Callable[..., Any]] = None,
        popen: Optional[Callable[..., Any]] = None,
        port_open: Optional[Callable[[int], bool]] = None,
        sleep: Optional[Callable[[float], None]] = None,
    ) -> None:
        self._command = (command or "").strip() or None
        self._unit = unit
        self._keep = bool(keep)
        self._port = _resolve_port(port)
        self._run = runner or subprocess.run
        self._popen = popen or subprocess.Popen
        self._port_open = port_open or _port_open
        self._sleep = sleep or time.sleep
        self._proc: Optional[Any] = None
        self._started_by_us = False
        #: 只缓存**确定**的答案 (loaded / not-found); 一次临时 systemctl 失败不缓存。
        self._unit_loaded: Optional[bool] = None
        #: `start()` 的结局; 页面经 `vr_conn` 的 `bridge` 字段读它 (issue #14)。
        self._status: Optional[BridgeStatus] = None

    # ------------------------------------------------------------------ 探询
    @property
    def started_by_us(self) -> bool:
        return self._started_by_us

    @property
    def status(self) -> Optional[BridgeStatus]:
        """`start()` 的结局; `None` = 还没跑过。"""
        return self._status

    @property
    def port(self) -> int:
        """判活/等就绪用的 WebSocket 端口。"""
        return self._port

    def _systemctl(self, *args: str, timeout: float = _SYSTEMCTL_TIMEOUT_S) -> Any:
        return self._run(["systemctl", "--user", *args],
                         capture_output=True, text=True, timeout=timeout)

    def _unit_is_loaded(self) -> bool:
        if self._unit_loaded is not None:
            return self._unit_loaded
        try:
            completed = self._systemctl("show", "-p", "LoadState", "--value",
                                        self._unit)
        except (OSError, subprocess.SubprocessError):
            # 临时失败 (总线没起来 / 超时) 不等于"没装": 不缓存, 下次再问。
            return False
        state = (completed.stdout or "").strip()
        if state == "loaded":
            self._unit_loaded = True
            return True
        if state in ("not-found", "masked"):
            self._unit_loaded = False
            return False
        # 有返回码但 LoadState 不明确: 同样按临时失败处理, 不缓存。
        return False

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
        return self._port_open(self._port)

    def is_ready(self) -> bool:
        """桥的 WebSocket 端口是否已经在听。"""
        return self._any_ready_port()

    def is_running(self) -> bool:
        if self._command is not None:
            # 本进程拉起的进程还活着就是在跑; 别人那份只能看配置的端口。
            if self._proc is not None and self._proc.poll() is None:
                return True
            return self._any_ready_port()
        return self._unit_active()

    def _wait_ready(self, timeout_s: Optional[float] = None) -> bool:
        """等桥的 WebSocket 端口就绪; 进程/单元中途退出立刻失败。"""
        timeout_s = READY_TIMEOUT_S if timeout_s is None else timeout_s
        deadline = time.monotonic() + timeout_s
        next_active_check = time.monotonic() + 1.0
        while True:
            if self._proc is not None and self._proc.poll() is not None:
                return False
            if self._any_ready_port():
                return True
            now = time.monotonic()
            if self._command is None and now >= next_active_check:
                if not self._unit_active():
                    return False
                next_active_check = now + 1.0
            if now >= deadline:
                return False
            self._sleep(0.2)

    # ------------------------------------------------------------------ 起停
    def start(self) -> bool:
        """确保桥在跑并就绪。返回"现在是否可用"。

        * 启动前已在跑: 复用, 不记为本进程拉起 (退出时也不停它)。
        * 本次拉起: 等 WebSocket 端口就绪; 失败或超时则收掉本次拉起的那一份,
          绝不把"进程 fork 成功"当成"桥起来了"。
        """
        if not self.available:
            log.info("VR 桥未安装 (没有 %s 单元, 也没设 %s), 本次由界面自行等待桥上线",
                     self._unit, CMD_ENV)
            self._status = BridgeStatus("not_installed", mode="none",
                                        port=self._port, command=self._command)
            return False
        mode = "command" if self._command is not None else "systemd"
        if self.is_running():
            # 已在跑的不归我们管: 退出时也不去停它 (可能是开机自启或现场手工起的)。
            # 端口可能还在起, VR 通道自己会重连, 不在这里等。
            log.info("VR 桥已在运行, 复用它；本次退出不会停它")
            self._status = BridgeStatus("reused", mode=mode, port=self._port,
                                        command=self._command)
            return True
        if self._command is not None:
            started = self._start_command()
        else:
            started = self._start_unit()
        if not started:
            self._status = BridgeStatus("start_failed", mode=mode, port=self._port,
                                        command=self._command)
            return False
        if self._wait_ready():
            log.info("VR 桥已就绪 (端口 %d)", self._port)
            obs.info(obs.BRIDGE_STARTED, body="VR 桥已就绪",
                     fields={"mode": mode, "port": self._port})
            self._status = BridgeStatus("ready", mode=mode, port=self._port,
                                        command=self._command)
            return True
        log.warning("VR 桥已拉起但 %gs 内未在端口 %d 就绪, 收掉本次拉起的那份",
                    READY_TIMEOUT_S, self._port)
        obs.warning(obs.BRIDGE_START_FAILED, body="VR 桥拉起后未就绪",
                    fields={"mode": mode, "port": self._port,
                            "reason": "ready_timeout"})
        self._status = BridgeStatus("ready_timeout", mode=mode, port=self._port,
                                    command=self._command)
        self.stop(force=True)
        return False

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
        log.info("已拉起 VR 桥进程, 等待端口 %d 就绪", self._port)
        return True

    def _start_unit(self) -> bool:
        try:
            completed = self._systemctl("start", self._unit,
                                        timeout=_SYSTEMCTL_ACTION_TIMEOUT_S)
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
        log.info("已启动 VR 桥服务 %s, 等待端口 %d 就绪", self._unit, self._port)
        return True

    def stop(self, *, force: bool = False) -> None:
        """停掉**本次由本程序拉起**的桥。不是自己拉起的一律不动。

        ``force`` 用于启动失败后的清理: 此时即使 ``--keep-bridge`` 也不留。
        """
        if not self._started_by_us:
            return
        self._started_by_us = False
        if self._keep and not force:
            log.info("%s 已设置, 退出后保留 VR 桥", KEEP_ENV)
            obs.info(obs.BRIDGE_KEPT, body="退出后保留 VR 桥",
                     fields={"mode": "command" if self._proc else "systemd"})
            return
        if self._proc is not None:
            self._stop_command()
            return
        try:
            completed = self._systemctl("stop", self._unit,
                                        timeout=_SYSTEMCTL_ACTION_TIMEOUT_S)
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
