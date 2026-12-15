# LiteArm VR Studio

**English** | [简体中文](README_ZH.md)

**LiteArm VR Studio** is the operator console for LiteArm 7-DoF collaborative robotic arms. It is a browser UI served by a local Python daemon, which the UI reaches over a WebSocket on `127.0.0.1`.

> **VR-only build.** This repository keeps only the **VR teleop console** (`/vr`). The
> manual control page (joint sliders / Cartesian jogging / gripper), the log page,
> and the settings page were removed, along with their navigation entries and
> page-only modules. Everything under `daemon/` and `sdk/` is unchanged; the
> hardware daemon and the VR bridge are untouched. The documents in this repository
> describe this build, not the upstream full-featured edition.

---

## Architecture

```
browser window (React UI)
   │  HTTP  → static assets, /api/health
   │  WS    → state push (down) / commands (up)
   ▼
litearm-vr-studio-daemon  (Python, loopback only, `daemon/`)
   ├── zenoh ──> litearm-vr-bridge ◀── Wi-Fi ── Pico headset
   │                  │  zenoh
   │                  └──> metavr teleop (IK) ──> follow service ──> STM32 ──CAN──> motors
   └── USB CDC ──> STM32  (fallback only: bridge unavailable or `--port`)
```

- **The VR link does not pass through the console.** Controller frames go headset → `litearm-vr-bridge` → teleop (IK) → follow service → arm. The daemon reads that chain from the bridge over zenoh (`--vr-endpoint`, default `tcp/127.0.0.1:7447`; development/debugging only — the bridge must run on the same machine) and sends start / stop / e-stop and configuration back the same way. Closing the console stops the bridge it started (unless `--keep-bridge`), which ends the link. A bridge that was already running before the console started is reused; on exit the console stops its VR teleoperation and the upstream processes it launched (releasing the arm serial) but leaves the bridge process itself running — also unless `--keep-bridge`.
- **In VR teleoperation the arm belongs to the bridge's follow service.** When the bridge is available, the daemon deliberately **does not open** the USB CDC port (unless you pass `--port`); it reads state from and sends actions to `litearm-vr-bridge` over zenoh, leaving the serial port to the bridge so the two never fight over it. It starts the installed bridge (systemd user unit) on launch and waits for its WebSocket port (default 8765; `--bridge-port` / `BRIDGE_PORT`) to become ready. A bridge that was already running is reused without waiting (the VR channel reconnects on its own); on exit the console stops its VR teleoperation and the upstream processes it launched (releasing the arm serial) but leaves the bridge process running — only a bridge **it started** is stopped as a whole. A bridge the console started in an earlier session is recognised as its own through an ownership marker (PID and process start time, or the systemd invocation ID and MainPID) and is stopped on exit too, unless `--keep-bridge` is set. If another process already holds the bridge port, the console reports `port_occupied`, does not start the unit (it would only crash-loop on `EADDRINUSE`), and leaves that bridge alone. If the bridge is not installed or never becomes ready, the console falls back to normal USB auto-discovery so it still works. `--no-bridge` opts out entirely; `--keep-bridge` / `LITEARM_KEEP_BRIDGE=1` leaves the bridge running so the headset can keep teleoperating.
- **The daemon also owns the window.** It hosts the built assets and opens an **embedded window** (`pywebview`), so there is one process and no browser to install. **Closing the window ends the program**; the bridge it started is stopped as well, and VR teleoperation on a reused bridge is stopped so the arm serial is released (unless `--keep-bridge`). Reloading the page does not end it.
- **Loopback only.** Binding anything else is refused in code — exposing an interface that can drive an arm on a LAN is treated as an incident, not a setting.

---

## Features

- **VR teleoperation console** — the page mirrors the whole control chain (headset → bridge → teleop (IK) → follow → arm) and gives the operator the switches:
  - **Teleop Control**: **Start / Stop Teleop** and a high-priority **E-STOP** that sends `stop` to the follow service and stops forwarding;
  - **In Control** ownership: VR headset / Console / Nobody / Both, with the console side (studio → `litearm-server:7449`) and the VR side kept mutually exclusive;
  - **Arm Mapping**: which serial port belongs to which arm and gripper, saved to the bridge, frozen while teleoperation runs;
  - **VR Link**: pose rate, wireless latency (relative to the window minimum), frames forwarded, bridge forward cost, dropped/blocked counts, per-hop diagnostics, and alert banners for follow-server faults, safe hold, fallback disabled and bridge version mismatch;
  - **Motor Load**: per-motor load with session peaks and MOS/coil temperatures, left arm on top and right arm below;
  - **Arm Preview**: 3D view driven by the live joint angles, with axes / focus / top view.
- **Link configuration** — the bridge's editable settings (machine and mounting, following, bridge service, safety), with source, writability and takes-effect-now / needs-restart per row; overrides live on the bridge and the dialog shows the file path.
- **Internationalization** — English / 简体中文.

### Not in this build

The upstream full-featured edition's manual control page (joint sliders, Cartesian jogging,
gripper panel), its log page, its telemetry page and its settings page are **not** part of this
build; their storage and daemon-side capabilities remain, but there is no page for them. The
activation form lived on that settings page, so a new arm has to be activated with the
full-featured build or through the supplier. Trajectory teaching/playback, dexterous-hand panels
and per-joint impedance or hold modes are out of scope ([docs/REFACTOR_PLAN.md](docs/REFACTOR_PLAN.md) §5–6).

---

## Quick Start

### 1. Prerequisites

- **Node.js** `v20.0.0`+ and **pnpm** (`corepack enable` or `npm install -g pnpm`).
  `corepack` ships with Node, so install Node itself first — with
  [nvm](https://github.com/nvm-sh/nvm) or NodeSource's repository — and only run
  `corepack enable` once `node -v` prints `v20.` or later.
- **Python** 3.10+ for the local daemon
- **Network access on the first build.** The robot model (URDF + meshes, about 60 MiB
  upstream) is not in this repository — `pnpm dev`, `pnpm build` and `pnpm test` fetch it from
  [litearm-description](https://github.com/nexform-tech/litearm-description) into
  `.cache/description/` and derive the ~6 MiB decimated preview that ships under
  `public/description/` before they run, then reuse both. See
  [The robot model](#the-robot-model) for the pinning and the offline options.
- **The two SDKs** (`litearm-python`, `litegrip-python`) — not on PyPI: they ship as git
  submodules under `sdk/`, pinned by tag. `make sdk` fetches and installs them; there is
  nothing to clone by hand.

- **`litegrip` (the LiteGrip gripper SDK) — Linux only**, is the other one of those two
  submodules (`sdk/litegrip-python`), so `make sdk` above is the whole installation — including
  the pinned revision (`git submodule status` prints it), which is the one the daemon was written
  against. Running does not strictly require it: on Linux the daemon
  starts without it and simply offers no gripper. **The tests do** — without it the
  `python -m pytest daemon/tests -q` from the Common Commands table at the end of this file stops
  during collection (`ModuleNotFoundError: No module named 'litegrip'`) and not one test runs.
  Details in the [daemon README](daemon/README.md).

**Do not confuse this with the older product of a similar name**: if `dpkg -l` lists
`lite-arm-studio` (described as a Tauri desktop app), that is the old product and neither its UI
nor its behaviour has anything to do with this one. This is a local Python program plus a browser
UI, and its command is `litearm-vr-studio-daemon`.

### 2. Run the whole application

```bash
cd litearm-studio
make sdk                           # fetch the pinned SDK submodules and install them
pip install -e "daemon[test]"     # installs fastapi/uvicorn and the `litearm-vr-studio-daemon` entry point
pnpm install && pnpm build         # build the UI the daemon will serve

litearm-vr-studio-daemon --fake       # offline: full session on the SDK's fake transport, no hardware
# litearm-vr-studio-daemon            # real arm: starts the installed VR bridge; falls back to USB auto-discovery
# litearm-vr-studio-daemon --port /dev/ttyACM1 --http-port 9000 --no-open
# litearm-vr-studio-daemon --vr-endpoint tcp/127.0.0.1:7447   # dev/debug only; the bridge must run on this machine
```

`--fake-unactivated` still turns the fake device unlicensed, but this build has no activation
page to exercise: the console reports the activation error and nothing else changes.

To move to a newer SDK: check the tag out inside `sdk/<repo>` and commit the updated
submodule pointer. `.gitmodules` plus that pointer is the only place the two versions live,
and every build path — dev, CI, `.deb`, Windows — follows it. (The robot model is the other
external input, and it is **not** pinned that way — see below.)

### The robot model

The 3D viewport's model is a package in a repository we do not own,
[`nexform-tech/litearm-description`](https://github.com/nexform-tech/litearm-description)
(`SE/litearm_description`). It is **not committed here**, and it takes two steps to get from
upstream to the shipped panel:

1. `scripts/fetch-description.mjs` fetches the ten files into `.cache/description/` — the raw
   upstream bytes, which the lock pins and verifies.
2. `scripts/build-description.mjs` decimates those meshes and writes the preview into
   `public/description/` (about 6.5 MiB / 137k triangles, down from 63 MiB / 1.31M). The URDF
   and every file name stay unchanged, so urdf-loader and the daemon need no special case.

Both steps run before every `pnpm dev`, `pnpm build` and `pnpm test`; the `dist/` the daemon
serves is built from the derived copy. Three modes, and which one you get depends on who is
building:

| | resolves | use it for |
| :--- | :--- | :--- |
| **track** (default) | the newest upstream tag; rewrites `description.lock.json` when it moved | local dev, `pnpm test` — you see a model change the next time you build |
| **locked** (`LITEARM_DESCRIPTION_MODE=locked`) | exactly the ref `description.lock.json` pins, hash-checked | `make deb`, the release workflow, CI — same tree, same package |
| **check** (`--check`, `make description-check`) | only compares the lock's ref with the newest upstream tag; downloads nothing | the daily freshness job and the release gate — a stale lock blocks a release |

`description.lock.json` pins each file's sha256, not just the tag, so a tag that moves upstream
cannot silently change what a release contains. When tracking moves it, **commit that file** —
it is the only thing that decides what a release ships. A scheduled workflow runs the check
daily and opens an issue when the lock falls behind; the release workflow runs the same check
before it tags a version, so a stale lock cannot ship. That closes the gap that let this
repository release with v2.0.0 while upstream was on v2.2.0.

Every run re-hashes the ten cached files against the lock, about 1.5 s. The preview step is
cached too: it costs about 2.5 s the first time and under 0.1 s after that. Track mode also
asks upstream for its tag list — one small request — and downloads nothing when the answer has
not moved; locked mode makes no request at all once the files are there. A machine that never
had the model downloads about 60 MiB once — ten files in parallel, ~30 s on a domestic
connection. If GitHub is not reachable, point
`LITEARM_DESCRIPTION_BASE_URL` (the files) and `LITEARM_DESCRIPTION_GIT_URL` (the tag list) at
a mirror, or run the fetch once somewhere that can reach it and copy `.cache/description/`
over.

```bash
make description                # fetch the newest tag now, update the lock, derive the preview
make description-locked         # fetch exactly what the lock pins, verify hashes, derive the preview
make description-check          # fail if the lock is behind the newest upstream tag (no download)
```

⚠ `public/description/` is a derived build artifact in track and locked builds and stays out of git
(`.gitignore`), so do not "fix" the model there by hand: the next build overwrites it, and
`src/description.model.test.ts` fails when what is on disk disagrees with the lock, with the
link and joint names the viewport drives, or with the preview's triangle budget. The pinned
upstream bytes live in `.cache/description/`, which is also gitignored.

The console prints the URL it bound to (default `http://127.0.0.1:49321/`, auto-incrementing if busy) and opens a window.

**Bridge takeover.** On a real-arm launch the daemon first starts the installed `litearm-vr-bridge` (systemd user unit) and waits for its WebSocket port to become ready (a bridge that was already running is reused without waiting), and then keeps its own daemon **off** the arm serial port — the bridge's follow service owns it. If the bridge is not installed or never becomes ready, the console keeps the serial and falls back to normal USB auto-discovery. On exit it stops the bridge **it started**, including one left running by an earlier console session (recognised by an ownership marker that records the PID and process start time, or the systemd invocation ID and MainPID); a bridge that was already running before the console ever started it is not taken over, but the console stops its VR teleoperation and the upstream processes it launched so the arm serial is released (unless `--keep-bridge`). In systemd mode readiness requires the unit's `MainPID` to own the WebSocket port; when another process holds the port the console reports `port_occupied` and does not start the unit. `--fake`, `--no-vr` and `--no-bridge` manage no bridge; `--keep-bridge` (or `LITEARM_KEEP_BRIDGE=1`) leaves it running; if the bridge is not a systemd unit here, pass `--bridge-cmd` (or `LITEARM_VR_BRIDGE_CMD`); a bridge whose WebSocket port is not 8765 needs `--bridge-port` (or `BRIDGE_PORT`). Machine/mounting settings are not written here — change them from the VR page's **Config** button (the bridge publishes the schema).

**Connecting to the arm is triggered by the UI** — the daemon never starts a connection on its own:
it waits for the UI to send a `{"t":"connect"}` frame over the WebSocket. Start it before
`pnpm build`, then, and it looks healthy while nothing is connecting:

- `GET /` returns **404**;
- `/api/health` reports `"ui": null` and `"connected": false`;
- it **never** tries to reach the arm — not a timeout, no attempt at all;
- the only hint is one INFO line: `没有静态目录 (前端未构建?) —— 只提供 /api/health 与 /ws`.

To debug the daemon on its own, run `pnpm build` first, or use the UI dev server from §3.

### 3. UI-only development

```bash
pnpm install
pnpm dev        # http://localhost:5173 — proxies /ws and /api to 127.0.0.1:49321
```

Run `litearm-vr-studio-daemon --fake --no-open` alongside it.

### 4. Prebuilt artifacts

Each release attaches a Debian package, standalone one-file executables for other Linux and for
Windows, and a `.sha256` next to each. They bundle the daemon, the `litearm` SDK and the built UI,
so a target machine needs **no Python, no pnpm and no repository checkout**.

On Ubuntu 22.04+ and Debian 12+, install the package: it makes itself executable, grants the
serial-port permission and adds an entry to the application list.

```bash
cd ~/Downloads
# replace with the tag of the release you want (drop the leading v);
# v0.17.4 is used as an example, latest tag on
# https://github.com/nexform-tech/litearm-vr-studio/releases
version=0.17.4
base="https://github.com/nexform-tech/litearm-vr-studio/releases/download/v${version}"
curl -LO "$base/litearm-vr-studio_${version}_amd64.deb"
curl -LO "$base/litearm-vr-studio_${version}_amd64.deb.sha256"
sha256sum -c "litearm-vr-studio_${version}_amd64.deb.sha256"   # prints: ...: OK
sudo apt install ./litearm-vr-studio_${version}_amd64.deb
litearm-vr-studio --fake     # offline, no hardware
```

`version` is a number that **goes stale**: copy an old one and nothing fails — `curl` happily
downloads that older build and you only notice after installing that it is several releases
behind. Check the releases page before you install.

Asset names are fixed per release: `litearm-vr-studio_<version>_amd64.deb`,
`litearm-vr-studio-<version>-linux-amd64`, `litearm-vr-studio-<version>-windows-amd64.exe`, each with a
matching `.sha256`.

Everywhere else — and on Windows — use the standalone file. It is not executable as downloaded, so
`chmod +x` it first; the Linux one needs glibc 2.35 or newer:

```bash
mkdir -p ~/Applications && cd ~/Applications
# $base and $version are the ones set above
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64"
curl -LO "$base/litearm-vr-studio-${version}-linux-amd64.sha256"
sha256sum -c "litearm-vr-studio-${version}-linux-amd64.sha256"
chmod +x "litearm-vr-studio-${version}-linux-amd64"
./"litearm-vr-studio-${version}-linux-amd64" --fake     # offline, no hardware
./"litearm-vr-studio-${version}-linux-amd64"            # real arm: starts the installed VR bridge (USB fallback)
```

[docs/INSTALL.md](docs/INSTALL.md) covers the requirements, the serial-port permission and
first-run activation in full.

Release assets are produced by the `package` job in `.github/workflows/release.yml`. To build
the Debian package yourself, run `make deb` (Docker; it pins the Ubuntu 22.04 toolchain the
frozen runtime has to be linked against — see [daemon/README.md](daemon/README.md#打包phase-5)).
For the bare executable instead, run `pnpm build` and then `python packaging/build.py`.

The Windows executable carries the LiteArm icon from `assets/litearm.ico`. It is committed, so a
normal build never regenerates it; rebuild it only when the brand mark changes, and keep
`assets/icon-source.svg` as the source of truth:

```bash
pnpm icon     # re-renders assets/icon-png/*.png and rewrites assets/litearm.ico
```

Do not point `--icon` at a file outside the repository: the release workflow checks out a clean tree,
so an untracked icon silently falls back to PyInstaller's default executable icon.

---

## Documentation

- **[Installation](docs/INSTALL.md)** — what each release file is, and how to install it on Ubuntu and Windows.
- **[User Manual (English)](docs/USER_MANUAL.md)** — the VR console, link status and configuration, the operating procedure, safety rules and troubleshooting.
- **[用户操作手册 (简体中文)](docs/USER_MANUAL_ZH.md)** — the same manual in Chinese.
- **[Quickstart](docs/QUICKSTART.md)** / **[快速开始](docs/QUICKSTART_ZH.md)**
- **[Activation contract](docs/ACTIVATION.md)** / **[激活接口约定](docs/ACTIVATION_ZH.md)** — the firmware, daemon and vendor-signer agreement behind activation. For developers changing any of the three.
- **[Log format](docs/LOGS.md)** — the record schema, where the files live, how to read them, and what is never written to them. For anyone answering "what happened?" after a session.
- **[Refactor plan](docs/REFACTOR_PLAN.md)** — architecture, interface contract and scope decisions.
- **[Daemon README](daemon/README.md)**

---

## Common Commands

| Command | Description |
| :--- | :--- |
| `pnpm dev` | Start the Vite dev server (proxies to a local daemon) |
| `pnpm build` | Production UI build into `dist/` (what the daemon serves) |
| `pnpm preview` | Preview the production build locally |
| `pnpm test` | Unit tests (Vitest) |
| `pnpm lint` | Static analysis (oxlint) |
| `pnpm exec tsc -b` | TypeScript typecheck |
| `make deb` | Installable Debian package into `packaging/dist/` (Docker, ~90 s) |
| `make description` | Fetch the robot model at the newest upstream tag, updating `description.lock.json` |
| `make description-locked` | Fetch the model exactly as the lock pins it, hashes checked |
| `make description-check` | Fail if the lock is behind the newest upstream tag (no download) |
| `python -m pytest daemon/tests -q` | Daemon unit tests (no hardware needed) |

**On a machine with ROS 2 installed, `pytest` dies during collection and none of this repository
is involved**: pytest auto-loads the plugins under `/opt/ros/...` by entry point, and `launch`
needs `lark`, which is not installed (`ModuleNotFoundError: No module named 'lark'`). A
virtualenv does not stop it — `PYTHONPATH` takes priority over the venv's `site-packages`. Either
of these works:

```bash
PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest daemon/tests -q
env -u PYTHONPATH python -m pytest daemon/tests -q
```

`-p no:launch_testing` is **not** enough: the `launch_ros` entry point gets loaded anyway.
