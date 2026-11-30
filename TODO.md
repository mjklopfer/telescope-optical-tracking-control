# Development priorities

Status date: **November 30, 2026**

This is the authoritative list of unfinished work. Completed ZWO transport
experiments remain in the investigation log, not in this queue.

## Next release gates

- [ ] Physically validate the new default **Learn Azimuth only** operation. It
  must save the azimuth X/Y image vector plus positive/negative backlash,
  return to its starting encoder position, and stop without running elevation.
  Then run Verify Azimuth and confirm failure cannot erase the saved result.
- [ ] Fix and retest final elevation return-to-start. The restored mapper saved
  both valid axis vectors on November 30, but cleanup made no progress with
  `0.200°` elevation remaining at maximum slew level 5. The combined profile
  correctly stayed unarmed. Add a backlash-aware loaded approach and prove the
  final encoder tolerance without discarding either axis measurement.
- [ ] Revisit the disabled fast optical-onset and exhaustive multi-trial
  backlash fitters only after the restored bounded adaptive mapper is physically
  stable. Preserve both implementations as experimental reference code, but do
  not put either on the normal path without a time-bounded comparison that
  retains a critical mass of good observations when a later lock jumps and
  demonstrates a material accuracy improvement.
- [ ] Expose the preserved six-trial fitter only as **Advanced Fine Tune
  (experimental)** after a valid or provisional 2x2 profile exists. Seed it
  from the saved transform and four directional priors, use short local probes,
  compare a closeout score, and atomically retain the old profile when the fit
  jumps, times out, becomes singular, or fails to improve. Never make this the
  default Learn action.
- [ ] Add a distinct finite **Mapped Pixel GoTo** mode. The operator places a
  box at an image coordinate; the app applies the saved 2x2 transform once to
  center that coordinate, without requiring ongoing feature recognition. Keep
  this separate from the existing purple hold/drag workflow, which freezes
  correction, reseeds the optical feature tracker, and then tracks the selected
  feature to center. Require a nonsingular mapping, bounded move and Stop.
- [ ] Physically validate the new full-frame saturation filter during idle,
  target lock and Learn. Audit evidence identified the observed ZWO white flash
  as an automatic-exposure/control transition: consecutive frames were 100%
  saturated immediately after exposure mode changed. The filter now withholds
  every >=95%-saturated, mean>=250 frame until structured imagery returns; it
  must still be checked against genuine abrupt illumination changes.
- [ ] Make ZWO stale-frame recovery durable. A November 30 run stopped at frame
  839 while the process, Bridge and cached "Camera live" message remained up.
  In-process Recover Camera advanced only one frame and stalled again; restarting
  only `telescope-vision-dashboard.service` restored sustained ~7 FPS without
  restarting the Bridge. Add a backend frame-age watchdog, truthful recovery
  state, bounded in-process retries, and an automatic dashboard-only restart
  fallback. Never restart the Bridge for a camera-only fault.
- [ ] Eliminate unleased native rate commands from learning and tracking. A
  Celestron AUX rate command remains latched in the motor controller until an
  explicit Stop/rate-zero command arrives; process death, browser loss or a dead
  TCP path does not stop it. Implement the dead-man lease in the authoritative
  Control Bridge (or replace learning motion with truly finite mount commands):
  every continuing rate must be renewed, lease expiry must issue both-axis Stop,
  and bounded feed-forward may renew only through its configured coast window.
  Test client death, dashboard restart, dropped Bridge client, stale encoder
  replies and telescope reconnect. First-traffic Stop is recovery cleanup, not
  prevention, and does not close this gate.
- [ ] Resolve the repeated condition where the Bridge/dashboard TCP connection
  remains open but both encoder replies stop advancing. Reproduce it with
  timestamped Bridge and dashboard logs, identify which owner/scheduler stops
  polling, and verify automatic recovery without discarding a valid partial
  camera-to-mount mapping.
- [x] Reproduce the November 30 runaway/Stop incident with stale live encoder
  encoders and live optical targets. Verify that watchdog staleness freezes
  motion without dropping the warm link, red Stop/OFF clears every queued
  manual/rate/finite target, and no later frame can renew motion until the user
  explicitly turns output ON again. The incident was a motor-rate command
  latched while the TCP path was stale. Every initial/recovered motor socket now
  sends redundant both-axis Stops before identity or encoder traffic; the Pi
  deployment was restarted and both fresh encoder counts remained stationary.
- [ ] Complete elevation mapping below the zenith keyhole. Retain the measured
  azimuth axis, use the editable +/-0.200-degree elevation priors, and require
  coherent positive/negative image response plus a confirmed return to the
  starting encoder position before calling the mapping complete.
- [ ] Run the deterministic textured-Moon and simulated visual-lock training
  tests after every mapping/control change. Keep them separate from the
  physical acceptance result; neither is proof of real optical tracking.

- [ ] Run a 30-minute ASI120MM Mini camera-only soak on Configuration B at 640x480.
  Record achieved processing FPS, SDK dropped frames, stale-frame events and
  recovery count.
- [ ] Unplug/reconnect the ZWO camera during a supervised test and verify the
  dashboard remains available, reports the failure clearly and recovers without
  restarting the Control Bridge.
- [ ] Perform a physical Picamera2 validation of dynamically reported sensor
  modes and both automatic-exposure strategies on a current Picamera2 system.
  The Buster host instead uses the separately supported legacy MMAL backend.
- [x] Install and verify the dashboard user service on Configuration B with the ZWO
  environment profile. Port 8000 and advancing frames returned within one minute
  after reboot without launching the port-8010 lab.
- [x] Start the companion Control Bridge on Configuration B and verify its data
  and management endpoints, fresh replies from both encoders, bounded manual
  jogs on all four directions, Stop and dashboard Bridge status after reboot.
- [ ] Characterize the post-Stop tail under repeated live tests. One elevation
  test continued to report changing encoder counts for approximately 1.6 seconds
  after the dashboard issued its new three-pass Stop burst, then remained stable.
  Determine how much is physical deceleration versus delayed encoder reporting.
- [ ] Correct Configuration B cooling or clock throttling and repeat the camera
  soak. After reboot it reported `get_throttled=0x80008` and approximately 9.4
  processed FPS at 640x480 instead of the earlier 22-25 FPS.
- [ ] Perform a bounded terrestrial or below-70-degree celestial mapping and
  tracking test. Log pixel error, encoder motion, target confidence, reconnects,
  achieved command rate and overruns for both axes.

## Camera and recording work

- [ ] Replace Configuration B's incompatible OpenCV 3.2 AVI writer in Camera Capture
  Lab with a bounded FFmpeg recorder, then verify that the saved file decodes
  while preview and capture remain live.
- [ ] Give each enabled camera role an independently supervised capture worker
  so ZWO Primary tracking can run concurrently with CSI or V4L2 preview/imaging.
  A failure in one backend must not stop the others.
- [ ] Preserve the current direct SDK path as the normal ZWO backend. Keep
  Allsky opt-in and diagnostic only.
- [ ] Retest Configuration A only if that setup must use the ZWO
  camera. Its continuous-video failure remains host-specific and does not
  invalidate the working Configuration B path.

## Control architecture and tracking work

- [ ] Add optional multi-point references for **learning only**. Let the user
  select one primary feature plus 2–4 secondary anchors; track them
  independently, estimate common 2D frame translation with a robust
  median/RANSAC fit, reject jumping/low-confidence anchors, and require a
  majority to agree before accepting motor-induced motion. Preserve ordinary
  single-target live tracking unless the user separately enables multi-point
  operation. Provide clear per-anchor overlays and retained rejection evidence.
- [ ] Design optional **Stellar/Planetary**, **Lunar**, **Solar**, and
  **Fast/unknown object** motion priors. These should constrain implausible
  acceleration or reversals and provide bounded feed-forward during a brief
  optical loss while optical measurements remain authoritative. Define the
  required time/location/object inputs and acceptance tests before coding; do
  not silently infer a celestial profile from an unidentified target.

- [x] Add a read-only dashboard MCP observer for live troubleshooting. The
  implemented facade calls the existing dashboard API and exposes complete
  status, compact learning updates, wait-for-update, and raw/annotated stills;
  it never creates another telescope socket owner.
- [ ] Decide whether to extend the dashboard MCP observer with command tools.
  If added, include schema versioning, explicit motion arm/Stop, start/abort
  learning, target selection, Bridge recovery, log export,
  authentication/network-scope guidance, and deterministic errors. Keep
  Emergency Stop callable even when another operation fails.
- [ ] Add an editable 2x2 camera-to-mount profile beside the four backlash
  priors. Expose azimuth degrees from image X/Y and elevation degrees from image
  X/Y, validate finite values and determinant, import/export them with the
  directional backlash values, and provide **Verify existing profile** as a
  distinct bounded workflow. Verification must compare measured signs,
  cross-axis coupling, scale and backlash without silently replacing the entered
  profile. Bounded Learn/Verify operations now exist independently for Azimuth,
  Elevation and Both, but Verify still needs numerical pass/fail tolerances and
  imported 2x2 coefficient comparison rather than only retaining the saved
  profile after a successful remeasurement.
- [ ] Make the Control Bridge the authoritative persistent telescope-session
  owner and expose motion/status through its local management API. Avoid a
  second independent telescope TCP owner in the dashboard.
- [ ] Run a one-hour Bridge/encoder soak with representative rate and Stop
  commands, measured latency and deterministic recovery from an intentionally
  broken telescope socket.
- [ ] Validate bounded encoder-loss coasting and reconciliation away from the
  zenith keyhole. Explicit Stop/OFF must remain immediate.
- [ ] Correlate the four measured directional hysteresis values (azimuth
  positive/negative and elevation positive/negative, in degrees) with the four
  Celestron controller backlash settings (integer 0-99 controller units). Read
  the current values through the Bridge scheduler, test small reversible value
  changes, fit the observed unit-to-angle response separately by axis and
  direction, then restore the original settings. Do not assume controller units
  are degrees or automatically write a recommendation.
- [ ] Add an explicit backlash recommendation workflow: show current controller
  values, repeated measured hysteresis with confidence/spread, proposed values,
  and expected effect; require Apply confirmation, readback, optical retest and
  one-click rollback. Relearn the software hysteresis model after any controller
  value change so controller compensation and vision compensation are not
  applied twice.

## Completed in the current checkpoint

- [x] Added an authoritative AI handoff and reusable test/tool catalog. They
  separate current facts, historical evidence, assumptions and release gates.
- [x] Added editable, persistent directional backlash priors and clearly
  distinguished direct azimuth measurements from provisional elevation values.
- [x] Added a deterministic textured-Moon scene with known feature coordinates
  and a portable built-in template tracker. This works without OpenCV-contrib.
- [x] Added simulated visual-lock mapping that recovers the configured transfer
  function without motor movement and stores a separate test profile.
- [x] Preserve successful per-axis learning when the other axis fails, and stop
  later trials when encoder feedback becomes stale.
- [x] Split mapping into Learn/Verify Azimuth, Elevation, or Both and restore the
  previously reliable bounded adaptive mapping probe as the normal Learn path.
  It uses the editable prior for each commanded direction, settles/averages the
  centroid, and saves completed axes independently. The fast optical-onset and
  slower multi-trial fitters remain in code but are disabled as experimental.
- [x] Decode a recent failed Bridge startup report when management port 3000
  never appears. The UI distinguishes never-active, lost-after-active, and live
  Bridge states and gives the specific no-AUX-replies remedy instead of only
  "Unavailable". A telescope reset restored the verified Bridge and fresh
  encoder pair during the November 30 validation.
- [x] Add always-on verbose JSONL auditing for all commands/settings and system
  transitions, including one-second image statistics/histograms, brightness
  transient events and credential redaction.
- [x] Make stale-feedback behavior actionable in the UI: Learn and jog report
  the Bridge recovery requirement; OFF and RESUME / ON no longer wrap into a
  broken mobile label.
- [x] Preserve selected threshold-object geometry at all four frame edges by
  anchoring the hidden side from the opposite visible edge. Overlay, centroid,
  motor error, telemetry and learning now share that reconstructed geometry.
- [x] Add a persistent Emergency Stop and first-traffic Stop interlock for every
  new/recovered motor connection.
- [x] Bound initial gear loading from each directional prior, slow before the
  expected engagement point, and stop a learning trial when the selected target
  fully leaves the frame or its one-direction optical response becomes
  nonlinear, reverses or collapses. Focused software tests and Pi deployment
  passed; the physical mapping acceptance run remains an open release gate.
- [x] Add automatic recovery for a live dashboard socket whose telescope motor
  replies remain stale after the feedback watchdog. Recovery now requires fresh
  replies from both axes—not merely `connection=live`—and reports separate
  Bridge, dashboard-socket and upstream-feedback state.
- [x] Make provisional/partial mapping replaceable one axis at a time without
  clearing backlash priors; require confirmation whenever both axes will move.
  Imported editable 2x2 profile verification remains open.

- [x] Verified the ASI120MM Mini and cable at approximately 97 FPS at 320x240,
  54 FPS at 640x480 and 13.5 FPS at 1280x960 in the isolated Configuration B benchmark.
- [x] Integrated the direct ZWO SDK backend into the full port-8000 dashboard.
  The verified 640x480 run processed approximately 24-25 FPS.
- [x] Fixed reboot-time ZWO access with `deploy/99-zwo-asi.rules`; the underlying
  failure was a `root:root 0664` USB node, not a camera or cable defect.
- [x] Read exposure/gain limits and automatic-control support from the selected
  ZWO hardware. Label FPS choices as tested requested caps rather than
  hardware-advertised modes.
- [x] Add selectable automatic-exposure behavior for supported ZWO cameras:
  long low-light integration or an exposure ceiling tied to the requested frame
  interval, with automatic gain compensation and an underexposure warning.
- [x] Normalize camera capability reporting across ZWO, Picamera2 and V4L2,
  including live Picamera2 sensor-mode publication, backend-specific mode
  provenance and explicit unavailable controls.
- [x] Add an optional Buster/MMAL `picamera:0` backend that is discovered only
  when Picamera2 is unavailable. Preserve ZWO/V4L2 in parallel and expose only
  the shutter, automatic gain and frame-duration behaviors the legacy API can
  actually provide.
- [x] Live-test the Buster OV5647 backend in the complete dashboard: 640x480
  frames, ZWO-to-CSI-to-ZWO switching, frame-budget exposure and long integration
  all passed without restarting the service.
- [x] Retained Camera Capture Lab as a separate port-8010 diagnostic. It does
  not auto-launch and must not compete with the full dashboard for camera
  ownership.
- [x] Installed both user services on Configuration B and verified automatic
  recovery of Bridge ports 2000/3000, dashboard port 8000, ZWO video, Bridge
  management and live motor feedback after a Raspberry Pi reboot.
- [x] Verified bounded rate-5 motion in azimuth positive/negative and elevation
  positive/negative. The four moves returned within 99 encoder counts of their
  starting positions and did not interrupt the camera or Bridge.
- [x] Added a redundant three-pass Stop burst after one isolated live Stop did
  not halt elevation promptly. Focused tests pass; the remaining post-Stop tail
  is explicitly retained above as an open characterization task.

## Do not repeat as generic fixes

- Do not flash original full-size ASI120MM/MC compatibility firmware onto the
  ASI120MM Mini (`03c3:120c`).
- Do not treat absence from `/dev/video*` as a ZWO detection failure; the native
  ASI backend uses the vendor SDK/libusb path.
- Do not run Camera Capture Lab and the full dashboard against the same ASI
  camera simultaneously.
- Do not reintroduce an ad-hoc boot-time `chmod`; install the vendor-scoped udev
  rule instead.
