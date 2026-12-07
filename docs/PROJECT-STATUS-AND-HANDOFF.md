# Project status and AI handoff

## December 7 Pi 5 camera checkpoint

The ZWO Mini and OV5647 streamed together on clean Bookworm arm64 and Trixie arm64 installations. On Trixie the dashboard processed 29.90 FPS at 640×480 and 14.01 FPS at 1280×960 while CSI acquisition continued. Both JPEG endpoints and the preview WebSocket returned fresh images. The Bridge management service was live, with upstream Wi-Fi retrying and motor output disabled. Physical tracking on the new installation remains to be verified. [Installation and measurements](PI5-CAMERA-INSTALL.md)

## December 3 paired calibration

The operator subsequently reported substantially smoother motion. At the 5:38 PM Pacific follow-up the Pi still had the paired profile, vector coordination, center aim, 3 px precision tolerance and shake filtering selected. Motor feedback was fresh. Tracking had already stopped and the target was lost, so that snapshot supplies configuration context only. Time inside the 3 px ring and the cause of the improvement remain unverified.

The [1280×960 profile](../examples/profile-exports/zwo-asi120mm-mini-50mm-1280x960-paired.json) was reconstructed from two signed encoder probes and recalled on the Pi at 5:02:59 PM Pacific with motor output off. Azimuth uses the previously measured directional seed. Elevation uses the two settled reversals recorded on this setup. At recall, the Bridge management endpoint was responding and the telescope link was retrying without fresh encoder replies. Physical motion and repeatability of this combined profile remain open.

## December 2 precision centering checkpoint

The Pi runs the persistent Bridge and the precision controller with finite slow GoTo on final approach. The same streetlight feature was reacquired by image matching after reloads. The measured centroid entered the configured 3 px ring at 1280 × 960. The [hardware test record](../artifacts/tracking-tuning/precision-20261202.md) includes the run statistics, per-sample errors, and the limits of this result.

## December 1 tracking checkpoint

The deployed vector controller uses a measured image-to-mount mapping, short-window drift estimation and bounded optical reacquisition. Independent-axis tracking remains available. ZWO, Picamera2, legacy Picamera and V4L2 share the acquisition buffer for the selected camera. Full-resolution ZWO hardware and the desktop/mobile-width dashboard have been exercised. The other buffered camera backends still need physical validation.

At 1280×960 the second run acquired 13.99 FPS, processed 8.47 FPS and delivered 8.43 MJPEG FPS. Median frame age at publication was 145 ms. The diagonal target remained roughly 80–85 pixels off center even as the controller sent corrections. The earlier primarily vertical run stayed locked and entered the capture radius. Use the [paired traces and test conditions](evidence/2026-12-01-camera-throughput/README.md) for the next encoder/image timing comparison. Full discovery on both the workstation and the Pi ran 212 tests each. Each environment passed 210 and skipped two optional tracker cases. The Pi tests used an isolated data directory and the dashboard service interpreter.

## November 30 camera-control and vector clarification

- The ZWO exposure range shown by the dashboard is capability data returned by
  `python-zwoasi`/the ZWO SDK through `Camera.get_controls()`. The tested camera
  advertised **64 to 2,000,000,000 microseconds**. Those are driver-reported
  limits, not guessed UI constants and not a promise that the full range is
  useful for real-time tracking. Requested frame rate, the selected integration
  strategy and USB/processing throughput define the practical operating range.
  For example, at a requested 30 FPS the frame-rate strategy applies an
  approximately 33,000-microsecond ceiling; automatic exposure may legitimately
  choose a much shorter current value such as 3,330 microseconds.
- Automatic exposure/gain control is only partly independent today. The working
  paths are full AE/AGC, lock both at the current values, and lock gain while a
  software loop adjusts exposure. A capability-driven pair of independent
  exposure and gain Auto/Lock controls is explicitly retained in `TODO.md`.
- The current finite-position correction already converts the image error
  through the measured 2x2 mapping and scales the resulting azimuth/elevation
  components as one bounded vector. Selectable Vector Output Methods,
  continuous native-rate/hybrid vector output, velocity-continuous segment
  joins and celestial priors remain planned. The December 1 local controller
  already biases its finite waypoints using credible observed motion.

This is the authoritative technical handoff for the repository. Read this file,
[`../TODO.md`](../TODO.md), and [`TEST-CATALOG.md`](TEST-CATALOG.md) before
changing behavior. Older dated sections in `DEVELOPMENT-RESUME.md` and the
camera-investigation document are evidence records, not descriptions of the
current deployment.

## Straight status

The browser dashboard, camera abstraction, synthetic tracking modes, Celestron
motion client, mapping learner, camera controls, recovery UI, and service files
are implemented. The direct ZWO video path and all four bounded manual motor
directions have worked together on the legacy Pi 3B+ deployment. The software
test suite has passed on the deployed Pi: 189 discovered tests, 187 passed and 2
expected optional OpenCV-contrib tracker cases skipped on November 30. The
focused dashboard module discovered 138 tests: 136 passed with the same 2 skips.

The November 30 live **Encoder following error** graph independently confirms
that target-acquisition direction is now correct but response tuning is not
finished. Observed behavior includes a growing following-error ramp, abrupt
braking reversal, opposite-side overshoot, repeated small reversal teeth and a
nonzero settled residual. Existing Dynamic Tracking controls reduce this
behavior but have not been physically tuned to an accepted response. See the
explicit live-centering controller item in `TODO.md`; do not describe the
overshoot/settling issue as resolved.

This is a **functioning, demonstrated end-to-end optical tracking system**. It
is not yet released for unattended operation. A real optical target
has not completed a sustained, non-zenith, two-axis closed-loop acceptance run.
Earlier physical mapping retained useful azimuth information, but later learner
revisions rejected otherwise visible azimuth motion or stopped on stale encoder
replies. The default learner is now split into independent Azimuth, Elevation,
Both, and Verify operations and has returned to the older bounded adaptive
mapping probe, seeded with separate directional backlash priors. The fast
optical-onset and exhaustive breakpoint variants remain disabled experimental
code. The restored path then saved both physical axis vectors: Azimuth `Left
29.85 / Down 3.20 px` and Elevation `Right 1.54 / Down 11.74 px`. Its final
elevation return stalled with `0.200°` remaining, so the combined profile
correctly stayed unarmed. Repeatable return-to-start and Verify remain open.
The dashboard still owns a separate client connection to the Bridge data port;
the planned single-owner Bridge command API is not complete. The companion
Bridge now owns a persistent supervised upstream session and a management API
that remains reachable while the telescope is offline.

The corrected measured 2x2 mapping has since moved a selected real feature in
the correct direction, but recent intercepts have not achieved accepted
convergence. They overshoot, reverse near intercept and retain nonzero residual
error, so the Dynamic Tracking Parameters controller adds finite
target-step taper, acceleration/deceleration ramps, derivative braking,
deadband, vibration filtering and backlash-phase telemetry. Software and Pi
tests pass; physical tuning/acceptance remains pending. The controls are under **Settings → Dynamic Tracking Parameters → Adjustment**. Named profiles persist the full dynamic-control
set, including rate limit, prediction, vibration, lost-lock and optional travel
boundary; loading a boundary intentionally rebases it from fresh encoders.
The active profile name and its complete values now restore after the
PositionController is created. The Pi restart proof verified Candidate B at
gain 0.40, derivative braking 0.20 s, 0.01-degree deadband, 180-pixel approach
zone, 8% minimum step, exponent 2.0, 0.75-second ramps and dominant-axis-first
enabled. Backlash faces correctly restart unknown rather than claiming stale
mechanical phase.

The first instrumented diagonal intercept and its follow-up are retained under
`artifacts/tracking-tuning/`. Candidate A reduced correction gain and began
tapering sooner. Its follow-up contained a verified optical lock jump with no
matching encoder or command displacement, so the post-jump portion is not valid
overshoot evidence. Candidate B adds an experimental independent-axis
acquisition policy: start with the larger calibrated mount-space error, retain
that axis with 1.15 switch hysteresis, and initially suppress the smaller axis.
It is deployed and saved on the Pi as `Independent Axis Candidate B - Dominant
First`, but physical A/B acceptance remains open. It is not the future
coordinated-vector controller.

A Candidate B deployment exposed and fixed a profile-loading regression. The
travel-envelope setter invalidated the camera mapping even though a travel bound
does not alter camera/mount geometry. TRACK then substituted a provisional
diagonal mapping whose sanity fallback globally reversed both axis rows; the
elevation correction consequently counter-tracked. The setter now preserves the
measured matrix. A regression test requires exact matrix equality across a
Dynamic Tracking profile load. Live Pi verification showed the saved elevation
inverse row remained `[+0.000640858, +0.005974419]` after Candidate B loaded,
with the mapping valid/non-provisional and motor output OFF.

The same correction removes the former provisional-mapping behavior that
negated the complete inverse matrix when image error increased. Divergence is
now diagnostic-only: an error increase of at least 25% from an 8-pixel-or-larger
baseline together with confirmed encoder motion remains visible in telemetry
and audit evidence, but it does not freeze output, discard a moving target or
rewrite either row/sign of the measured 2x2 matrix. This avoids nuisance stops
when a real target simply outruns the current correction. Explicit Stop
Tracking and Emergency Stop remain authoritative.

The first physical run exposed a nuisance case in that initial detector: a
correctly signed correction crossed the selected point, overshot, and therefore
ended with a larger error magnitude. Magnitude alone cannot distinguish that
from wrong-way motion. The monitor now searches the full observation interval.
If error improved at least 30% before growing, or the old/new error vectors lie
on opposite sides of the aim point, it reports `overshoot-observed` and logs
`tracking_overshoot_observed`. The mapping remains unchanged in all cases.

That run also exposed a separate persistence defect: named Dynamic Tracking
profiles survived restart, but the active profile name did not, so the service
silently resumed baseline gain/braking/taper values. The profile document now
stores `active_profile`; a live dashboard reapplies the complete selected
profile immediately after `start()` creates the PositionController; applying it
inside the constructor is too early because the motor controller does not exist
yet. Display-only/test engines retain the selection without attempting hardware
configuration. Restart validation must compare the
active name and every control term, not merely confirm that the profile appears
in the dropdown.

Live convergence exposed both command wind-up and the opposite failure: a small
rate-capped target could sit inside the low-level confirmation tolerance without
moving, while an old `engaged` flag prevented further accumulation. The current
rule is based on fresh evidence from each correction, not historical face state.
Each axis accumulates bounded target steps until its encoder moves measurably,
then immediately rebases from that feedback. This escapes sub-threshold stalls
without retaining a target materially ahead of real mount motion.

This stall/wind-up correction is software-tested and deployed, not yet physically
accepted. The app still needs a continuous observer for encoder coast while no
new optical correction is commanded, plus the bounded **Establish Backlash
Position** operation after restart, power cycle, encoder outage or unobserved
hand-controller movement. Do not persist a session gear face across those
events. The planned ST-4 output is a separate firmware-managed correction mode:
Celestron firmware owns motion and anti-backlash, while this app supplies only
bounded guide pulses and disables application compensation.

The immediate physical repeat further isolated the closeout limit. Candidate B
at gain 0.40 stopped improving near a 38-pixel error with a complete mapped
azimuth destination only about 0.034 degrees ahead of the encoder. Candidate C
at gain 0.50 moved through the mount's observed onset but crossed the aim point
and returned to a similar residual. Candidate C is retained as experimental
evidence; tracking was stopped and Candidate B restored. This is positive
system-identification evidence for the hybrid low-native-rate closeout already
specified in `TODO.md`, not a reason to keep increasing position gain.

A later supervised intercept confirmed the final-step failure independently on
azimuth and elevation: each axis became acceptably close and then overshot on
one more finite target. The deployed capture brake now holds an axis inside a
20-pixel-equivalent inner radius and releases only beyond 30 pixels. Unit tests
pass; physical acceptance is pending. During deployment, the Pi dashboard and
camera restarted normally, but the telescope accepted TCP without returning AUX
motor replies even after a clean 25-second client/Bridge shutdown. Treat that
as an upstream telescope/AUX recovery condition, not a dashboard-camera failure.

The November 30 brake was designed for static closeout. The local vector build
releases it for credible measured drift. Low-rate motion below the short-window
jitter threshold and sustained celestial following still require validation.

The latest Verify exposed a separate release blocker: a feature-ROI approaching
the frame boundary could clamp visually and shift its centroid. The deployed
containment guard sends Stop when an outward fixed-size ROI reaches a 10-pixel
edge clearance. Full virtual partial-patch geometry is not complete. Do not
describe Verify as accepted until all four edges pass a physical test.

A November 30 follow-up made the transport problem more specific: the camera
remained live near 12 FPS, the Bridge heartbeat briefly received both encoder
positions, then the telescope stopped replying after the dashboard data client
connected and began polling. Bridge logs continued to show outbound position
requests without motor replies. The dashboard therefore remained Connecting
with feedback not live. This is an unresolved Bridge/WiFly upstream-session
failure, not evidence that azimuth optics or mapping stopped working.

The optical dashboard exposes HTTP/WebSocket integration points: `GET
/api/status`, compact `GET /api/learning-status`, `GET /api/camera-controls`,
`POST /api/command`, `/ws`, `/video_feed`, and one-shot raw/annotated JPEGs.
`/video_feed` is the low-resource, low-latency MJPEG endpoint intended for a
browser or simple network viewer. It is JPEG-compressed rather than raw sensor
data. `/api/frame/raw.jpg` is a one-shot unannotated processed tracking image;
`/api/frame/annotated.jpg` adds the server-side tracking overlays. The camera
worker uses RAW8/NumPy frames internally, but no public raw-byte stream is
currently exposed.
`vision_dashboard_mcp.py` is a read-only MCP observer over those APIs. It reports
the learning phase, reference/current centroid, dx/dy, pixel magnitude, encoder
travel, command direction/slew, accepted count, and retained rejection history;
it can also return a current raw or server-annotated still. It never opens
another telescope connection. The companion Celestron MCP remains the separate
hardware-control interface.

Verbose JSONL audit logging is enabled by default. It records every UI/API
command, setting payload, completion/rejection, automatic learning/recovery/
Bridge transition, and camera brightness transient. It also samples image
mean, median, standard deviation, min/max, dark/saturated fractions, a 16-bin
luminance histogram, and exposure metadata once per second. `/api/status`
reports the active audit path. Credential-like fields are redacted. Optional
CSV target telemetry remains a separate operator-controlled recorder.
Its current schema is optical-target oriented and does not reproduce the
browser's encoder-following graph or the causal motor/controller state. The live
`/api/status` and `/ws` payloads do expose those current values, so the next real
tracking run can be observed and externally sampled, but durable synchronized
capture and regression-based candidate tuning remain open. See
[Dynamic Tracking System Identification](DYNAMIC-TRACKING-SYSTEM-IDENTIFICATION.md)
for the exact schema, estimator, validation and rollback plan.

## Repository scope and companion project

This repository owns optical acquisition and tracking:

- camera discovery and capture for ZWO ASI, Picamera2/libcamera, legacy
  picamera/MMAL, and USB/UVC;
- browser live/test UI, target selection, feature and threshold tracking;
- camera-to-mount mapping, directional hysteresis measurement, motion dispatch,
  encoder visualization, telemetry, and recovery actions;
- repeatable synthetic, null-optical-input, and physical-hardware test tools.

The companion
[`celestron-telescope-network-control`](https://github.com/mjklopfer/celestron-telescope-network-control)
repository owns Celestron Wi-Fi discovery, the SkyQLink/WiFly Control Bridge,
Wi-Fi provisioning, and its desktop UI. Do not duplicate its discovery scanner
or WiFly configuration logic here.

## Current architecture

```text
camera backend -> acquisition worker -> configurable acquisition ring (8, 16 or 24 frames) -> tracker/centroid -> control law
      |                                                   |
      +---------------- browser MJPEG/status ------------+
                                                          |
dashboard PositionController client -> Bridge :2000 -> SkyQLink/WiFly -> mount
             |                         |
             +---- read-only/recovery management :3000
```

Primary tracking, acquisition and recording can run on different cameras. Each active device has its own acquisition ring. Select the device and mode, choose an acquisition or recording role, then use **Secondary camera → Start selected role**. External recorders can also consume the tracking camera’s existing ring. The hardware evidence covers concurrent ZWO and Buster CSI capture.

Calibration profiles record camera identity, orientation and field geometry.
Equal-aspect native-pixel field/ROI changes reuse the measured 2x2 coefficients
in either direction and require Verify; a backend must explicitly report
binning/resampling before coefficients are scaled. Never infer plate scale from
frame width alone.

The dashboard currently launches with one configured mount endpoint. The
planned discovery-backed Telescope Connection Profile popup will consume the
companion control project's existing discovery/profile API and list legacy
Bridge, modern Celestron Wi-Fi, future USB/AUX or ESP32, and named multi-scope
instances. One dashboard owns one selected mount; simultaneous scopes require
separate service instances and local ports.

The dashboard sends Celestron-compatible traffic to the Bridge data port and
independently polls encoders. The Bridge is now the persistent supervised owner
of the telescope-side session: its management endpoint remains live while the
existing AUX relay retries an unavailable upstream. The desired final
architecture still adds a local command API so dashboard clients no longer need
their own Celestron-compatible data connection. Until that refactor is complete,
encoder freshness and Bridge status remain separate: management can be live
while the dashboard motor client has stale or absent replies.

Recovery is layer-specific. If Bridge management and upstream encoders are
healthy, the dashboard reconnects only its client. If the supervisor reports
upstream Connecting/Unreachable, the dashboard leaves it running and displays
the endpoint/error/retry state. A service restart is reserved for loss of the
management process itself. Two November 30 telescope resets retained the same
supervisor process; companion discovery re-verified the RN-171 2.40-CEL and
both 5.24 motor controllers, and fresh encoders returned. Automatic bounded
discovery retargeting to a changed telescope address remains open.

The dashboard-client-only recovery is physically verified. On November 30 a
controlled local socket reset left the Bridge ready and its telescope encoder
cache fresh. The dashboard recognized that exact combination, bypassed the
60-second full-failure cooldown, rebuilt only its motor client and restored both
live encoder streams in about three seconds; neither the dashboard Bridge-restart
counter nor systemd's Bridge restart count changed. The subsequent reset test
also retained the persistent management endpoint while upstream recovered. A
one-hour soak plus forced Bridge-process and telescope-network interruptions
remains a P0 release gate.
Acceptance still requires truthful layer-specific status, preserved
target/profile intent and no latched motor motion.

Current UI semantics are intentionally separate:

- motor/encoder-link readiness reports whether fresh encoder replies exist;
- tracking actions say **SELECT TARGET FIRST**, **START TRACKING**, **STOP
  TRACKING**, or **CLEAR TARGET**;
- image orientation transforms preview, click and tracking coordinates and
  clears the current lock;
- jog-button reversal changes only the operator's manual direction buttons;
- the encoder-marker zero action is visual/session-relative only and sends no
  motion or alignment command.

## Current deployment snapshot

The last working full deployment was a Raspberry Pi 3B+ legacy/Buster system,
referred to in the documents as **Configuration B**. At the time of the last
test its LAN address was `192.168.1.209`; that address is DHCP-derived and must
be rediscovered. The checkout was:

```text
~/telescope-optical-tracking-control
```

The Buster hardware/backend deployment was tested with its historical pinned
Python 3.7 environment. That does not make Python 3.7 a supported current
runtime. The application metadata requires Python 3.10 or newer. Keep Buster's
system Python 3.7 intact and build a separate Python 3.10 interpreter and
application-only virtual environment. Migration of the services to that venv
and a complete regression test are open work, not a completed verification.

User services:

```text
telescope-vision-dashboard.service
celestron-bridge.service
```

Default ports:

| Port | Service | Meaning |
| ---: | --- | --- |
| 8000 | vision dashboard | Browser UI, API, MJPEG |
| 2000 | Control Bridge data | Celestron-compatible application connection |
| 3000 | Control Bridge management | Status and controlled recovery |

The telescope Wi-Fi endpoint was `192.168.1.231:2000` during testing. Treat it
as a historical example, not a hard-coded installation fact. The launcher
derives the Pi source address from the current route and allows environment
overrides.

## Verification matrix

`Implemented` means code exists. `Automated` means simulated/unit coverage.
`Pi` means exercised on a Raspberry Pi. `Physical` means the real mount or
camera participated. A blank cell is intentionally not a claim.

| Capability | Implemented | Automated | Pi | Physical result / limitation |
| --- | :---: | :---: | :---: | --- |
| Browser UI/API loads without camera frames | yes | yes | yes | Recovery controls remain available |
| ZWO ASI direct-SDK capture | yes | yes | yes | Configuration B: ~97 FPS 320x240, ~54 FPS 640x480, ~13.5 FPS 1280x960 isolated; ~24-25 processed FPS in dashboard before thermal throttling |
| Picamera2/libcamera capture | yes | yes | yes | Configuration A worked but had an intermittent CSI timeout that was not root-caused |
| Legacy picamera/MMAL capture | yes | yes | yes | Configuration B: live 640x480 and camera switching passed |
| USB/UVC capture | yes | partial | yes | Live 640x480 was observed; no long soak |
| Concurrent multi-camera roles | inventory only | partial |  | One active capture worker only |
| Threshold-object selection/tracking | yes | yes | yes | Real-scene behavior observed; sustained motor tracking not accepted |
| KCF/MOSSE/CSRT | yes when OpenCV contrib exists | two optional tests may skip | host-dependent | Configuration B OpenCV 3.2 lacks contrib trackers; Live defaults to Template there instead of falling into contour mode |
| Built-in template feature tracker | yes | yes | yes | Textured-Moon scene held a crater-like point at ~15 FPS |
| Synthetic moving objects and blinking/coast logic | yes | yes | yes | No physical motion required |
| Textured-Moon ground-truth scene | yes | yes | yes | Real template tracker follows a known moving feature |
| Null-optical-input transfer-function mode | yes | yes | yes | Keeps real camera active; can use real encoders/motors |
| Simulated mapping learner | yes | yes | yes | Recovers transfer coefficients without moving mount |
| Immediate four-direction jog/Stop | yes | yes | yes | Real bounded rate-5 jogs passed all four directions |
| Async dispatch; encoder polls do not gate commands | yes | yes | yes | Required for higher command rates; physical rate limit not established |
| Adjustable command loop 1-20 Hz | yes | yes | yes | 4 Hz conservative default; above 4 Hz remains experimental |
| Camera-to-mount 2x2 mapping | yes | yes | yes | Measured axes have driven a real feature in the correct direction; convergence tuning remains. Equal-aspect native-pixel field modes reuse coefficients with Verify recommended |
| Per-axis partial mapping/resume | yes | yes | partial | Either completed axis survives failure/abort of the other; both latest vectors were retained independently |
| Directional backlash/hysteresis | yes | yes | partial | Az +0.161/-0.197 degrees measured; elevation +/-0.200 degrees are provisional priors |
| Return to starting encoders | yes | yes | partial | Attempts on success/failure/abort; not always confirmed during stale feedback |
| Dashboard HTTP/WebSocket API | yes | yes | yes | Status, camera controls, commands, WebSocket and MJPEG are available; schema/auth hardening remains |
| Dashboard-local MCP observer | yes | Local tests; Pi API live | `vision_dashboard_mcp.py` | Read-only facade over existing API; never owns another telescope socket |
| Dynamic Tracking named profiles | yes | yes | yes | Complete parameter set round-trips; physical comparison/tuning remains pending |
| Exposure freeze during mapping/lock | yes | yes | yes | Restores prior state; camera-reported values are used |
| Persistent Bridge and dashboard boot services | yes | yes | yes | Management remains live through upstream loss; two telescope resets reacquired the RN-171 and fresh encoders. One-hour soak and pre-login startup remain open |
| Telescope profile selector | deployed | Selection persistence and rollback tested with mocked service commands | Installed legacy profile confirmed on Pi | Two physical scopes and modern direct AUX acceptance remain open |
| Sustained real optical closed loop | yes | partial | partial | **Not accepted**; needs a below-zenith terrestrial/celestial run |

## Mapping and backlash facts

The learned camera-to-mount relationship is a full 2x2 matrix. This is
necessary because a rotated camera can make either physical axis move the image
in both X and Y. Manual Normal/Reversed switches were removed from the primary
workflow; the learner measures the direction and cross-axis coupling.

The four editable starting priors are:

| Axis/direction | Default | Evidence |
| --- | ---: | --- |
| Azimuth positive-going | 0.161 degrees | early direct optical measurement |
| Azimuth negative-going | 0.197 degrees | early direct optical measurement |
| Elevation positive-going | 0.200 degrees | provisional estimate from incomplete runs |
| Elevation negative-going | 0.200 degrees | provisional estimate from incomplete runs |

These are search priors, not completed measurements and not controller values.
Celestron's native backlash fields are integer 0-99 units. No verified
degrees-to-controller-unit conversion exists and the dashboard does not write
those settings automatically.

Learning behavior now includes:

- independent per-axis persistence and explicit Azimuth, Elevation and Both
  operations;
- Stop on Abort while retaining every completed axis;
- exposure freeze, fresh-frame wait, vibration settling, robust centroid
  averaging, outlier rejection, and drift invalidation;
- a restored bounded adaptive mapping probe seeded with the editable backlash
  prior for the commanded direction; centroid settling and encoder polling are
  observational rather than per-command gates;
- edge-aware initial direction and virtual fixed-size boxes when one or both
  geometric edges leave the frame;
- common threshold-target edge reconstruction: preserve selection-time width
  and height, anchor each hidden side from its opposite visible side, and feed
  the reconstructed box/centroid to overlay, control, telemetry and learning;
- real-pixel and path-credibility guards: virtual edge geometry is usable only
  while a target fragment intersects the frame; disappearance, nonlinear motion,
  reversal or collapse stops and rejects the active trial;
- bounded attempts to return both encoders to their initial positions without
  rewriting encoder zero or claiming sky alignment;
- fatal handling of stale encoder feedback during calibration: Stop, retain
  completed axes, and do not issue unverified cleanup movement.
- persistent Emergency Stop plus a reconnect interlock: every new motor socket
  sends redundant both-axis Stops before any identity/poll/control request.

The fast coherent-onset and repeated-breakpoint implementations remain in the
source as disabled experiments. They must not be described as the deployed
learner without an explicit future code change and new physical validation.

November 30 live evidence exposed the reason for the reconnect interlock. A
learning run lost encoder replies while a rate command remained latched. The UI
was OFF and had no queued target, but its Stop could not traverse the stale TCP
path. After Bridge recovery, fresh azimuth counts continued changing until Stop
was resent. The corrected build was deployed and restarted; on the next link it
sent Stop first and held both encoder counts constant with output OFF.

## Test modes and what they prove

- **Live Mode** uses a real camera and can command the real mount. It is the
  only mode that can establish real optical performance. Its default selection
  method is **Click any image feature**; **Pick from detected threshold
  objects** remains an explicit alternative.
- **Moving objects** tests threshold selection, identity, blinking/coasting,
  reacquisition and UI plots without a camera or mount.
- **Moving textured Moon** renders a repeatable lunar texture with known feature
  coordinates. It exercises the real built-in template tracker and reports
  tracker-to-ground-truth error, but it does not prove motor control.
- **Hybrid Camera Test** keeps the real camera, Bridge and encoders active but
  supplies a deterministic synthetic target. It separates optical detection
  problems from telescope transport/control problems.
- **Transfer Function** is a null-optical-input model: real encoder motion is
  transformed into synthetic pixel motion while a known target path moves
  across an artificial field. It tests signs, coupling, asynchronous command
  flow, learning and long-run dropouts without relying on scene texture.
- **Run simulated visual-lock training** uses only the configured transfer
  matrix and creates a separate test mapping profile. It never moves the mount.

See [`TEST-CATALOG.md`](TEST-CATALOG.md) for commands, scripts and limits.

## Assumptions that must stay explicit

1. Only one external client owns the legacy telescope endpoint at a time.
2. Encoder counts are feedback, not an absolute sky alignment.
3. An encoder reply does not prove optical tracking, and a Ready management
   endpoint does not prove the dashboard motor client is live.
4. The 4 Hz dispatch default is a conservative tested starting point, not a
   measured hard Celestron limit. Higher values are experiments.
5. The selected mapping probe angle and slew level are bounds/ceilings; the
   learner may use slower/finer motion.
6. Camera FPS selections can be requested caps rather than enumerated hardware
   modes, especially for ZWO SDK cameras.
7. Low-light integration is allowed to reduce actual FPS. Frame-rate-preserve
   mode caps exposure but cannot eliminate USB, CPU, or processing bottlenecks.
8. Alt-az geometry near zenith is ill-conditioned. Do not use a near-zenith
   result to validate azimuth tracking.
9. A passed simulated test never substitutes for a bounded physical run.
10. Paths recorded in calibration JSON are provenance only. A missing source
    path must not prevent loading portable calibration values or fallbacks.
11. Virtual off-frame geometry is not a target prediction. It is valid only
    while a real selected-target fragment remains visible.
12. Native AUX rate commands do not expire when application commands stop.
    Encoder-delay tolerance and bounded feed-forward are separate from the
    required Bridge-side command-renewal lease.

## Known current issues

1. **Encoder feedback can become stale while the TCP socket remains open.** The
   latest physical learning run stopped for this reason. Root cause may be in
   Bridge scheduling/session ownership, not the optical learner. When the
   configured watchdog declares feedback stale and it survives another monitor
   pass, the dashboard disarms motion and automatically runs full Bridge and
   motor-link recovery. Recovery is accepted only after fresh replies from both
   axes and does not resume the old request. User OFF/Stop cannot auto-resume.
2. **Elevation mapping is not accepted.** The current +/-0.200-degree values are
   priors. A complete positive/negative optical characterization and confirmed
   return are still required.
3. **The Bridge is not yet the sole motion authority.** The dashboard has its
   own data-port client and reconnect/freshness policy.
4. **No sustained real-target acceptance run.** The required test is away from
   zenith with ample clearance and combined video/encoder/command logs.
5. **Concurrent camera hardware coverage.** The Pi streamed ZWO and legacy CSI concurrently. Picamera2, a separate USB webcam and unplug/recovery under tracking load remain to be tested.
6. **Thermal throttling affected Configuration B.** A later run reported
   `get_throttled=0x80008` and ~9.4 processed FPS.
7. **Post-Stop motion/feedback tail is not characterized.** One live retest
   showed changing counts for ~1.6 seconds after the redundant Stop burst.
8. **Sustained remote recording.** The lab FFV1 writer and the dashboard recording endpoint passed short decoding checks. At full resolution the external LAN reader skipped frames.
9. **Pre-login service startup is not proven.** Graphical/user-session startup
   is the verified path.
10. **Optional OpenCV contrib trackers vary by host.** The built-in template
    and threshold trackers are the portable fallbacks.
11. **Native rate motion is not leased.** A single motor-rate command can remain
    latched after the application stops issuing commands if Stop cannot cross a
    failed TCP path. First-traffic Stop cleans up after reconnect but does not
    prevent the interval. A Bridge-owned dead-man lease or truly finite learning
    command path is required before unattended learning is acceptable.
12. **Operator-entered 2x2 profile verification is not implemented.** The UI
    exposes directional backlash priors and measured-axis Verify/Fine Tune, but
    not the four editable transform coefficients or imported-profile numerical
    comparison tolerances.

## Resume procedure

1. Check out the latest `main`; confirm `git status --short` is clean.
2. Read this document and `TODO.md`; do not use historical IP addresses without
   rediscovery.
3. Run `python -m unittest -v` and the runtime preflight.
4. On the Pi, check both user services, ports 8000/2000/3000, advancing camera
   sequence number, Bridge identity, and fresh replies from both encoders.
5. Run the simulated mapping and textured-Moon tests before physical motion.
6. For physical learning, use a terrestrial feature or the Moon below about 70
   degrees, provide mechanical clearance, and start with the measured priors.
7. Retry only the missing elevation axis if the saved azimuth axis is valid.
8. Record the full run. Treat stale encoder feedback as a transport failure,
   not as proof that elevation backlash is larger.
9. Do not tune feed-forward or native controller backlash until basic latest-
   position tracking converges and the Bridge ownership issue is resolved.

## Definition of the next credible milestone

The next milestone is not another UI feature. It is one reproducible, bounded,
below-zenith session that:

- starts from boot with live camera and Bridge status;
- learns or resumes both mapping axes and confirms return to start;
- tracks a real feature for at least 60 seconds;
- shows non-gating encoder telemetry, achieved dispatch rate and overruns;
- survives a brief delayed encoder reply without dropping the user's tracking
  request, while Stop/OFF remains immediate;
- saves logs sufficient to distinguish optical loss, camera loss, Bridge loss,
  encoder staleness and mechanical response.

