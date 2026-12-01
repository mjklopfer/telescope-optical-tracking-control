# Telescope Optical Tracking Control

Raspberry Pi visual tracking, camera control, target reacquisition and bounded
Celestron AUX motor output for telescope-mounted cameras.

This repository is the new development home for the **Telescope Visual Tracking
Dashboard**. It contains the live-camera and synthetic-test modes extracted from
[`mjklopfer/celestron-telescope-network-control`](https://github.com/mjklopfer/celestron-telescope-network-control)
at commit `54fbc7fb08b6b494a84f21ef3a0cf963797ed8c3`.

The original repository remains the home of the Celestron Wi-Fi discovery,
SkyQLink/WiFly provisioning and Control Bridge desktop application. Nothing was
removed from it during this extraction.

## Start here

- [Current project status and AI handoff](docs/PROJECT-STATUS-AND-HANDOFF.md) —
  authoritative architecture, assumptions, verification matrix, known issues,
  deployment snapshot and exact resume procedure.
- [Unfinished work](TODO.md) — authoritative prioritized release queue.
- [Test and reusable-tool catalog](docs/TEST-CATALOG.md) — every automated,
  synthetic, camera, Bridge and physical-test path that should be retained.
- [Runtime requirements](docs/RUNTIME-REQUIREMENTS.md) — human and
  machine-readable environment checks.
- [Dynamic Tracking system identification](docs/DYNAMIC-TRACKING-SYSTEM-IDENTIFICATION.md)
  — current graph/API availability, required synchronized telemetry, first-pass
  parameter estimation, validation and rollback design.
- [Pi vision-stack engineering notes](docs/PI-VISION-STACK.md) and
  [ASI120MM investigation](docs/ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md) —
  detailed implementation and historical evidence.

Straight status as of **November 30, 2026**: the dashboard and its synthetic
tracking/mapping tools work, ZWO video and bounded four-direction mount motion
have worked together on the Pi, and all 127 focused dashboard tests pass
locally. A measured two-axis profile has driven a selected real feature in the
correct direction and converged, but overshoot/reversal tuning and a sustained
non-zenith acceptance run remain open. Experimental Candidate B can begin with
the larger calibrated axis error, but has not completed physical A/B acceptance.
Verify still has an unresolved frame-boundary geometry defect; the deployed
containment guard stops an outward feature-ROI probe before its fixed box is
clipped.

## Current capabilities

- Browser-based live video with click-to-lock feature tracking.
- Both Live selection methods remain available: **Click any image feature** is
  the default fixed-box feature lock, while **Pick from detected threshold
  objects** selects one of the visible contour candidates under the click.
- Threshold-object Demo Mode and synthetic hardware-loop testing.
- A **Moving textured Moon** scene in Test Mode exercises the real built-in
  template feature
  tracker: click a crater-like feature, watch the green box follow the moving
  image, and compare the reported centroid with the scene's known ground-truth
  point. This is separate from Transfer Function mode, which tests simulated
  image response to encoder motion.
- KCF feature tracking is preferred when the installed OpenCV build provides
  it, with MOSSE and higher-CPU CSRT alternatives, correlation checks and
  jump-credibility checks. On hosts without OpenCV-contrib, Live Mode defaults
  to the built-in Template tracker so an arbitrary click still creates a feature
  lock after restart. A requested unavailable contrib tracker can fall back to
  thresholded-object tracking without stopping camera capture.
- Lost-target latch that freezes correction rather than hunting blindly.
- A common object overlay across live feature, threshold, demo, hybrid and
  transfer-function modes: every credible target uses the same bounding box,
  object ID and centroid cross. Lost/reacquiring targets do not display a false
  centroid until a credible position is available again.
- A default-ON target-lock exposure hold freezes automatic exposure, exposure
  time and analogue gain while a credible optical lock is active. Its adjustable
  expiration restores the previous camera state even if the lock continues;
  losing and later reacquiring the target begins a new bounded hold interval.
- Automatic reacquisition only after two consistent, unique matches to the
  original selected image patch.
- Per-axis camera-to-mount mapping with separate **Learn Azimuth**, **Learn
  Elevation**, **Learn Both**, and corresponding **Verify** operations. Azimuth
  is the default next operation. A successful axis is saved immediately and a
  failure on the other axis cannot erase it. Each axis vector includes both X
  and Y pixel components, so a rotated camera is represented in the eventual
  2×2 transform.
- The default mapper uses the previously reliable adaptive axis probe with
  separate positive- and negative-direction backlash priors. It takes up the
  prior for the actual commanded direction, settles, then measures a bounded
  image/encoder displacement. The newer fast onset learner and the older
  multi-trial breakpoint fitter are both preserved as experimental code but are
  disabled from normal Learn after failed physical runs.
- Four editable **directional backlash training values** provide initial search
  priors. Early COSMOS 90GT WiFi Telescope measurements supply defaults of
  **azimuth +0.161° / -0.197°** and **elevation +0.200° / -0.200°**. The
  azimuth values are direct real-world measurements; the elevation values are
  preliminary real-world estimates from incomplete trials. Press **Apply
  training values** after changing them. Accepted learning measurements replace
  these priors. They do not write the mount controller's native 0-99 backlash
  settings.
- Camera-to-mount learning provides a default-ON **Freeze exposure during
  training** option. It disables automatic exposure and freezes exposure time
  and analogue gain at their current camera-reported values before probing,
  waits for six fresh frames at those values, and averages a stable multi-frame
  centroid cluster after post-move vibration settles,
  restores the exact previous exposure state afterward, and always attempts a
  bounded return to the starting encoder positions after success, failure, or abort.
  Azimuth and elevation measurements are saved independently. Choose the exact
  axis operation from the menu; **Learn Both** deliberately runs both operations
  in sequence. **Clear saved mapping** only erases
  the stored profile after warning that partial axes are included. **Abort
  learning** sends Stop but retains completed axes. Measured positive/negative
  backlash and median/spread are
  shown beside each axis. In threshold-object tracking and threshold-object learning,
  a selected target keeps its selection-time box size when one side leaves the
  image. The still-visible opposite side is the anchor: left hidden uses the
  visible right edge, right hidden uses the visible left edge, top hidden uses
  the visible bottom edge, and bottom hidden uses the visible top edge. The
  hidden edge and centroid may therefore continue virtually outside the frame;
  the box must not compress toward its visible fragment. Virtual geometry is
  valid only while a real target fragment remains visible. If the object fully
  leaves the sensor, the centroid response becomes nonlinear, reverses, or
  collapses during a one-direction trial, learning sends Stop, rejects that
  trial, and uses the normal return-to-start cleanup while encoder feedback is
  healthy. A target spanning both opposing edges uses selected-centroid
  continuity instead of aborting. This return does not rewrite encoder zero or
  perform sky alignment.
- Feature-ROI Learn/Verify uses a fixed-size image patch rather than a contour.
  The deployed boundary guard stops an outward probe within 10 pixels of the
  frame edge before the box can clamp or shift its centroid. Full virtual
  partial-patch traversal is not implemented and remains a release blocker.
- Encoder feedback, tracking-error graphs and adjustable 1–20 Hz command loop;
  4 Hz remains the conservative default.
- Runtime Picamera2 hardware-control enumeration and camera-specific exposure,
  exposure-compensation and analogue-gain limits.
- Unified camera inventory for Raspberry Pi CSI/Picamera2, ordinary USB/UVC
  V4L2 cameras and native ZWO ASI SDK cameras. Each selected camera is assigned
  a Primary tracking, Preview/acquisition, or Imaging/recording role.
- Camera-recovery and motor-link/bridge-recovery controls.
- Automatic stale-feedback recovery distinguishes a running Bridge process, a
  live dashboard data socket, and fresh telescope motor replies. If a live
  socket remains stale for another monitor pass after the feedback watchdog,
  the dashboard reconnects only its motor client first and escalates to a Bridge
  restart only if both encoders do not return. The operator-facing **Recover
  Telescope Link** button runs that same least-disruptive chain. A 60-second
  cooldown prevents restart loops and the UI reports the active layer/countdown.
  Existing companion discovery verified that a temporarily absent RN-171 can
  rejoin at the same IP without a physical reset; automatic discovery-driven
  retargeting remains open.
- A persistent **EMERGENCY STOP** cancels learning, tracking and manual motion,
  clears queued targets, and requests redundant Stops on both axes. Every new
  or recovered motor connection also sends Stops as its first AUX motor traffic,
  before identity or encoder queries, so a rate command latched during a broken
  TCP session cannot silently resume.
- Important current limit: a native Celestron rate command itself has no lease;
  command silence does not stop it. If the TCP path fails before Stop is
  delivered, motion can continue until recovery sends Stop. First-traffic Stop
  is cleanup, not prevention. Bridge-owned lease expiry (or a truly finite
  learning command path) is a release blocker and is distinct from tolerating
  delayed encoder feedback or bounded feed-forward.
- Manual press-and-hold target placement, point-centering, all nine general
  Celestron native slew levels, immediate jog controls and a relative encoder
  marker. Approximate angular rates shown by this deployment are measured
  implementation references, not universal Celestron specifications.
- **Dynamic Tracking Parameters** is a collapsible, full-width control menu that
  exposes proportional lead, derivative braking,
  deadband, approach-zone taper, minimum target-step scale, taper exponent,
  acceleration/deceleration ramps, an experimental **dominant axis first**
  acquisition policy, vibration filtering, lost-lock behavior, live
  directional-backlash phase and the optional session-origin travel bound.
  Complete named parameter sets can be saved and reloaded from
  `dynamic-tracking-profiles.json`; loading an enabled travel boundary rebases
  it from fresh encoders rather than restoring an obsolete origin. The selected
  active profile name is persisted and reapplied at dashboard startup so a
  restart cannot silently revert to the default controller. Travel-bound
  and Dynamic Tracking profile changes preserve the measured camera-to-mount
  matrix; they cannot force a provisional mapping or change an axis sign. This first
  implementation tapers finite
  encoder targets and issues Stop in the deadband; native continuous rate-band
  control remains planned experimental work.
- A live divergence monitor stops optical correction when total pixel error
  grows by at least 25% from an initial error of at least 8 px over a 1.2-second
  interval with at least 0.02 degrees of confirmed encoder motion. It sends Stop,
  latches further optical targets, preserves the camera-to-mount matrix and keeps
  the Bridge/encoder link alive. The dashboard reports the measured growth and
  tells the operator to click **Stop Tracking**, correct/reload the mapping or
  reacquire the target, and deliberately restart. It never guesses a new matrix
  sign automatically. Correctly directed motion that substantially approaches
  or crosses the aim point is classified separately as overshoot, receives a
  two-second braking/settling interval and does not latch the divergence alarm.
- Non-blocking camera discovery and recovery: the page and Bridge controls remain
  usable while a camera is absent or retrying.
- ZWO full-frame saturation protection: automatic-exposure/control transitions
  that produce structureless white frames retain the last credible image for
  preview and tracking until image detail returns. The audit records the rejected
  histogram and camera controls. See
  [camera failure paths](docs/CAMERA-FAILURE-PATHS.md) for observed stalls and
  the verified dashboard-only restart sequence.
- External automation can use `GET /api/status`, compact live learner telemetry
  at `GET /api/learning-status`, `GET /api/camera-controls`, `POST
  /api/command`, `/ws`, `/video_feed`, and one-shot raw/annotated JPEGs at
  `/api/frame/raw.jpg` and `/api/frame/annotated.jpg`.
  `/video_feed` is the lightweight, low-latency browser feed: a directly served
  MJPEG stream with no dashboard HTML or chart rendering. It is JPEG-compressed,
  not a raw sensor-byte interface. `/api/frame/raw.jpg` returns one unannotated
  processed tracking frame and `/api/frame/annotated.jpg` returns the same frame
  with server-side tracking overlays. RAW8/NumPy sensor frames remain internal
  to the camera worker unless a dedicated binary transport is added later.
  `vision_dashboard_mcp.py` is a read-only MCP observer over these endpoints.
  Its `learning_status`, `wait_for_learning_update`, and `capture_frame` tools
  let an AI follow pixel/encoder motion and exact per-trial rejection reasons
  without opening another telescope socket. The companion Celestron MCP remains
  the separate hardware-control interface.
- Verbose JSONL audit logging is ON by default and is independent of optional
  high-rate CSV telemetry. It records every browser/API command, button action,
  submitted setting, result/error, learning update, Bridge state transition,
  camera transient and automatic system action with wall-clock and monotonic
  timestamps plus its origin. Credential-like fields are redacted. A one-second
  camera evidence sample records mean, median, standard deviation, min/max,
  dark/saturated percentages, a 16-bin luminance histogram, and current
  exposure metadata. Isolated white-frame rejection has its own audit event.
  The active path is reported as `audit_log.path` by `/api/status`.

Physical optical closed-loop performance is still under supervised development.
Passing software tests does not establish unattended tracking safety, mechanical
clearance or reliable high-rate AUX throughput.

### Camera-backend architecture requirement

ZWO support is an optional backend; it must not replace or disable Raspberry Pi
CSI/Picamera2 or generic USB/UVC V4L2 support. Camera transports are discovered
independently and must remain individually enableable. The intended multi-camera
operation permits, for example, a ZWO camera as the Primary tracking camera while
a Pi CSI or USB webcam remains enabled for Preview/acquisition or
Imaging/recording. A failed or disabled backend must not prevent the other camera
families from operating.

The current UI discovers all three camera families and assigns an explicit role,
but the capture worker still opens only one selected camera at a time. Concurrent
capture from multiple enabled roles remains an implementation item; it must be
completed without regressing the existing Picamera2 or V4L2 paths.

## Relationship to the Celestron bridge

The dashboard can connect directly to a compatible Celestron/AUX TCP endpoint.
For the legacy COSMOS 90GT SkyQLink/WiFly adapter, run the companion Control
Bridge from `celestron-telescope-network-control` and point this dashboard at the
bridge computer on port `2000`. The read-only bridge management endpoint on port
`3000` enables status and restart reporting.

Only one process or control application can own the telescope endpoint at a time.

## Raspberry Pi environment

Two Raspberry Pi 3B+ environments have been tested:

| Host | Environment | Verified result |
| --- | --- | --- |
| Configuration A | Raspberry Pi OS Trixie 32-bit, kernel 6.18, Python 3.13.5 | CSI/V4L2 dashboard and individual ZWO/INDI exposures work; ZWO continuous video remains host-incompatible. |
| Configuration B | Raspbian Buster 32-bit, kernel 5.10.103-v7+; system Python 3.7.3 | Direct ZWO video, full dashboard and LAN MJPEG preview were verified with the historical pinned Python 3.7 environment. Supported continued use requires a private side-by-side Python 3.10 runtime for this application. |

The project metadata targets Python 3.10 or newer for supported installations.
Configuration B proves that the Buster kernel, ZWO SDK, legacy MMAL camera and
dashboard hardware path work. That historical verification used Python 3.7 and
pinned older web dependencies, but Python 3.7 is not the supported application
runtime. On Buster, build Python 3.10 side-by-side under an application-owned
prefix and create this application's virtual environment from that interpreter.
Do **not** replace `/usr/bin/python3`, because Buster operating-system tools rely
on the distribution Python. Building Python 3.10 on a Pi 3B+ is slow and adds a
maintenance obligation; the completed side-by-side build and full application
retest remain pending and must not be reported as verified yet.

On the current Trixie host, use the operating system's OpenCV/NumPy packages
plus a virtual environment created with system site packages:

```console
sudo apt update
sudo apt install python3-venv python3-opencv python3-numpy python3-picamera2
python3 -m venv --system-site-packages .venv
.venv/bin/pip install -e .
```

For a ZWO ASI camera, install the optional SDK binding and USB rule after the
vendor/INDI ARM library is present:

```console
tools/install_zwo_asi_support.sh
```

The script installs `zwoasi`, the architecture-matched `libASICamera2.so`, and
the repository's vendor-scoped udev rule. It requires administrator
authentication for those system files. Native ASI cameras do not normally
appear as `/dev/video*`; their absence from V4L2 is not a detection failure.

The complete human and machine-readable runtime requirements are documented in
[`docs/RUNTIME-REQUIREMENTS.md`](docs/RUNTIME-REQUIREMENTS.md) and
[`runtime-requirements.json`](runtime-requirements.json). Verify the actual
interpreter, OpenCV tracker symbols and camera backends with:

```console
.venv/bin/python tools/runtime_preflight.py --json
```

The managed Pi launcher writes the same check to
`logs/runtime-preflight.json` at every start. Missing KCF/MOSSE/CSRT support is
reported as degraded and uses the threshold tracker fallback; missing core
dashboard or vision functions are reported as blocked.

Results are host-dependent. On Configuration A, a Pi 3B+/Trixie/kernel 6.18 system,
SDK discovery and controls work but direct continuous video times out and the
native Allsky recovery path returns only about 0.25 FPS. The same physical
ASI120MM Mini and replacement cable sustain approximately 97 FPS at 320x240,
54 FPS at 640x480 and 13.5 FPS at 1280x960 on Configuration B, an older Pi 3B+/kernel
5.10 environment. Camera and cable are therefore verified; the remaining
compatibility problem is board/kernel/OS/SDK dependent. Picamera2 and V4L2
remain independent and unaffected.

Use the standalone [Camera Capture Lab](docs/CAMERA-CAPTURE-LAB.md) to validate
capture, measured frame rate and browser preview without telescope or tracking
activity. On Configuration B it is a separate ad-hoc utility on port 8010 and must not
run concurrently with the full dashboard. The full port-8000 dashboard now uses
the direct ASI SDK at 640x480 and approximately 24-25 processed FPS. Recording
remains disabled on that host until the old OpenCV writer is replaced by FFmpeg.

KStars 3.6.2/Ekos and the isolated INDI ASI driver returned normal exposure-mode
FITS images on Configuration A: one 1-second preview and five consecutive
0.1-second previews passed. INDI live video remained at zero FPS on that host.
This is historical diagnostic evidence; the working Configuration B dashboard uses the
direct SDK and does not require the INDI or Allsky fallback.

See the
[ASI120MM Mini / Pi 3B+ capture investigation](docs/ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md)
for the exact hardware, complete direct-SDK/Allsky/INDI test matrix, changes
deliberately not made, ruled-out and suspected causes, remaining transport
tests, production architecture, integration roadmap, and release gates.

Start a live dashboard manually:

```console
PYTHONPATH=. .venv/bin/python tools/vision_dashboard.py \
  --mode live-run --source picamera2 --device picamera2:0 \
  --width 640 --height 480 --fps 20 \
  --hil-host 127.0.0.1 --hil-port 2000 \
  --hil-envelope-degrees 0 --hil-display-span-degrees 5 \
  --hil-dispatch-rate-hz 4 --host 0.0.0.0 --allow-lan --port 8000
```

Open `http://<pi-address>:8000/`. Motor output starts OFF.

For ZWO cameras, the interface reads exposure/gain limits and auto-control
support from the selected hardware. Resolution choices use the SDK sensor
dimensions; FPS choices are labeled tested application presets/requested caps
because ASICamera2 does not provide a definitive supported-FPS table.
When the camera advertises an automatic-exposure ceiling, the dashboard offers
two explicit strategies. **Low-light integration** (the default) permits an
exposure longer than one requested frame interval, so actual FPS can fall while
the sensor gathers more light. **Maintain requested frame rate** caps automatic
exposure through the dashboard's software AE/AGC loop to approximately
`1 / requested FPS`, raises gain as needed, and clearly warns that the result
can remain underexposed. This exposure budget does not guarantee the requested
end-to-end rate when USB transfer or image processing is slower.

The exposure-time slider changes behavior with the automatic-exposure checkbox.
While automatic exposure is ON, the slider is disabled but follows the live
camera-reported exposure time. When automatic exposure is switched OFF, the
slider becomes editable and restores the last manual exposure stored by that
browser. The exact manual-exposure number box and slider remain synchronized.

The camera panel uses one normalized capability summary across ZWO, Picamera2
and V4L2 devices. Picamera2 exposure/gain limits and sensor modes are read after
the selected camera opens; its current scaled output remains listed separately.
ZWO choices are derived from the detected sensor dimensions plus tested ROI
presets because ASICamera2 does not publish a definitive FPS-mode table. V4L2
resolution/FPS choices come directly from the driver. Controls that a selected
backend does not report are shown as unavailable rather than populated with a
different camera's defaults.

### Legacy Raspberry Pi camera mode (Buster/MMAL)

Raspberry Pi OS Buster systems that cannot run Picamera2 can use the optional
`picamera:0` backend. The dashboard discovers it only when no Picamera2 camera
is available and the firmware reports `detected=1`; it remains alongside ZWO
and V4L2 choices and never replaces those backends. It uses the installed
`python3-picamera`/MMAL stack, publishes compatible sensor-derived resolution
presets, supports automatic or manual shutter control, and offers the same
low-light integration versus frame-budget choice. MMAL analogue gain is
reported but direct manual gain is correctly shown as unavailable.

Enable the Buster camera interface with `sudo raspi-config nonint do_camera 0`
and reboot. A working legacy camera should then report `supported=1 detected=1`
from `vcgencmd get_camera` before it is selected in the dashboard.
The managed launcher now defaults to automatic camera discovery. To make the
legacy camera the explicit boot selection, set:

```text
TELESCOPE_CAMERA_SOURCE=picamera
TELESCOPE_CAMERA_DEVICE=picamera:0
```

Existing ZWO or Picamera2 environment selections remain unchanged.

At runtime, choose the camera, role, resolution and requested frame rate, then
click **Use selected camera as live camera**. Dropdown changes are staged and do
not replace the live feed until that button is clicked. **Recover active camera**
only reopens the camera already supplying the feed; it never applies a staged
selection.

The standalone diagnostic uses port 8010 and must remain stopped during normal
port-8000 operation because ASICamera2 camera ownership is exclusive.

For the managed user service, inspect and run:

```console
tools/install_pi_dashboard_service.sh
```

The service expects this checkout at `~/telescope-optical-tracking-control`. Override paths and
addresses with the environment variables documented in
`tools/run_pi_vision_dashboard.sh`.

To select the working ZWO profile for the managed service, create
`~/.config/telescope-optical-tracking-control/environment`:

```ini
TELESCOPE_CAMERA_SOURCE=zwoasi
TELESCOPE_CAMERA_DEVICE=zwoasi:0
TELESCOPE_CAMERA_WIDTH=640
TELESCOPE_CAMERA_HEIGHT=480
TELESCOPE_CAMERA_FPS=30
ZWO_ASI_BANDWIDTH=40
ZWO_ASI_HIGH_SPEED=0
```

The `EnvironmentFile` is optional; Picamera2 remains the default when it is
absent. Set `ZWO_ASI_LIB` there only when the SDK is not installed at a standard
library path.

The service starts after a graphical login on the tested desktop Pi. Starting it
before any login requires the separate administrator action documented in
[`docs/PI-VISION-STACK.md`](docs/PI-VISION-STACK.md). Pre-login startup remains
an explicit release gate and has not yet been verified on Configuration B.

## Testing

The included tests use simulated adapters and do not move physical hardware:

```console
python -m unittest -v test_motor_control.py test_position_control.py \
  test_camera_sources.py test_camera_capture_lab.py test_vision_dashboard.py
```

See [the complete Pi vision-stack engineering notes](docs/PI-VISION-STACK.md) and
[the captured OV5647 control manifest](hardware/camera-profiles/ov5647-libcamera-controls.json).

## Current verification status — 2026-11-30

Latest mapping/control checkpoint:

- Test Mode now includes a deterministic textured-Moon scene. The built-in
  template tracker followed a clicked crater-like feature at approximately
  15 FPS on the Pi and reported its error against the scene's known point.
- Transfer Function mode includes a simulated visual-lock learning action that
  recovers the configured 2x2 relationship without motor movement and saves a
  separate test-only profile.
- Initial directional backlash priors are editable and persist by profile.
  Azimuth +0.161/-0.197 degrees are based on direct early measurements;
  elevation +0.200/-0.200 degrees remain provisional estimates.
- Earlier physical learning retained a useful azimuth axis, but subsequent
  learner revisions either stopped on stale encoder replies or traversed about
  `0.284–0.290°` without accepting the visually apparent displacement. The
  normal path has therefore returned to the older bounded adaptive mapping
  probe, now seeded by separate positive/negative backlash priors. Physical
  acceptance of that restored path remains pending.
- The **Recover Telescope Link** operation restored fresh replies
  from both encoders without restarting camera capture. The UI now treats a
  live socket with stale replies as unavailable for Learn/jog and tells the
  operator that recovery is required. Persistent staleness now starts the same
  least-disruptive recovery automatically after another monitor pass: reconnect
  the dashboard motor client first, then restart the Bridge only if both encoder
  streams do not return. Selected target and ON intent are retained, but motion
  remains stopped until the recovered link is confirmed.
- The fast optical-onset learner and exhaustive six-trial breakpoint learner
  remain in the source for later evaluation but are disabled in the normal UI.
  Their observed long runtime, target-loss sensitivity and false no-motion
  failures are not represented as solved.
- The UI now provides explicit **Learn Azimuth**, **Learn Elevation**, and
  **Learn Both Axes** actions. Each completed axis is saved immediately; Abort
  stops the active axis without deleting a previously completed one, while
  Clear saved mapping requires confirmation.
- The four 2x2 transform coefficients are not yet editable in Live Mode. Verify
  and Fine Tune actions exist for measured axes, but imported-profile numerical
  tolerances and comparison remain cataloged in `TODO.md`.
- Tracking uses distinct non-wrapping **STOP TRACKING**, **START TRACKING**,
  **SELECT TARGET FIRST**, and **CLEAR TARGET** states on narrow/mobile layouts.
  A synchronized copy beside the live image keeps the tracking action visible
  while aiming; it is separate from motor-link readiness.
- Image orientation is immediately above the preview because it transforms the
  preview, click coordinates and tracking coordinates. Applying it clears the
  current lock, and saved mappings remain orientation-specific. Manual jog-button
  reversal is a separate operator convenience and never changes tracking math.
- The relative encoder marker is explicitly visual-only. **Zero encoder marker
  at center** moves no hardware and performs no sky alignment.
- Mapping provenance is displayed per axis: learner method, save time,
  prior-assisted versus measured backlash, Verify result and Fine Tune result.
  A retained two-axis pair whose final return failed is labeled unarmed rather
  than ambiguously called a partial mapping.
- The full local test result for this checkpoint is recorded in the release
  commit and [test catalog](docs/TEST-CATALOG.md); optional contrib-tracker
  cases can skip when those OpenCV symbols are absent.
- A November 30 interruption proved that Bridge process health, dashboard-client
  health and telescope upstream feedback can diverge. The current UI reports all
  three layers and can self-recover, but sustained one-hour operation plus forced
  client, Bridge-process and telescope-network failures is still a P0 release
  gate. The project does not claim that link instability is solved.

Configuration B full-stack run:

- The ASI120MM Mini full-dashboard integration is live on Configuration B at
  640x480 and approximately 24-25 processed FPS. Fresh-frame and MJPEG endpoint
  checks passed.
- The reboot-only `Camera removed` failure was traced to USB permissions and
  fixed with `deploy/99-zwo-asi.rules`.
- The selected ZWO camera reports manual/automatic exposure and gain support;
  the dashboard publishes its actual ranges and disables unsupported controls.
- The Control Bridge and dashboard are installed as enabled user services.
  Following a Raspberry Pi reboot, Bridge data port 2000, management port 3000,
  dashboard port 8000, advancing ZWO video and fresh encoder feedback all
  returned within approximately one minute.
- Bounded rate-5 jogs passed in all four directions. Azimuth moved +2701/-2733
  counts and elevation +2801/-2702 counts; the round trip ended within 32
  azimuth counts and 99 elevation counts of its starting point without losing
  the camera or Bridge.
- One later elevation test did not stop promptly after a single Stop request.
  The controller now sends Stop to both axes three times over 0.2 seconds. A
  live retest stopped and held, although encoder counts continued changing for
  approximately 1.6 seconds before stabilizing. That tail still needs to be
  separated into physical deceleration and delayed feedback.
- The post-reboot camera remained live at approximately 9.4 processed FPS, but
  the Pi reported `get_throttled=0x80008` (current/past soft temperature limit).
  Cooling and a repeat performance soak remain open; this is below the earlier
  22-25 FPS result but above the dashboard's 8 FPS general-operation floor.
- Real-camera closed-loop optical tracking has not yet been verified on this
  full stack.
- Live automatic-exposure strategy switching passed with the ASI120MM Mini. At
  a 30 FPS request, frame-rate preservation held exposure at 33,000 µs and
  raised gain to 100; low-light integration subsequently allowed exposure to
  rise above 100,000 µs. Actual processing remained approximately 14-16 FPS,
  proving the exposure cap works while also demonstrating that it cannot remove
  separate USB/processing limits.
- The Buster legacy OV5647 backend passed live dashboard capture at 640x480,
  switch-over to ZWO and back without restarting, and both exposure strategies.
  Frame-budget mode held exposure at approximately 33.2 ms for a 30 FPS request;
  integration mode restored approximately 63 ms exposure. Both cameras remained
  independently listed and selectable.

Earlier Configuration A control/CSI evidence, retained for context:

- The companion Bridge management API, both motor encoders and approximately
  3.998 Hz polling with zero observed overruns were verified after reboot.
- The dashboard document now loads even when the MJPEG stream has no frames;
  startup telemetry also tolerates an empty object list.
- The installed OV5647 first produced repeated libcamera `Camera frontend has
  timed out` errors in both the dashboard and a standalone `rpicam-still` check.
  After the final dashboard service restart it recovered and advanced at about
  20.6 FPS. The intermittent CSI failure is therefore not root-caused or closed.
- The final Bridge management check was Ready and verified, but the dashboard's
  motor client remained `connecting` with no cached encoder positions. Do not
  treat the management endpoint alone as a live motion link.
- No real-camera closed-loop tracking or new physical motion test was completed
  in this verification session.

See [TODO.md](TODO.md) for the authoritative remaining release gates. The older
transport experiments and host-specific failures are retained in the
[ASI120MM Mini investigation](docs/ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md),
not repeated as current generic troubleshooting steps.

## Repository boundary

This initial extraction intentionally carries the tested AUX framing, endpoint
locking and WiFly route-validation modules used by the position controller. A
later cleanup can package those internals under a dedicated namespace after the
live interfaces stabilize; behavioral changes should not be mixed into the
repository split.

