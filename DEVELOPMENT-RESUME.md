# Development resume and evidence history

## Exposure hold update

The target-lock camera hold supports timed expiry and a persistent hold with a configurable reacquisition grace. The camera and tracking timers operate independently. See the [operator controls](docs/USER-GUIDE.md#exposure-and-gain) and [regression tests](docs/TEST-CATALOG.md#target-lock-exposure). Match the audit event `target_lock_exposure_restored` and its reason to camera statistics when investigating white flashes.


## Precision centering follow-up

The December 2 [hardware retest](artifacts/tracking-tuning/precision-20261202.md) traces the same streetlight feature through the precision final approach, with both remote services reloaded. It supersedes the pending physical test below for this camera, field and orientation.

A live run held the selected streetlight feature well outside the configured radius with an unchanged elevation count. The servo had marked elevation backlash optically engaged at zero encoder travel. Precision mode now requires signed encoder travel to corroborate that event, extends a finite take-up request on fresh stationary replies within the directional prior, and uses the requested physical heading for reversal braking. Validate on the physical telescope at 3 px. The [preserved samples](docs/evidence/2026-12-01-bridge-encoder-loss/precision-observation.json) are the before case.

## December 1 camera recording and Bridge checkpoint

Both Pi services were restarted with the verified build. In the staged Pi suites 219 dashboard tests ran with two skips, and all 47 companion tests passed. The installed telescope route returned fresh encoder replies. ZWO and CSI delivered independent frames to a recorder while the dashboard continued processing. See the [camera evidence](docs/evidence/2026-12-01-camera-throughput/README.md) and [Bridge poll analysis](docs/evidence/2026-12-01-bridge-encoder-loss/README.md). Repeat physical elevation Verify and Precision Track against an operator-selected feature. Use this session to compare target identity and optical displacement with signed encoder travel. The 2.28× elevation scale disagreement remains open.

## December 1 evening hardware checkpoint

The 1280×960 streetlight session produced a saved two-axis mapping and a confirmed return. The two elevation probes in the profile archive were −8,488 and +2,503 encoder counts. Their normalized headings agree within one degree, while their image scales differ by 2.28×. Use a fresh Verify before combining samples. Keep directional backlash estimates separate from image scale.

The deployed build adds staged elevation mapping, optional paired backlash measurements for either axis, and quantitative signed-travel verification. Chrome rendered Live, Demo, Transfer and Hybrid status snapshots. Windows discovery ran 216 tests with two skips. The Pi ran 164 dashboard tests with two skips and passed 46 relay/service tests using a simulated telescope. Pending hardware checks include backlash repeatability, convergence through small template shifts, endpoint recovery under tracking load and a physical modern Wi-Fi transport test.

During the observed control interruption the Bridge remained reachable. The telescope accepted TCP connections at 192.168.1.231:2000 but failed the encoder handshake over repeated attempts. Retrying the dashboard alone cannot establish encoder feedback while this persists. The ZWO stream continued independently.

Current checkpoint: **December 1, 2026**

For a new human or AI session, start with
[`docs/PROJECT-STATUS-AND-HANDOFF.md`](docs/PROJECT-STATUS-AND-HANDOFF.md), then
[`TODO.md`](TODO.md) and [`docs/TEST-CATALOG.md`](docs/TEST-CATALOG.md). Those
files are authoritative for current architecture, status and remaining work.
The dated sections below preserve evidence and decision history. Their IP
addresses, paths and incomplete conclusions are historical unless repeated in
the current handoff.

## December 1 deployment

The deployed hardware capture worker publishes the newest of three timestamped frames. Preview JPEG encoding runs on demand. The dashboard now separates camera, processed and preview rates and groups operator settings by task. Live and Test share vector correction after the camera-to-mount transform. Independent axes remains selectable.

The [two live runs](docs/evidence/2026-12-01-camera-throughput/README.md) document the faster preview and the outstanding diagonal centering error. Start the next motion investigation with their image errors, encoder positions and commanded targets. Use the [operator guide](docs/USER-GUIDE.md) for the current menu layout.

## Historical handoff — 2026-11-30

- Latest deployed checkpoint: 138 focused dashboard tests were discovered;
  136 passed and 2 optional OpenCV-contrib cases skipped;
  embedded JavaScript parsed cleanly; the Pi file checksum matched the local
  controller; ZWO frames, Bridge identity, telescope upstream and both encoders
  were live after restart. The HTML is served `no-store` so a browser refresh
  cannot retain an obsolete control script after deployment.
- Full Pi discovery then ran 189 tests: 187 passed and the
  2 expected optional OpenCV-contrib tracker cases skipped.
- Forced dashboard-client failure now passes physically: with Bridge management
  ready and both cached upstream encoders fresh, automatic recovery bypassed the
  60-second full-failure cooldown, restored the live client/encoder streams in
  about three seconds and did not restart the Bridge.
- The companion Bridge now runs under a persistent supervisor. Management TCP
  3000 stays available while the existing AUX relay retries an unavailable
  telescope; schema-2 status reports the upstream endpoint, connecting/
  unreachable/connected state, last error and retry data. The dashboard does
  not restart a healthy supervisor merely because upstream is offline. Two
  telescope resets retained the same supervisor, rediscovered the RN-171
  2.40-CEL, verified both 5.24 motor controllers and restored fresh encoders.
  The one-hour forced-failure soak remains open.
- Live Mode no longer invents a provisional diagonal mapping. It loads a
  compatible measured profile or blocks tracking. Equal-aspect native-pixel
  camera field/ROI changes retain the 2x2 coefficients in both directions,
  record source/current field dimensions and require Verify; backend-declared
  binning/resampling remains to be validated.
- Added a collapsible, full-width Dynamic Tracking Parameters menu and the first
  response-taper controller.
  It exposes PD terms, deadband, near-center taper, minimum step scale,
  acceleration/deceleration ramps, vibration filtering, lost-lock policy and
  directional-backlash phase plus the optional session-origin travel bound. Named
  parameter profiles now persist all menu values in
  `dynamic-tracking-profiles.json`; loading a profile rebases any enabled travel
  boundary from fresh encoders. It presently scales finite encoder targets and
  Stops in the deadband; native continuous rate-band taper remains future work.
- The active Dynamic Tracking profile name now persists and is applied only
  after startup creates the PositionController. A two-restart Pi proof verified
  Candidate B's exact controller values rather than only its dropdown name.
- Correctly directed center crossings are classified as overshoot rather than
  divergence. Sustained growth without intervening approach still latches Stop;
  neither path rewrites matrix signs.
- Per-axis finite targets now accumulate until the current correction produces
  fresh measurable encoder motion, then rebase from that feedback. This replaces
  the stale-engaged-flag rule that could repeat a tolerated 0.0188-degree target
  without moving. Physical retest remains open, as do continuous coast-phase
  observation and Establish Backlash Position.
- A November 30 supervised run then isolated an additional final-step failure:
  both AZ and EL approached center and overshot on one more finite target. The
  standard capture brake held an axis inside 20 pixel-equivalent units and
  released beyond 30. Precision Track now uses its selected radial jitter tolerance. Physical
  acceptance of that November run was interrupted when the telescope stopped returning AUX replies
  after deployment even though its TCP endpoint remained reachable.
- The subsequent local vector controller measures drift and can follow through
  the capture radius. In the deterministic dispatch regression, a simulated
  feature drifts at 0.12°/s. It starts 88.9 px off center, averages 4.2 px
  absolute error over the 15 frames preceding the false lock, and finishes
  3.1 px off center after reacquisition within the 0.5 s recovery window. Reproduce with
  `python -m unittest test_vision_dashboard.VisionDashboardTests.test_vector_dispatch_catches_drift_and_coasts_only_for_configured_loss_window`.
  Hardware acceptance, very slow drift, native-rate output and celestial arcs
  remain open.
- Added experimental `Independent Axis Candidate B - Dominant First`. It
  compares calibrated AZ/EL errors in mount degrees, begins with the larger
  error, uses 1.15 switch hysteresis, and initially scales the smaller axis to
  zero. The policy and active axis are in status telemetry and saved Dynamic
  Tracking profiles. This is independent-axis acquisition, not coordinated
  vector control, and physical A/B acceptance remains pending.
- Retained the baseline and Candidate A follow-up datasets under
  `artifacts/tracking-tuning/`. Candidate A's follow-up reduced error before a
  one-frame optical target jump; zero simultaneous encoder and command deltas
  show that the discontinuity was not physical mount overshoot.
- A real Verify run exposed feature-ROI boundary failure: the point was driven
  to the edge and the box/centroid no longer represented the original fixed
  selection. The deployed containment guard Stops an outward ROI at 10 pixels
  clearance. Full virtual partial-patch geometry remains unresolved and is a
  release blocker.
- During that run, the telescope endpoint at `192.168.1.231` temporarily timed
  out with `ARP INCOMPLETE`. It later rejoined at the same address without a
  physical reset; the companion repository's existing discovery verified the
  RN-171 identity and both motor firmware replies. The Bridge and dashboard
  client recovered. UI text now separates temporary telescope absence from
  dashboard/Bridge failure; discovery-driven automatic retarget/recovery is
  still open.

- Replaced the brittle default combined learner with isolated axis operations:
  Learn Azimuth, Learn Elevation, Learn Both, and matching Verify choices.
  Azimuth is the UI default and each completed axis persists independently.
  After the fast optical-onset revision repeatedly traversed about 0.284–0.290
  degrees without accepting visible motion, the normal workflow was restored to
  the older bounded adaptive mapping probe. It now receives separate
  positive/negative backlash priors. Both the fast onset and six-attempt
  breakpoint implementations remain preserved but disabled as experimental.
- Added always-on verbose JSONL audit logging. Every UI/API command and submitted
  setting is logged with origin, result and timestamps; system learning, Bridge,
  recovery and camera-transient events are included. Credential-like keys are
  redacted. Camera evidence is sampled once per second with mean/median/stddev,
  min/max, dark/saturated percentages, 16-bin luminance histogram and exposure
  metadata. This is independent of the optional CSV tracking recorder.
- Added an isolated-bright-frame filter before preview and tracking. A
  structureless frame with mean >=250 and >=95% saturated pixels is never
  promoted into tracking, regardless of repetition; the last credible frame is
  retained until structured imagery returns. Physical verification against the
  observed ZWO white flashes remains pending.
- Added phase-by-phase learning observability. The learner now retains every
  accepted/rejected backlash trial and publishes axis, phase, attempt,
  direction, slew level, reference/current centroid, dx/dy, pixel magnitude,
  encoder travel and exact rejection through the UI, `/api/learning-status`,
  WebSocket state and a read-only MCP observer. One-shot raw and server-annotated
  JPEG endpoints support visual correlation. This fixes the prior loss of trial
  evidence behind the generic "accepted 0 of 6" message.
- During the first intended monitored physical run, the camera and high-contrast
  streetlight-corner lock were live, but the RN-171 accepted TCP connections and
  returned its 2.40-CEL identity while neither motor controller answered AUX
  firmware/position requests. Bridge startup therefore exited before its
  management endpoint could remain available. No learning motion started. A
  telescope power-cycle restored motor replies. The dashboard now decodes that
  no-AUX-replies startup report and distinguishes Bridge unavailable from a
  reachable Bridge whose telescope upstream is not responding.
- Added editable directional backlash priors: azimuth +0.161/-0.197 degrees
  from early direct measurements and elevation +0.200/-0.200 degrees as
  provisional estimates. Priors guide search; they are not accepted axis
  measurements or Celestron 0-99 controller settings.
- Added a deterministic textured-Moon scene and portable template tracker. A
  clicked crater-like feature was followed on the Pi at about 15 FPS with
  explicit tracker-versus-ground-truth error.
- Added simulated visual-lock learning for Transfer Function mode. It recovers
  the configured 2x2 matrix without motor movement and writes a separate test
  profile.
- The latest physical learner retained a successful azimuth axis, then stopped
  when both encoder streams became stale while the socket remained open.
  Elevation and the final return were not accepted. This is a Bridge/polling
  upstream-feedback failure from that historical run, not evidence that the
  elevation axis completed. The later persistent-supervisor work resolves the
  invisible restart loop; calibration still requires fresh encoders.
- The existing full Bridge recovery restored fresh replies on both axes. The
  web UI now disables Learn/jog on stale replies with an explicit recovery
  message instead of allowing a button press that the backend rejects.
- After deploying the restored bounded adaptive mapper on November 30, live
  Azimuth and Elevation runs saved both axis vectors independently. Azimuth was
  `Left 29.85 / Down 3.20 px`; Elevation was `Right 1.54 / Down 11.74 px`.
  Camera capture stayed near 5.8 FPS and Bridge/encoder feedback remained live.
  The final elevation return made no progress with `0.200°` remaining at slew
  level 5, so the combined profile correctly remained unarmed even though both
  measurements were retained. A backlash-aware return and Verify run remain.
- Persistent staleness now starts least-disruptive recovery automatically after
  another monitor pass. A healthy Bridge/upstream pair triggers dashboard-client
  recovery only. A live supervisor with Connecting/Unreachable upstream is left
  running to retry the telescope. Only loss of management itself permits a
  Bridge service restart. Recovery is accepted only after a live data socket
  and fresh replies from both axes; an open socket with stale ages is not
  success. A one-hour soak and forced failure matrix remain a P0 release gate.
- Mobile tracking control now uses non-wrapping **STOP TRACKING**, **START
  TRACKING**, **SELECT TARGET FIRST**, and **CLEAR TARGET** actions. Motor-link
  readiness is reported separately from optical tracking authorization.
- Image orientation now sits immediately above the preview and explicitly
  transforms preview, click and tracking coordinates; applying it clears the
  current lock. Jog-button reversal remains a separate user-only convenience.
- The encoder-marker zero action is labeled visual-only and moves no hardware.
- Live Mode now chooses KCF at startup only when the running OpenCV exposes it;
  otherwise it selects the built-in Template tracker. This prevents a restart
  on the legacy Pi from turning the first arbitrary feature click into a
  threshold-object list merely because KCF is absent.
- A live November 30 incident showed why stale feedback and Stop authority must
  be separate. Optical output continued generating finite targets from a stale
  encoder marker, and the operator could not reliably stop it from the page.
  The revised rule is: individual late replies never gate the scheduler, but
  watchdog-level staleness freezes motion while retaining the warm link; red
  Stop/OFF disarms, clears every pending target/rate/jog, and sends Stop so no
  optical frame can restart motion without another explicit ON.
- Generated logs/captures remain local. All reusable test implementations are
  cataloged in `docs/TEST-CATALOG.md` and retained in the repository.
- A later live learning attempt exposed excessive initial azimuth loading: the
  target fully left the frame while the prior implementation could continue
  toward its 0.50-degree fallback. Known-prior loading is now capped at the
  directional prior plus 0.08 degrees (about 0.24–0.28 degrees with current
  defaults), slows to native level 1 before expected engagement, and stops if
  real selected-target pixels disappear for 0.15 seconds or the optical path
  becomes nonlinear, reverses, or collapses. The Pi was redeployed and focused
  tests passed; physical relearning is not yet accepted.
- Mobile Safari could leave the purple manual hold latched when pointer-up was
  lost, freezing correction while Center appeared ineffective. Global release
  handling and a backend Center action now commit/clear a stranded hold before
  requesting output. Provisional mappings can enter ordinary Resume without a
  destructive clear; the page warns when that means a full two-axis run.
- A subsequent November 30 combined-workflow retry failed before accepting
  either axis. The ZWO
  camera continued advancing at roughly 12 FPS, but the Bridge entered a
  restart/reconnect cycle. Its own five-second heartbeat briefly received both
  motor positions; after the dashboard data client connected and began polling,
  requests continued to be logged but the telescope stopped returning position
  replies. The dashboard correctly rejected recovery because both fresh
  encoders were absent. The exact upstream WiFly/Bridge contention or recovery
  transport fault remains unresolved. Separately, the combined adaptive
  learner introduced a practical azimuth regression by rejecting usable motion
  through its shared centroid-quality/failure boundary. The isolated simple
  Azimuth Learn path is the replacement to test next.

## Historical checkpoint — 2026-11-29

## Historical handoff — 2026-11-29

- The core ASI120MM Mini live-video problem is solved on Configuration B, a
  Raspberry Pi 3B+ (`192.168.1.209` during verification). The full dashboard on port
  `8000` sustained advancing 640x480 frames at approximately 24-25 processed
  FPS through the direct ZWO SDK.
- The same camera and replacement cable also sustained approximately 97 FPS at
  320x240, 54 FPS at 640x480, and 13.5 FPS at 1280x960 in the isolated direct
  SDK benchmark with no SDK timeouts or dropped frames.
- `deploy/99-zwo-asi.rules` fixes the post-reboot USB permission regression.
  The earlier `Camera removed` state was caused by a `root:root 0664` device
  node, not a failed camera or cable.
- Camera controls and their hardware-reported limits now populate dynamically.
  Requested FPS choices are explicitly labeled application caps because the
  ASI SDK does not expose a definitive supported-FPS table.
- The Camera Capture Lab on port `8010` remains an intentionally separate
  diagnostic. Keep it stopped during normal port-8000 operation because the
  ASI camera has exclusive process ownership.
- The complete stack is now installed on Configuration B. Enabled user services
  returned Bridge ports `2000`/`3000`, dashboard port `8000`, advancing ZWO
  video and fresh encoder feedback within approximately one minute after reboot.
- Rate-5 bounded jogs passed in all four directions and returned to within 32
  azimuth counts and 99 elevation counts of the starting point. Camera and
  Bridge stayed live throughout.
- One later elevation test exposed an unreliable single Stop. The position
  controller now sends a three-pass Stop burst to both axes over 0.2 seconds.
  The live retest stopped and held, but encoder counts changed for approximately
  1.6 seconds after Stop before stabilizing; deceleration versus delayed feedback
  remains to be characterized.
- After reboot, ZWO video remained live but fell to approximately 9.4 processed
  FPS while the Pi reported `get_throttled=0x80008`. Cooling/performance retest,
  a 30-minute camera soak, unplug/reconnect recovery, FFmpeg recording,
  concurrent multi-camera workers, and bounded real optical tracking remain open.
- Automatic exposure now has two verified ZWO strategies. Low-light integration
  permits exposures longer than a frame interval. Frame-rate preservation uses
  a software AE/AGC loop; with 30 FPS requested it held exposure at 33,000 µs
  and raised gain to 100 in the dark test scene. Actual processing was 14-16
  FPS, so the exposure budget is enforced but USB/processing throughput remains
  an independent limit.
- Configuration B is a Buster/MMAL system, so a separate optional `picamera:0`
  backend now supports its OV5647 CSI camera without replacing ZWO, V4L2 or the
  Picamera2 backend used on current operating systems. Firmware detection and a
  standalone 640x480 `raspistill` capture and full dashboard capture passed after
  enabling camera support. Switching ZWO to legacy CSI, back to ZWO and back to
  CSI worked without a service restart. Frame-budget mode held approximately
  33.2 ms exposure at a 30 FPS request; integration restored approximately 63 ms.
  These results were obtained with the historical pinned Python 3.7 environment.
  For maintained Buster use, leave the operating-system Python 3.7 untouched and
  build Python 3.10 side-by-side for an application-only virtual environment.
  That Python 3.10 build and full service/regression validation are still open.
  The authoritative queue is [TODO.md](TODO.md).

The sections below preserve earlier Configuration A and optical-control evidence.
Addresses are historical and must be rediscovered before reuse.

## Historical 2026-11-25 closeout update

- Used the companion application's existing discovery implementation, not a new
  scanner. It found the physical SkyQLink/WiFly RN-171 at `192.168.1.231:2000`,
  WiFly `2.40-CEL` (03-05-2012), MAC `00:06:66:54:a2:bb`, and motor firmware
  `5.24` on both axes. Discovery made no settings or motion changes.
- After Bridge restart, its management endpoint was verified Ready; both encoder
  streams were fresh and polling measured about 3.998 Hz with zero observed
  overruns.
- Fixed a dashboard startup crash caused by startup telemetry legitimately
  omitting `objects`. Backend defaults now publish the complete schema and the
  browser treats a missing/non-array object list as empty.
- Deferred opening the endless MJPEG request until after the document load event.
  The dashboard and Bridge recovery controls now load when a camera provides no
  bytes instead of leaving the browser document perpetually pending.
- The tracking-start action now reports why it is unavailable when there is no advancing
  camera frame or selected live target instead of appearing inert.
- The OV5647 initially blocked testing: both the dashboard and an independent
  `rpicam-still` probe repeatedly reported `Camera frontend has timed out`. After
  the final dashboard service restart it recovered and advanced at about 20.6
  FPS. The intermittent CSI fault remains unexplained; do not call it fixed.
- The final Bridge management report was Ready and verified, but the dashboard's
  motor client remained `connecting` without cached encoder positions. Motion
  readiness was not reestablished or tested.
- Pre-login auto-start remains incomplete because user lingering is still off.
  Normal graphical-login startup is the verified path.
- No real-camera closed-loop tracking or fresh physical movement was performed
  during this closeout.

## Historical paused state

Development was deliberately paused after a live lunar test with the Moon very
near zenith. Do not use that geometry to judge normal azimuth tracking. The
alt-az mount was near its zenith keyhole, where azimuth motion has little
translational authority and can appear primarily as field rotation.

The short-lived change that made adaptive feed-forward the default was undone.
The default outer-loop preset is again **Off — latest position only**. Feed-forward
presets remain available for later controlled evaluation.

## Historical system addresses and services

- Raspberry Pi: `192.168.1.149`
- Telescope Wi-Fi interface: `192.168.1.231:2000`
- Tracking dashboard: `http://192.168.1.149:8000/`
- Pi user services: `celestron-bridge.service` and
  `telescope-vision-dashboard.service`
- Pi deployment directories: `~/vision-tracking` and
  `~/celestron-telescope-network-control`

## Verified during this session

- Added **Hybrid Camera Test** mode. It keeps the real CSI camera, real Bridge,
  real encoder polling and real telescope active, overlays a deterministic
  synthetic dot on the camera image, and supplies that dot's known coordinates
  directly to motion control. Real scene features cannot steal the synthetic
  target. The Hybrid button presents the camera controls, not the demo-only
  controls.
- A stationary two-minute baseline passed with the same Bridge PID, zero
  dashboard reconnects, fresh encoder ages and approximately 4.00 Hz polling.
- Four bounded manual jogs at slew 5 (azimuth positive/negative and elevation
  positive/negative, 0.75 seconds each) all moved the expected encoder and
  stopped in paused state with zero reconnects or Bridge errors.
- A 60-second moving Hybrid Camera Test passed: 60/60 samples stayed ON, zero
  dashboard reconnects, zero non-live intervals, zero reported errors, both
  axes followed the generated path, and achieved command rate remained about
  3.98–4.00 Hz. Stop/OFF was sent at completion.
- These results isolate the observed dropout to the real optical
  target/mapping/tracker path or its interaction with that control path; basic
  Bridge polling, manual motion and repeatable synthetic target motion were
  stable in the tested intervals.
- CSI camera capture and `/video_feed` were live. The backend continuously
  advanced frames; a browser MJPEG reconnection handler was added because the
  displayed stream could remain blank after a stream/service interruption.
- Bridge management reported ready and fresh azimuth/elevation encoder replies.
- Default mapping probe is **0.05 degrees** and default manual/calibration slew
  level is **5**. Both remain adjustable.
- The running motor target dispatch was corrected from an accidental 1 Hz to
  the intended conservative default of **4 Hz**.
- A mapping pass completed and returned to its starting encoder position.
- Measured mapping during the near-zenith lunar test:
  - Azimuth: 4.138 pixels from 0.056198 degrees / 2619 encoder counts.
  - Elevation: 32.141 pixels from 0.061176 degrees / 2851 encoder counts.
  - Azimuth optical response was barely above the acceptance threshold and is
    not a reliable normal-sky calibration result.
- A KCF reacquisition bug that passed float/NumPy bounding boxes into OpenCV was
  corrected. True loss now clears the stale optical cross instead of leaving a
  frozen cross while the encoder marker continues moving.
- Learning has an Abort action. A failed/aborted learner sends Stop and retains
  the Bridge rather than intentionally tearing it down. Abort also preserves
  every completed axis; Clear saved mapping separately warns that it deletes
  both complete and partial/single-axis mappings.
- Mapping results are durable per axis. The UI exposes explicit **Learn
  Azimuth**, **Learn Elevation**, and **Learn Both Axes** buttons; Clear saved
  mapping is the only action that erases complete and partial measurements and
  requires confirmation. Abort stops only the active operation and preserves
  completed axes.
- Directional backlash values, median, and spread are visible in the mapping
  menu. A one-sided clipped extended-object box retains its full recorded size
  and uses the visible opposite edge to reconstruct its virtual off-frame
  center. A box spanning both opposing edges now retains its virtual dimensions
  and follows the selected centroid's temporal displacement instead of aborting.

### November 30 latched-rate incident and edge-compression correction

- During a supervised learning failure, encoder feedback went stale while an
  azimuth rate command remained active in the mount. Dashboard state was OFF,
  unarmed and target-free, but the dead TCP path could not deliver Stop. Fresh
  encoder samples after Bridge recovery proved continued azimuth motion; a new
  Stop then held the count constant. A second reproduction confirmed the same
  failure mechanism.
- `PositionController` now sends redundant both-axis Stops as the first AUX
  motor traffic on every initial connection and reconnect, before GET_VER or
  encoder queries. Dashboard reconnect/service-recovery paths also queue manual
  Stop, and the header exposes a persistent **EMERGENCY STOP** action.
- Threshold contours previously compressed to their visible pixels at a frame
  edge, shifting the centroid. The selected threshold target now retains its
  selection-time width/height and reconstructs a hidden left/right/top/bottom
  edge from the opposite visible edge. The virtual box and center are shared by
  display, control, telemetry and learning.
- The corrected Pi build was restarted with output OFF. Fresh azimuth and
  elevation counts remained fixed across repeated samples after recovery.
- Editable initial backlash priors default to azimuth +0.161° / -0.197°
  (direct early measurements) and elevation +0.200° / -0.200° (preliminary
  estimates from incomplete live trials). They persist per camera/orientation
  profile, seed the next search, and are replaced by accepted measurements.
  They do not write the Celestron controller's backlash fields.
- The selected calibration slew level is a ceiling. Return cleanup reduces the
  native level as the encoder approaches its reference (level 1 at or below
  0.05 degrees), retains the 0.01-degree tolerance, and skips backlash preload
  for an axis already home. This addresses the 0.030-degree elevation failure
  without weakening the measurement target and prevents cleanup from moving an
  already-returned azimuth axis away from its start.
- Fine return begins at the rate selected from remaining error, but promotes
  one native level after four seconds without measurable encoder progress. The
  promoted level becomes the floor for that approach and never exceeds the
  operator-selected ceiling. This addresses the observed 0.020-degree
  elevation residual that remained stationary at level 1.
- Backlash sweeps use the selected level only for coarse take-up and switch to
  level 1 at the first one-pixel optical response. The first unknown trial does
  not crawl through an arbitrary presumed gap; later trials use prior accepted
  breakpoints to slow about 0.04 degrees before expected response. Every
  accepted sample records its actual slew level for audit.
- Backlash distance is no longer assumed to fit inside 0.20 degrees. A reversal sweep
  extends in 0.02-degree increments until coherent optical movement is measured,
  with a 0.50-degree bound. Its measured or provisional take-up is then used to
  overshoot and reload the gears during return, including rejected trials.
- The former fixed 0.08-degree opposite preload could leave the elevation gear
  train inside its dead travel. Loading now accumulates same-direction encoder
  movement with one continuous rate command until coherent optical response
  proves engagement. A later correction limits a known-prior load to the
  directional prior plus 0.08 degrees and slows before expected engagement;
  0.50 degrees remains only the no-prior fallback ceiling. The earlier stepped
  implementation stopped and restarted every 0.04 degrees, which looked weak
  and could chatter inside static backlash.
- Virtual edge geometry never licenses blind motion. It is maintained only
  while a real fragment intersects the sensor. Complete disappearance or a
  nonlinear/reversing/collapsing response stops the active rate command,
  rejects the trial, and invokes the normal feedback-qualified return path.
- Learning uses a robust multi-frame centroid at every intermediate point (up
  to 12 reads, median outlier rejection, stable-cluster average, six-second
  settling allowance). Exposure freeze now requires six fresh frames at the
  locked exposure/gain and invalidates a sample window if those values drift.
- Backlash sweeps retain a positive-motor image vector. For an edge target, the
  full mapping probe projects that vector toward frame center—including rotated
  cameras—and starts in the inward sign; outward motion returns and reverses.
- Live Mode now exposes candidate polarity, threshold, minimum contour area,
  and maximum displayed candidates. The prior 2-pixel/20-candidate defaults
  were active but only threshold and polarity were reachable under Test Mode.
- A November 29 live run exposed a learning-only feedback fault: the TCP socket
  stayed connected after both encoders stopped replying, so six reversal trials
  continued to issue commands. Learning now treats stale encoder feedback as a
  fatal calibration condition, sends Stop, starts no later trial, and skips any
  unverified return movement. Ordinary tracking's warm-link policy is unchanged.
- Backlash is now modeled separately for positive- and negative-going movement
  on each axis. Celestron's four stored backlash fields use integer 0-99
  controller units, not degrees; conversion and automatic application remain
  unverified. Use a reversible stepped calibration, explicit apply/readback,
  optical retest and rollback before recommending controller changes.
- Basic tracking no longer requires a completed Learn mapping; a provisional
  mapping can start motion. This remains experimental and needs a non-zenith
  validation.
- Focused position-control and reconnect tests passed locally.

## Earlier unresolved behavior retained for control-architecture context

- **Required architecture correction:** The Control Bridge must be the single
  persistent owner and authority for the telescope TCP/Wi-Fi session. The vision
  dashboard must not duplicate telescope connection ownership, reconnect logic,
  encoder freshness policy, keep-alive behavior or local-reference lifecycle in
  its own `PositionController` client. That duplication caused the repeated
  design/debug loop observed in this session.
- Add a local Bridge control interface (loopback HTTP/WebSocket or Unix socket)
  for `set axis rate/target`, `Stop`, encoder/status subscription, connection
  health, sequence acknowledgement and explicit session/reference events. The
  dashboard sends desired motion to that interface and consumes authoritative
  Bridge telemetry. It does not connect to a Celestron-compatible data port as
  if it were another external astronomy application.
- Encoder polling, telescope keep-alive, TCP reconnect, retry timing, command
  sequencing and bounded encoder-loss coasting belong inside the Bridge. A
  dashboard/browser disconnect must not disturb the Bridge-to-telescope link.
  When the telescope link itself reconnects, the Bridge reports whether the
  prior reference is continuous or invalidated; clients do not independently
  guess and rebuild it.
- **Temporary development continuity mode:** For motion/feed-forward validation,
  encoder feedback is telemetry, not motion authority. Once the operator turns
  tracking ON, a missing or late encoder sample changes the reported state to
  `FEEDBACK_INTERRUPTED` but must not disconnect the Bridge client, clear ON,
  disarm, send Stop, or discard the last motion request. The Bridge continues
  the last commanded axis rate/trajectory while the camera and telemetry remain
  visible so the operator/AI can judge whether optical tracking is working.
- When encoders resume in development continuity mode, report the time without
  feedback, the predicted versus reported position delta and the reconciliation
  action. Do not hide the experiment by knocking out motion control. Explicit
  operator Stop/OFF remains immediate. A separately configured terminal-failure
  policy may end motion, but an ordinary encoder-reporting blip may not.
- Development continuity mode is specifically for validating motion and
  encoder-loss feed-forward. It is not the intended permanent production
  default; production policy will be chosen only after measured testing.
- Before more optical tuning, build an automated Bridge soak test: sustained
  encoder polling plus representative rate/Stop commands for at least one hour,
  with zero unintended client release, measured latency/packet loss, reconnect
  reason codes, and deterministic recovery after an intentionally broken
  telescope socket.
- **Feed-forward clarification:** In this project, the requested feed-forward
  behavior primarily means surviving a temporary **encoder-feedback loss**. Do
  not clear tracking ON or drop the Bridge client. Continue the last credible
  axis rate/trajectory open-loop for a bounded, configurable coast interval;
  visibly report that feedback is unavailable; then reconcile smoothly to new
  encoder readings when they resume. This is distinct from the existing
  outer-loop target-position prediction/lead presets, which must remain optional.
- Implement encoder-loss coasting with explicit states such as
  `TRACKING_FEEDBACK`, `COASTING_NO_ENCODER`, `RECONCILING`, and
  `FEEDBACK_TIMEOUT`. The Bridge remains the connection authority. A transient
  missing encoder reply must not by itself flip the user's motor-output request
  to OFF. Define a configurable coast timeout and a separate terminal-failure
  policy before resuming live tests.
- During live tracking the dashboard motor client reconnected twice. A 4 Hz
  requested loop achieved about 2.07 Hz with 198 overruns in the observed run.
- The old behavior that cleared motor output when feedback stopped being live
  was changed locally: transient interruption now freezes corrections, retains
  the ON request, and restores the last optical-session local reference after
  fresh encoder replies return. This passed focused tests but still needs a
  deliberate live reconnect test away from zenith.
- Near zenith, the learned camera-to-mount matrix is poorly conditioned for a
  single tracked feature. Future work should estimate a dynamic 2x2 Jacobian,
  use multiple lunar features to measure field rotation, and explicitly report
  zenith-keyhole geometry.
- The apparent azimuth failure may also have coincided with the selected lunar
  feature reaching the camera-frame boundary. Treat this as an unverified
  hypothesis. The next test must log the feature bounding box, frame-edge state,
  azimuth command, encoder response and optical displacement together so a
  frame-exit loss is not mistaken for a failed azimuth motor command.
- Historical warning: automatic direction reversal once changed the saved
  mapping after error increased. That behavior has been removed. The current
  monitor preserves all matrix signs and latches Stop on sustained divergence;
  do not reuse any older near-zenith auto-corrected profile as evidence.
- Actual frame processing with KCF was roughly 135 ms per frame (about 7 FPS in
  the heavier live state), despite the camera itself being capable of a higher
  capture rate. Decouple capture/display from tracking computation before
  expecting consistently smooth video.
- Directional backlash priors and live face/phase telemetry are implemented,
  but Establish Backlash Position, continuous phase observation through all
  uncommanded coast, and validated native Celestron 0-99 read/write ownership
  are not. No telescope backlash write is currently authorized by this app.
- The complete suites must pass in the closeout commit; any failing test is a
  release blocker rather than an accepted known failure.

## First test next session

1. Refactor and soak-test the Bridge as the only telescope-session owner before
   resuming optical tracking tests.
2. Use a terrestrial feature or the Moon below roughly 70 degrees elevation,
   with ample mechanical clearance.
3. Confirm Bridge ready, fresh encoders, and live camera frames.
4. Lock one distinct feature and run the 0.05 degree / slew-5 mapping once.
5. Verify both axis vectors are comfortably above the pixel-motion threshold
   and not nearly parallel.
6. Turn tracking ON and record horizontal/vertical pixel error, encoder motion,
   reconnect count, achieved dispatch rate and overruns for at least 60 seconds.
7. Intentionally suppress or delay encoder replies in a non-moving/synthetic
   test and verify the new encoder-loss feed-forward state retains ON, coasts
   for the configured interval, and reconciles without a command jump.
8. Only after latest-position control converges should Conservative/Auto
   feed-forward be evaluated as an optional improvement.

## ASI120MM Mini capture investigation - November 29, 2026

The new isolated Camera Capture Lab passed its synthetic producer, browser/API,
and AVI paths at approximately 20 FPS. On Configuration A, the
ASI120MM Mini was discovered and its controls enumerated, but direct Python/C++
SDK, Lin_guider-style buffer flushing, and INDI continuous-video tests did not
sustain advancing frames. The Allsky native capture loop recovered real 640x480
frames at only approximately 0.25 FPS while handling USB timeouts/resets. This
was a host-specific ASI/Pi capture problem below the dashboard, not a generic
tracking-loop or camera failure.

KStars 3.6.2 is running on the Pi with an isolated camera profile targeting the
separate ASI INDI server on port 7626. Device/property enumeration passed. A
1-second 1280x960 preview and five consecutive 0.1-second previews returned FITS
images, while KStars live video remained at exactly zero FPS. The complete
hardware and test matrix is in
`docs/ASI120MM-MINI-PI3-CAPTURE-INVESTIGATION.md`. No firmware was flashed and
the prepared DWC FIQ boot-parameter experiment was not applied.

That investigation document records what is verified, failed, ruled out,
suspected and still untested. The former Configuration A transport experiments
remain optional compatibility research; they are not prerequisites for the
working Configuration B path.

The second setup subsequently passed on Configuration B, a Pi 3B+ Rev 1.3 with its
older kernel 5.10 environment. The same ASI120MM Mini and replacement cable
sustained approximately 97 FPS at 320x240, 54 FPS at 640x480, and 13.5 FPS at
1280x960 with zero SDK timeouts or dropped frames. The immediate priority is no
longer camera replacement: cross-test the Configuration B SDK on Configuration A, then
separate board hardware from kernel/OS behavior with matched software.

The full dashboard integration subsequently passed on Configuration B at port 8000:
640x480 ZWO frames advanced continuously at approximately 24-25 processed FPS,
and the MJPEG feed remained live. The apparent post-reboot `Camera removed`
failure was a USB permission regression (`root:root 0664`), not a camera fault;
`deploy/99-zwo-asi.rules` now persists vendor-scoped access. The UI dynamically
reports the SDK exposure/gain capabilities and ranges, while clearly labeling
FPS entries as tested requested caps. Bridge/motor integration was not tested
there because no Bridge service was listening on port 2000.

## Repository state at this checkpoint

Generated captures and runtime logs remain local and are intentionally excluded
from Git.

