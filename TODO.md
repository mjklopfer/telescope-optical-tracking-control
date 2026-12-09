# Development priorities

Tracking checkpoint: **December 3, 2026**

This is the authoritative list of unfinished work. Completed ZWO transport
experiments remain in the investigation log, not in this queue.

## Calibration and link acceptance

- [ ] Repeat stationary-field centering with the December 3 paired 1280×960 profile and fresh replies from both axes. In vector mode compare the finite waypoint, encoder trace and camera motion during the approach. Record whether carrying the remaining forward portion of a waypoint reduces tripod shake, and check center error and overshoot. The operator observed smoother motion during the learning probes. The profile was recalled through the live dashboard with tracking off. [Profile evidence](examples/profile-exports/zwo-asi120mm-mini-50mm-1280x960-paired.json)
- [ ] Compare the new staged elevation result against a repeat run at the same field and speed. At 1280×960 two historical elevation probes gave +11.4/−100.7 px over −0.18213° and −8.5/+67.6 px over +0.05371°. The normalized directions agree within one degree while their sensitivities differ by a factor of 2.28. Verify the scale before combining repeated runs. Keep separate directional backlash values.
- [ ] Reproduce the December 3 streetlight centering stall. At about 18:14 Pacific the filtered error was 51.97 px with a 3 px jitter setting and both precision brakes clear. Finite targets continued going out while 21 azimuth and 22 elevation replies over five seconds showed unchanged counts on their respective axes. The optical lock then expired. Compare each requested target with the corresponding encoder position, remaining backlash and next camera sample to establish why motion stopped making progress. Separately record how long the lock survives and how long the centroid stays inside the selected radius. Pi log identifiers are `20261204T014844Z-position-stream-295489` and `vision-audit-20261204T011140Z-7735.jsonl` (UTC).
- [ ] Exercise the companion's direct AUX transport on a physical modern Wi-Fi module. A network-selected scope/profile chooser and runtime transport changes are pending.

## Next tracking milestone

Follow the [vector tracking implementation and acceptance plan](docs/VECTOR-TRACKING-IMPLEMENTATION-PLAN.md).
The finite-vector controller, short-window drift estimate and optical-loss
deadline were deployed to the Pi and verified on December 1. The [two full-resolution traces](docs/evidence/2026-12-01-camera-throughput/README.md) establish a capture-rate baseline and an outstanding diagonal error. Record matched
finite-vector and independent-axis runs, then use the results to tune the
approach. Compare Straight lead and Observed arc on the same physical turn.
Measured waypoint joins, celestial priors and native-rate output
have separate implementation and acceptance steps below.

## Backlash ownership and known-position initialization

The [December 3 baseline and endpoint survey](docs/evidence/2026-12-03-native-backlash/README.md) records the installed AZ 13/13 and EL 17/17 controller values and initial jog observations. A same-feature finite GoTo comparison and power-cycle persistence check remain open.

December 3 investigation. The companion's **Motor control → Controller Angle / Backlash Settings → Telescope controller** already reads positive and negative values for each axis and checks writes by acknowledgement and readback. Its settings tool requires exclusive access. On the installed mount the recorded SkySafari session shows both axes accepting writes, positive readback changing from 0 to 7, and later writes of 21 for azimuth and 28 for elevation. These are historical controller values. [Hardware trace](https://github.com/mjklopfer/celestron-telescope-network-control/blob/main/docs/engineering/2026-11-17-skysafari-aux-observations.md)

Celestron describes extra motor travel on reversal. A manual slew against active tracking can trigger take-up both when the arrow is pressed and when it is released. Compare native jog and the dashboard's finite GoTo separately. Before adjusting anything, read and save all four installed values and the mount tracking state. Repeat the same bounded reversals on a stationary feature at the same slew setting. Record encoder displacement until coherent optical movement, reversal delay, optical jump and settled error. Compare one compensation owner at a time, restore the original settings, and verify all four readbacks. The measured degree values in the paired optical profile are a baseline for this comparison. [Celestron's explanation](https://www.celestron.com/blogs/knowledgebase/controlling-backlash-in-your-mount)

- [ ] Physically validate the new fused live backlash-band estimator. The
  November 30 Rate-6/7 incident showed that the previous implementation could
  treat one large cumulative finite target as if it had consumed the band
  before fresh output-side evidence arrived. The local replacement retains
  separate command-history and encoder-progress fractions, gives encoder travel
  the larger weight, and uses coherent whole-frame translation to confirm that
  motion has reached the optical axis. Acceptance requires positive and negative
  reversals on both axes, truthful `taking-up-slack` / `estimated-at-face` /
  `optically-confirmed` telemetry, bounded behavior when the frame has too
  little texture for phase correlation, and no large blind probe at levels 6–9.

- [ ] Add an **Establish Backlash Position** option to the advanced-operation
  pull-down for application-managed backlash mode. This is a quick
  initialization/check, not a full Learn run: use a short bounded probe to
  confirm encoder onset and the current positive/negative gear face, estimate
  the fractional position inside the known backlash band, and deliberately
  leave each axis at a documented position in that band so the next tracking
  correction starts from a known hysteresis state. Preserve partial phase
  across reversals, braking Stops, deadband pauses and target changes; continue
  observing encoder coast while no new correction is commanded, and do not
  count slack take-up as optical displacement. Mark the phase unknown after an
  unobserved hand-controller move, encoder outage, process restart or telescope
  power cycle instead of restoring a possibly stale gear face.
  Disable or clearly reject this operation when Celestron firmware owns
  backlash compensation so native and application compensation cannot be
  applied together accidentally.
- [ ] Provide a single ownership selector with **Application compensates**, **Telescope compensates**, and **Restore original settings**. Before the first change on a mount, archive all four firmware readbacks with mount identity and time. Preserve that original backup across mode switches. For application ownership, verify four zeros before enabling software take-up. For telescope ownership, suspend software take-up, apply the operator’s four 0–99 values, and read them back. Show partial writes or missing replies explicitly and offer verified restoration.
- [ ] Recheck the expected four values through the Bridge’s existing socket owner on reconnect, following a setting change, and periodically when traffic permits. Record expected/observed values, last successful check time, and a mismatch or unavailable status. Avoid competing clients or silent rewrites. Track mechanical effectiveness separately using optical reversal evidence for the actual command path.
- [ ] Verify power-cycle persistence and rollback on this mount. Compare reversal delay and optical overshoot under native jog and finite GoTo before selecting the default compensation owner.
- [ ] Convert measured optical backlash in degrees to Celestron controller
  units only through a rate-specific empirical calibration. The mount values
  are unitless 0–99 compensation settings, not degrees, and Celestron notes
  that useful values change with slew rate.

## Next release gates

- [x] Expose the existing legacy Bridge heartbeat and position-polling settings in the scope popup. Saving applies through the companion scheduler while both services remain running. The Pi confirmed a 2 s heartbeat and 1 s position polling, then confirmed restoration of its installed defaults.
- [ ] Repeat the streetlight intercept with Precision Track set to 3 px. Success requires the filtered centroid to reach the radial tolerance, stay there through settled jitter, and resume correction for persistent departures. Log signed elevation travel, take-up, reversal brakes, optical error and both reply ages. Green lock alone does not establish convergence.

- [x] Add the **Select telescope** popup and a companion-owned profile store. The dashboard offers discovery, named endpoints and legacy WiFly or direct AUX transport. Both services load the same profile. Each custom profile has separate calibration and dynamic settings.
- [ ] Verify switching and rollback with two physical scopes, including a modern direct AUX module. Validate encoder freshness, correct calibration selection, reconnect after power loss and explicit tracking restart. Multiple independent Bridge instances, richer inactive-scope status and additional transports remain future work.
- [x] Compare outgoing encoder queries with replies around the December 1 outage. The dashboard now coalesces pending reads and backs off independently per silent axis. See the [incident counts](docs/evidence/2026-12-01-bridge-encoder-loss/poll-summary.json).
- [ ] Repeat a long tracking run with the hand controller connected. Compare query counts and last replies against the incident. The cause of hand-controller lockup remains undetermined.

- [ ] Verify camera-mode/FOV profile reuse on every backend. The November 30
  1280x960 ZWO run exposed an automatic fallback to a guessed diagonal mapping
  after the only measured profile had been taken at 640x480; the guessed
  azimuth sign was wrong and high slew levels amplified the error. Live Mode
  now refuses guessed-axis correction and reuses the latest compatible measured
  native-pixel mapping while recording source/current field dimensions. Confirm
  ZWO ROI, CSI sensor modes and representative UVC modes; where a driver uses
  binning/resampling rather than native-pixel crop, expose that geometry and
  transform the matrix explicitly. Never infer pixel scale from width alone.

- [ ] Repeat the [December 2 precision test](artifacts/tracking-tuning/precision-20261202.md) from fresh offsets and both approach directions. Record time to enter the selected ring, fraction inside during the hold, reacquisition and overshoot. Repeat on moving sky targets and with tripod shake filtering enabled before treating this single-field result as general acceptance.
- [ ] Evaluate a buffer-assisted centroid check during slews. The December 3 streetlight run produced 25 identity checks with valid template frames after a single selection. Record the capture sequence gap and innovation for each check. When a raw frame exists between the last trusted observation and the current candidate, test matching the same local patch in that intermediate frame. Keep steering from the newest confirmed frame. Compare time spent reacquiring, wrong-feature acceptance and processing latency against the 0.75 s coast trial.
- [ ] **P0 — validate the now-persistent motor/encoder recovery path under
  sustained tracking.** The November 30 implementation added a Bridge
  supervisor whose TCP 3000 management endpoint remains available while the
  existing AUX relay retries an unavailable telescope in the background. It
  reports Bridge-live separately from upstream connecting/unreachable, carries
  endpoint/error/retry details downstream, and does not expose TCP 2000 until
  upstream plus both encoders are verified. The dashboard now leaves that
  healthy supervisor running instead of restarting it while upstream retries.
  This materially resolves the earlier invisible systemd restart loop, but the
  release gate remains open pending the soak and forced-failure tests below.
  Earlier on November 30 the
  dashboard again accumulated repeated manual reconnects, socket reconnects,
  stale-feedback recoveries and Bridge restarts, then displayed no encoder
  packets while the telescope endpoint was temporarily absent from the LAN.
  Recovery must keep a healthy dashboard-to-Bridge client warm, distinguish
  dashboard-client loss from Bridge-process loss and upstream telescope silence,
  use the companion application's bounded discovery when the module disappears,
  and automatically resume polling when it rejoins. Acceptance requires at least
  a one-hour tracking/encoder soak plus forced client-socket, Bridge-process and
  telescope-network interruptions, with automatic recovery, truthful actionable
  status, preserved target/profile state and no latched motor motion.
  December 2 bench regression covers a TCP peer that acknowledges writes but stops answering both encoder reads, with automatic upstream reconnection. On hardware, record the first failure, endpoint, retry count, both reply ages and whether motion resumed only as intended during the remaining soak.
  Earlier November 30 evidence: after a telescope reset the Bridge management
  endpoint stayed live, reported `192.168.1.231:2000` connecting/refused, then
  the AUX relay re-established itself and both encoder streams became fresh.
  Repeat this without manual Bridge intervention and complete the one-hour soak.
  Preserve the Bridge startup log directory and surface this exact upstream
  state through the dashboard while bounded automatic retries continue.
- [ ] **Block release until Verify/Learn preserves selected geometry at every
  frame edge.** The November 30 physical Verify run drove the point of interest
  to the frame boundary; the visible box then compressed and its reported
  centroid shifted. Preserve the selection-time width/height and continue the
  hidden edges virtually from the opposite visible edge for both threshold and
  feature-ROI tracking. Verify must stop before the target becomes
  unreconstructable, retain the last credible centroid, return toward the
  starting encoder position when feedback is live, and report the exact edge
  condition. Acceptance requires left/right/top/bottom tests plus a physical
  Verify in which neither the box dimensions nor centroid jump at the boundary.
- [ ] **Block release until calibration/Stop cannot strand the dashboard motor
  client.** During the November 30 Verify run the dashboard lost current
  encoder values and entered repeated recovery while the Bridge service cycled
  through inactive/activating states. Correlate dashboard audit events, Bridge
  reports and systemd restarts; distinguish dashboard-client loss, Bridge
  process loss and silent telescope upstream. Automatic recovery must reconnect
  the dashboard client first, escalate once to Bridge restart if necessary,
  preserve the selected target/partial mapping, and either restore both fresh
  encoder streams or present one specific user action. It must not sit in an
  indefinite generic Recovering/Pending state or enter a restart loop.
- [ ] Integrate the companion application's existing bounded module discovery
  into telescope-link recovery. The November 30 incident produced TCP timeout
  and `ARP INCOMPLETE` for `192.168.1.231`, then the module rejoined at that same
  address without a physical reset and discovery verified both motors. Report
  this first as **temporarily unreachable**, keep bounded Bridge/discovery
  retries running, and escalate to power/Wi-Fi guidance only after the recovery
  window expires. Do not build another scanner in this repository.

- [ ] Tune the live centering controller against the physically verified
  November 30 baseline: the corrected measured 2x2 mapping now converges on the
  selected target in the proper direction, but it overshoots and applies one
  or more corrective reversals near center. Preserve the measured matrix signs
  and current working profile while separately evaluating proportional lead,
  derivative braking/damping, near-center slew reduction, correction deadband,
  and application-managed backlash take-up. Record settling time, peak
  overshoot, reversal count and steady-state pixel error; retain the current
  values automatically when a candidate does not improve the closeout score.
  A November 30 follow-up also exposed a sub-threshold finite-target stall:
  an old engaged-face flag let the low-level tolerance call an approximately
  `0.0188°` target confirmed even though the encoder did not move. The deployed
  fix accumulates targets until the current correction produces fresh encoder
  motion, then rebases from feedback. The follow-up showed Candidate B can still
  plateau when its *complete proportional destination* is only about `0.034°`,
  while Candidate C at gain `0.50` moves through that threshold but overshoots
  and returns across the aim point. Preserve both traces as system-identification
  evidence. Implement the hybrid low-native-rate closeout rather than continuing
  to trade a stuck GOTO target against an overshooting one.
  A first capture-brake containment is now unit-tested and deployed: each
  calibrated axis holds inside a 20-pixel-equivalent radius and resumes only
  beyond 30 pixels. This directly targets the observed extra final AZ/EL step,
  but still needs physical acceptance after the telescope resumes AUX replies.
  It is containment, not the completed hybrid controller.
  Reproduced again in the November 30 **Encoder following error** plot: one
  axis accumulated a smooth ramp, crossed the requested point with a sharp
  braking reversal, overshot in the opposite direction, and then stopped with
  a nonzero residual; the other axis showed repeated short reversal teeth
  before flattening with its own offset. Treat this as a closed-loop response
  defect, not graph noise. Acceptance requires bounded peak overshoot, no more
  than one deliberate braking reversal per intercept, convergence into the
  configured deadband, and near-zero steady residual without backlash chatter.
  Proposed implementation and operator workflow:
  1. Add **Tune Tracking Response** to the advanced-operation pull-down. Require
     a live target, fresh encoders and a valid measured/provisional 2x2 mapping;
     tuning may read the mapping but must never change its vectors or signs.
  2. Save an immutable baseline snapshot containing the mapping/profile ID,
     camera orientation, controller terms, directional backlash state, target
     location and starting encoders. Provide **Abort Tuning** at every stage;
     Abort sends Stop and restores the baseline controller values.
  3. Run a short baseline centering response from a bounded pixel offset. Log
     time-series pixel error, encoder motion, requested/achieved target rate,
     backlash phase and every direction reversal. Do not synchronously gate
     motor dispatch on encoder polling.
  4. Implement a hybrid approach controller. The present optical path sends
     finite encoder targets (fast GoTo, plus slow GoTo on the precision final approach). Shortening the target increment
     bounds travel but does **not** directly reduce the velocity selected by
     the mount. Use bounded finite targets only outside a configurable
     approach zone. Inside that zone, switch to closed-loop native rate
     commands (`0x24/0x25`) and select progressively lower Celestron slew
     levels as pixel/encoder error falls. Stop and reevaluate each axis at the
     normal asynchronous control cadence; never wait synchronously for an
     encoder reply before dispatching the other axis. Add hysteresis between
     rate bands so jitter cannot chatter between adjacent rates; retain the
     capture brake as a final Stop/settle guard.
  5. Adjust derivative braking/damping to step down or Stop the native rate
     before crossing the aim point. Then tune the deadband just above observed
     stationary centroid jitter so vibration does not cause repeated
     reversals. Keep the target lock/exposure frozen during each comparable
     trial. Treat rate 1–9 as discrete implementation choices, not a promise of
     an exact angular velocity; record the observed rate for the active mount.
  6. Treat a reversal as two separate effects: controller overshoot and
     mechanical slack take-up. Use the tracked backlash-band position to issue
     only the remaining take-up, then resume the rate-tapered optical
     correction. Never alter the 2x2 matrix to compensate for backlash or a
     delayed encoder reply.
  7. Score every candidate against the baseline using peak pixel overshoot,
     settling time inside the deadband, correction/reversal count,
     steady-state RMS error, target-loss events and encoder/Bridge dropouts.
     Reject and roll back candidates that lose the target, exceed the bounded
     move, worsen the score or lack enough valid samples.
  8. Present the old and proposed values plus measured score changes. Allow
     **Keep Improved Values**, **Restore Baseline**, or another bounded trial.
     Save accepted tuning with the camera/mapping profile and provenance; do
     not silently make it a universal setting for another camera orientation,
     optical train or mount load.
  9. Finish with a longer Verify Tracking Response run using small offsets in
     several image directions. Mark tuning verified only when it converges
     without a matrix-sign change and improves or matches the baseline across
     all valid directions. Keep automatic tuning experimental until physically
     validated on both slow terrestrial and moving astronomical targets.
  10. Distinguish static jitter from coherent target drift automatically.
  A November 30 live test exposed a separate high-rate interpretation defect:
  selecting Celestron reference level 6 (`~0.272°/s`) or 7 (`~1.01°/s`)
  allowed that ceiling to become an oversized finite-target advance and the
  selected feature ran away. The local correction now treats the selection as
  a velocity ceiling only: a new correction begins from a level-5 baseline,
  approaches the requested ceiling over roughly 0.75 seconds only while
  substantial mapped error persists, limits
  catch-up after delayed camera frames, derives braking speed from remaining
  distance, and cancels the previous finite target on a reversal or live rate
  change. Unit coverage proves level 7 no longer becomes a one-cycle `~0.253°`
  target at a 4 Hz dispatcher. Physical Rate-6/7 moving-target acceptance is
  still required before calling the high-rate path complete. A subsequent
  field-of-view guard converts each proposed mount increment back through the
  active mapping. For a stationary feature it allows 35% of the residual
  error, with a 3-pixel floor and 80-pixel ceiling. The local vector build
  includes the supported one-period drift in this allowance while retaining
  the same ceiling. This preserves
  repeated Rate-8/9 pulses for sustained large error while preventing one
  high-rate dispatch from consuming the whole visible intercept. Physically
  validate all four high levels against stationary and moving targets and tune
  the pixel fraction/cap from recorded settling data rather than assuming the
  initial values are universal.
      Static residuals should remain held inside the capture radius. Consistent
      multi-frame motion should establish an observed mount-space velocity
      vector and keep a low baseline rate active, with optical error trimming
      that rate. Do not wait for a slowly moving Moon/star/planet/aircraft to
      leave the release radius and then jump toward it. Blend successive short
      AZ/EL moves as credible observations change the direction of travel.
- [ ] Physically validate **Independent Axis Candidate B - Dominant First**.
  The implementation is complete and deployed: it compares calibrated
  azimuth/elevation error in mount degrees, begins with the larger-error axis,
  holds that choice until the other error exceeds it by a configurable
  hysteresis ratio, and scales the secondary correction independently. The
  initial experimental profile uses ratio `1.15` and secondary scale `0.0`.
  Confirm acquisition time, axis-switch count, overshoot and target retention
  against Candidate A. This is an optional independent-axis acquisition mode,
  not a substitute for the coordinated-vector controller described below.
- [x] Prevent Dynamic Tracking profile/travel-bound loading from invalidating
  the measured 2x2 camera-to-mount matrix. The old travel-envelope setter
  incorrectly discarded a valid matrix, causing TRACK to create and globally
  reverse a provisional diagonal mapping. The setter now rebases only the
  encoder travel origin and preserves the matrix exactly. Regression coverage
  loads a complete Dynamic Tracking profile and asserts that the measured
  matrix is unchanged. Pi verification confirmed Candidate B retains the saved
  positive elevation row while tracking remains OFF.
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
- [ ] Check whether target-lock exposure-freeze **timeout** causes the reported ZWO white flash. On a steady scene, timestamp the timeout and exact restored AE/AGC mode, exposure and gain. Match these to consecutive raw frame IDs, mean brightness, saturated-pixel fraction and any centroid jump. Compare expiry into automatic and manual modes with a run that stays frozen. Record whether the preview or tracker accepts the transient and whether the target lock survives. The target-lock release audit now identifies timed expiry, grace expiry, explicit clear and disable. Existing evidence ties a previous flash to a camera control transition; the timeout trigger for this occurrence still needs confirmation.
  - Pi audit `vision-audit-20261204T011140Z-7735.jsonl`: the system applied automatic integrate mode at 05:15:58.368 UTC on December 4. At 05:15:58.955 UTC the filter rejected a frame with mean 255 and 100% saturation; the previous mean was 75.489. The control event records system origin without the specific restore reason.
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
- [x] Profile the serial frame loop and compare buffered acquisition on the Pi.
  Full-resolution locked processing went from about 1.5 FPS in the original
  live build to a median 8.47 FPS on the revised 30-second run, with raw
  acquisition at 13.99 FPS. Continue with matched-target A/B tests and the
  640×480 soak. [Measurement conditions and samples](docs/evidence/2026-12-01-camera-throughput/README.md)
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

- [ ] Replace the combined camera auto-control presentation with a
  capability-driven exposure/gain state model. Where the selected driver
  supports it, expose independent **Auto/Lock exposure** and **Auto/Lock gain**
  controls, retain each last manual value, show the current camera-reported
  value while automatic control is active, and make unsupported combinations
  explicit rather than simulating hardware independence. Preserve the existing
  working modes as named presets: fully automatic AE/AGC, lock both at current
  values, and lock gain while software adjusts exposure. Add an exposure-only
  lock with automatic gain only when the camera/SDK can provide it reliably.
  A target-lock or learning freeze must snapshot and restore the exact prior
  exposure/gain state, not collapse it into a single Boolean.
- [ ] Persist the selected camera exposure strategy and applicable manual/lock
  state per camera profile. The Apply action is verified to change the running
  ZWO session, but the November 30 dashboard service restart restored the
  default `integrate` strategy until `frame-rate` was applied again. Startup
  must restore the last valid strategy only for the same camera identity and
  clamp it to that backend's currently reported capabilities and limits.
- [x] Replace the Camera Capture Lab AVI writer with a separate bounded FFmpeg recorder and verify decoded output on Buster.
- [x] Add independent secondary camera workers and lossless sequential recording from the existing primary or secondary ring. Slow recorder clients report gaps.
- [x] Decouple the selected camera from processing. ZWO ASI, Picamera2/CSI,
  legacy Picamera and V4L2 use a configurable acquisition ring (16 frames by default). Preview encodes
  the newest processed frame on demand outside the tracking loop. The API reports
  raw acquisition FPS, processed FPS, preview JPEG FPS, skipped input frames and
  age at publication. Full-resolution ZWO hardware was tested on December 1.
- [x] Exercise legacy CSI and its V4L2 path alongside full-resolution ZWO on Buster. A remote recorder decoded frames from both camera roles.
- [ ] Test Picamera2 and a physical USB webcam, unplug/reconnect a secondary camera during tracking, and measure sustained full-rate recording over the LAN. A full-resolution local reader kept up in a short test. The Windows LAN reader skipped frames. Compare local FFmpeg compression against network capacity.

- [ ] Diagnose the December 1 diagonal intercept that stayed roughly 80 px off
  center with confirmed finite targets. Compare camera-to-encoder timing, gear
  engagement and commanded steps with image displacement. Repeat along both
  calibrated mount axes before introducing per-axis braking limits.
  Acceptance on Configuration B at 640x480: ZWO exposure remains at or below
  the selected frame budget (33.39 ms for 29.95 FPS), acquisition approaches
  the already demonstrated isolated SDK rate, tracking sustains at least
  20 FPS without an increasing queue, and preview load does not reduce native
  acquisition FPS. Apply the same contract and telemetry to every backend even
  when its hardware-native maximum is lower.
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
  **Current behavior and verified building blocks:**
  - The live loop continuously converts current pixel error through the measured
    2x2 camera-to-mount mapping. It normally updates at the conservative 4 Hz
    dispatch rate; it does not intentionally wait for a large error before
    calculating another correction.
  - Balanced response, prediction look-ahead, proportional correction,
    derivative braking, near-center taper, acceleration/deceleration scale,
    center deadband, vibration filtering, directional-backlash state and bounded
    lost-lock coast exist. These reduce overshoot and blind hunting but are still
    experimental on real celestial targets.
  - The current correction output is a series of bounded finite encoder-position
    targets. It is an optical error follower, not a sidereal, lunar, solar or
    planetary rate generator. Mechanical backlash and the minimum useful mount
    step can therefore still produce visible drift/correct/brake cycles.
  - Initial slow-object trajectory estimation exists in the controller, and
    bounded predictive coast exists for brief optical loss, but neither is a
    complete user-selectable celestial tracking model.

  **Desired operator behavior:**
  - Keep **Motion Coordination** separate from **Tracking Behavior**:
    - **Axis-isolated / legacy test:** deliberately command only azimuth or only
      elevation. Preserve this for mapping, backlash measurement, manual
      diagnostics and comparison with historical behavior. It should eventually
      live under Test/Diagnostics rather than appear to be the normal tracker.
      The UI must name the active axis and make clear that diagonal target motion
      cannot be followed smoothly in this mode.
    - **Coordinated vector — default for tracking:** calculate one AZ/EL vector,
      preserve its component ratio, and command both axes within the same
      scheduler cycle. Native rate commands are serialized on the AUX wire, so
      "together" means back-to-back/interleaved without waiting for encoder
      confirmation—not electrically simultaneous packets. The controller must
      use common ramp/taper timing so the physical result approximates one smooth
      vector rather than alternating large single-axis corrections.
  - When Coordinated vector is selected, expose an advanced **Vector Output
    Method** setting. Keep high-level Tracking Behavior independent from the
    low-level command transport:
    1. **Finite-position vector — current/fallback:** scale the complete vector to
       the per-cycle correction limit and send both absolute encoder targets
       back-to-back. This is bounded and avoids a continuously latched rate, but
       each motor chooses its own internal position profile, so simultaneous
       physical arrival is not guaranteed.
    2. **Continuous native-rate vector — experimental:** convert vector magnitude
       and direction to coordinated AZ/EL rate requests. Preserve the component
       ratio as closely as the mount permits, renew the command through a Bridge
       dead-man lease, and issue both-axis Stop on lease expiry. This is the
       preferred steady-tracking implementation after physical validation.
    3. **Hybrid automatic — intended production default after validation:** use
       bounded finite-position vectors for gross acquisition or large errors,
       transition with hysteresis to continuous native-rate vectors inside a
       configurable approach zone, and return to finite acquisition only after a
       larger exit threshold. Preserve the baseline vector through the handoff so
       it does not Stop and restart at the method boundary.
  - Advanced coordinated-vector settings should include dispatch rate; maximum
    AZ-to-EL packet skew; fixed versus alternating first-axis order; common
    acceleration, deceleration and jerk limits; approach/exit thresholds; rate
    quantization or minimum useful per-axis rate; vector-ratio tolerance; arrival
    skew tolerance; and fallback policy. Defaults should be conservative, and
    normal users should need to select only Tracking Behavior.
  - "Interleaved" has a precise meaning: both commands are calculated from the
    same timestamped vector and transmitted in one scheduler cycle. Alternate
    which axis packet is sent first on successive cycles, or prove fixed packet
    skew is negligible, so the same axis is not systematically late. Encoder
    requests run independently and never gate the second axis command. Do not
    implement a vector by finishing one axis and catching up with the other.
  - If native rate resolution cannot represent a small vector component,
    evaluate bounded pulse-density/time-proportioning across scheduler cycles or
    hold that component inside its deadband. Any modulation must preserve average
    vector direction, avoid backlash chatter, respect the dead-man lease and be
    explicit in telemetry; never silently round a small axis to a large minimum
    rate.
  - Evaluate these established coordinated-motion strategies independently and
    select the simplest one that passes physical tests; do not combine every
    technique into one opaque controller:
    - **Normalized vector decomposition:** calculate a scalar vector speed, then
      assign AZ/EL rates from the normalized component ratio. This is the basic
      continuous-vector implementation when both requested rates are directly
      representable.
    - **Coordinated time-to-go:** compute a common arrival time and choose each
      axis rate so both components finish together. Recompute on fresh optical
      residuals without restarting the complete move every frame.
    - **Trapezoidal or S-curve common profile:** apply one shared progress/ramp
      variable to both axes. Trapezoidal acceleration is simpler; S-curve jerk
      limiting may reduce tripod shake and image-lock loss during transitions.
    - **Digital differential analyzer / pulse-density modulation:** when native
      rates are discrete, maintain an error accumulator and schedule the smaller
      axis on the appropriate fraction of control cycles, analogous to drawing a
      straight line with discrete steps. Bias/alternate packet order so serialized
      AUX transmission does not consistently delay the same axis.
    - **Cross-track-error correction:** evaluate deviation perpendicular to the
      desired image/mount vector, not only independent AZ and EL endpoint errors.
      Correct cross-track error without unnecessarily changing along-track speed.
    - **Velocity feed-forward plus bounded feedback:** use the observed-object or
      celestial baseline vector as feed-forward, then apply proportional/
      derivative optical residual correction. Keep derivative braking from
      canceling the valid along-track baseline at intercept.
    - **Gain scheduling:** use different bounded gains/rate bands for gross
      acquisition, approach and steady tracking, with hysteresis between states.
      Avoid rapid method/rate chatter around thresholds.
    - **Backlash-phase-aware vector control:** maintain each axis's estimated gear
      face/slack position and compensate only the remaining reversal slack before
      resuming its vector component. Do not distort the 2x2 mapping to hide
      backlash.
    - **Latency compensation:** estimate capture, processing, Bridge and mount
      delay and apply a separately bounded look-ahead. Keep this distinct from
      the baseline moving-object/celestial vector and expose the estimate.
  - Compare candidate methods using the same recorded/synthetic trajectories.
    Prefer the method with lower RMS/cross-track error, overshoot, arrival skew,
    reversal count and image shake while retaining immediate Stop, predictable
    fallback and understandable telemetry. CPU complexity alone is not a benefit.
  - Within **Coordinated vector**, add a clear **Tracking Behavior** selector
    with three primary modes:
    1. **Direct optical correction — shortest vector:** no persistent baseline.
       On every credible frame, calculate the current feature-to-aim-point error,
       convert it through the 2x2 mapping, and command the most direct coordinated
       AZ/EL vector toward the aim point. "Direct" does not mean one axis at a
       time or unbounded motion: both axes preserve the vector ratio and still
       obey the selected rate cap, approach taper, acceleration/deceleration
       ramp, deadband, backlash state, travel boundary and Stop authority. This
       is the former Optical-only concept renamed to describe its behavior.
    2. **Observed moving-object vector:** estimate recent credible direction and
       speed, continue that short-horizon vector as the baseline, and add the
       direct optical error only as a bounded residual correction. This reduces
       lag, catch-up bursts and overshoot for aircraft, satellites, rockets and
       other distant objects with useful short-term directional continuity.
       The local finite-position controller now uses a two-interval speed
       estimate, heading agreement, and a centroid continuity check in default
       vector mode. Regression tests cover a drifting feature, mount-induced
       image motion, a turn, a false jump and timed reacquisition. Compare
       capture time and settled error against independent-axis mode on the
       physical mount, recording actual frame cadence, encoder ages, gear
       reversals and lock rejections. Check low-light cadence and fast turns
       where the feature moves farther than the association gate between frames.
       Record true feature positions during tripod shake, brief occultations
       and look-alike crossings. Use the logged jump distances and scene-shift
       agreement to compare false selections against missed reacquisitions at
       each camera scale before changing default tolerances.
       Long-window sub-jitter drift estimation and celestial arc fitting
       remain open.
    3. **Celestial-guided vector:** choose Stellar/sidereal, Lunar, Solar, or a
       named planet. Support a learned local arc when the observer's site,
       absolute time or mount alignment is unknown. The operator's selection
       supplies a prior for smooth apparent sky drift. For a star, expect
       sidereal motion; for the Moon, Sun or a planet, allow drift relative
       to that background. Learn the local tangent, speed and curvature from
       observations. Object identity alone does not specify their AZ/EL values.
       With sufficient site, time, pointing and object information, also
       support an ephemeris-derived baseline.
       Never infer the Sun or another celestial object from imagery alone. Solar
       selection must carry an explicit eye/equipment warning; this software
       cannot make unfiltered solar viewing safe.
  - Put **Motion Coordination**, **Vector Output Method**, **Tracking
    Behavior**, and the optional straight-vector/curved-arc model inside the
    existing **Dynamic Tracking Parameters** menu. Motion Coordination is
    available. Straight lead and Observed arc are selectable in Tracking method and precision. Separate output and celestial behavior selectors remain open.
    As each becomes available,
    include them in Dynamic Tracking named-profile save/load data, status
    telemetry and audit logs so a recalled profile states exactly which motion
    architecture produced its commands.
  - Present the active behavior, baseline source, confidence and commanded vector
    plus the Motion Coordination mode in the main tracking status. Changing
    either setting while motion is active must
    blend or Stop/re-arm explicitly; it must never silently retain an incompatible
    baseline from the previous mode.
  - Treat **Observed moving-object vector** and the celestial modes as
    two sources for the same coordinated AZ/EL baseline vector. Moving-object
    mode derives direction and rate from recent accepted optical motion.
    Celestial mode takes the local tangent from the observed arc or the
    ephemeris. Both then add only a bounded optical residual correction
    and send one coordinated two-axis command vector.
  - Moving-object vector mode uses past credible direction and speed to bias the
    near future. Most distant aircraft, satellites, rockets and other moving
    objects retain useful short-term directional continuity, so the controller
    should keep advancing the recent vector instead of waiting for image error,
    stopping, and rushing to catch up. Estimate the vector with a robust
    time-window fit or filtered velocity average, propagate it with a bounded
    constant-velocity horizon, and update direction/magnitude gradually from new
    credible samples. This **is** short-horizon prediction from observed motion;
    it is not an unlimited trajectory extrapolation, acceleration model, object
    classifier, or assumption that the path cannot change.
  - Use short, coordinated linear AZ/EL segments for smooth paths, including
    curves. Carry the commanded velocity across segment boundaries and turn
    it progressively within the mount's acceleration limits. Choose segment
    length for the actual update cadence and acceptable image-space path error.
    Check measured speed through the joins as well as the shape on screen.
  - An optional **observed curved-path / arc model** can refine the expected
    direction when the target follows a sustained turn. For that extension, fit a bounded
    local circular arc or constant-turn-rate model, then command the tangent to
    that path rather than repeatedly aiming at isolated segment endpoints. Use
    a robust fit and compare it with the straight-vector residual; keep the
    simpler straight vector unless the arc materially improves cross-track
    error. Bound curvature, angular rate, look-ahead distance and confidence so
    jitter or a lock jump cannot create a false turn. Fall back immediately to
    the short-vector mode when support drops below the required sample count.
    This spatial path arc is distinct from the controller's S-curve acceleration
    ramp, which only smooths motor speed along whatever path was selected.
  - Carry speed through intermediate waypoints. Use a common path-speed
    schedule for both axes. A tangent line-to-arc transition should retain
    speed when both axes can sustain it. If curvature or an axis limit requires
    a lower speed, start slowing before the transition. Brake to rest at a
    stationary destination. For a moving target, match its apparent angular
    velocity at intercept and continue tracking.
  - During acquisition, use the mount's current motion and the target's
    estimated sky motion to choose the approach. Estimate sky motion from
    credible centroid samples together with time-aligned, mapped mount motion:
    a centered feature can be moving across the sky while its image stays still.
    Blend out the closing velocity as the image error shrinks. A side-on
    approach can curve into the direction of travel; a mount already moving
    along that direction can close the gap on a straight path. Favor a short
    approach that retains the feature in view. Reduce the moving-target bias
    smoothly when estimated drift is small relative to measurement uncertainty.
  - Exercise acquisition from behind, from the side, and with the mount
    initially moving the opposite way. Include stationary and slowly drifting
    controls. Count acquisition as settled only while both centroid error
    and residual image velocity stay inside the test tolerances for a dwell
    interval. Record time to settle, field-of-view losses and any extra
    reversals after the first aim-point crossing.
  - Compare the planner and independent-axis fallback on the same synthetic
    straight line, constant-speed arc, and tangent line-to-arc trajectory.
    Keep the reference path and timestamps independent of the tracker. Record
    cross-track error, along-track lag, and variation in measured path speed
    at waypoint boundaries. Repeat with mount feedback and optical measurements
    to distinguish smooth commands from smooth telescope travel.
  - Use vector confidence and age to limit that bias. Reduce the horizon or blend
    toward Direct optical correction when recent samples curve, accelerate, disagree,
    become noisy, or approach the frame boundary. A credible new direction must
    transition smoothly rather than causing an immediate reversal. Expired or
    low-confidence history must never keep moving the telescope indefinitely.
  - Fit the observed celestial path in a local mount-relative frame using
    elapsed frame times, credible centroids and synchronized encoder motion
    through the measured mapping. Start with the measured tangent. Give
    curvature weight once it improves prediction on subsequent samples over
    a straight tangent by more than the measured jitter. Use its changing
    tangent for short, blended AZ/EL commands. Refine the fit while locked.
    Report the baseline source (observed tangent, observed arc or ephemeris)
    and confidence. For an ephemeris, compute the local rate using the
    observing site, absolute time, mount pointing and object identity. Start the
    baseline only after the user deliberately enables tracking. The image loop
    then supplies small residual corrections instead of repeatedly creating the
    entire motion from accumulated pixel error.
  - For an unidentified slow object, extend the estimator with a longer
    observation window and compare its residuals with measured static jitter.
    An optional pre-motion measurement can show confidence and proposed axis
    rates before Start Tracking. The normal observed-motion behavior should
    acquire its estimate during tracking without a separate approval or wait.
  - When optical lock is credible, blend the measured residual smoothly into the
    baseline. Reject one-frame jumps and implausible accelerations/reversals. If
    lock is lost, continue only the last credible baseline for the configured
    recovery interval under the selected loss policy. Show the predicted box
    as Reacquiring. At the deadline clear the box and selection, stop optical
    output and keep the Bridge warm. Only a confirmed return before expiry may
    resume automatically. Blend that return over bounded corrections.

  **Controller work still required:**
  - Separate `baseline_rate`, `optical_residual`, `backlash_takeup`, and final
    `commanded_rate` in code and telemetry. Do not mix a celestial baseline with
    target-loss prediction or encoder-loss continuity; they are different state
    machines with different time limits.
  - Implement true continuous/native Celestron rate-band output with a renewable
    dead-man lease in the Bridge. The current finite-position fallback remains
    available until native rate control and Stop/lease behavior pass physical
    tests.
  - Add bounded blending, acceleration and jerk limits so changing optical error
    cannot abruptly replace the baseline rate. Derivative braking should reduce
    only the residual closing component; it must not unnecessarily cancel the
    expected celestial motion at intercept.
  - Separate **controller latency look-ahead** from **moving-object vector
    prediction** in both code and UI. Latency look-ahead offsets a command to
    compensate for capture/processing/mount delay. Moving-object prediction
    continuously advances the baseline using the recently measured two-axis
    velocity and its own confidence/age limit. Turning latency compensation OFF
    must not disable an explicitly selected Observed moving-object or
    Celestial-guided baseline. Conversely, choosing Direct optical correction
    must immediately retire the old persistent baseline vector.
  - Add a vector-validity state machine: `LEARNING`, `READY`, `ACTIVE`,
    `QUESTIONABLE`, `COASTING`, and `EXPIRED`. Update the moving-object vector only from
    credible locked samples; reject feature jumps, frame-edge geometry failure,
    exposure transients and mount-shake intervals. If new measurements disagree
    persistently, reduce confidence and blend toward the new vector rather than
    abruptly reversing both motors. If velocity confidence expires while the
    same optical feature is still credible, use direct correction. Optical
    identity expiry ends the run and requires manual reselection.
  - Track positive/negative backlash position separately for each axis. A
    baseline that keeps an axis loaded in one direction should not repeatedly
    pay the full reversal take-up. If a genuine reversal is required, command
    only the estimated remaining slack before resuming smooth residual guidance.
  - Define behavior near the Alt-Az zenith keyhole, where smooth apparent motion
    may require an impractically large azimuth rate. Report the condition and
    degrade or Stop explicitly rather than allowing a violent correction.
  - Save motion-model preferences with the camera/mapping profile. Reinitialize
    the observed fit for each new target. Refresh site, time, pointing and
    object inputs for each ephemeris session.

  **Required telemetry and acceptance:**
  - Replay a curved celestial path using only elapsed time, mount-relative
    encoders and a selected feature. Withhold site, UTC and sky alignment.
    Compare next-position prediction and tracking RMS against a tangent-only
    baseline. Include a nearly straight segment with jitter, where estimated
    curvature should carry little weight, and a centered moving target, where
    encoder motion should sustain the learned drift.
  - Display baseline AZ/EL rate, optical residual, final commanded AZ/EL rate,
    measured encoder rate, pixel error, confidence, coast age, backlash phase,
    dispatch timing, Motion Coordination, Tracking Behavior, Vector Output
    Method, per-axis packet timestamps/skew, first-axis order, requested versus
    achieved vector angle/magnitude, native-rate quantization, method-transition
    count and arrival skew.
  - Test synthetic sidereal/lunar/solar/planetary rates first, including injected
    jitter, brief loss, false feature jumps and reversals. Compare RMS pixel error,
    peak error, settling time, rate smoothness, reversal count and target loss
    against Direct optical correction.
  - Include synthetic straight-line Moving-object vector tests with constant
    speed, diagonal motion, unequal AZ/EL components, mild noise, a short optical
    dropout, a real direction change and a false lock jump. The retained vector
    must reduce catch-up corrections without continuing indefinitely after its
    confidence/lease expires or treating the false jump as a new velocity.
  - Complete physical terrestrial and below-70-degree celestial runs. Acceptance
    requires sustained smooth tracking without large catch-up moves, uncontrolled
    reversals, loss of Stop authority, encoder-gated dispatch or Bridge dropouts.
    During a short optical dropout, permit the selected coast behavior only
    within the recovery window. Confirm that even a valid celestial fit cannot
    restart the run after the optical identity deadline.
- [ ] Add durable Dynamic Tracking run capture and a first-pass parameter
  estimator. The current browser graph histories disappear on reload, the live
  `/api/status` and `/ws` payloads expose only the latest sample, and the existing
  CSV omits synchronized encoder error, dispatched commands, backlash phase and
  controller settings. Implement the rolling buffer, CSV/JSON download API,
  deterministic offline analyzer, candidate-profile comparison and bounded A/B
  validation specified in
  [Dynamic Tracking System Identification](docs/DYNAMIC-TRACKING-SYSTEM-IDENTIFICATION.md).
  Start with deadband/noise, delay, local axis gain, approach taper, braking and
  directional backlash estimates. Never silently apply an estimate; display its
  evidence/confidence, require operator confirmation and retain automatic
  rollback to the previous named profile.
- [x] Default Live and Test optical corrections to coordinated finite-position
  vectors. The controller brakes on radial closing speed and uses one image
  capture radius for both axes. Dynamic Tracking Parameters exposes the legacy
  independent-axis fallback. Bench coverage includes a shallow diagonal.
- [ ] Validate the finite-vector path on the mount and implement coordinated
  native-rate motion for sustained tracking. Preserve the correction as one vector:
  scale both components by the same factor, dispatch both axes back-to-back
  without synchronous encoder gating, and ramp both together so the shorter
  axis does not complete while the longer axis repeatedly catches up. The
  current finite-target path already vector-scales the two components and sends
  changed axis targets consecutively, but the mount independently chooses each
  axis's internal position profile and therefore does not guarantee simultaneous
  arrival. Add a native-rate coordinated mode that selects per-axis rates from
  the vector ratio, applies a common acceleration/deceleration envelope, tapers
  both components near intercept, and preserves the baseline celestial motion
  while optical feedback supplies only residual corrections. Fall back to the
  current bounded finite-vector path when native rate control is unavailable.
  The baseline vector source is independent of this actuator layer: it can be
  the retained Observed moving-object vector, a Celestial-guided object vector,
  or the instantaneous shortest error vector from Direct optical correction.
  The actuator must consume all three identically and
  preserve the AZ/EL ratio rather than choosing an axis-first sequence.
  Report commanded and measured rate for both axes, cross-track error, arrival
  skew and reversal count. Acceptance requires diagonal and strongly unequal
  axis moves without azimuth-then-elevation stair-stepping, target loss, or
  synchronous encoder waits.
  - December 3 rate-9 baseline, 16:25:05 PST, ZWO at 1280×960 and 15 FPS,
    Precision Track at 3 px. The first AZ/EL endpoint went out together 0.39 s
    after selection. Encoder changes of at least 0.002° first appeared at
    1.60 s on AZ and 2.48 s on EL. There were 11 optical recovery starts in
    15 s and one Stop burst at selection. Encoder samples can lag physical
    motion. Repeat a comparable diagonal after the image-distance slow-GoTo
    gate and feedback-paced backlash increment change. Compare command-to-first
    motion, axis onset separation, optical cross-track error and final overshoot.
    Use a hand-controller slew between the same two field points as the physical
    reference. Record frame timestamps and both encoder positions during each run.
    Compare optical speed through the turn and intervals in which only one axis
    advances. The hand controller's internal scheduling has not been established.
    - A subsequent rate-3 selection produced 303 target batches in 123.8 s, with
      14 optical reacquisitions, zero Stop bursts and zero stale-feedback events.
      The two axes appeared in 237 and 256 batches respectively. In another
      selection 17 of 87 batches were sent with an encoder read outstanding.
      Repeat the comparison with vector-based change detection and dispatch on
      the first eligible cycle. Match the initial offset and slew ceiling.
  Preserve **Axis-isolated / legacy test** as an explicit diagnostic alternative,
  not an automatic fallback. If coordinated vector operation cannot be supported,
  report that limitation and require an operator choice rather than silently
  reverting to alternating one-axis tracking.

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

- [x] Replace automatic whole-matrix reversal and the later latched Divergence
  Stop with a **diagnostic-only divergence flag**. Error growth is ambiguous for
  a moving object: it can mean an incorrect mapping, but it can also mean the
  target is simply outrunning the current correction. The monitor still records
  the 25% growth / encoder-motion evidence in API telemetry and the audit log,
  preserves the measured/provisional 2x2 matrix and clears the flag on the next
  deliberate tracking restart. It does not freeze motion, clear finite targets,
  suppress later optical commands, change the tracking pilot or display an
  operator warning. Explicit Stop Tracking and Emergency Stop are unchanged.
  Correctly directed aim-point crossings remain separately recorded as
  `overshoot-observed` for controller analysis.
- [x] Add live camera-rate diagnostics to the dashboard: actual FPS and frame
  interval, requested FPS and frame budget, current exposure duration,
  integrated capture/processing cycle time and an evidence-based preliminary
  limiter classification. This is diagnostic wording, not a root-cause claim.
- [x] Persist and automatically restore the selected Dynamic Tracking profile
  at dashboard startup. This closes the November 30 failure where a service
  restart retained the saved Candidate profiles but silently ran the aggressive
  default response until the operator manually loaded Candidate B again.
- [x] Use fresh per-correction encoder motion to prevent both finite-target
  stall and wind-up. An old `engaged` flag is not enough: the native controller
  can accept a sub-threshold target without moving. Each axis now accumulates
  bounded target advance until its encoder changes measurably, then rebases from
  that feedback. A reversal again accumulates only until the new face moves.
  Physical convergence acceptance remains in the open controller-tuning gate.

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
  the telescope-link recovery requirement; tracking now uses distinct **SELECT
  TARGET FIRST**, **START TRACKING**, **STOP TRACKING**, and **CLEAR TARGET**
  actions rather than a broken mobile rocker label.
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
  Bridge, dashboard-socket and upstream-feedback state. A November 30 forced
  client-socket reset also verified the complementary healthy-upstream case:
  fresh Bridge-cached encoders trigger immediate client-only recovery, restore
  live feedback in about three seconds and do not restart the Bridge.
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
- [ ] Build Python 3.10 side-by-side on the Buster Pi 3B+, create a private venv
  for this application, migrate only the dashboard/Bridge application services,
  and run the complete regression, boot recovery, ZWO, MMAL and bounded-motion
  tests. Do not replace Buster's system Python 3.7. The hardware/backend path is
  tested; the supported Python 3.10 Buster runtime remains pending validation.
- [ ] Add an optional camera guide-port correction backend for cameras that
  actually expose an ST-4-compatible guide output, including applicable ZWO
  models. This backend sends only bounded N/S/E/W tracking-correction pulses;
  it does not provide GoTo, manual slewing, encoder feedback, or replace the
  Celestron AUX/Wi-Fi control path. Enumerate the capability from the selected
  camera/driver and hide or disable it when unavailable. Define it as **ST-4 /
  firmware-managed correction**: the dashboard emits
  only correction pulses while Celestron firmware remains authoritative for
  motor timing, native tracking and anti-backlash across the hand controller
  and every other motion source. Application backlash take-up and phase-driven
  correction must be disabled in this mode; never stack both compensation
  layers. Keep **Bridge/AUX application-managed motion** as a separate explicit
  ownership mode. Before enabling live
  use, verify the exact connector/pinout, electrical compatibility, axis and
  direction mapping, pulse-duration limits, interaction with an Alt-Az mount,
  simultaneous camera streaming, Stop behavior, and whether the ZWO SDK or
  INDI guide interface is the appropriate transport.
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

- Evaluate timestamped short-window motion differences on reduced-size copies of ring frames. Compare motion estimates with unblended centroid measurements during shake, diagonal motion and reacquisition, including the CPU and memory cost on a Pi 3B+.

### Persistent link acceptance

On December 7, 2026, the operator observed another loss of mount control with the hand controller physically disconnected from the telescope. The WiFly adapter answered two pings from the Pi. At 23:50 UTC the Bridge management endpoint was reachable and optical tracking was off, but neither axis had a current encoder reading after a dashboard recovery request. A connected handset was unnecessary for this failure. The point at which AUX replies stopped remains open. On recurrence, correlate the last successful reply on each axis with the Bridge's outbound packet trace.

The operator confirmed the telescope was on wall power when it failed and on battery after the reset. The handset remained disconnected throughout. Both axes were replying by 23:51:39 UTC. Over the next four seconds each axis's reply count rose from 176 to 192. Both encoders held at zero with optical tracking off. A follow-up at 23:52:40 UTC confirmed seven more replies per axis in two seconds on battery. The reset and supply change occurred together, so this run cannot isolate the cause of recovery. Motion and sustained uptime remain untested for this run.

Record Bridge outbound AUX timestamps and both encoder reply ages during idle, tracking, a return to idle and a dashboard reconnect on a joined telescope. Verify the existing idle heartbeat takes over at the configured interval, ordinary traffic suppresses redundant queries, and the Bridge retains upstream ownership through client transitions. Include a sustained run and measure the final optical centroid distance against the selected precision radius.
