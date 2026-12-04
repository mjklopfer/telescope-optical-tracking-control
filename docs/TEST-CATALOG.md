# Test and reusable-tool catalog

## Target-lock exposure

Run `python -m unittest test_vision_dashboard.VisionDashboardTests.test_target_lock_exposure_freezes_expires_and_rearms test_vision_dashboard.VisionDashboardTests.test_persistent_exposure_reacquisition_uses_one_camera_hold test_vision_dashboard.VisionDashboardTests.test_persistent_exposure_clear_and_zero_grace_release_immediately`. These cover timed expiry, a long credible lock, a brief loss, release at the grace deadline, zero grace and explicit clear. In the live settings panel, toggle Persistent lock before Apply and through a status refresh. Only the applicable numeric input should accept focus or edits.


Status date: **December 3, 2026**

The [precision-centering retest](../artifacts/tracking-tuning/precision-20261202.md) indexes the physical samples and the finite-motor stopping-offset regression.

This catalog identifies the test code that must remain reusable. Reviewed run excerpts and profiles are retained under `docs/evidence/` and `examples/`. Full runtime logs, local configuration and credentials stay outside Git.

## Automated suite

The December 3 regressions in `test_vision_dashboard.py` cover retaining directional seeds after Learn, returning on fresh encoder feedback after loss of the optical feature, and bounding the outstanding waypoint during stationary centering. The [paired calibration export](../examples/profile-exports/zwo-asi120mm-mini-50mm-1280x960-paired.json) records both optical reversal passes and the original axis measurements for replay.

### Physical reference for comparison

On December 1, 2026, the operator confirmed that a stationary feature stayed
selected during a vector correction with the ZWO ASI120MM Mini and 50 mm
spotter scope. Between 12:21:34 and 12:22:40 p.m. Pacific, the dashboard
entered optical recovery twice and recorded zero terminal expirations or
target reselections. The interval ended when the operator raised the slew
ceiling from 0.0753 to 1.010633 degrees/s with tracking still enabled.
Use the lower ceiling to repeat this lock-retention test. Centering accuracy,
overshoot and moving-target interception need separate measurements.

- [Run settings, calibration matrix, build hash and evidence interval](evidence/2026-12-01-static-target-vector/run.json)
- [Repeatable vector tuning profile](evidence/2026-12-01-static-target-vector/dynamic-profile.json)
- [Timestamped Pi audit excerpt, including camera exposure and gain](evidence/2026-12-01-static-target-vector/events.jsonl)

### Dashboard regressions

The two [full-resolution live runs](evidence/2026-12-01-camera-throughput/README.md#buffered-live-runs-on-the-zwo-asi120mm-mini-50-mm-spotter) include sampled commands, image errors, encoder feedback, processing times and measured MJPEG intervals. Reuse the JSON traces to compare latency and settling. The second run improved throughput and failed diagonal convergence. The dashboard suite covers slow-frame scene corroboration, diagonal template matching and ramp reset on capture braking. The camera-source suite checks that acquisition continues with a slow reader and that reused camera buffers cannot mutate an earlier frame.

The [Pi frame-rate investigation](evidence/2026-12-01-camera-throughput/README.md)
records locked and unlocked frame-loop replays at two resolutions.
`test_histogram_statistics_match_pixel_reductions` checks the luminance metrics
and focus calculation against direct pixel reductions.

The December 1 local vector regressions live in `test_vision_dashboard.py`.
Run `python -m unittest test_vision_dashboard.VisionDashboardTests.test_vector_dispatch_catches_drift_and_coasts_only_for_configured_loss_window`
for moving-target dispatch through a brief dropout. The same class includes
`test_expired_lock_discards_even_a_perfect_late_match` and
`test_loss_timeout_stops_optical_output_when_no_more_frames_arrive` for the
terminal deadline. The physical comparison and required evidence are in the
[tracking implementation plan](VECTOR-TRACKING-IMPLEMENTATION-PLAN.md).
December 1 full discovery on the workstation and in an isolated checkout on the Pi ran 212 tests in each environment. Both passed 210 and skipped two optional tracker cases.
On the deployed Pi's Python 3.7 runtime, four isolated cases passed covering
vector dispatch through a dropout, direction changes and rejection of apparent
motion caused by mount travel, late matches, and expiry after frames stop.

Run all tests from the repository root:

```console
python -m unittest -v
```

November 30 closeout result on the deployed Pi: the full discovery set ran **189 tests: 187 passed
and 2 optional OpenCV-contrib tracker tests
skipped**. The focused dashboard module now discovers **138 tests: 136 passed and 2 optional
cases skipped**. The skips cover unavailable CSRT symbols, not the built-in
Template or threshold paths.

The tests use fakes/synthetic frames unless a test explicitly says otherwise;
they do not authorize or move physical hardware.

| File | Coverage |
| --- | --- |
| `test_motor_control.py` | direct motor lifecycle, polling, idle release, keep-alive, jog/Stop, post-Stop feedback, failure cleanup |
| `test_position_control.py` | Celestron packets, adjustable dispatch rate, non-gating encoder confirmation, per-axis scheduling, manual jogs, Stop burst, stale/over-rate input |
| `test_camera_sources.py` | ZWO inventory/capture/controls, auto-exposure strategy, legacy MMAL inventory/capture |
| `test_camera_capture_lab.py` | producer/consumer decoupling, frame draining, recording, rate limiting |
| `test_runtime_preflight.py` | tracker-symbol namespaces, degraded versus blocked requirements, native ZWO library lookup |
| `test_vision_dashboard.py` | UI language, threshold and feature tracking, object identity, Moon ground truth, fixed virtual edge geometry, real-pixel visibility guard, camera switching/controls, fresh-feedback Bridge recovery, manual motion, mapping, provisional/partial resume, directional hysteresis, vibration/outlier tolerance, exposure locks, reconnects, Dynamic Tracking controls, dominant-axis priority/hysteresis, closeout capture/release braking and complete named-profile round trips |

The dashboard suite records divergence as diagnostic evidence without using it
as a hard Stop: confirmed encoder motion plus sustained 25% optical-error growth
leaves the measured 2x2 mapping and target stream unchanged. This avoids false
stops when a real moving target simply outruns the current correction. An
adjacent regression constructs a correct-direction center crossing with an
intermediate low-error sample and confirms it is classified as overshoot rather
than wrong-axis motion.
The Dynamic Tracking round-trip additionally asserts that the active profile
name survives construction of a new engine, guarding against silent fallback to
default gain/braking/taper values after a service restart.
Backlash/convergence coverage separately proves that a current correction with
no fresh encoder motion accumulates bounded target steps even when an old face
flag says engaged. Once the encoder moves measurably, the next finite target
rebases from that feedback and cannot retain a stale target ahead of the mount.
Bridge-recovery coverage also proves that a verified persistent supervisor in
Connecting/Unreachable upstream state is left running rather than being churned
by the dashboard recovery worker.

Some KCF/MOSSE/CSRT tests can skip when the local OpenCV build does not contain
the optional contrib trackers. A skip is not a pass for that optional tracker;
the built-in template and threshold paths remain covered.

The Dynamic Tracking profile round-trip test verifies that controller response,
prediction, dominant-axis acquisition policy, vibration, lost-lock, optical
rate limit and optional travel-bound settings persist together. It also verifies
that loading an enabled bound uses fresh encoder state rather than restoring an
obsolete session origin, and that loading the profile leaves the measured 2x2
camera-to-mount matrix exactly unchanged.

## Retained tracking-tuning datasets

The following deliberately retained JSONL files are versioned test evidence,
not ordinary generated logs:

| Dataset | Purpose |
| --- | --- |
| `artifacts/tracking-tuning/intercept-20261130T174520.jsonl` | Baseline diagonal intercept with synchronized optical, controller and encoder state |
| `artifacts/tracking-tuning/candidate-a-tail-20261130T175505.jsonl` | Candidate A follow-up showing a one-frame optical lock jump without matching encoder/command displacement |
| `docs/images/candidate-c-slow-staircase-20261130.png` | Retained Candidate C graph showing slow stepped convergence before a larger correction |
| `docs/images/candidate-c-overshoot-return-20261130.png` | Retained Candidate C graph showing aim-point crossing, overshoot and return |

Each dataset has a Markdown summary in the same directory. The camera was a ZWO
ASI120MM Mini at 640x480 through an operator-reported 50 mm spotter scope.
Sanitized runtime-format examples of that measured mapping and the experimental
Candidate B settings are retained under `examples/profile-exports/`. They are
evidence and starting points, not universal calibration values.

## Runtime preflight

```console
python tools/runtime_preflight.py --json
python tools/runtime_preflight.py --json --output logs/runtime-preflight.json
```

Use `--require-feature-tracker` only when a KCF/MOSSE/CSRT deployment is a hard
requirement. Missing contrib trackers are otherwise degraded, not fatal.

## Dashboard test modes

These modes are part of `tools/vision_dashboard.py` and the browser UI.

| Mode | Camera | Encoders/motors | Purpose |
| --- | --- | --- | --- |
| Live | real | optional/real | actual optical acquisition and tracking |
| Test: moving objects | synthetic | off unless separately armed | object IDs, blinking/coast, reacquisition, graphs |
| Test: textured Moon | synthetic | off unless separately armed | real template tracker against a known moving crater-like feature |
| Hybrid Camera Test | real feed plus synthetic target | real | isolate motor/Bridge behavior from optical detector behavior |
| Transfer Function | real camera kept open but ignored for target | real or simulated | map encoder motion through a known 2x2 pixel transform; long-run command/feedback testing |
| Simulated visual-lock training | synthetic math | no movement | recover the configured transfer matrix and save a separate test profile |

The textured-Moon scene is deterministic code, not a copyrighted or downloaded
image asset. It reports the known selected feature and tracker error.

## Long transfer-function soak

`tools/run_transfer_function_soak.py` drives the dashboard API, samples status,
and writes a reusable JSON/CSV evidence set:

```console
python tools/run_transfer_function_soak.py \
  --duration 1800 --interval 0.5 --progress-interval 60 \
  --status-url http://127.0.0.1:8000/api/status \
  --command-url http://127.0.0.1:8000/api/command
```

Default output is `logs/transfer-function-soak/`. This is the preferred 30-minute
synthetic motion/encoder dropout test. It is not a real optical acceptance test.

## Camera Capture Lab

`tools/camera_capture_lab.py` is the isolated producer/preview/recording utility.
It normally serves port 8010 and must not own a ZWO camera while the port-8000
dashboard owns that camera.

Synthetic producer:

```console
python tools/camera_capture_lab.py --source synthetic --port 8010
```

Direct ZWO producer:

```console
python tools/camera_capture_lab.py --source zwo --width 640 --height 480 \
  --fps 30 --bandwidth 40 --disable-recording --port 8010
```

The lab is retained because it separates camera/USB/SDK faults from tracking,
Bridge and browser-state faults.

## ZWO diagnostics and benchmarks

| Tool | Use |
| --- | --- |
| `tools/probe_zwo_capture.py` | a small direct SDK still/video probe with explicit timeout and ROI |
| `tools/zwo_video_benchmark.py` | timed Python continuous-video benchmark with minimum-FPS and JSON reporting |
| `tools/zwo_video_benchmark.cpp` | minimal C++ SDK benchmark to remove Python as a suspected cause |
| `tools/zwo_backend_benchmark.py` | exercises the repository's production ZWO backend rather than a raw SDK loop |
| `tools/pi3_zwo_usb_compat_test.sh` | captures Pi USB/kernel/power evidence and runs bounded compatibility probes |
| `tools/install_zwo_asi_support.sh` | installs the optional binding/library/rule; it is setup code, not a benchmark |

Example bounded raw benchmark:

```console
python tools/zwo_video_benchmark.py --width 640 --height 480 \
  --exposure-us 10000 --bandwidth 40 --high-speed 0 \
  --seconds 15 --minimum-fps 8
```

Do not flash original full-size ASI120 compatibility firmware onto an
ASI120MM Mini. Do not infer failure merely because a native ASI camera is absent
from `/dev/video*`.

## Generic vision probe

`tools/vision_tracker_probe.py` records centroid/threshold behavior without the
dashboard:

```console
python tools/vision_tracker_probe.py --source synthetic --seconds 10 \
  --csv vision-tracker-probe.csv
```

It also accepts `v4l2` and `file` sources. Use it to compare threshold settings
or produce a compact CSV before involving motor output.

## Service and boot checks

Install/restart the dashboard user service:

```console
tools/install_pi_dashboard_service.sh
systemctl --user --no-pager --full status telescope-vision-dashboard.service
journalctl --user -u telescope-vision-dashboard.service -n 200 --no-pager
```

Also inspect the companion `celestron-bridge.service`. Confirm ports and API
content rather than treating a running process as a functional system:

```console
ss -ltnp | grep -E ':(2000|3000|8000|8010)\b'
curl -fsS http://127.0.0.1:8000/api/status

# Compact learning telemetry for an observer; safe during motion.
curl -fsS http://127.0.0.1:8000/api/learning-status

# One current processed frame, without and with server diagnostics.
curl -fsS -o raw.jpg http://127.0.0.1:8000/api/frame/raw.jpg
curl -fsS -o annotated.jpg http://127.0.0.1:8000/api/frame/annotated.jpg
curl -fsS http://127.0.0.1:3000/status
```

Port 8010 should normally be absent when the dashboard is using ZWO.

## Physical test evidence already obtained

- Four bounded rate-5 jogs moved the expected axes in both directions and
  returned within 32 azimuth counts and 99 elevation counts of start.
- One Stop retest stopped and held, with approximately 1.6 seconds of reported
  encoder change afterward; the mechanical/feedback split is unresolved.
- The direct ZWO benchmark on Configuration B reached approximately 97 FPS at
  320x240, 54 FPS at 640x480 and 13.5 FPS at 1280x960.
- The full ZWO dashboard previously processed approximately 24-25 FPS at
  640x480; a throttled later run fell to approximately 9.4 FPS.
- A 60-second Hybrid run held both axes and about 4 Hz without reconnects.
- An earlier real mapping attempt retained azimuth but stopped after stale
  encoder replies before elevation/return could be accepted.
- A November 30 repeat failed earlier: ZWO frames stayed live near 12 FPS, the
  Bridge heartbeat briefly received both encoders, and replies then stopped
  after the dashboard data client connected. Outbound polls continued. This
  isolates the immediate failure to the Bridge/WiFly/telescope reply path, but
  does not yet identify which layer owns the fault.
- A later supervised learning attempt exposed excessive initial azimuth loading
  and complete target loss. The corrected Pi build limits known-prior loading,
  slows before engagement, and stops on real-pixel loss/nonlinear response.
  Focused tests passed; this correction has not completed a physical mapping
  acceptance run.
- The fast optical-onset correction subsequently traversed approximately
  0.284–0.290 degrees without accepting visible azimuth movement, so it was
  removed from the normal workflow and retained as disabled experimental code.
- On November 30 the restored bounded adaptive mapper persisted both physical
  axis vectors independently: Azimuth `Left 29.85 / Down 3.20 px`, Elevation
  `Right 1.54 / Down 11.74 px`. The ZWO feed advanced near 5.8 FPS, both encoders
  were fresh, and Bridge upstream feedback was confirmed. Final elevation
  return stalled with `0.200°` remaining at level 5; both measurements survived
  but the combined profile remained unarmed. Return and Verify remain pending.
- A native rate remained latched when the TCP path could not deliver Stop. The
  recovered first-traffic Stop held both encoders, but this proves cleanup only.
  Client-death and lease-expiry tests remain required after the Bridge-owned
  dead-man lease is implemented.

These numbers are observations from particular sessions, not guaranteed device
specifications.

## Required evidence for the next physical run

Save together:

- camera backend/device/mode, sequence number, capture and processing FPS;
- target ID, box, centroid, confidence, loss/reacquisition state;
- desired error, command per axis, requested/achieved dispatch rate, overruns;
- encoder counts/angles/age for both axes without gating command dispatch;
- mapping matrix, directional priors and accepted measurements;
- Bridge state, reconnect count, socket errors, Stop requests and replies;
- exact start/end time, geometry, selected slew ceiling and probe limit.

Do not commit raw captures, runtime logs, local IP inventories, credentials or
personal paths. Summarize verified results in the handoff and preserve only
small, reusable, non-personal fixtures when a regression test needs them.

## Acquisition, telescope selection and polling

`test_camera_sources.py` exercises independent sequential ring cursors and overruns. `test_vision_dashboard.py` covers acquisition encoding and secondary role ownership. `test_camera_capture_lab.py` decodes FFV1 output with ffprobe. `test_position_control.py` checks that delays on one encoder leave the other axis on schedule. The companion repository tests selection and rollback in `test_connection_profiles.py`. [External recording results](evidence/2026-12-01-camera-throughput/external-recording.json) and [Bridge incident query counts](evidence/2026-12-01-bridge-encoder-loss/poll-summary.json) are available for comparison.

The Pi ran 221 dashboard tests (two skips) and 51 focused Bridge tests for the 3 px Precision Track and Bridge polling update. The dashboard tests cover radial capture/release, unchanged physical heading during finite endpoint adjustment, and bounded elevation take-up on fresh stationary replies despite misleading image motion. The Pi also applied and read back live polling changes through the HTTP API. Full desktop-repository discovery on Buster additionally exercises desktop GUI and newer Python test dependencies and did not pass in the staged headless environment.

### Persistent telescope connection and profile selection

The Pi and Windows dashboard suites each ran 222 cases with two skips. The Pi Bridge suite passed 52 cases covering forwarding, heartbeat scheduling, recovery and profile persistence. Use separate temporary directories when running both repositories' suites concurrently. They intentionally use the same simulated endpoint and cross-process lease.

On the installed WiFly profile, the dashboard changed the running Bridge idle interval to 1.5 seconds and restored the 2-second Pi default. The management endpoint acknowledged both values. Continuous position polling stayed off. The Bridge retained its process across the dashboard reload. The active endpoint reported `No route to host` and continued retrying. Checking real AUX traffic through an idle-to-tracking transition, a sustained connected run and three-pixel centering still requires the telescope to rejoin. The expanded selector also needs physical validation on a second module.
