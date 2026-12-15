本文说明如何安装 LiteArm VR Studio 发布版，适用于直接下载发布文件、不从源码构建的用户。

# 安装 LiteArm VR Studio

每个版本都为两个平台发布同一个程序。程序自带 Python 运行时、机械臂 SDK、夹爪 SDK、USB DFU 烧录引擎和网页界面，无需安装 Python、Node.js，也无需下载源码仓库。

## 1. 发布文件说明

| 文件 | 平台 | 说明 |
| :--- | :--- | :--- |
| `litearm-vr-studio-<版本号>_amd64.deb` | Ubuntu 22.04+、Debian 12+ | 安装包，见 § 2 |
| `litearm-vr-studio-<版本号>-linux-amd64` | 其他 64 位 x86 Linux | 单文件可执行程序，见 § 3 |
| `litearm-vr-studio-<版本号>-windows-amd64.exe` | 64 位 x86 Windows | 同一程序的 `.exe` 版本，见 § 4 |
| `<文件名>.sha256` | — | 同目录文件的 SHA-256 校验值 |

只发布以上架构。arm64 设备无法运行这些文件，请从源码构建。

**Ubuntu 和 Debian 请安装 `.deb`。** 只有它能完成单文件版做不到的三件事：自动设置执行权限、授予机械臂串口访问权限、在应用列表中添加入口。

Linux 单文件版刻意不带扩展名，因此：

- 从 GitHub 下载后权限为 `0644`，**没有执行权限**，必须先执行 `chmod +x`，否则运行时提示 `Permission denied`；
- 在文件管理器中双击，会提示「不受信任的应用程序启动器」，或把它当作文本打开。请按 § 3.3 在终端中运行。

**VR 遥操要求桥与上位机同机。** 桥（`litearm-vr-bridge`）由单独的 `litearm-vr-bundle` 包发布，必须安装在运行 LiteArm VR Studio 的**同一台机器**上；不支持把桥部署到另一台主机。`--vr-endpoint` 仅供开发与调试。

## 2. 在 Ubuntu 或 Debian 上安装

### 2.1 下载并校验

在下载目录执行以下命令。示例使用 0.4.1 版本；最新版本见[发布页](https://github.com/nexform-tech/litearm-vr-studio/releases)，请把 `version` 改成对应版本号。

```bash
mkdir -p ~/Downloads
cd ~/Downloads
version=0.4.1
base="https://github.com/nexform-tech/litearm-vr-studio/releases/download/v${version}"
curl -LO "$base/litearm-vr-studio_${version}_amd64.deb"
curl -LO "$base/litearm-vr-studio_${version}_amd64.deb.sha256"
sha256sum -c "litearm-vr-studio_${version}_amd64.deb.sha256"
# litearm-vr-studio_0.4.1_amd64.deb: OK
```

### 2.2 安装

```bash
cd ~/Downloads
sudo apt install ./litearm-vr-studio_0.4.1_amd64.deb
```

请使用 `apt install ./文件名.deb`，不要用 `dpkg -i`。apt 会自动处理依赖，并在系统低于 Ubuntu 22.04 / Debian 12 时拒绝安装，避免装好后因缺少 `GLIBC_2.35` 无法启动。

窗口由**系统自带**的 GTK 3 与 WebKitGTK 4.1 绘制：apt 会把 `gir1.2-webkit2-4.1`（以及随之而来的 GTK、GLib、gdk-pixbuf 加载器、GIO 模块）作为依赖装上。包里再带一份同样的库曾经导致 Ubuntu 24.04 上窗口打不开，所以机器上只有一份，就是系统那一份。

### 2.3 启动

安装后 `litearm-vr-studio` 命令可直接使用，应用列表中也会出现 **LiteArm VR Studio**。两种方式都可以启动程序。

```bash
litearm-vr-studio
litearm-vr-studio --fake     # 离线模式：无需硬件的完整会话
```

程序会打印监听地址（默认 `http://127.0.0.1:49321/`）并打开窗口。端口被占用时会自动换用下一个空闲端口，**请以打印出的地址为准**。这个窗口就是完整的操作界面，而且它属于这个程序：**关掉窗口就是退出程序**。最后一个 Studio 会话退出时会停止已核实的本地 systemd 桥服务，包括开机自启的桥。再次打开会重新启动服务。指定 `--keep-bridge` 时保留桥。刷新页面不会退出——只有关窗口才会。

在一个实例还在跑的时候再次启动 `litearm-vr-studio`，不会另起第二个程序，而是**把那个实例的窗口抬到前面**。这一点很要紧：第二个程序驱动不了同一条臂——串口（或持有它的桥）归第一个进程管理。显式要求某种会话的选项（`--port`、`--fake`、`--can-channel`、`--ui-dir` 等）例外，它们会另起一个实例，因为复用等于把这些选择静默丢掉。**版本不同**的在跑实例也不复用：装了新版之后，新版会照常启动。要无界面运行用 `litearm-vr-studio --no-open`，那时界面可以用浏览器连打印出的地址。

### 2.4 安装包写入的内容

| 路径 | 用途 |
| :--- | :--- |
| `/usr/bin/litearm-vr-studio` | 启动程序的命令 |
| `/usr/lib/litearm-vr-studio/litearm-vr-studio-daemon` | 可执行程序；它自带的 `_internal/` 目录就在旁边，两者要一起留着 |
| `/usr/share/applications/litearm-vr-studio.desktop` | 应用列表入口 |
| `/usr/share/icons/hicolor/*/apps/litearm-vr-studio.png` | 图标 |
| `/usr/lib/udev/rules.d/60-litearm-vr-studio.rules` | 允许当前登录的桌面用户访问机械臂串口，无需加入 `dialout` 组 |

这条 udev 规则通过 systemd-logind 的 ACL（`TAG+="uaccess"`）生效，只对桌面登录有效。通过 SSH 登录时请按 § 5 操作。

### 2.5 卸载

```bash
sudo apt remove litearm-vr-studio
```

设置文件保留在 `~/.config/litearm-vr-studio/`，日志在 `~/.local/state/litearm-vr-studio/`，见 § 8。

## 3. 在 Linux 上安装单文件版

适用于非 Ubuntu / Debian 的 Linux，或没有 root 权限的情况。

### 3.1 下载

在你想存放程序的目录执行以下命令。

```bash
mkdir -p ~/Applications
cd ~/Applications
version=0.4.1
base="https://github.com/nexform-tech/litearm-vr-studio/releases/download/v${version}"
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64"
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64.sha256"
```

### 3.2 校验

```bash
cd ~/Applications
sha256sum -c litearm-vr-studio-0.4.1-linux-amd64.sha256
# litearm-vr-studio-0.4.1-linux-amd64: OK
```

`.sha256` 文件里记录的是可执行文件的文件名，因此两个文件必须放在同一目录下，`sha256sum -c` 才能通过。移动了可执行文件，就要连同校验文件一起移动。

### 3.3 设置执行权限并运行

```bash
cd ~/Applications
chmod +x litearm-vr-studio-0.4.1-linux-amd64
./litearm-vr-studio-0.4.1-linux-amd64
```

程序会打印监听地址（默认 `http://127.0.0.1:49321/`）并自动打开窗口。端口被占用时请以打印出的地址为准。

### 3.4 运行要求

| 要求 | 说明 |
| :--- | :--- |
| glibc 2.35 及以上 | 即 Ubuntu 22.04+、Debian 12+。在 Ubuntu 20.04 上程序无法启动，终端提示缺少 `GLIBC_2.35` |
| GTK 3 与 WebKitGTK 4.1 | 窗口由系统自带的 WebKitGTK 绘制，可执行文件里不带它。Ubuntu / Debian 上执行 `sudo apt install gir1.2-webkit2-4.1` 即可。缺了它会打印 `无法打开应用窗口: 没有可用的 webview 后端` 与三条出路，并以状态码 3 退出，而不是打开窗口 |
| `$TMPDIR` 可执行 | 每次启动都会把整包解压到 `$TMPDIR`（默认 `/tmp`）并从中运行。`/tmp` 以 `noexec` 挂载时无法启动，请把 `TMPDIR` 指向普通目录 |
| 浏览器（可选） | 仅当你想用浏览器代替内置窗口时：用 `litearm-vr-studio --no-open` 启动，再打开它打印出的地址 |
| 串口访问权限 | 仅连接真实机械臂时需要，见 § 5 |

启动需要几秒钟，这是解压造成的，属于正常现象。

### 3.5 常用命令行参数

| 参数 | 作用 |
| :--- | :--- |
| `--fake` | 用模拟机械臂运行完整会话，无需硬件 |
| `--fake-unactivated` | 与 `--fake` 合用：把模拟机械臂标成未激活，点**使能**会被固件以激活错误拒绝。本版没有激活页可走 |
| `--port /dev/ttyACM1` | 指定自动发现没有选中的串口设备 |
| `--http-port 9000` | 改用其他 HTTP 端口 |
| `--no-open` | 不自动打开浏览器窗口 |
| `--no-gripper` | 不启动夹爪会话 |
| `--can-channel can0` | 指定夹爪所在的 SocketCAN 接口 |
| `--no-can-setup` | 不尝试通过 `pkexec` 拉起 CAN 接口 |
| `--verbose` | 输出调试日志 |

完整参数见 `litearm-vr-studio --help`；单文件版请执行 `./litearm-vr-studio-0.4.1-linux-amd64 --help`。

## 4. 在 Windows 上安装

从同一发布页下载 `litearm-vr-studio-<版本号>-windows-amd64.exe`，双击运行即可，不需要其他组件，打开的是同一个窗口。

出现的只有应用窗口：可执行文件按**图形子系统**打包，Windows 不会再配一个控制台窗口。双击到窗口出来之间有几秒：单文件版每次启动都要把整包解到 `%TEMP%`，之后才是内嵌浏览器的初始化。程序若起不来，原因会以对话框弹出，完整记录见 [docs/LOGS.md](LOGS.md) 里指出的那个日志文件。想在终端里读同样的消息，就从 `cmd` 或 PowerShell 启动它 —— 它会把输出接回那个终端。

校验下载文件：在文件所在目录执行以下命令，并将输出与 `.sha256` 文件的内容比对。

```powershell
certutil -hashfile litearm-vr-studio-0.4.1-windows-amd64.exe SHA256
```

可执行文件没有代码签名，首次运行时 Windows 会提示「Windows 已保护你的电脑」。点击**更多信息**，再点击**仍要运行**，否则程序无法启动。**不要**为此关闭整台电脑的 SmartScreen。

## 5. 授予串口访问权限（单文件版）

安装了 `.deb` 的用户可跳过本节，安装包里的 udev 规则已经授权。

机械臂以 USB CDC 设备出现，VID:PID 为 `1d50:606f`，属于 `dialout` 组。没有访问权限时，界面能打开，但始终连不上机械臂。

```bash
sudo usermod -aG dialout "$USER"   # 注销并重新登录后生效
```

必须注销后重新登录，只打开新终端不起作用。也可以改用 udev 规则授权桌面用户，这与 `.deb` 安装的规则相同：

```bash
sudo tee /etc/udev/rules.d/60-litearm-vr-studio.rules >/dev/null <<'EOF'
SUBSYSTEM=="tty", ATTRS{idVendor}=="1d50", ATTRS{idProduct}=="606f", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=tty
```

两种方式设置完成后，都需要重新插拔机械臂。

## 6. 夹爪（仅 Linux，可选）

夹爪与机械臂共用 CAN 总线，需要一个 SocketCAN 接口。默认情况下，程序会通过 `pkexec` 请求拉起该接口，并弹出图形化授权窗口。这个窗口依赖运行中的 polkit 代理，在纯 SSH 会话中不会出现。

- 自行拉起接口，并加上 `--no-can-setup` 跳过授权窗口；
- 加上 `--no-gripper`，完全不使用夹爪；
- 接口不是程序记住的那个时，用 `--can-channel <设备名>` 指定。

夹爪功能仅包含在 Linux 版中。Windows 版没有这个功能，而不是被禁用：所依赖的 SDK 在 Windows 上无法导入。本 VR-only 版本没有夹爪面板；夹爪所在的接口在桥的链路配置里设置。

## 7. 首次运行：激活

新机械臂首次使用前必须激活，否则固件拒绝使能；其他功能不受影响。

本版本只带 VR 遥操控制台，激活表单所在的设置页不在其中。要激活一台机械臂：

1. 在同一台机器上用全功能版 LiteArm Studio 提交激活，或把机器编号发给供方代为激活；
2. 机械臂未激活时控制台会报激活类错误，但本控制台无法提交表单。

激活是产品里唯一需要联网的操作。它只对当前这一台机械臂有效，更换机械臂需重新激活，且无法在软件中撤销。提交表单的一方提示「没有这台机器的凭据」时，把复制的机器编号发给供方，补录后再提交一次。

## 8. 设置文件位置

程序把少量设置放在 `$XDG_CONFIG_HOME/litearm-vr-studio/`（默认 `~/.config/litearm-vr-studio/`）：

| 文件 | 内容 |
| :--- | :--- |
| `arm.json` | 上次连接的机械臂串口（`LITEARM_STUDIO_ARM_CONFIG` 可改路径） |
| `gripper.json` | 夹爪的 SocketCAN 接口及其配置（`LITEARM_STUDIO_GRIPPER_CONFIG` 可改路径） |

Linux 上结构化日志在 `$XDG_STATE_HOME/litearm-vr-studio`（默认 `~/.local/state/litearm-vr-studio`；`--log-dir` 或 `LITEARM_STUDIO_LOG_DIR` 可改），夹爪的实测标定文件在 `~/.litegrip/<channel>_calibration.json`。

VR 控制台还会编辑**桥的**设置。桥把这些设置放在 `$XDG_CONFIG_HOME/litearm-vr-bridge/`（默认 `~/.config/litearm-vr-bridge/`）：

| 文件 | 内容 |
| :--- | :--- |
| `overrides.json` | 控制台「链路配置」里保存的值——机械臂构型、遥操 home 位姿、跟随、桥服务与安全；它们压过部署时的 `EnvironmentFile` |
| `arms.json` | 控制台「臂映射」卡里确认过的机械臂串口与夹爪口 |

用户级桥的日志在 `$XDG_STATE_HOME/litearm-vr-bridge/logs`（默认 `~/.local/state/litearm-vr-bridge/logs`）；系统级桥写在 `/var/log/litearm-vr-bridge`。

卸载控制台不会删除这些内容：

```bash
sudo apt remove litearm-vr-studio                          # 安装包方式
rm ~/Applications/litearm-vr-studio-0.4.1-linux-amd64     # 单文件方式
rm -rf ~/.config/litearm-vr-studio ~/.local/state/litearm-vr-studio
rm ~/.litegrip/<channel>_calibration.json                 # 夹爪实测标定
```

桥的文件是另一套；只有在同时卸载桥时才需要删除：

```bash
rm -rf ~/.config/litearm-vr-bridge ~/.local/state/litearm-vr-bridge
```

## 9. 常见问题

| 现象 | 原因与处理 |
| :--- | :--- |
| `bash: ./litearm-vr-studio-0.4.1-linux-amd64: Permission denied` | 单文件版没有执行权限。执行 `chmod +x`（见 § 3.3），或改装 `.deb` |
| `cannot execute binary file: Exec format error` | 文件只支持 x86-64，或下载被代理截断。重新下载并校验 |
| `version 'GLIBC_2.35' not found` | 系统低于 Ubuntu 22.04 / Debian 12，请从源码构建 |
| `apt install` 报 `libc6 (>= 2.35)` 无法满足 | 原因同上，由 apt 在安装前报出，请从源码构建 |
| 程序启动后立即退出，提示解压失败 | `$TMPDIR`（通常是 `/tmp`）以 `noexec` 挂载。先创建 `~/tmp`，再执行 `TMPDIR=~/tmp litearm-vr-studio` |
| 界面能打开，但顶栏一直显示「连接失败」 | 串口设备不存在或没有读取权限。检查 § 5，并用 `--port` 显式指定设备 |
| 界面能打开，但一直没有状态 | WebSocket 被拦截。握手要求同源，改写来源的代理或浏览器扩展会导致失败 |
| 没有窗口，终端只提示 `无法打开应用窗口: 没有可用的 webview 后端` | 没有可用的 webview 后端，窗口建不出来。提示里给了三条出路：装系统的 WebKitGTK（`sudo apt install python3-gi gir1.2-webkit2-4.1`）、装自带内核的 Qt（`pip install "litearm-vr-studio-daemon[ui-qt]"`），或者不要窗口地运行（`litearm-vr-studio-daemon --no-open`）再打开它打印的地址。程序以状态码 3 退出 —— 它**刻意不静默退回无界面** |
| 点「使能」没有反应，或出现激活类错误 | 机械臂尚未激活，见 § 7 |
| 激活报「固件不支持」 | 固件版本低于 1.8.0，需要先升级固件。升级用全功能版 LiteArm Studio 或交由供方处理 |
