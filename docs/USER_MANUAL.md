---
title: "LiteArm VR Studio"
subtitle: "User Manual"
title-meta: "LiteArm VR Studio User Manual"
author: "NEXFORM ROBOTICS"
version: "v2.0"
date: "November 27, 2026"
---

# LiteArm VR Studio User Manual

## 1. Introduction and connection

> [!IMPORTANT]
> The robotic arm moves with inertia and force. Before starting teleoperation, ensure the working envelope is clear of personnel and free of obstacles, and keep the physical emergency stop within reach.

### 1.1 What this console is

LiteArm VR Studio in this build is the **VR teleoperation console**. It does not drive the arm in the control loop: controller frames go from the headset through `litearm-vr-bridge` into the teleoperation service (metavr), which solves IK and commands the follow service; the follow service drives the arm's STM32 controller. The console watches that whole link and gives you the switches:

```
Pico headset ──Wi-Fi──> litearm-vr-bridge :8765
                             │  zenoh
                             ├──> metavr teleop (IK) ──> follow service ──> STM32 ──CAN──> motors
                             └──> this console (status, start/stop, e-stop, configuration)
```

Two consequences worth remembering:

- **The console is not in the motion path, but it manages the bridge.** Closing the console stops the bridge it started (unless `--keep-bridge`), which ends the link; a bridge that was already running before the console started is reused, and on exit its VR teleoperation and the upstream processes it launched are stopped so the arm serial is released (also unless `--keep-bridge`). Use **Stop Teleop** or the physical emergency stop to stop deliberately.
- **The arm's serial port is exclusive.** When the bridge is available, the console does not open it at all — the bridge's follow service owns it from launch. If the console was holding the port itself (bridge unavailable, or `--port`), **Start Teleop** disables the arm and releases the port first; while VR holds it, the console refuses to reconnect, and it does not reopen the port by itself — the page sends its `connect` once, at load, so it stays disconnected until the page is reloaded or the WebSocket reconnects. The motor-load and port readings on this page come from the bridge, not from a serial session.

The console is one local program (`litearm-vr-studio-daemon`) plus one embedded window. The daemon binds `127.0.0.1` only; the UI talks to it over loopback, and the daemon talks to the bridge over zenoh.

### 1.2 What must be running

| Piece | Where | Default |
| :--- | :--- | :--- |
| `litearm-vr-bridge` | The **same machine** as the console; the console starts it on launch and stops the one it started on exit (unless `--keep-bridge`); a bridge already running is reused, and its teleoperation is stopped on exit so the arm serial is released (also unless `--keep-bridge`) | Headset ingress `ws://<control-host>:8765` (this port serves the headset only); the console reads its status over zenoh |
| Teleop + follow service | Started by the bridge's managed processes | — |
| `litearm-vr-studio-daemon` | The **same machine** as the bridge | zenoh endpoint `tcp/127.0.0.1:7447` |
| Headset | Wi-Fi, pointing at the bridge | `ws://<control-host>:8765` |

The daemon reaches the bridge at `tcp/127.0.0.1:7447`. The bridge must run on the **same machine** as the console: remote bridge deployment is not supported, and `--vr-endpoint` exists for development and debugging only. The endpoint is machine configuration, not something the page asks the operator for.

### 1.3 Install and run

Download the executable for your platform and verify it against the `.sha256` published next to it:

| Platform | File | How to run |
| :--- | :--- | :--- |
| Ubuntu / Debian | `litearm-vr-studio-<version>_amd64.deb` | `sudo apt install ./litearm-vr-studio-<version>_amd64.deb` |
| Windows | `litearm-vr-studio-<version>-windows-amd64.exe` | Double-click |
| Other Linux | `litearm-vr-studio-<version>-linux-amd64` | `chmod +x`, then run |

The `.deb` also installs a desktop entry and the udev rule that lets the logged-in user open the arm's serial port. The standalone Linux file needs glibc 2.35 or newer (Ubuntu 22.04+, Debian 12+). [INSTALL.md](INSTALL.md) has the download commands, checksum verification, serial-port permissions and where settings live.

The program is self-contained: no Python install and no browser — it opens its own embedded window. **Closing that window quits the program**, and stops the bridge it started (unless `--keep-bridge`); on a bridge that was already running it stops VR teleoperation and the upstream processes it launched so the arm serial is released (also unless `--keep-bridge`); reloading the page does not quit. It prints the address it listens on, `http://127.0.0.1:49321/` by default; if that port is taken it picks the next free one and prints it.

> [!IMPORTANT]
> **On Linux the current user must be allowed to open the serial port** (normally the `dialout` group), otherwise the console opens but cannot read the arm:
> ```bash
> sudo usermod -aG dialout "$USER"   # takes effect after you log in again
> ```

### 1.4 Activation

This build ships **only the VR console**: the activation form that lived on the removed Settings page is not part of it. Activate the arm with the full-featured LiteArm Studio build before delivery, or ask your supplier to activate it.

If the firmware refuses to enable the arm because it is not activated, the console shows an activation error in the status messages. The request itself has to be submitted from that full-featured build (or by the supplier); nothing in this console can submit it.

---

## 2. The VR console

The page is three columns: motor load on the left, 3D arm preview in the centre, and three cards stacked on the right — **Teleop Control**, **VR Link**, and **Arm Mapping**. The top bar carries the page title, a badge that appears only while the console side is driving the arm, and the **Link config** button.

### 2.1 Arm mapping

Tells the bridge which serial port belongs to which arm, and which CAN port holds the gripper. Getting this wrong does not raise an error — the left controller's solution simply goes to the right arm.

- One row per arm (left / right). Each row holds that arm's port and, when the bridge reports a gripper for that arm, that arm's gripper port; choose the port from the list (or type it if the list is unavailable) and press **Save to the bridge**.
- Each arm row reports where its values came from: **Confirmed** (recorded on the bridge), **Install default**, or **Not reported**.
- A mismatch banner appears if the follow server actually opened a different device than the one selected.
- **Ports are frozen while teleoperation runs** — the port is part of the managed command line at launch. Stop teleoperation before changing it.

### 2.2 Teleop control

| Control | What it does |
| :--- | :--- |
| **E-STOP** | Sends `stop` to the follow service and stops forwarding controller frames. The most-used control in an emergency. |
| **▶ Start Teleop** | Starts the managed upstream processes through the bridge and begins forwarding. If this launch was holding the arm's serial port (bridge unavailable, or `--port`), it disables the arm and releases the port first. Disabled while the bridge is offline or no headset is connected. |
| **■ Stop Teleop** | Stops forwarding and requests a hold (latch) from the follow service; the follow service and the bridge keep the serial port. The console does not reopen it by itself (see §1). |
| **In Control** | Who currently commands the arm: **VR headset**, **Console**, **Nobody**, or **Both** (a conflict — stop one side immediately). |

The console side (studio → `litearm-server:7449`) and the VR side are **mutually exclusive**: the same motors cannot be commanded by two controllers. While the console side is executing a motion, following, dragging in zero gravity or running impedance, Start Teleop stays disabled and the card says which activity is blocking it.

After a safe hold or a stop, following does not resume by itself: **release and press the grip again** on the headset.

### 2.3 VR link

The state of the whole chain, with one data source line naming the bridge:

| State | Meaning |
| :--- | :--- |
| Connected · Idle | Bridge reachable, nothing following |
| Following | Frames are being forwarded to the arm |
| Connected · Holding | Frames arriving, but the arm is holding its pose |
| Safe Hold | No frames for longer than the fallback window; the bridge latched a hold |

Statistics: pose rate (Hz), wireless latency (shown as the increase over the window's minimum — the headset clock is not comparable with the host, so this is not an absolute latency), time since last frame (`—` when the headset is offline), frames forwarded, bridge forward cost, dropped and blocked counts.

Diagnostics list each hop in order — headset, bridge, IK, follow, arm. The headset hop shows its pose rate in Hz and the bridge hop its forward cost in ms (or `not connected` when that hop is down); the IK hop shows `connected` / `not connected`; the follow hop shows the follow service's own state (`Following`, holding, a fault) or `not connected`; the arm hop shows `Following` once the follow service is driving a real arm, `Simulated` or `Unknown` otherwise.

Alert banners appear above the statistics when something is wrong:

- **Follow server faults** — one line per faulted joint or flag (`J3: 5`, `FB_STALE`, …);
- **Follow server error** — the follow service's own error message;
- **Safe hold engaged** — with the frame gap that triggered it; following resumes only after a fresh grip press;
- **Headset recentered** — the tracking frame changed; release and press the grip again to re-anchor and resume following;
- **Fallback is off** — when the bridge runs with `FALLBACK_ENABLED=0`: no automatic hold at all;
- **Version mismatch** — the bridge reports a version other than the one this page was written against; some fields may already be read wrongly. Bring one side up to date.

### 2.4 Motor load

Left arm on top, right arm below, one bar per motor with the current load, the session peak, and MOS / coil temperatures. A gripper row appears when the bridge reports one. Sections keep their place when an arm is missing or reports no data, so the layout does not jump with the link. Rated values come from the arm's own state; `rated value unavailable` means the firmware did not report them.

### 2.5 Arm preview

A 3D view of the arm driven by the live joint angles. **Axes**, **Focus** and **Top View** are on the title row. The source line says whether the pose is **Real** or **Simulated**.

With a single arm, the preview renders the same URDF as the control page (studio/SDK) while the joint angles come from metavr's own model; the two differ in joint origins, axes and limits, so the picture does not match what metavr believes and the arm can look askew. That is a known deviation, not bad data. With two arms the preview is the rig model (metavr's dual-arm description: two side-mounted arms on one column).

### 2.6 Link configuration

The **Link config** button opens the bridge's editable settings, grouped into **Machine and mounting**, **Following**, **Bridge service**, and **Safety**:

- Machine and mounting: real arm vs simulation, single-arm mount direction (side or upright), viewer, hand enable, gripper enable;
- Following: follow link (`stm32` or `sdk`), control law (`jf` / `js` / `j` / `mit`), serial port, CAN interface for `sdk` mode;
- Bridge service: log level (applies immediately) and status push rate (needs a bridge restart);
- Safety: fallback hold enabled, frame warning threshold, and fallback hold threshold.

Single vs dual arm and the per-arm ports are not in this dialog: dual-arm mount is a deployment setting in the bridge's environment file, and the arm ports live on the **Arm Mapping** card (§2.1). Read-only deployment values (bridge host/port, zenoh endpoints, upstream repositories) are not shown.

Each row says where its value comes from (`set here`, `config.toml`, `default`), whether it is writable, and whether it takes effect **now** or **needs restart**. Saved values are stored as overrides on the bridge; the dialog shows the file path. The bridge's own refusal (in its words) is shown instead of a generic error.

Editing is disabled while the link is following frames: managed command lines are fixed at launch. Stop teleoperation first.

---

## 3. Operating procedure

1. **Bridge.** The console starts the installed bridge itself; if the bridge is managed separately, start it first. The headset connects to `ws://<control-host>:8765` and the console reports the bridge on the VR Link card.
2. **Start the console.** It starts or attaches to the bridge and reads it over zenoh (`tcp/127.0.0.1:7447`; `--vr-endpoint` is for development and debugging only).
3. **Check Arm Mapping.** Pick the port for each arm and the gripper and save to the bridge. Do this before starting teleoperation.
4. **Check the VR Link card.** The headset hop shows a pose rate and the bridge hop a forward cost in ms (these two report live numbers rather than `connected`), the IK hop reads `connected`, the follow hop shows the follow service's state, and there is no version-mismatch or fault banner.
5. **Press ▶ Start Teleop.** The console starts the managed upstream processes and begins forwarding; if it was holding the arm's serial port (bridge unavailable, or `--port`), it disables the arm and releases the port first.
6. **On the headset, press the grip** to anchor and start following; release to hold.
7. **To stop:** **■ Stop Teleop** for a normal stop, **E-STOP** in an emergency. After a stop or a safe hold, press the grip again (release → press) to resume.
8. **When finished,** stop teleoperation and close the window; closing it stops the bridge the console started (unless `--keep-bridge`). A bridge that was already running is reused, and closing the console stops its VR teleoperation and upstream processes so the arm serial is released (also unless `--keep-bridge`).

---

## 4. Safety rules and troubleshooting

### 4.1 Safety rules

1. Clear the working envelope before starting teleoperation, and keep the physical emergency stop within reach;
2. **E-STOP** in the console sends a stop to the follow service and stops forwarding — it is not a substitute for cutting power in a critical situation;
3. The console is not in the motion path, but it manages the bridge: closing the window stops the bridge it started (unless `--keep-bridge`), and stops VR teleoperation on a reused bridge, which ends teleoperation; use **Stop Teleop** first;
4. Do not change arm mapping or link configuration while teleoperation is running;
5. Do not let the console side and the VR side drive the arm at the same time; the **Both** ownership state means exactly that conflict.

### 4.2 Troubleshooting

| Symptom | Cause | What to do |
| :--- | :--- | :--- |
| VR Link says the bridge is not connected | The console could not start the bridge (not installed, start failed, or port occupied) | Read the hint on the card — it names the failed step and the logs. The bridge must run on the same machine as the console; `--vr-endpoint` is for development and debugging only |
| Headset shows `not connected` | Headset not joined to the bridge's address, or Wi-Fi dropped | Check the headset's bridge address (`ws://<control-host>:8765`) and the network |
| Version mismatch banner | Bridge version differs from the one this page was written against | Update the bridge or the console so both match; until then treat empty fields as suspect rather than as zeros |
| Start Teleop is greyed out | Bridge offline, no headset, or the console side is driving the arm | Read the card's banner: it names the blocking activity. Stop the console-side motion first |
| Safe Hold keeps triggering | No frames within the fallback window | Check the headset link and Wi-Fi; press the grip again (release → press) to resume following |
| Following does not resume after the headset recenters | The tracking frame changed | Release and press the grip again to re-anchor |
| The arm does not move although Following shows | Follow service fault or the arm is not enabled | Read the fault banner; clear the fault on the follow side, then press the grip again |
| "This arm is not activated" when starting | The firmware refuses to enable an unlicensed arm | Activate the arm with the full-featured LiteArm Studio build or through your supplier; this console cannot submit the form |
| Arm mapping keeps reverting | A value was edited while teleoperation was running | Stop teleoperation, edit, then save again |
