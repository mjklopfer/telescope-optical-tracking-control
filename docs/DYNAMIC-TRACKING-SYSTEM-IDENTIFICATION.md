# Dynamic Tracking System Identification and First-Pass Tuning

This document defines how recorded tracking runs can be used to propose better
initial values for the **Dynamic Tracking Parameters** menu. The estimator is a
tuning aid, not an autonomous authority to move the telescope or silently
replace a working profile.

## December 1 vector evidence

Two recorded [vector intercepts](evidence/2026-12-01-camera-throughput/README.md) include pixel errors, commanded target, speed profile, encoder positions and frame age. One entered the capture radius. The diagonal run stayed substantially off center. The trials used different features and approach directions and cannot establish a braking gain improvement. Use matched starts and synchronized image/encoder samples before fitting gains. The older Candidate A/B tuning data below applies to independent-axis motion.

## Available measurement paths

The dashboard already publishes enough *live* state to observe an instrumented
tracking run:

- `GET /api/status` returns the latest optical error, selected-target state,
  camera timing, encoder following error, requested/current motor targets,
  controller terms, approach-taper state, directional backlash state, Bridge
  freshness and the active Dynamic Tracking settings;
- `/ws` sends the same evolving status to the browser;
- the browser graphs retain optical-error and encoder-following-error samples in
  JavaScript memory for the current page session; and
- **Start telemetry recording** writes a CSV on the Pi.

The plotted histories are not currently server-persisted or directly
downloadable. The existing CSV contains optical centroid, bounding-box,
confidence, brightness, object-count, camera-rate and processing-time fields,
but it does **not** contain the synchronized encoder errors, motor commands,
backlash phase or controller settings needed to reproduce the graphs or identify
the controller. There is no current history/download API. A browser refresh
clears the graph buffers.

The tracking-error bullseye also distinguishes **Static jitter** samples in a
second color. A sample is static only when the feature is credibly locked, no
motor command is active, no meaningful encoder movement has been observed for
two seconds, no link recovery is pending and any available encoder feedback is
fresh. The UI reports its sample count, combined geometric pixel RMS and
separate image-X and image-Y RMS values. These are camera axes, not direct
azimuth/elevation measurements. This provides a useful live noise-floor
estimate, but it remains browser-session data until the server-side history work
below is implemented.

Consequently, the existing graphs can support visual diagnosis and limited
noise/error statistics, but the current CSV alone must not be described as a
complete controller-tuning dataset.

## Can regression help?

Yes. A recorded real tracking sequence can provide a useful first-pass estimate
for the Dynamic Tracking parameters. This is better described as **system
identification plus bounded parameter fitting** than as one global linear
regression.

The mount is not a single linear plant. It includes discrete Celestron slew
levels, capture and network delay, direction-dependent backlash, saturation,
tripod vibration, camera/mount rotation, target motion and controller state
changes. One least-squares line cannot identify all of those effects. A robust,
segmented fit can still produce much better starting values than manual guessing.

### Values that can be estimated

- **Vibration threshold and deadband:** derive from the stationary locked-target
  optical-error distribution, using robust spread and upper percentiles rather
  than a single peak.
- **Capture-to-motion delay:** cross-correlate issued commands with the first
  credible encoder and optical response.
- **Per-axis response gain:** compare requested movement/rate with encoder and
  optical displacement while the axis is engaged and unsaturated.
- **Approach zone and taper:** locate the closing error at which continued
  correction produces overshoot, then fit a decreasing correction scale.
- **Acceleration and braking timing:** use rise time, peak overshoot, settling
  time and reversal count from bounded step/intercept responses.
- **Directional backlash:** measure each reversal separately and preserve
  positive/negative values and remaining-slack state per axis.
- **Prediction/look-ahead candidate:** estimate the repeatable transport delay;
  do not confuse latency compensation with persistent target-trajectory
  prediction.

A stationary lock is enough to estimate noise, deadband and vibration filtering.
It is not enough to estimate controller gain, braking or delay. Those require a
bounded correction/intercept run with recorded commands and measurable motion.

## Required synchronized sample schema

Record one row or JSON object for every controller/status sample with, at
minimum:

- UTC and monotonic timestamps, frame number and control-cycle number;
- selected target ID, lock state, confidence and credibility/reacquisition state;
- optical X/Y error, filtered error and X/Y error velocity;
- bounding-box/centroid geometry and whether any edge is virtual/off-frame;
- camera FPS, processing latency, exposure/gain state and frame age;
- requested and actual Dynamic Tracking profile and every active parameter;
- raw controller error, derivative term, correction vector and taper scale;
- final requested AZ/EL target or rate and the command actually dispatched;
- AZ/EL encoder position, measured encoder rate, following error and packet age;
- positive/negative backlash values, direction, engagement state, remaining
  slack and reversal events;
- Bridge/dashboard connection state, encoder freshness, loop rate and overruns;
- Stop, target-selection, profile-change and operator-command events; and
- saturation, slew-level/rate cap, travel-bound and safety-state flags.

All samples must use a shared monotonic clock. Merely exporting pixels drawn on
a canvas is insufficient because the causal command and delayed response would
be unknown.

## Proposed data and API work

1. Add a bounded server-side rolling telemetry buffer independent of the
   browser page lifetime.
2. Expand the existing CSV recorder to include the synchronized fields above.
3. Add read-only history endpoints, for example:
   - `GET /api/telemetry/history?seconds=60`
   - `GET /api/telemetry/download?format=csv`
   - `GET /api/telemetry/runs`
4. Retain raw run files under the normal project data/log directory with a
   manifest containing camera, mapping, Dynamic Tracking profile, software
   revision and test description.
5. Add an offline/replayable analysis tool before adding an in-process fitting
   endpoint. The same input file must always produce the same proposal.
6. Later expose an explicit **Estimate Dynamic Parameters** action that produces
   a candidate profile and evidence report; it must never silently activate it.

## First-pass fitting procedure

1. Reject intervals with stale encoders, camera gaps, exposure flashes, target
   loss/jump, clipped/unreconstructable geometry, manual intervention or rate
   saturation unless the interval is specifically being analyzed for that fault.
2. Segment the remaining run by axis direction, backlash engagement, command
   level, approach phase and reversal.
3. Estimate noise/deadband from locked, uncommanded intervals.
4. Estimate command-to-encoder and command-to-optical delay using
   cross-correlation and first-response thresholds.
5. Fit local per-axis response around the operating range. Use robust regression
   or median slopes so a lock jump cannot dominate the result.
6. Fit approach/braking values from error, closing velocity, peak overshoot and
   settling time. Penalize repeated reversals and long residual error.
7. Generate a candidate profile with confidence and the source run identified.
8. Compare it with the current profile using held-out data or replay before any
   physical validation.

Useful objective metrics are optical RMS error, geometric encoder-following RMS,
peak optical/encoder error, overshoot, settling time, reversal count, time in
deadband, lost-lock count, rate saturation and command smoothness. Report AZ and
EL separately as well as the combined geometric result.

## Validation and application policy

- Split fitting and validation intervals; do not grade a candidate only on the
  data used to fit it.
- Present current and proposed values side by side with confidence and expected
  effect.
- Apply only after explicit operator confirmation.
- Validate with a bounded run and keep immediate Stop authority.
- Automatically restore the previous profile when RMS error, peak overshoot,
  target loss, reversal count or settling behavior becomes materially worse.
- Save accepted candidates as ordinary named Dynamic Tracking profiles with the
  source run and estimator version.
- Never infer that a stationary target, one axis, one direction or one slew
  level validates the entire controller.

## Recommended first physical dataset

Use a distinctive terrestrial target with both encoders fresh and mechanical
clearance. Record:

1. several seconds locked and stationary for jitter/deadband;
2. a small bounded offset/intercept in each AZ direction;
3. a small bounded offset/intercept in each EL direction;
4. one modest diagonal intercept to observe coordinated-axis behavior; and
5. a return to the original target.

The first analysis should propose values only. After replay review, run one
bounded A/B comparison between the current and proposed profiles. A longer
celestial or moving-target run comes after the basic intercept response is
cleaner.

## November 30, 2026 two-intercept observation

A browser screenshot covering two attempted intercepts showed repeatable
stepwise rather than smoothly tapered convergence. In the clearer second event,
X error jumped to approximately +269 pixels, descended through several discrete
plateaus, crossed the aim point and settled with a negative residual. Y error
changed much less. The earlier event showed a smaller but similar staircase and
residual behavior.

This is qualitative evidence of an overly large initial finite-target advance
and insufficient braking/taper near intercept. It is not evidence that static
centroid jitter caused the overshoot. Preserve this observation as an estimator
target: the instrumented replay should measure initial step magnitude, plateau
duration, zero-crossing time, peak overshoot, settling residual and reversal
count for each event. The proposed profile should reduce those values without
materially increasing acquisition time.

## November 30, 2026 coordinated-axis intercept observation

A later 60-second graph showed a simultaneous two-axis intercept with clearly
different axis dynamics. X error stepped to a large negative value and remained
there through a delayed plateau. Y error stepped positive at the same instant,
then reduced through several plateaus and reached approximately zero first. X
subsequently recovered in larger delayed steps, crossed slightly positive and
finally settled near zero. A read-only status check after the event reported the
feature still `LOCKED`, optical error near X +4.5 px/Y +1.0 px, controller output
OFF and motion `paused`.

This capture shows that a single global response scalar is insufficient. The
estimator must identify AZ and EL delay, response gain, engaged backlash and
settling behavior separately. Coordinated vector control should then scale or
schedule the two axis components so their image-space result approaches the aim
point together. The fit should penalize axis-arrival skew in addition to total
RMS error and overshoot. Static-jitter samples must remain a separate noise-floor
dataset and must not be fitted as commanded response.

## November 30, 2026 encoder-following observations

Two 30-second encoder-following captures corroborated the image-error plots.
The first used a displayed range of approximately +/-0.128 degrees and the
second approximately +/-0.091 degrees. In both, azimuth following error (cyan)
developed a persistent negative bias and then changed relatively little, while
elevation following error (magenta) repeatedly ramped and then dropped or
reversed abruptly. The combined geometric magnitude (gold) largely followed
the elevation events. The cleaner second capture contained two distinct
elevation ramp-and-reset cycles while the azimuth bias persisted.

These sharp changes are not consistent with ordinary encoder noise. They may be
new finite-target commands, Stop/braking events, backlash-state transitions or
a combination. A screenshot cannot distinguish those causes. The synchronized
recorder therefore must log every requested/current/commanded target, dispatch,
Stop, backlash transition and encoder packet beside the graph values. The
estimator should fit per-axis response and persistent bias separately, penalize
abrupt reversals/resets, and report which axis dominates geometric following
error rather than hiding the behavior in one combined RMS number.

## November 30, 2026 instrumented diagonal intercept

The first synchronized real intercept is retained under
`artifacts/tracking-tuning/intercept-20261130T174520.jsonl`, with a human-readable
summary beside it. It contains 638 samples over 147.67 seconds and includes a
settled pre-motion window, 71.71 seconds of active tracking, Stop and post-Stop
observation. No feedback drops occurred and the explicit post-Stop encoder check
showed zero movement on both axes.

The run used a ZWO ASI120MM Mini through the native ZWO SDK at 640x480 on an
operator-reported 50 mm spotter scope. The selected application cap was 30 FPS;
actual capture rate was exposure/scene dependent and approximately 5.4 FPS near
the end of the run.

The target began 253.43 px from the aim point, reached 6.18 px at 22.55 seconds,
crossed twice on both image axes and ended the active interval at 12.73 px.
Static spread immediately before START was only 0.0716 px X and 0.3713 px Y.
AZ encoder-following RMS was 0.02199 degrees; EL was 0.03199 degrees. This rules
out ordinary centroid jitter or a feedback dropout as the primary reason for the
intercept overshoot/residual in this run.

The recorded global `braking` flag never asserted because its current
implementation requires both corrected motor-axis values to become zero on the
same cycle. Add per-axis braking/settled telemetry before treating that flag as
evidence that derivative braking did or did not operate on one axis.

The baseline was saved as `Baseline 2026-11-30 Intercept A`. A provisional
independent-axis A/B profile named `Independent Axis Candidate A` was then
applied: position gain 0.40, derivative damping 0.20 s, deadband 0.010 degrees,
180 px approach zone, 8% minimum step, exponent 2.0, 0.75 s acceleration and
0.75 s deceleration. Prediction horizon remains 0.05 s. This does not implement
or test coordinated vector motion. Candidate A remains experimental until the
same capture procedure demonstrates improvement.

### Candidate A follow-up and lock-jump finding

The follow-up tail is retained as
`artifacts/tracking-tuning/candidate-a-tail-20261130T175505.jsonl` with a summary
beside it. Before the discontinuity, Candidate A reduced geometric image error
from 67.74 px to 17.05 px in 44.71 seconds without a verified crossing. At
50.79 seconds the selected optical lock jumped for one frame from approximately
X -16.5/Y -5.0 px to X +106.5/Y +82.0 px while both encoder-marker deltas and
both commanded-target deltas were zero. Treat that event as an optical
identity/reacquisition jump, not physical overshoot. Candidate A therefore
appeared slower and more tapered, but this run does not establish final
mechanical overshoot performance.

### Candidate B dominant-axis-first experiment

`Independent Axis Candidate B - Dominant First` retains Candidate A's response
values and enables an optional independent-axis acquisition policy. Selection
uses the calibrated raw azimuth/elevation errors in mount degrees after the 2x2
camera mapping. It initially corrects the larger-error axis and keeps that axis
until the other error exceeds it by the configured hysteresis ratio. The first
physical-test profile uses a switch ratio of `1.15` and a secondary-axis scale
of `0.0`, so the smaller-error axis is paused during the initial acquisition.

This should close the largest gap sooner and avoid rapid AZ/EL alternation, but
it can create a staircase path and is not coordinated vector motion. Telemetry
reports the current priority axis and both pre/post-priority corrections. A
bounded A/B intercept must compare acquisition time, switch count, target loss,
overshoot and settled residual before the mode is accepted.

### November 30 finite-target follow-up

Two physical intercept graphs confirmed correct mapping direction but retained
opposite-side overshoot, staircase handoff and nonzero residual error. Live API
inspection then isolated a separate no-motion case: elevation remained roughly
257 pixels from center while the controller repeated the same approximately
0.0188-degree target. The Bridge and both encoders were fresh, but an old
engaged-face flag caused every cycle to rebase before the current correction had
produced encoder movement; the low-level target tolerance still labeled the
request confirmed.

The deployed rule now accumulates a finite target on each axis until that axis
produces at least 0.002 degrees of fresh encoder movement, then rebases from the
new encoder position. Automated coverage proves both halves: stale engagement
cannot suppress accumulation, and real encoder motion immediately prevents
target wind-up. A supervised physical repeat is still required before treating
the convergence response as accepted.

That physical repeat was completed immediately afterward. Candidate B at gain
`0.40` reduced the optical error but plateaued near 38 pixels: its full azimuth
destination remained about `0.034°` ahead of the encoder, below the roughly
`0.042°` onset observed in the live backlash state. Candidate C changed only
the position gain to `0.50`. It escaped the plateau, crossed the aim point and
then returned to approximately the same residual on the opposite side. The two
traces therefore bracket the native `MC_GOTO_FAST` limitation: one destination
is too small to move reliably; the next useful destination overshoots.

![Candidate C slow staircase before the larger correction](images/candidate-c-slow-staircase-20261130.png)

![Candidate C overshoot and return across the aim point](images/candidate-c-overshoot-return-20261130.png)

Candidate C remains saved as experimental evidence, but Candidate B was restored
as the default after the trial and tracking was stopped. The next controller
step is the already planned hybrid: use finite position targets for coarse
acquisition, then switch to bounded low native-rate pulses inside the approach
zone, with asynchronous encoder/optical feedback, braking hysteresis and the
same immediate Stop authority. More proportional-gain trials alone are not an
adequate closeout strategy.

The next supervised run showed the same practical failure on both axes: the
feature approached the aim point, then one additional finite position command
carried it past the better position. A capture-brake containment was therefore
added on November 30. It allocates image error across the calibrated mount axes,
holds an axis inside a 20-pixel-equivalent capture radius, and releases it only
outside a 30-pixel radius. Focused synthetic tests cover axis isolation and
release hysteresis. The code is deployed to the Pi, but physical acceptance is
pending because the telescope subsequently accepted TCP while returning no AUX
firmware or encoder replies.

This hold is appropriate for a static target but intentionally creates a small
dead zone for a slowly moving target. The final design must distinguish random
static jitter from coherent drift. Coherent multi-frame motion should feed an
observed mount-space velocity/vector baseline, preferably through low native
rate commands, while image error supplies bounded trim. Without that layer a
slow target will drift to the release radius and receive a discrete correction;
that behavior is not considered finished celestial or moving-object tracking.
