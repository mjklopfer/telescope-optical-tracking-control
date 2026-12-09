# Vector tracking implementation and acceptance plan

## December 1 checkpoint

The deployed dashboard defaults to coordinated finite-position waypoints. Live
and Test share the controller following their respective image-to-mount
transforms. Independent-axis tracking remains selectable for comparison.
On December 1 the working-tree controller and page were installed on the Pi.
The served page matched the local bytes. The status API reported vector
mode, a valid measured mapping, advancing ZWO frames and both encoders live.
Four vector and lock-loss tests passed using the Pi service's Python 3.7
environment. Only the dashboard service restarted. The [full-resolution runs](evidence/2026-12-01-camera-throughput/README.md) subsequently demonstrated faster tracking and preview. A mainly vertical intercept entered the capture radius. The diagonal run retained a large residual despite encoder-confirmed commands. Repeat comparable approaches on both calibrated axes and align optical and encoder timestamps before tuning separate braking limits. Physical moving-target acceptance remains pending.

| Operator behavior | Implemented behavior | Remaining work |
| --- | --- | --- |
| Approach a stationary feature | A measured 2×2 transform maps image error to both axes. One speed ceiling, approach taper and radial braking shape finite waypoints. | Measure the final step, overshoot, reversal count and actual arrival skew on the mount. |
| Catch and follow a moving feature | The controller estimates local target motion from image error plus encoder position over two intervals. Speed adds authority while closing a gap. Heading agreement gives up to one dispatch period of directional lead. | Align encoder and frame timestamps, detect sustained drift below single-interval jitter, and measure velocity matching through intercept. |
| Distinguish a turn or tripod shake from a switch of object | Image continuity, whole-frame shift and feature appearance contribute evidence. Threshold tracking reserves the selected ID. Feature reacquisition checks the saved patch and rejects ambiguous matches. | Measure identity switches and rejected genuine turns on labeled scenes at actual camera cadence and magnification. |
| Handle a blink or disappearance | The recovery window runs from the last credible observation. A confirmed return **before** the deadline resumes tracking. At or after it the box clears and optical tracking stops. A new selection and Start Tracking are required. The Bridge remains available for jog. | Verify at multiple frame rates, with capture stalled during recovery and with a Bridge reconnect overlapping expiry. A celestial model must obey the same deadline. |
| Follow an arc | Select Straight lead or Observed arc in the vector controller. A local quadratic must predict a withheld sample within the jitter limit and outperform the straight fit. Crossing one axis can preserve forward motion through a turn. | Measure velocity and centering through waypoint joins on the real mount. Object-specific celestial priors remain open. |

## Observed-arc comparison

The regression replays the same 24 positions on a circular path at 4 Hz in Live
Mode with a synthetic camera centroid and ideal encoder response. After the
first six samples, mean one-step target prediction error was 2.51 px with
Observed arc and 4.48 px with Straight lead. The dispatch path requested zero
freezes with Observed arc and two with Straight lead. The test checks forward
waypoints through the turn, including where the azimuth component changes sign.
Mean distance from the synthetic centroid to the aim point over the same 18
samples was 4.71 px for Observed arc and 14.73 px for Straight lead. The largest
change between successive arc waypoint headings was 19.7 degrees. These
measurements use the ideal encoder model and the standard capture setting.

A separate network test sent each mode's finite waypoints to the ESP32 bench
controller (0.3.6.2) with physical AUX disconnected and used its returned encoder
positions for the next synthetic observation. Both virtual axes moved in both
modes. The optical residual and tripod vibration on a physical mount remain to
be measured.

## Implementation order

1. **Deploy and identify the baseline.** Run suite discovery, record the source revision plus working-tree changes, back up the installed dashboard and active profiles, then deploy to the Pi. Verify the served page and API against the local build, fresh camera frames and both encoder ages. Retain the previous build and independent-axis profile for comparison. For a physical run record camera, optical setup, ROI/binning, image orientation, mapping, axis backlash evidence, slew ceiling and actual frame/dispatch cadence.
2. **Record a replayable run before tuning.** Extend the existing telemetry recorder with synchronized accepted/rejected detections, frame timestamps, per-axis encoder observation times, estimated drift, both commanded waypoints, backlash state, loss deadline and active settings. Preserve dropped samples as gaps. Export the same samples used by the charts. Start with the existing static-jitter and independent-axis datasets for controls. Collect a separate vector dataset before fitting vector gains. See [system identification](DYNAMIC-TRACKING-SYSTEM-IDENTIFICATION.md) and the [test catalog](TEST-CATALOG.md).
3. **Validate finite-vector acquisition and identity.** Use the existing synthetic and transfer-function tests with known feature positions, a rotated mapping, and directional slack. Compare vector and independent-axis runs on the same stationary, constant-drift and turning paths. Start with the target ahead, to one side and moving against the current mount motion. Inject tripod shake, a similar neighboring feature, clipping, and brief and expired losses. Repeat a stationary and a drifting run on the mount away from the zenith. Use timing data to distinguish camera lag, backlash take-up, and an extra commanded step before changing gains.
4. **Blend the approach and match velocity.** Separate estimated target velocity from the correction that closes the positional gap. Carry the two-axis command velocity between waypoints. As the gap shrinks, taper its closing component while preserving the credible target velocity. A side approach can then join the target path tangentially. When the direction becomes uncertain, shorten the lead while retaining speed evidence for a credible target. A rejected observation supplies neither position nor velocity. Keep the slew level a ceiling, account for remaining slack on each reversal, and dispatch both axes without waiting on an encoder reply between them.
5. **Add observed arcs and celestial behavior.** Compare a local tangent with a short curved fit on subsequent accepted samples. Enable curvature only when its prediction improvement exceeds measured jitter. Send short coordinated segments along the fitted tangent. Offer Direct optical, Observed motion and Celestial-guided behavior in Dynamic Tracking Parameters as each becomes available. For a selected star, Moon, Sun or planet, object class supplies a smoothness prior. Elapsed time, the image and encoder motion establish the local path. An optional ephemeris additionally needs site, UTC, pointing/alignment and object identity. Reset the fit on target change and preserve the optical-loss deadline for every behavior.
6. **Evaluate alternative motor output separately.** Compare the finite-position baseline with leased native rates, then a hybrid if useful near center. Measure AZ/EL packet skew, rate quantization, reversal travel and actual path speed. Validate Stop, command lease expiry and Bridge reconnect before enabling sustained rate output. Keep the operator-selectable independent-axis fallback. Save behavior, output method and tuning in named profiles with migration for existing profiles.

## Acceptance evidence

| Question | Evidence to retain |
| --- | --- |
| Did it catch the target and stay with it? | Time to enter and stay inside a declared pixel tolerance **and** residual image-speed tolerance for a declared dwell. Report along-track lag, cross-track RMS, peak overshoot and field exits. Set tolerances from the recorded stationary jitter and image scale before comparing runs. |
| Was motion smoother without sacrificing acquisition time? | Compare measured angular velocity through waypoint joins, extra reversals, and both axes' settling times against the same independent-axis replay. A smooth command graph alone cannot answer this. |
| Did it keep the correct identity? | Count missed genuine matches and false selections separately. Exercise a blink shorter than the window, a look-alike that persists through it, and a perfect match arriving exactly at the deadline. Expiry must produce zero automatic restarts. |
| Can the mount sustain it? | Retain requested versus achieved speed, frame interval, encoder ages, remaining backlash and Stop tail. Stage higher slew ceilings after bounded results at lower levels. Repeat with a real celestial target below the zenith and retain a sustained run. |

## Other TODOs that affect this work

- **Bridge reliability and motion leases.** The one-hour soak and forced-outage tests answer whether motors stop after command loss and whether the client reconnects with the same selection. Encoder staleness and optical identity loss have separate causes and deadlines. A late Bridge recovery cannot revive an expired selection.
- **Camera cadence and calibration.** Profile acquisition, tracking, JPEG and preview timing before assigning a low FPS cause. The deployed backend-neutral latest-frame buffer carries acquisition timestamps across ZWO, CSI and USB camera modes. Frame-edge Verify, elevation return and mapping reuse across ROI/binning affect the reliability of a physical comparison.
- **Backlash ownership.** Preserve the independent positive/negative take-up evidence and remaining position through a pause. Validate the software estimate on reversals. Establish Backlash Position, firmware read/save/restore and optional guide-port corrections remain separate work. Choose one compensation owner for each output path.
- **Parallel work.** Camera-specific AE/gain controls, multi-camera roles, additional scope connection profiles and packaging can proceed independently of finite-vector replay. They need their own acceptance evidence before being included in a hardware result.
