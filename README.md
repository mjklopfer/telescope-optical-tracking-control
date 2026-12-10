# Celestron Telescope Optical Tracking Control

Optical tracking for a Celestron Wi-Fi GoTo mount using a Raspberry Pi.

This is a distinct camera-guided tracking project. It acquires a target from a
live telescope camera, learns the camera-to-mount relationship, monitors mount
encoder feedback, and sends bounded corrections that keep the selected feature
near an aim point.

Mount communication comes from the separate
[`mjklopfer/celestron-telescope-network-control`](https://github.com/mjklopfer/celestron-telescope-network-control)
project. That project owns Celestron Wi-Fi discovery, SkyQLink/WiFly support,
AUX motor communication and the Control Bridge. This repository owns the camera,
target selection, optical tracking, mapping, browser dashboard, telemetry and
tracking-control algorithms.

On the MacBook Pro, Python 3.11.4 served the dashboard and reported a lock on
54 sampled synthetic frames at 640×480 with motor output disabled. macOS
enumerated the FaceTime HD camera. Live webcam capture still required camera
permission. Mac ZWO capture and physical mount tracking remain unverified.
[Mac webcam check and approval](docs/USER-GUIDE.md#mac-webcam-sanity-check)

![Live tracking overview](docs/images/live-tracking-overview.png)

*A demonstrated live run with a ZWO camera, measured two-axis mapping, fresh
azimuth/elevation feedback and optical tracking active.*

Calibration can measure both backlash directions during an azimuth, elevation or combined run. The profile records the image dimensions and slew level for each new axis measurement. Verify compares signed image displacement per encoder degree and reports the direction and scale differences. See the [user guide](docs/USER-GUIDE.md) for the controls and the [hardware checkpoint](DEVELOPMENT-RESUME.md) for test results.

**Select telescope** shows the active Bridge, telescope endpoint and encoder reply ages. Search for modules or save a named IP, port and connection profile. The legacy WiFly Bridge owns its persistent connection and supplies a heartbeat after two seconds of idle time by default. The dashboard can change it while running. [Telescope setup and controls](docs/USER-GUIDE.md)

## Project status

**Pi 5 camera acquisition is verified on fresh 64-bit Raspberry Pi OS Trixie and Bookworm installations.** On Trixie, with both cameras at 640×480, the ZWO ASI120MM Mini supplied 56.0 FPS at 10 ms exposure, the dashboard processed 29.9 FPS with 30 requested, and the OV5647 CSI camera supplied 32.4 FPS. All three frame counters advanced throughout the one-minute test. [Installation and measured results for both releases](docs/PI5-CAMERA-INSTALL.md)

The system is functioning end to end on a Raspberry Pi 3B+/pi-top development
host:

- live ZWO ASI120MM Mini video and browser preview;
- click-to-lock arbitrary image features or select detected threshold objects;
- measured two-axis camera-to-mount mapping, including camera rotation;
- live azimuth/elevation encoder feedback through the Control Bridge;
- manual four-direction jogging and all nine Celestron slew levels;
- bounded optical correction, lost-lock handling and Emergency Stop;
- camera-specific exposure/gain controls with a timed or persistent [target-lock exposure hold](docs/USER-GUIDE.md#exposure-and-gain);
- synthetic Moon, moving-object, transfer-function and hybrid test modes;
- JSONL audit logging, telemetry charts and API/MCP observation endpoints.

At **1280×960**, the Raspberry Pi 3B+ with a ZWO ASI120MM Mini and 50 mm spotter delivered **8.43 preview FPS** over the LAN during a 30-second vector-tracking run. The camera worker acquired **13.99 FPS** and the tracker processed **8.47 FPS** (median rates, 15 FPS requested). The earlier serial build delivered about **1.5 processed FPS** with a full-resolution template lock. The selected camera now feeds a configurable acquisition ring (8, 16 or 24 frames). Tracking takes the newest image, and viewers share an on-demand JPEG of the processed frame. [Measurements and run traces](docs/evidence/2026-12-01-camera-throughput/README.md)

Coordinated vector tracking is the default. **Independent axes** remains available beside Start Tracking. In one bounded intercept, vertical error fell from +82.5 to +9.6 pixels without crossing zero. The later diagonal run improved throughput but finished about 85 pixels from center. The next comparison repeats matched approaches along each calibrated mount axis. Sustained moving-target acceptance and celestial arc guidance remain open. [Tracking plan](docs/VECTOR-TRACKING-IMPLEMENTATION-PLAN.md)

## How the two projects fit together

```text
Camera (ZWO / Pi CSI / USB UVC)
                 │
                 ▼
Telescope Optical Tracking Control  ← this repository
  video • lock • mapping • tracking • telemetry • web UI
                 │
                 ▼
Celestron Control Bridge            ← celestron-telescope-network-control
  Wi-Fi discovery • AUX packets • encoder polling • motor commands
                 │
                 ▼
Celestron Wi-Fi GoTo mount
```

Only one process should own the telescope Wi-Fi endpoint. The optical dashboard
connects to the Control Bridge rather than opening a second telescope socket.

## Dashboard tour

### Live camera, target and manual pointing

![Live camera, encoder marker and controls](docs/images/live-camera-encoder-controls.png)

Choose a task in **Settings**. For tuning, select **Dynamic Tracking Parameters**, then choose an **Adjustment**. The screenshots illustrate a demonstrated session from the earlier layout. The live workspace combines the selected target, fixed aim point,
encoder-reported marker, current encoder values, manual pointing controls and
camera-specific settings. Preview mirror/flip controls change the operator view
and tracking image together; separate jog-button reversal switches affect only
human button direction.

### Tracking and encoder telemetry

![Tracking and encoder telemetry](docs/images/tracking-error-telemetry.png)

The dashboard plots selected-object pixel error, static jitter, encoder
following error and recent encoder-error range. The same values are available
through the status API for analysis and controller tuning.

### Bridge and telescope-link health

![Bridge and telescope link health](docs/images/bridge-link-health.png)

The link panel distinguishes four states that should not be conflated:

1. Bridge process/management endpoint;
2. dashboard-to-Bridge client connection;
3. telescope upstream AUX replies;
4. freshness of both motor encoders.

Recovery first rebuilds only the dashboard client when the independent Bridge
heartbeat proves the upstream is healthy. The persistent Bridge supervisor keeps
management port 3000 alive while its existing AUX relay retries a missing
telescope, so the dashboard reports the exact upstream endpoint/error without
restarting a healthy supervisor. A Bridge service restart is reserved for loss
of the management process itself.

Controlled November 30 tests physically verified both recovery paths: a forced
dashboard-client failure restored both encoder streams in about three seconds
without restarting the Bridge; later telescope resets left the same Bridge
supervisor and management endpoint alive while the relay reacquired the RN-171
and returned both fresh motor streams.

## Supported camera backends

| Backend | Typical device | Control source |
| --- | --- | --- |
| ZWO ASI SDK | `zwoasi:0` | SDK-reported exposure/gain support and sensor dimensions; tested application FPS/ROI presets |
| Raspberry Pi Picamera2 | `picamera2:0` | libcamera/Picamera2 sensor modes and controls |
| Generic USB/UVC | `/dev/video*` | V4L2-advertised modes and controls |
| Raspberry Pi MMAL / Buster compatibility | `picamera:0` | Provides Raspberry Pi CSI support through Buster's established `picamera`/MMAL stack and coexists with ZWO and UVC backends |

Primary tracking, acquisition and recording can run on different cameras. Each active device has its own acquisition ring. Select the device and mode, choose an acquisition or recording role, then use **Secondary camera → Start selected role**. External recorders can also consume the tracking camera’s existing ring. See the [user guide](docs/USER-GUIDE.md#recording-and-secondary-cameras).

The Buster compatibility backend is a deliberate supported camera path, not a
reduced version of the ZWO or UVC architecture. It uses the camera framework
native to that operating-system generation while keeping the same dashboard,
selection, exposure strategy and role model.

## Quick start

### 1. Install the optical project

Supported installations target Python 3.10 or newer.

```console
git clone https://github.com/mjklopfer/telescope-optical-tracking-control.git
cd telescope-optical-tracking-control
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
.venv/bin/python tools/runtime_preflight.py --json
```

On Raspberry Pi OS, install the system camera packages first:

```console
sudo apt update
sudo apt install python3-venv python3-opencv python3-numpy python3-picamera2
```

For ZWO cameras, after the architecture-matched ASI SDK library is available:

```console
tools/install_zwo_asi_support.sh
```

Complete runtime and legacy-Buster requirements are in
[`docs/RUNTIME-REQUIREMENTS.md`](docs/RUNTIME-REQUIREMENTS.md) and
[`docs/PI-VISION-STACK.md`](docs/PI-VISION-STACK.md).

### 2. Start the Celestron Control Bridge

Install and configure the companion project first. For the tested legacy
SkyQLink/WiFly arrangement, its data port is `2000` and its read-only management
endpoint is port `3000`.

### 3. Start the dashboard

Example Picamera2 launch:

```console
PYTHONPATH=. .venv/bin/python tools/vision_dashboard.py \
  --mode live-run --source picamera2 --device picamera2:0 \
  --width 640 --height 480 --fps 20 \
  --hil-host 127.0.0.1 --hil-port 2000 \
  --hil-envelope-degrees 0 --hil-display-span-degrees 5 \
  --hil-dispatch-rate-hz 4 --host 0.0.0.0 --allow-lan --port 8000
```

Open `http://<raspberry-pi-address>:8000/`. Tracking starts **OFF**.

For boot/service installation:

```console
tools/install_pi_dashboard_service.sh
```

The tested ZWO service profile uses:

```ini
TELESCOPE_CAMERA_SOURCE=zwoasi
TELESCOPE_CAMERA_DEVICE=zwoasi:0
TELESCOPE_CAMERA_WIDTH=640
TELESCOPE_CAMERA_HEIGHT=480
TELESCOPE_CAMERA_FPS=30
ZWO_ASI_BANDWIDTH=40
ZWO_ASI_HIGH_SPEED=0
```

See the [operator guide](docs/USER-GUIDE.md) for target selection, camera
changes, mapping, tracking, link recovery and Emergency Stop.

## Normal operating flow

1. Confirm the camera is live and the Bridge reports fresh replies from both
   encoders.
2. Choose **Click any image feature** or threshold-object selection.
3. Click a distinct target and confirm the green box/centroid remains credible.
4. Load a measured camera-to-mount profile or run the per-axis learning process.
5. Use manual jog controls if framing is required.
6. Click **Start Tracking**. Use **Stop Tracking** to pause optical correction
   without discarding the target or disconnecting the motor link.
7. Use **Clear Target** to remove the lock. Use **Emergency Stop** whenever all
   commanded motion must be stopped immediately.

## Control behavior

- The conservative dispatch default is 4 Hz; faster rates are experimental.
- Mapping is a measured 2×2 transform, so a rotated guide camera is supported.
- Equal-aspect native-pixel camera modes reuse the measured plate scale in both
  directions while recording the changed field of view and recommending Verify.
  Binned/resampled modes require explicit backend geometry rather than a guess.
- Finite targets accumulate only until fresh encoder motion is observed, then
  rebase from that feedback.
- Standard capture on a static target engages braking at 20 pixels and releases at 30.
  Coordinated mode applies these radii to the whole error vector and releases
  the hold when measured drift calls for motion. Independent mode brakes each
  axis separately.
- Precision Track uses the selected jitter radius (default 3 px). Its final approach uses finite slow GoTo targets and reports individual axes awaiting encoder motion. [Precision tracking and capture](docs/USER-GUIDE.md) describes the response to a persistent residual.
- A brief optical dropout can recover within the selected interval. At timeout
  the dashboard clears the lock and stops optical tracking. The operator
  selects a target to start again while the motor link stays available.
- Tracking profiles never rewrite the measured camera-to-mount matrix.

## API and diagnostics

| Endpoint | Purpose |
| --- | --- |
| `GET /api/camera/acquisition.pnm?role=active&frames=30` | Finite lossless acquisition recording with source sequence numbers and timestamps |
| `GET /api/telescope/profiles` | Selected scope, saved endpoints and Bridge upstream status |
| `GET /api/status` | Complete camera, tracking, motor, Bridge and telemetry state |
| `GET /api/learning-status` | Compact learning/verification telemetry |
| `GET /api/camera-controls` | Active camera capabilities and values |
| `POST /api/command` | Dashboard command API |
| `GET /video_feed` | Lightweight MJPEG preview |
| `WS /ws/preview?compact=true` | Send a text request for the newest processed JPEG. An empty binary reply means no new frame within one second. |
| `GET /api/frame/raw.jpg` | One processed frame without overlays |
| `GET /api/frame/annotated.jpg` | One frame with tracking overlays |
| `/ws` | Browser telemetry and control WebSocket |

`vision_dashboard_mcp.py` provides a read-only MCP observer for status, learning
updates and one-shot frames. It does not open another telescope socket.

Verbose JSONL audit logging is enabled by default and records UI/API commands,
settings, learning state, camera transients and Bridge transitions with
credential-like fields redacted.

## Testing

The automated tests use simulated adapters and do not move telescope hardware:

```console
python -m unittest discover
```

December 1 result on both the workstation and Pi (isolated test directory): **212 tests discovered, 210 passed, two optional tracker tests skipped**. Reusable
physical/synthetic test evidence is cataloged in
[`docs/TEST-CATALOG.md`](docs/TEST-CATALOG.md).
Sanitized, schema-correct examples of the measured ZWO/50 mm camera mapping and
the experimental Candidate B Dynamic Tracking profile are retained under
[`examples/profile-exports/`](examples/profile-exports/). They preserve test
evidence and reusable starting values; Verify or Learn is still required after
changing the optical train, camera orientation or field of view.

## Documentation

- [Operator guide](docs/USER-GUIDE.md)
- [Current status and AI handoff](docs/PROJECT-STATUS-AND-HANDOFF.md)
- [Prioritized unfinished work](TODO.md)
- [Active work ledger](docs/ACTIVE-WORK-LEDGER.md)
- [Dynamic tracking and system identification](docs/DYNAMIC-TRACKING-SYSTEM-IDENTIFICATION.md)
- [Pi deployment and camera architecture](docs/PI-VISION-STACK.md)
- [Runtime requirements](docs/RUNTIME-REQUIREMENTS.md)
- [Camera failure and recovery paths](docs/CAMERA-FAILURE-PATHS.md)
- [ASI120MM Mini / Pi 3B+ investigation](docs/ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md)

## Current release gates

- repeat the [physical precision-centering test](artifacts/tracking-tuning/precision-20261202.md) from both directions and with a moving target;
- validate finite-position drift following on the mount and evaluate continuous
  native rates for very slow drift;
- complete sustained non-zenith closed-loop and forced link-recovery runs;
- verify the scope selector on a second physical telescope and a modern direct AUX module;
- finish four-edge feature-ROI Verify geometry;
- verify service startup before graphical login on the legacy Pi deployment.

The detailed failure history and experiments live in the linked engineering
documents so this README remains a useful project overview.
