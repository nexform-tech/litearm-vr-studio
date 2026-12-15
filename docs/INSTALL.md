How to install LiteArm VR Studio from a release. Read this if you downloaded a release
instead of building the project from source.

# Installing LiteArm VR Studio

Every release publishes the same program for two platforms. The program is
self-contained: it carries the Python runtime, the arm SDK, the gripper SDK, the USB
DFU engine and the web UI. You need no Python, no Node.js and no repository checkout.

## 1. What the release files are

| File | Platform | What it is |
| :--- | :--- | :--- |
| `litearm-vr-studio-<version>_amd64.deb` | Ubuntu 22.04+, Debian 12+ | the package to install; see § 2 |
| `litearm-vr-studio-<version>-linux-amd64` | other Linux, 64-bit x86 | the program as a plain one-file executable; see § 3 |
| `litearm-vr-studio-<version>-windows-amd64.exe` | 64-bit x86 Windows | the same program with an `.exe` suffix; see § 4 |
| `<file>.sha256` | — | SHA-256 checksum of the file it is published next to |

No other architecture is published. An arm64 machine cannot run these files; build from
source instead.

**On Ubuntu and Debian, install the `.deb`.** It is the only artifact that can do the
three things the standalone file cannot: make itself executable, grant access to the
arm's serial port, and put an entry in the application list.

The standalone Linux file deliberately has **no extension**, which has two consequences:

- GitHub serves it with mode `0644`, so it is **not executable** until you run
  `chmod +x`. Running it first gives `Permission denied`.
- Double-clicking it in a file manager either fails with "Untrusted application
  launcher" or opens it as text. Run it from a terminal instead, as § 3.3 shows.

**VR teleoperation needs the bridge on the same machine.** The bridge
(`litearm-vr-bridge`) ships in the separate `litearm-vr-bundle` package and must be
installed on the **same machine** as LiteArm VR Studio. Running the bridge on another
host is not a supported deployment; `--vr-endpoint` exists for development and debugging
only.

## 2. Install on Ubuntu or Debian with apt

### 2.1 Download and verify

Run these commands in your download directory. This example uses release 0.4.1; check the
[releases page](https://github.com/nexform-tech/litearm-vr-studio/releases) for the newest
version and change `version` to it.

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

### 2.2 Install

```bash
cd ~/Downloads
sudo apt install ./litearm-vr-studio_0.4.1_amd64.deb
```

Use `apt install ./file.deb` rather than `dpkg -i`: apt resolves the dependencies, and it
refuses the install on a distribution older than Ubuntu 22.04 / Debian 12 instead of
leaving you with a program that dies on a missing `GLIBC_2.35`.

The package draws its window with the **system's** GTK 3 and WebKitGTK 4.1: apt installs
`gir1.2-webkit2-4.1` (and, through it, GTK, GLib, the gdk-pixbuf loaders and the GIO
modules) as a dependency. Bundling a second copy of that stack is what made the window fail
to open on Ubuntu 24.04, so there is exactly one copy on the machine and it is the system's.

### 2.3 Start it

`litearm-vr-studio` is now on `PATH`, and **LiteArm VR Studio** appears in the application
list. Either one starts the program.

```bash
litearm-vr-studio
litearm-vr-studio --fake     # offline: a complete session with no hardware
```

The program prints the address it listens on, `http://127.0.0.1:49321/` by default, and
opens a window. If that port is taken it picks the next free one, prints it, and **the
printed address is the one to use**. The window is the whole interface, and it belongs to
the program: **closing it quits the program**. The last Studio session stops the verified local systemd bridge, including a boot-started unit, unless `--keep-bridge` is set. Studio starts it again on the next launch. Reloading the page does not quit — only closing the window
does.

Starting `litearm-vr-studio` again while an instance is already running **raises that
instance's window** instead of starting a second program. This matters: a second program
cannot drive the same arm, because the first one holds the serial session (or the bridge
that owns it). Options that ask for a
specific session — `--port`, `--fake`, `--can-channel`, `--ui-dir` and the other session
flags — start a separate instance instead, since reusing the running one would silently
discard them. A running instance of a *different* version is not reused either, so after a
package upgrade the new launch starts normally. Run `litearm-vr-studio --no-open` to start
without a window (the UI is then reachable in a browser at the printed address).

### 2.4 What the package sets up

| Path | Purpose |
| :--- | :--- |
| `/usr/bin/litearm-vr-studio` | the command that starts the program |
| `/usr/lib/litearm-vr-studio/litearm-vr-studio-daemon` | the program itself; its `_internal/` directory sits beside it — keep the two together |
| `/usr/share/applications/litearm-vr-studio.desktop` | the application-list entry |
| `/usr/share/icons/hicolor/*/apps/litearm-vr-studio.png` | the icon |
| `/usr/lib/udev/rules.d/60-litearm-vr-studio.rules` | lets the logged-in desktop user open the arm's serial port, so you never join the `dialout` group |

The udev rule works through a systemd-logind ACL (`TAG+="uaccess"`), which covers a
desktop login. Over SSH, use § 5 instead.

### 2.5 Uninstall

```bash
sudo apt remove litearm-vr-studio
```

Settings stay in `~/.config/litearm-vr-studio/` and logs in `~/.local/state/litearm-vr-studio/` — see § 8.

## 3. Install the standalone executable on Linux

Use this on any Linux that is not Ubuntu or Debian, or when you have no root access.

### 3.1 Download

Run these commands in the directory where you want to keep the program.

```bash
mkdir -p ~/Applications
cd ~/Applications
version=0.4.1
base="https://github.com/nexform-tech/litearm-vr-studio/releases/download/v${version}"
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64"
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64.sha256"
```

### 3.2 Verify the checksum

```bash
cd ~/Applications
sha256sum -c litearm-vr-studio-0.4.1-linux-amd64.sha256
# litearm-vr-studio-0.4.1-linux-amd64: OK
```

The `.sha256` file names the executable, so `sha256sum -c` only works while both files
sit in the same directory. Do not verify a file you moved without moving its checksum
as well.

### 3.3 Make it executable and run it

```bash
cd ~/Applications
chmod +x litearm-vr-studio-0.4.1-linux-amd64
./litearm-vr-studio-0.4.1-linux-amd64
```

The program prints the address it listens on, `http://127.0.0.1:49321/` by default, and
opens a window. Use the printed address if that port was taken.

### 3.4 Requirements

| Requirement | Why it matters |
| :--- | :--- |
| glibc 2.35 or newer | Ubuntu 22.04+, Debian 12+. On Ubuntu 20.04 the program fails to start and the shell reports a missing `GLIBC_2.35` |
| GTK 3 and WebKitGTK 4.1 | The window is drawn by the system's WebKitGTK, so the executable does not carry one. On Ubuntu or Debian: `sudo apt install gir1.2-webkit2-4.1`. Without a usable backend the program prints `无法打开应用窗口: 没有可用的 webview 后端` plus three ways to supply one, and exits with status 3 instead of opening a window |
| An executable `$TMPDIR` | Every start unpacks the whole bundle into `$TMPDIR` (default `/tmp`) and runs from there. A `/tmp` mounted `noexec` breaks the start; point `TMPDIR` at a normal directory instead |
| A browser (optional) | Only if you prefer one over the built-in window: run `litearm-vr-studio --no-open` and open the address it prints |
| Access to the serial port | Real arm only. See § 5 |

Starting the program takes a few seconds, because of that unpack. That is expected.

### 3.5 Useful command-line flags

| Flag | What it does |
| :--- | :--- |
| `--fake` | Runs a complete session against a simulated arm, with no hardware |
| `--fake-unactivated` | With `--fake`: marks the simulated arm as unlicensed, so **Enable** is refused with an activation error. This build has no activation page to walk |
| `--port /dev/ttyACM1` | Uses a serial device the automatic discovery did not pick |
| `--http-port 9000` | Binds a different HTTP port |
| `--no-open` | Does not open a browser window |
| `--no-gripper` | Does not start the gripper session |
| `--can-channel can0` | Names the SocketCAN interface the gripper is on |
| `--no-can-setup` | Does not try to bring the CAN interface up with `pkexec` |
| `--verbose` | Prints debug logging |

The full list is in `litearm-vr-studio --help`, or
`./litearm-vr-studio-0.4.1-linux-amd64 --help` for a standalone install.

## 4. Install on Windows

Download `litearm-vr-studio-<version>-windows-amd64.exe` from the same release and
double-click it. Nothing else is needed; the same window opens.

Only the application window appears. The executable is built for the graphical
subsystem, so Windows opens no console alongside it. Expect a few seconds between the
double-click and the window: the single-file build unpacks itself into `%TEMP%` on every
launch, and the embedded browser initialises after that. If the program cannot start, the
reason arrives as a dialog box; the full record is the log file named in
[docs/LOGS.md](LOGS.md). To read those messages as text instead, start the executable from
`cmd` or PowerShell — it attaches to that terminal.

To verify the download, run this in the directory holding the file and compare the
value with the content of the `.sha256` file:

```powershell
certutil -hashfile litearm-vr-studio-0.4.1-windows-amd64.exe SHA256
```

The executable is not code-signed, so Windows shows "Windows protected your PC" the
first time. Choose **More info** and then **Run anyway**; without that, the file never
starts. Do not work around it by disabling SmartScreen for the whole machine.

## 5. Let the program use the serial port (standalone installs)

If you installed the `.deb`, skip this section: its udev rule already grants access.

The arm appears as a USB CDC device with VID:PID `1d50:606f`, owned by the `dialout`
group. Without access to it the UI opens but never connects.

```bash
sudo usermod -aG dialout "$USER"   # takes effect after you log out and back in
```

Logging out and back in is required; a new terminal is not enough. Alternatively, add a
udev rule that grants the desktop user access — this is the same rule the `.deb`
installs:

```bash
sudo tee /etc/udev/rules.d/60-litearm-vr-studio.rules >/dev/null <<'EOF'
SUBSYSTEM=="tty", ATTRS{idVendor}=="1d50", ATTRS{idProduct}=="606f", ENV{ID_MM_DEVICE_IGNORE}="1", TAG+="uaccess"
EOF
sudo udevadm control --reload-rules && sudo udevadm trigger --subsystem-match=tty
```

Reconnect the arm after either change.

## 6. Gripper (Linux, optional)

The gripper shares the arm's CAN bus and needs a SocketCAN interface. By default the
program asks to bring it up through `pkexec`, which shows a graphical authorisation
prompt; that prompt needs a running polkit agent, so it does nothing over a plain SSH
session.

- Bring the interface up yourself and pass `--no-can-setup` to skip the prompt.
- Pass `--no-gripper` to run without the gripper entirely.
- Pass `--can-channel <device>` to name the interface if it is not the one the program
  remembers.

The gripper is present in the Linux build only. It is absent from the Windows build,
not disabled: the SDK it needs cannot import there. In the VR-only build there is no
gripper panel; the port the gripper sits on is set in the bridge's link configuration.

## 7. First run: activation

A new arm must be activated once before it can move; until then the firmware refuses
to enable it, and everything else works.

This build ships only the VR teleoperation console, and the activation form lives on a
page it does not include. To activate an arm:

1. Use the full-featured LiteArm Studio build on the same machine, or send the machine
   number to your supplier and let them activate it;
2. the console reports an activation error while the arm is not activated, but it
   cannot submit the form itself.

Activation is the only operation in the product that needs the internet. It applies to
that one arm only, so a second arm needs its own activation, and it cannot be undone
from the software. If the tool that submits the form says "no credential for this
machine", send the copied machine number to your supplier and submit again once they
confirm.

## 8. Where settings live

The program keeps a few settings under `$XDG_CONFIG_HOME/litearm-vr-studio/`
(`~/.config/litearm-vr-studio/` by default):

| File | Holds |
| :--- | :--- |
| `arm.json` | the arm serial port it last connected to (`LITEARM_STUDIO_ARM_CONFIG` overrides the path) |
| `gripper.json` | the gripper's SocketCAN channel and its configuration (`LITEARM_STUDIO_GRIPPER_CONFIG` overrides the path) |

On Linux the structured log files go to `$XDG_STATE_HOME/litearm-vr-studio`
(`~/.local/state/litearm-vr-studio` by default; `--log-dir` or `LITEARM_STUDIO_LOG_DIR`
moves them), and the gripper's measured calibration is
`~/.litegrip/<channel>_calibration.json`.

The VR console also edits the **bridge's** settings. The bridge keeps them under
`$XDG_CONFIG_HOME/litearm-vr-bridge/` (`~/.config/litearm-vr-bridge/` by default):

| File | Holds |
| :--- | :--- |
| `overrides.json` | values saved from the console's **Link config** dialog — arm mount, teleop home pose, following, bridge service and safety; they override the deployment `EnvironmentFile` |
| `arms.json` | the arm port and gripper port confirmed in the console's **Arm Mapping** card |

A user-level bridge writes its logs to `$XDG_STATE_HOME/litearm-vr-bridge/logs`
(`~/.local/state/litearm-vr-bridge/logs` by default); a system-level one writes to
`/var/log/litearm-vr-bridge`.

Removing the console does not remove any of them:

```bash
sudo apt remove litearm-vr-studio                          # package install
rm ~/Applications/litearm-vr-studio-0.4.1-linux-amd64     # standalone install
rm -rf ~/.config/litearm-vr-studio ~/.local/state/litearm-vr-studio
rm ~/.litegrip/<channel>_calibration.json                 # measured gripper calibration
```

The bridge's files are separate; remove them only if you are also removing the bridge:

```bash
rm -rf ~/.config/litearm-vr-bridge ~/.local/state/litearm-vr-bridge
```

## 9. Troubleshooting

| Symptom | Cause and fix |
| :--- | :--- |
| `bash: ./litearm-vr-studio-0.4.1-linux-amd64: Permission denied` | The standalone file is not executable. Run `chmod +x` on it (see § 3.3), or install the `.deb` |
| `cannot execute binary file: Exec format error` | The file is x86-64 only, or the download was truncated by a proxy. Re-download it and check the checksum |
| `version 'GLIBC_2.35' not found` | The distribution is older than Ubuntu 22.04 / Debian 12. Build the program from source instead |
| `apt install` refuses with `libc6 (>= 2.35)` | The same thing, reported by apt before anything is installed. Build from source |
| The program exits immediately, mentioning extraction | `$TMPDIR` (usually `/tmp`) is mounted `noexec`. Run it with `TMPDIR=~/tmp litearm-vr-studio` after creating that directory |
| The UI loads but the badge stays "Connect failed" | The serial device is missing or not readable. Check § 5, then pass `--port` explicitly |
| The UI loads but never shows state | The WebSocket is blocked. Same-origin handshakes are required; a proxy or a browser extension that rewrites origins breaks it |
| Nothing opens; the terminal prints `无法打开应用窗口: 没有可用的 webview 后端` | No usable webview backend, so the window cannot be created. The message names three remedies: install the system WebKitGTK (`sudo apt install python3-gi gir1.2-webkit2-4.1`), install the self-contained Qt backend (`pip install "litearm-vr-studio-daemon[ui-qt]"`), or run without a window (`litearm-vr-studio-daemon --no-open`) and open the printed address. The program exits with status 3 — there is no silent headless fallback, by design |
| **Enable** does nothing, or an activation error appears | The arm is not activated. See § 7 |
| Activation reports the firmware has no license feature | The firmware predates 1.8.0. Update it first, with the full-featured build or through your supplier |
