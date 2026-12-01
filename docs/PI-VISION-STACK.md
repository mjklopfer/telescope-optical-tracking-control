# Raspberry Pi vision-tracking evaluation stack

Status note (November 30, 2026): this document contains detailed engineering
notes and historical test evidence. The concise authoritative state, unresolved
issues and resume procedure are in
[`PROJECT-STATUS-AND-HANDOFF.md`](PROJECT-STATUS-AND-HANDOFF.md); reusable test
entry points are cataloged in [`TEST-CATALOG.md`](TEST-CATALOG.md).

This is an evaluation environment, not a validated autonomous telescope tracker.
It can start with the user service manager when the supplied service is installed.
Display-only mode never owns the telescope endpoint.
Live Mode and the explicitly selected synthetic Demo Mode can own one bridge
client connection and command bounded physical movement only after output is armed.

## Test host and installed base

The base optical/control stack was validated on 2026-11-22 on a Raspberry Pi
3B+, Raspberry Pi OS Trixie 32-bit (`armv7l`), Python 3.13.5. The recommended
checkout and isolated environment are:

```text
~/telescope-optical-tracking-control/.venv
```

It uses the operating system's OpenCV 4.10.0, NumPy 2.2.4, SciPy 1.15.3 and
PySerial 3.5, plus isolated installs of:

- Skyfield 1.55, SGP4 2.27 and jplephem 2.24;
- FilterPy 2.0.0 and simple-pid 2.0.1;
- imutils 0.5.4, tifffile 2026.11.16, PyYAML and Requests;
- geocoder 1.38.1 for evaluating legacy candidate code only.

OpenCV exposes CSRT, KCF, legacy MOSSE and DNN support. Hamlib `rotctld` 4.6.2
and Gpredict are installed separately. The system reported NTP synchronized with
the clock in UTC internally and the display timezone set to America/Los_Angeles.
No GPS/PPS receiver is installed or verified.

The driver-advertised OV5647 camera controls captured from
`Picamera2(0).camera_controls` are preserved in
[`hardware/camera-profiles/ov5647-libcamera-controls.json`](../hardware/camera-profiles/ov5647-libcamera-controls.json).
That manifest records all returned ranges and defaults, the capture environment,
an observed automatic-exposure state and the generic dashboard limits that did
not match the hardware. Enumerate controls again for a different sensor, driver,
camera mode or operating-system image; do not assume this profile is universal.
The dashboard now enumerates the selected Picamera2 device when it opens, applies
the detected exposure-compensation, exposure-time and analogue-gain limits to the
controls and server-side validation, and restores the selected manual values after
a camera reopen. The complete detected manifest is available read-only at
`/api/camera-controls`. USB/V4L2 devices without Picamera2 control enumeration use
the documented conservative fallback limits.

For ZWO cameras that advertise `AutoExpMaxExpMS`, automatic exposure has two
dashboard strategies. Low-light integration restores the hardware's long
automatic-exposure ceiling and allows actual FPS to fall below the requested
processing cap. Maintain requested frame rate uses the dashboard's software
AE/AGC loop to enforce approximately one requested frame interval and then
increase gain within its advertised range. The native maximum-exposure control
is also set, but is not trusted as the sole enforcement mechanism because the
live ASI120MM Mini continued beyond that ceiling during initial testing. This is
a throughput preference, not an assurance that
the image will be correctly exposed; insufficient light can still produce an
underexposed frame.

The camera-only probe is at `tools/vision_tracker_probe.py` in this repository.
It never commands motors.
A 640x480 USB-camera bright-centroid run processed 96 frames in 5.012 seconds
(19.15 FPS, mean processing time 52.0 ms). This does not include a detector,
registration, Kalman/PID, web display or motor I/O.

## Candidate source inventory

Candidate repositories were evaluated as shallow source checkouts below the
repository's `candidates` directory. They were not installed into the system
Python and have no telescope authority.

| Candidate and exact checkout | Useful material | Current result / boundary |
| --- | --- | --- |
| AstronomyLiveYt/SatTraker `0d97f492313e` (2023-10-05) | TLE and video-guidance application structure | Source parses on Python 3.13, but directly imports Windows `win32com`, pins Python-era NumPy/OpenCV packages and needs a new backend. Not runnable on this Pi as checked out. GPL-3.0. |
| AstronomyLiveYt/RocketTraker `0b751a4ab41c` (2026-02-08) | FlightClub ingestion, trajectory and optical-guidance application structure | Source parses, but directly imports `win32com` and pins Windows/old scientific packages. The reusable pieces need extraction and tests. Apache-2.0. |
| esa/pypogs `a0340bf0480b` (2022-03-11) | Closed-loop system, alignment and spot-tracker design | Source parses. Its Celestron backend opens a 9600-baud NexStar hand-controller serial port; no INDI backend was found. Requirements pin old Astropy/NumPy/SciPy versions incompatible with the current base. The checkout does not include an obvious root license file; review reuse terms before copying code. |
| EPFLRocketTeam/MantisTracker `187b4b9e712d` (2021-01-21) | MOSSE/KCF/SiamRPN/YOLO comparison assets | Large 2.1 GB source/data checkout. Base source parses, but startup selected an incompatible bundled `libdarknet_MAC_CPU.so` and failed with an invalid ELF header on armv7. Full old ML stack is not installed. GPL-2.0. |
| UCI-Rocket-Project/rocket-tracker `26863aad5a7e` (2025-10-15) | Kalman/PID/simulation/ZWO design reference | Source parses, but its own README says current dependency versions no longer run; requirements include DeepSparse/JAX/TensorFlow/ONNX stacks unsuitable for this Pi. Submodules were not initialized and no root license file was present. Reference only until selectively ported. |

`compileall` succeeding means Python can parse the files. It is not an import,
runtime, camera, trajectory, motor or safety test.

## Recommended evaluation order

1. Keep all output disconnected from motors. Benchmark V4L2, CSI and future
   ASI120 capture through one grayscale-frame plus monotonic-timestamp adapter.
2. Compare threshold/centroid, MOSSE, KCF and CSRT on recorded clips. Record loss,
   false reacquisition, latency and CPU/thermal throttling.
3. Export a compact custom detector off-device to an armv7-compatible format and
   benchmark OpenCV DNN. Do not install an unsupported PyTorch/Ultralytics stack
   on the Pi merely to satisfy a package name.
4. Add registration/background subtraction, then bounded Kalman prediction and
   PID in simulation. Treat target age/uncertainty as a Stop/reacquire condition.
5. Adapt selected trajectory/vision components to this project's authenticated
   latest-target contract. Do not let candidate applications open the telescope.
6. Characterize discrete AUX `0x24`/`0x25` direction/speed behavior separately.
   Implement a rate backend only after measured degrees/second, update latency,
   reversal/backlash, braking and watchdog tests.
7. Perform supervised movement only after clearance, explicit authorization and
   a bounded simulation/replay test. Preserve source commit, model, video, camera
   settings, clock state, rates and logs for every result.

## Transport choices

The existing MCP target worker can use SkyQLink or another compatible TCP endpoint,
but its native target path remains experimental. A future ESP32 AUX bridge or a
USB-to-AUX adapter can reduce transport jitter. Neither changes the need for a
compliant AUX electrical interface, single-owner arbitration, one serialized
request/reply at a time and Stop priority. A generic USB-UART cable is not a safe
AUX adapter.

## Browser dashboard

`tools/vision_dashboard.py` and `tools/vision_dashboard_static/index.html` provide
an evaluation dashboard. Install the optional web dependencies in an
environment that already has OpenCV:

```console
python -m pip install -e ".[vision-dashboard]"
python tools/vision_dashboard.py --mode display-only --source synthetic
```

For the currently identified USB camera on the test Pi:

```console
python tools/vision_dashboard.py --mode display-only --source v4l2 --device /dev/video1
```

From another computer, create an SSH tunnel and open the local URL:

```console
ssh -L 8000:127.0.0.1:8000 <pi-user>@raspberrypi.local
# Open http://127.0.0.1:8000
```

The page shows client-rendered bounding boxes, bright/dark object polarity,
object IDs, selected-object error vector, capture/processing status, a selectable
10/30/60-second X/Y centroid drift chart and a 100-sample bullseye. Select an
object by clicking its box or using the visible-object list; either method can
change the active object. **Thresholded objects** is the Demo Mode default.

**Feature ROI** is an explicit alternative for a crater or other textured feature.
Drag a rectangle around it and select KCF, MOSSE or CSRT. KCF is the live-camera
default because it preserves better Pi responsiveness; CSRT is available when
its higher CPU cost is acceptable. **Lock Feature ROI size** defaults ON to
prevent scale drift and growing boxes; disable it only when real target scale is
expected to change. CSRT tolerates moderate scale/appearance/field rotation, not
arbitrary rotation. KCF and MOSSE trade robustness for speed. CSV recording is
explicitly enabled from the page. Display-only mode does not load telescope
control and labels motor output unavailable.

## Live optical run mode

Live Mode is the normal startup page. It enumerates Linux V4L2 capture cameras,
lists the resolution/frame-rate combinations advertised by each camera, and can
refresh that inventory after a camera is added. Discovery and camera recovery run
outside the request path so an absent or failing camera does not prevent the page
or Bridge controls from loading. On the validated Pi, `auto` selects the USB UVC
camera in preference to a generic video node.

The same selector also lists Raspberry Pi CSI/Picamera2 cameras and native ZWO
ASI SDK cameras. Assign the active device one role:

- **Primary tracking camera** supplies the optical error used for mount output.
- **Preview / acquisition camera** supplies a selectable live view but cannot
  enable optical motor output.
- **Imaging / recording camera** is reserved for image/telemetry recording and
  likewise cannot drive the mount.

Camera transports are independent and individually enableable. ZWO is an
optional backend and must never replace or disable Picamera2 or generic V4L2.
The intended concurrent arrangement can use ZWO for Primary tracking while a Pi
CSI or USB webcam remains active for Preview/acquisition or Imaging/recording.
Failure or disablement of one backend must leave the others usable.

The present capture worker opens one selected camera at a time; role assignment
makes authority explicit, but simultaneous capture from multiple enabled roles
is still an implementation item. Complete that work by adding one independently
supervised capture worker per enabled role, not by replacing the existing camera
paths. Install ZWO support with `tools/install_zwo_asi_support.sh`. The ASI SDK is
proprietary and optional, so missing SDK/Python/USB permission is reported beside
the camera without preventing Picamera2 or V4L2 operation. The ASI120 family
requires valid SDK ROI dimensions; the application offers 640x480 and
sensor-bounded presets.

### Tested ASI120MM Mini compatibility status (2026-11-29)

- The dashboard and isolated lab discover the ASI120MM Mini and read its
  controls.
- KStars/INDI individual exposures return FITS frames, including five
  consecutive 0.1-second requests.
- Standard Python/C++ SDK and INDI continuous-video paths do not sustain an
  advancing stream on Configuration A's Pi 3B+/Trixie 32-bit USB path. Small ROI,
  RAW8, manual bandwidth and high-speed ON/OFF did not resolve it; kernel logs
  show repeated `dwc_otg` USB resets.
- The same camera and replacement cable pass direct SDK streaming on the older
  Configuration B Pi 3B+/kernel 5.10 environment: approximately 97 FPS at 320x240,
  54 FPS at 640x480 and 13.5 FPS at 1280x960, with zero timeouts or SDK drops.
  This rules out the camera and cable as the primary cause and makes the
  Configuration A board/kernel/SDK combination the compatibility target.
- The full dashboard on Configuration B now passes live integration on port 8000 at
  640x480 and approximately 24-25 processed FPS with a 30 FPS requested cap.
  A persistent vendor-scoped udev rule fixes the reboot-time USB permission;
  the separate port-8010 Camera Capture Lab remains stopped during normal use.
- A later full-stack run with feature tracking, image statistics, JPEG preview,
  motor telemetry and per-frame SDK metadata enabled measured approximately
  5-7 processed FPS even though the requested rate was 30 FPS and the live ZWO
  exposure was only about 3.9 ms. The dashboard now displays actual frame
  interval, requested frame budget, exposure duration, integrated cycle time
  and the evidence-based limiting category. This does not overturn the isolated
  54 FPS camera result; it identifies the synchronous integrated loop as the
  optimization target. The planned fix is a bounded asynchronous latest-frame
  buffer for every camera backend, with acquisition, tracking, preview and
  recording rates reported separately.
- A native Allsky `capture_ZWO` recovery process returns real frames at only
  approximately 0.25 FPS. It is diagnostic, not tracking-ready.
- The authoritative test matrix, suspected causes, remaining experiments,
  production architecture and release gates are in
  [ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md](ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md).
- The slow alternating-frame behavior applies only to the Configuration A Allsky
  diagnostic. It does not describe the Configuration B direct-SDK dashboard, which
  sustains advancing video. Closed-loop motor tracking remains separately
  unverified.
- The UI reports `Camera live` only after it has received a fresh frame; old
  offline/retry text is cleared on successful capture.

Start Control Bridge first, with no other data client, then run:

```console
cd ~/telescope-optical-tracking-control
PYTHONPATH="$PWD" .venv/bin/python tools/vision_dashboard.py \
  --mode live-run --device auto --hil-host 127.0.0.1 --hil-port 2000 \
  --hil-envelope-degrees 5 --hil-display-span-degrees 5 \
  --hil-dispatch-rate-hz 4 --host 0.0.0.0 --allow-lan --port 8000 \
  --log-directory "$PWD/logs/live-optical"
```

### Automatic Pi startup

The standalone repository installs the dashboard as a user-level systemd service.
The legacy Celestron Control Bridge remains a separate companion service from
`celestron-telescope-network-control`; start it first when the selected telescope
requires that proxy. Neither project requires a root-owned service file:

```console
cd ~/telescope-optical-tracking-control
./tools/install_pi_dashboard_service.sh
```

This enables and starts `telescope-vision-dashboard.service`, which uses
`Restart=always`. When installed separately, the companion Bridge keeps retrying
when the telescope Wi-Fi adapter is temporarily unavailable. On the validated Raspberry Pi OS
desktop, graphical automatic login starts the user service manager after boot.
For a headless Pi with no user login, an administrator must additionally enable
lingering once with `sudo loginctl enable-linger "$USER"`.

Useful checks are:

```console
systemctl --user status celestron-bridge.service
systemctl --user status telescope-vision-dashboard.service
systemctl --user restart telescope-vision-dashboard.service
```

The launcher discovers the Pi's routed IPv4 address and adds this standalone
checkout to `PYTHONPATH`; no address or import-path edit is required after a
normal DHCP address change.

If the page loads but remains at frame `-1`, use **Recover camera** first. It
reopens capture in-process and leaves the dashboard and Bridge online; background
retries continue if no advancing frames arrive. A libcamera `Camera frontend has
timed out` message means the CSI sensor was detected but delivered no image data;
if a standalone `rpicam-still` test also times out, power down and reseat or
replace the ribbon cable/sensor. If the Bridge service shows repeated restarts while the dashboard
remains available, inspect its status: the normal cause is the telescope adapter
refusing or resetting the upstream connection. The service keeps retrying, but it
cannot repair a lost SSID configuration or power-cycle the physical adapter.

Click a distinct high-contrast point while output is OFF. The page creates a
fixed-size KCF region around the click by default. Choose **Bring selected feature to frame
center** or **Track at its present field position** before selecting the point.
The second choice records the clicked location as the desired image location.
Camera rotation, mirroring and axis direction are measured by the bounded
**Learn / validate motor mapping** routine rather than guessed with manual
Normal/Reversed selectors.

Each accepted axis measurement is written to the camera/orientation profile as
soon as that axis completes and returns. A later-axis failure therefore leaves
the completed axis visible as a partial saved mapping. Use **Learn Azimuth** or
**Learn Elevation** to replace only that axis, or **Learn Both Axes** to run the
same two operations in sequence. **Clear saved mapping** is the only action that
erases the stored complete or partial profile and it requires confirmation. A
partial mapping is diagnostic and cannot arm closed-loop tracking until both
axes form a valid 2x2 transform. The menu reports each axis's measured
positive-command and negative-command backlash as soon as that axis is saved.

**Abort learning** sends Stop immediately but does not erase work already
completed. Any independently saved azimuth or elevation measurement remains a
partial mapping; run the explicit button for the missing axis.
**Clear saved mapping** is the destructive action: its confirmation explicitly
states that it removes complete and single-axis/partial measurements.

The Mapping source line is evidence provenance, not just a completeness label.
For each retained axis it reports the learner method, save timestamp, whether
backlash was directly measured or prior-assisted, and the latest Verify/Fine
Tune outcome. If both vectors exist but return-to-start failed, it explicitly
labels the measured pair retained and unarmed.

### Initial directional backlash values

The mapping panel exposes four adjustable initial values in degrees. They are
search priors, not completed axis calibration:

| Axis and direction | Initial value | Evidence |
| --- | ---: | --- |
| Azimuth positive command | 0.161° | Direct early real-world optical/encoder measurement |
| Azimuth negative command | 0.197° | Direct early real-world optical/encoder measurement |
| Elevation positive command | 0.200° | Preliminary estimate from incomplete real-world trials |
| Elevation negative command | 0.200° | Preliminary estimate from incomplete real-world trials |

Press **Apply backlash training values** after editing. The learner uses each value to
refine its search near the expected gear take-up transition. A valid live
characterization replaces the corresponding prior. Transfer Function mode
carries the same values through simulated training but does not turn an
estimate into a physical measurement. These degree values do not directly
correspond to, or automatically update, the Celestron controller's integer
0-99 backlash fields.

The four 2x2 transform coefficients are not yet operator-editable in Live Mode.
Future profile import must expose azimuth degrees from image X/Y and elevation
degrees from image X/Y beside the backlash priors, reject non-finite or singular
matrices, and compare imported values through explicit numerical Verify
tolerances. Learn, Verify and Fine Tune must not be presented as equivalent.

The mapping movement selector is a **maximum**, not the first movement. Each
axis now starts at no more than 0.05 degrees and increases only when the measured
feature displacement is under 3 pixels, never beyond the selected maximum. An
axis stores positive-going and negative-going backlash separately because the
gear-train hysteresis can be asymmetric. Every preload selects the measured
take-up distance for its commanded direction instead of averaging the two. An
edge feature is probed toward frame center. A detected overshoot returns to the
starting encoder position and retries with a smaller movement. Normal optical
corrections also ramp from roughly 0.024 degrees per command during initial
acquisition and remain capped at 0.15 degrees per command. These software limits
address the large initial jump seen in early tests, but physical repeatability
still requires another supervised telescope session.

The backlash reversals also derive the image-space vector produced by positive
motor motion. When a feature is near a frame edge, the subsequent full mapping
probe uses that vector to choose the motor sign projected toward frame center,
including cameras mounted at an arbitrary angle. If the observed displacement
is nevertheless outward, the learner returns to the recorded encoder start and
retries in reverse. The first still-unknown reversal remains bounded and
reversible because no software can know its image direction before observing it.

An extended object may legitimately cross one camera-frame edge during ordinary
threshold-object tracking or a learning probe. The common selected-target path
records the box's full width and height at selection, then uses the still-visible
opposite edge to carry the hidden edge virtually beyond the frame. The exact
rule is: left hidden anchors the right edge; right hidden anchors the left edge;
top hidden anchors the bottom edge; bottom hidden anchors the top edge. The
virtual box therefore keeps a constant size and its center keeps translating
instead of collapsing toward the visible portion. The virtual box can have a
negative origin or extend beyond the sensor dimensions; that is intentional and
is used consistently by the overlay, motor error, telemetry and learning logic.
If an extended object spans both opposing edges, learning no longer aborts. It retains the
original virtual dimensions and uses the selected feature centroid's temporal
displacement for that clipped dimension. This permits a crater or texture lock
inside a Moon-sized box. A non-credible or stationary centroid can still fail
later as no coherent optical motion; box size alone is not a fatal condition.

Virtual continuation requires visible evidence. The learner checks the
selected target's real, frame-intersecting pixels independently from its virtual
box. If no real fragment remains for 0.15 seconds, the active axis command is
stopped and the trial is rejected. A response that becomes nonlinear for the
same interval, exceeds the jump bound, reverses, or collapses during a
one-direction move is rejected the same way. Cleanup then attempts the recorded
encoder start only while feedback is fresh. This prevents a shrinking or
invented off-screen box from authorizing continued motion.

The selected calibration slew level is a maximum, including during
return-to-start cleanup. Return motion automatically steps down through slower
native levels as the encoder approaches its reference; a residual at or below
0.05 degrees uses level 1. Cleanup retains the 0.01-degree final encoder
tolerance and leaves an axis alone when it is already within that tolerance,
instead of introducing a new backlash preload.

If a slow return level produces no measurable encoder progress for four
seconds, the learner raises the native level one step and continues, never
exceeding the selected maximum. That promoted level remains the floor for the
current approach so the next poll does not immediately reduce it again. This
handles mount orientations where level 1 cannot overcome the static load.

The normal learner uses the restored bounded adaptive mapping probe. Before a
probe it selects the editable backlash prior matching the commanded direction,
measures a stable centroid cluster, allows post-move settling, and then measures
a bounded displacement while encoder polling runs asynchronously. It does not
gate the next motion command on every encoder poll. Completed axes are saved
independently. The newer fast optical-onset loader and the older repeated
0.02-degree breakpoint fitter are preserved in source as disabled experimental
implementations: live runs showed excessive duration, target-loss sensitivity,
and false no-motion results even when the image visibly moved. They are not the
documented production path.

Learning never treats one centroid read as a motor measurement. Each stationary
or intermediate step uses up to 12 recent centroid reads, rejects isolated
tracker jumps around the median, and averages the stable inlier cluster. It
waits up to six seconds for post-move ringing to decay. The measured inlier
count and maximum jitter are shown in the learning status. Live tracking uses a
separate default-ON vibration filter: short oscillatory excursions are held or
smoothed, while a consistent displacement is accepted.

### Emergency Stop and reconnect interlock

**EMERGENCY STOP** is always visible in the page header. It disables optical
output, cancels learning and manual jogging, clears finite/rate targets, and
requests a redundant Stop burst for both axes. If the telescope TCP path is
stale, the request cannot be assumed delivered. Therefore every initial motor
connection and every automatic or manual reconnect sends the redundant Stop
burst as its first AUX motor traffic, before firmware identity or encoder
queries. Only then can the link report fresh feedback or accept new motion.

This rule was added after a November 30 supervised learning failure left an
azimuth rate command latched in the mount while encoder feedback was stale. The
dashboard correctly showed output OFF but could not deliver its first Stop over
the dead socket; after link recovery the motor continued until a fresh Stop was
sent. The corrected startup/recovery ordering was then live-verified: the
recovered link sent Stop first and both fresh encoder counts remained constant.

This reconnect interlock is cleanup, not a dead-man lease. Celestron native rate
commands remain latched until Stop/rate-zero reaches the motor controller. If
the dashboard or TCP path dies after a rate command, command silence alone does
not stop the axis. Continuous learning-rate motion therefore remains a release
blocker until the authoritative Bridge requires periodic command renewal and
issues Stop on lease expiry, or learning is converted to truly finite mount
commands. Bounded feed-forward is different: it may renew that lease only for
its configured coast interval; it must not inherit an indefinitely latched
native rate.

An open dashboard socket with stale encoder ages is not considered healthy.
After the configured feedback watchdog expires and staleness survives another
monitor pass, recovery is selected by layer. Fresh Bridge-cached upstream
encoders cause a dashboard-client-only reconnect. A verified persistent Bridge
whose upstream is Connecting/Unreachable is left running to retry the telescope.
Only an absent management process permits service restart escalation. The UI
disables Jog, Learn and optical output while feedback is unavailable and reports
the exact layer and retry state.
The status panel deliberately reports three separate layers: verified Bridge
process, dashboard-to-Bridge data socket, and **Telescope upstream feedback**.
Only a fresh pair of azimuth/elevation replies is labeled upstream Confirmed;
aged replies are labeled Stale even when the first two layers remain Ready/live.
The schema-2 Bridge API publishes native upstream state, endpoint, last error,
retry count and next retry delay in addition to cached encoder ages. The
dashboard still validates fresh position ages independently before enabling
motion.

Automatic recovery is not permission to continue unverified motion. It sends or
queues the first-traffic Stop interlock and waits for `connection=live`,
`feedback_live=true`, and fresh encoder values from both axes. A live socket
with stale feedback is not accepted. Target/ON intent may be retained across a
dashboard-client repair, but learning is not resumed mid-trial and actual motor
correction remains unavailable until the encoder pair is current.

With **Freeze exposure during training** enabled (the default), the learner
freezes automatic exposure, exposure time, and gain at their current reported
values, discards centroid history captured before that change, and requires six
fresh frames at the locked values before establishing its baseline. A later
exposure/gain mismatch invalidates the sample window so a brightness-driven
centroid shift cannot be learned as motor motion. Cleanup restores the exact
pre-learning camera mode after success, failure, or abort.

Live Mode exposes candidate polarity, pixel threshold, minimum contour area,
and maximum displayed candidates. These tune the selectable candidate overlay
without changing camera exposure. Identity persistence and largest-area-first
sorting remain automatic so temporary flicker does not immediately renumber a
selected object.

The disabled experimental learners retain richer sweep and breakpoint logic for
future comparison. They are not invoked by the normal Learn buttons. Do not use
their source-level limits to describe the currently deployed mapper.

Learning requires fresh encoder feedback even though ordinary tracking retains
its warm TCP link through brief feedback interruptions. If either learning
encoder becomes stale, the current movement receives Stop, the learning run
ends immediately, and no further reversal trial or unverified return movement
is started. The Bridge link remains available for its normal recovery action.

Feature ROI tracking retains the original clicked image patch. Three consecutive
non-credible tracker results release the drifting tracker and change the state to
**REACQUIRING**. Motor corrections freeze; the program does not scan the mount or
promote arbitrary new points. It searches the camera frame for a unique match to
the original patch and recreates the selected tracker only after two spatially consistent frames.
This preserves a sensitive normal lock while preventing aimless hunting after the
object leaves the field. A returned original feature can therefore reestablish
tracking automatically. Similar-looking repeated texture can remain ambiguous,
so use a distinctive ROI and watch the reported state.

Live Mode draws a compact fixed-size green lock box but deliberately omits the
long green target-to-aim error vector used by Demo Mode; that vector became an
oversized stripe on a responsive browser display. **Reset live view** requires
output OFF, clears the target and plotted history, restores center aim, and
reopens the selected camera without changing
its chosen device or advertised resolution/frame-rate setting.

Live corrections are incremental: each correction uses the latest encoder
position plus the calibrated pixel error, rather than treating image coordinates
as absolute celestial coordinates. The display-span value is the assumed camera
field width used to convert pixels to degrees; an incorrect value produces an
incorrect correction magnitude. Tracking output defaults OFF. A direction sanity
monitor compares sustained pixel error with actual encoder motion. It reports
error growth as diagnostic evidence but does not stop a moving-target run merely
because the target temporarily outruns the correction. It never silently guesses
or reverses a matrix axis.

The **Maximum tracking slew rate** control is a speed ceiling, not a request to
move at that rate and not a position-step size. The controller begins a new or
reversed correction from the demonstrated level-5 reference, approaches the
selected ceiling over roughly 0.75 seconds when a large error persists, calculates braking
from remaining mapped distance, and cancels the old finite target before a
reversal or live ceiling change. Levels 6–9 therefore remain available to catch
faster targets without forcing every correction to use that speed. The status
line reports both the requested ceiling and the currently selected profile
speed/phase. A field-of-view guard also maps each proposed increment back into
predicted image pixels and limits a single dispatch to the smaller of 80 pixels
or 35% of the current image error. It does not lower the selected maximum:
sustained large error may use repeated fast pulses, while the permitted pulse
distance contracts automatically near interception.

Application-managed backlash now keeps a fused fractional position inside each
directional hysteresis band. Command history predicts intended loading, fresh
encoder deltas dominate the motor-side progress estimate, and coherent
whole-frame translation confirms that the optical output actually moved. Weak
or textureless frames lower confidence instead of inventing confirmation; the
controller uses only the bounded estimated remainder and never adds an
unbounded blind high-rate probe. This online estimator complements, but does not
replace, the planned Celestron-firmware backlash ownership mode.

Calibration profiles record camera identity, measurement resolution, image
mirror/flip state, the two measured pixel vectors and the complete 2x2
transform. Camera resolution is treated as field geometry rather than blindly
as image resizing. When the same camera/orientation changes between
equal-aspect-ratio native-pixel modes, the measured plate-scale coefficients
are retained, the new field dimensions and field-of-view factors are recorded,
and the dashboard labels the derived mode **Verify recommended**. A backend may
apply pixel scaling only when it explicitly identifies binning/resampling
geometry. Live Mode never invents a diagonal provisional mapping: it loads the
latest compatible measured profile, reconstructs one from two retained measured
axes, or reports that Learn/profile selection is required.

The common **Control Bridge and motor link** panel reads the bridge's dedicated read-only
management endpoint on port 3000 in a background thread, outside the video and
motor loop. It reports verified proxy identity, bridge readiness, dashboard data
connection, manual/automatic reconnect counts, cached motor-feedback age and the
current connection error. The primary **Recover Telescope Link** action first
closes and recreates only this dashboard's port-2000 client, preserving target/
ON intent while motion remains stopped. If the persistent supervisor is alive
but upstream is Connecting/Unreachable, the dashboard leaves it running.
Service restart is a fallback only when management itself is absent.

The installed Bridge service now keeps that management endpoint alive
independently of the telescope socket. If the telescope endpoint cannot answer,
the Bridge reports its process as live and the upstream as `connecting` or
`unreachable`, including endpoint, last error, retry count and next retry delay.
It retries the existing AUX relay without relying on a systemd restart loop and
does not expose the local motor-data listener until the upstream connection and
both encoder replies have been verified. The dashboard therefore distinguishes
**Bridge unavailable** from **Bridge live — telescope endpoint unreachable**.
Advanced diagnostics retain separate client-only and Bridge-restart actions.
Neither path restarts the telescope Wi-Fi adapter or another control application.
If the adapter itself is offline or refuses connections, the service continues
retrying and the page states that telescope-side condition explicitly. Sustained
stability is not yet accepted: a one-hour soak plus forced client, Bridge-process
and telescope-network interruptions remains a P0 release gate.

Verified on 2026-11-22 on the Pi: the UVC camera produced live 640x480 frames,
the bridge management identity reported Ready, cached replies for both axes were
fresh, and a supervised dashboard-client reconnect returned to a live connection
with zero motor output. This does not yet verify physical optical closed-loop
tracking; click-lock, lost-feature latching, two-frame reacquisition and direction
safety are software/OpenCV tested only.

Rechecked on 2026-11-25 after reboot: the companion Bridge management endpoint
was verified, both encoder streams were fresh, and polling held approximately
3.998 Hz with zero observed overruns. The dashboard document loaded and its
Bridge controls updated without waiting for MJPEG bytes. The installed OV5647
was detected but initially delivered no frame in either the dashboard or a
standalone `rpicam-still` probe; both reported `Camera frontend has timed out`.
After the final dashboard service restart it recovered and advanced at about
20.6 FPS. The CSI failure remains intermittent and not root-caused. The Bridge
management endpoint was Ready and verified, but the dashboard motor client still
reported `connecting` without cached encoder positions; real-image tracking and
fresh physical motion validation therefore remain incomplete. The Pi still reported user lingering disabled, so
pre-login service startup is also not verified; graphical-login startup remains
the tested path.

The bright-contour IDs are temporary nearest-neighbor associations, not semantic
identities. Crossing objects, occlusion or large inter-frame movement can exchange
or replace IDs. This first dashboard is for measuring and selecting candidate
tracks; it is not evidence of safe closed-loop telescope control.

## Saved synthetic hardware-loop mode

### Textured-Moon feature-tracker test

Under **Test Mode > Synthetic Demo**, select **Moving textured Moon** and apply
the scene. The dashboard selects the built-in Template Feature ROI tracker,
which works even when optional OpenCV-contrib KCF/CSRT modules are absent. Click a crater-like
feature to create the normal green lock box. The entire generated lunar disc
moves along a deterministic path, while the backend retains the selected
feature's exact offset from the disc center. The page reports tracker error in
pixels against that known ground-truth point. Motor output may remain OFF for a
pure optical-tracker test or be enabled deliberately for the existing bounded
hardware-loop test. This mode exercises actual image-feature tracking; it does
not substitute known coordinates for the tracker result.

The built-in image is procedural and is not an astronomical photograph. A
future file-input option can reuse the same ground-truth path with a user image.

This supervised mode maps a selected moving black object on a white synthetic
frame into a local encoder target. The synthetic target is not optical feedback.
The cyan circle labeled **Encoder Reported Location** comes only from live mount
encoder replies, so its lag, stepping and error remain visible independently of
the requested target.

Start the Control Bridge first, with no other client connected. Then run:

```console
cd ~/telescope-optical-tracking-control
PYTHONPATH="$PWD" .venv/bin/python tools/vision_dashboard.py \
  --mode synthetic-hardware-loop --hil-host 127.0.0.1 \
  --hil-port 2000 --hil-envelope-degrees 5 --hil-display-span-degrees 5 \
  --hil-dispatch-rate-hz 4 \
  --host 0.0.0.0 --allow-lan --port 8000 \
  --log-directory "$PWD/logs/synthetic-hardware-loop"
```

Replace the bridge address with the Pi or computer actually running the bridge.
Open `http://<pi-address>:8000`, select an object, and deliberately enable
**Hardware-in-the-loop motor output**. OFF sends Stop and leaves encoder polling
live. Link loss, stale feedback, stale targets, travel-envelope violation or
measured divergence disarms the controller and attempts Stop. The local reference
maps the initial encoders to screen center; it does not write telescope alignment.

The launch above uses the hard software maximum of 5 degrees from the initial
position on each axis. The synthetic display span can be changed while motor
output is OFF among 0.1, 0.5, 1, 5 and 10 degrees edge-to-edge per axis. A 10-degree
span maps to approximately ±4.5 degrees because a 10% margin is retained. The
page also reports the selected target's current azimuth/elevation demand in
degrees/second. The dispatch default is 4 Hz.
The page permits 1, 2, 4, 6, 8, 10, 15 and 20 Hz while output is OFF. Values above
4 Hz are unverified; 15–20 Hz are stress-test requests, not throughput promises.
The page reports full start-to-start achieved cycle rate and serialized-cycle
overruns. The controller still performs two encoder reads and up to two target
request/reply exchanges per cycle.

Verified on 2026-11-22 through the Pi bridge and physical COSMOS 90GT: both axes
responded, live encoder feedback drove the cyan marker, a ±4-degree test envelope
was enforced, OFF disarmed and paused the worker, and stationary encoder counts
were unchanged across a post-Stop check. This verifies the synthetic command and
encoder-reporting path; it does not validate optical acquisition, real-camera
closed-loop tracking, sustained 15–20 Hz operation or unattended use.

The motor control is an explicit OFF/ON rocker with a pilot light. It defaults
OFF after every launch and ON is unavailable until the bridge and fresh encoders
are confirmed. Faults and controller disarm return it to OFF.

Target loss defaults to **Stop and reacquire**. Optional predictive coast advances
the last measured velocity for 0.25, 0.5, 1, 2, 3 or 5 seconds, then Stops; five
seconds is aggressive. Selected threshold tracks use predicted-position gating
through short dark intervals and do not deliberately substitute another flash.
Crossing targets inside one gate can still be ambiguous. The synthetic blink test
provides adjustable fade-out, hidden, fade-in and repeat timing for testing this.

Outer-loop prediction uses **Balanced** by default. Off, Conservative, Aggressive,
Auto-estimate and Custom modes add bounded velocity feed-forward and proportional
lead. There is no external integral term: the mount already has an internal
position servo, and integral windup through backlash could fight it. All corrected
targets are clamped inside 95% of the hard envelope.

The current dashboard groups these controls in a collapsed, full-width **Dynamic
Tracking Parameters** menu. It also contains vibration, lost-lock, maximum optical
correction rate and optional session-origin travel-bound controls. Named profiles
persist the complete menu in `dynamic-tracking-profiles.json`; an enabled travel
boundary is deliberately rebased from fresh encoders when loaded rather than
restoring a stale session origin. The nearby encoder-marker zero control is a
visual-only reference and never commands the mount.

The current finite-target limiter treats azimuth and elevation as one vector:
when the requested increment exceeds the configured correction limit, both
components receive the same scale factor. The dispatcher then transmits changed
axis targets consecutively, normally within one scheduler cycle, and never waits
for one axis's encoder reply before sending the other. This avoids deliberate
axis-by-axis stair-stepping. It does **not** guarantee simultaneous physical
arrival because `MC_GOTO_FAST` leaves each motor controller to choose its own
position trajectory. A future coordinated native-rate mode must preserve the
vector ratio, ramp both axes together and layer optical residual correction over
the selected celestial baseline rate.

Finite-target accumulation is feedback-driven per axis. A prior engaged-face
flag is not enough to rebase a new correction because a target of roughly one
4-Hz step can fall inside the low-level confirmation tolerance without moving.
The optical layer therefore accumulates bounded targets until the current axis
shows at least 0.002 degrees of fresh encoder motion, then rebases immediately
from that encoder value. This allows backlash/minimum-motion take-up while
preventing the old command target from winding up after real motion begins.

Two baseline-vector sources are planned. **Observed moving-object vector**
robustly measures recent image direction and speed, converts them
through the 2x2 map, and uses that history as a bounded constant-velocity
prediction of near-future AZ/EL motion while credible measurements support it.
It may adapt gradually to a new direction or speed, but it does not invent an
unbounded trajectory, infer the object class, or continue after confidence/age
expires. **Celestial vector** computes the characteristic AZ/EL rate for an
explicitly selected Sun, Moon, star or planet from session time/location/object
data. Both feed the same coordinated two-axis actuator and accept only bounded
optical residual corrections. The existing controller look-ahead is a separate
latency-compensation horizon layered onto the command; it is not the source of
either baseline vector.

The planned UI has two independent layers. **Motion Coordination** chooses the
actuator geometry:

- **Axis-isolated / legacy test** deliberately commands only one selected axis
  and is retained for mapping, backlash and diagnostics. It belongs in Test Mode.
- **Coordinated vector** is the normal tracking default. It preserves the AZ/EL
  ratio and dispatches both changed axes back-to-back in one scheduler cycle.
  AUX packets remain serial/interleaved; the software must not wait for one
  axis's encoder reply before sending the other.

Within Coordinated vector, **Tracking Behavior** chooses the source of that
vector, not a vague "optical-only" toggle:

1. **Direct optical correction — shortest vector** recomputes the current
   image-to-aim-point vector every credible frame and commands the most direct
   coordinated AZ/EL correction permitted by the configured limits. It has no
   persistent baseline vector.
2. **Observed moving-object vector** advances a bounded recent-motion baseline
   and uses current image error as a residual trim.
3. **Celestial-guided vector** advances the explicitly selected object's
   sidereal/lunar/solar/planetary baseline and uses current image error as a
   residual trim.

All three behaviors must use the same vector-preserving two-axis actuator. The
difference is the source and lifetime of the baseline, not whether one axis is
allowed to move before the other. Axis-isolated mode must never become a silent
fallback for normal tracking.

Coordinated vector has a separate advanced **Vector Output Method**:

- **Finite-position vector** is the implemented bounded fallback: both absolute
  targets are vector-scaled and transmitted back-to-back, while each motor still
  chooses its own internal position trajectory.
- **Continuous native-rate vector** will express both components as renewed rate
  commands and requires a Bridge-owned dead-man lease before physical use.
- **Hybrid automatic** will use finite vectors for gross acquisition and switch
  with hysteresis to native-rate vectors for smooth approach and steady tracking.

Implementation controls include scheduler rate, maximum packet skew, alternating
first-axis order, common acceleration/deceleration/jerk limits, transition
thresholds, rate quantization/minimum useful component and fallback policy.
"Interleaved" means both commands are derived from one timestamped vector and
sent in the same scheduler cycle; encoder polling remains asynchronous and never
gates the second axis. Telemetry must expose packet skew and requested versus
achieved vector angle so axis-by-axis stair-stepping cannot hide behind a generic
"vector" label.

Candidate implementations to test include normalized vector-rate decomposition,
coordinated time-to-go, shared trapezoidal/S-curve ramps, DDA/pulse-density
scheduling for discrete rate levels, cross-track-error correction, baseline
velocity feed-forward with bounded residual feedback, gain scheduling,
backlash-phase compensation and separately bounded latency look-ahead. These are
alternatives or composable layers only where evidence justifies them; the goal is
the simplest observable controller that produces smooth motion, not maximum
algorithmic complexity.

The outer loop also provides a **correction deadband** from 0 to 0.5 degrees.
When an axis error is inside that threshold, the dashboard holds that axis at its
reported encoder position instead of issuing another tiny reversal. This is a
software chatter threshold only: it does not measure, write or replace the
telescope controller's stored backlash setting. Start with the preset value and
increase it only enough to stop visible reversal chatter, because an excessive
deadband intentionally permits more centering error.

Two encoder panels appear only with a requested target and live replies. **Encoder
following error** plots requested target minus Encoder Reported Location. A second
panel plots signed minimum/maximum AZ/EL error in five-second windows to expose lag
and overshoot. The cyan Encoder Reported Location circle always comes from replies.

Automatic backlash writing is not implemented. Future estimation should use
multiple controlled low-speed reversals, separate transport/image latency from
mechanical deadband, report confidence, retain prior values, and require explicit
apply, readback, retest and rollback approval.

The Celestron motor controllers also expose separate positive- and
negative-direction backlash settings for each axis. They are integer 0-99
controller units, not degrees. The vision learner's four directional angular
measurements can be used to characterize and recommend those settings only after
a reversible stepped experiment establishes the unit-to-angle response for this
mount. Any accepted controller change invalidates the corresponding software
hysteresis measurement and requires relearning; otherwise the mount and vision
loop could compensate the same dead travel twice.
