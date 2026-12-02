# Active work ledger

## December 2 precision centering plateau

On the 1280 × 960 live feed, Precision Track was armed with a 3 px radius and a valid lock. Over four successive samples, X error stayed near −66 px and Y error near +178 px. The absolute encoder counts stayed at AZ 16754508 and EL 16754922 while the requested finite endpoints changed. Both reply ages were fresh. The closeout brakes were released, the software deadband was zero and the motor transmit log recorded a fast GoTo for elevation (command 0x02, target count 16751988 at 10:08:39 UTC). The observations locate the stall downstream of the centroid filter; the mechanical or firmware cause is still unconfirmed.

Live retesting at 1280 × 960 used the same streetlight feature and the ZWO ASI120MM Mini. The Bridge log contains the mount's GoTo reply while counts were stationary. Reopening the dashboard with slow GoTo improved the approach, but one run plateaued near 63 px. Increasing the finite request on stationary axes brought a subsequent run to about 25 px. Allowing a bounded final offset reduced that residual further. During a separate 49-second check, independent template registration found about 1 px of net image movement while the encoders changed by +348 AZ and −498 EL counts.

Precision Track now measures optical progress on engaged axes even while encoders advance. In the first 100 samples with that change, the selected feature reached 2.36 px and was inside 3 px on 26 samples. Final approach and hold use separate thresholds within the user-selected radius. See the [hardware retest and sample data](../artifacts/tracking-tuning/precision-20261202.md) for the individual runs and limits of the result.

## December 2 WiFly address change and reversion (UTC)

Bridge discovery observed the SkyQLink / WiFly RN-171 at `192.168.1.231:2000`, then temporarily at `192.168.1.150:2000`, and again at `.231` after a telescope reset. Both addresses returned module firmware `2.40-CEL` and azimuth and elevation firmware `5.24`. Discovery reported MAC `22:aa:4b:54:a2:bb` at .150 and `00:06:66:54:a2:bb` at .231. The cause of the address and MAC changes is unconfirmed. We did not capture a DHCP lease exchange.

After switching the saved profile back to .231, both encoder replies were about 0.15 seconds old. The link subsequently stalled at that same address. The Pi still listed the WiFly neighbor as reachable, but TCP had 1,470 bytes queued, retransmissions in progress and no recent acknowledgements. The encoder cache was over 150 seconds old. A successful discovery or a short run of fresh replies establishes connectivity only for that interval.

The retained TCP session recovered after a fresh upstream connection at .231. The failure evidence supports retrying that connection before suggesting a telescope reset. The initiating cause of the stall and long-duration hardware reliability remain open. See [Recover the telescope link](USER-GUIDE.md#recover-the-telescope-link) for the operator procedure.

## December 1 vector tracking

The dashboard and camera changes are deployed. The 1280×960 buffered ZWO run sustained a median 8.47 processed FPS. One physical intercept entered the capture radius and the diagonal comparison failed to converge. Documented next steps are matched axis runs, encoder/image timing comparison and a sustained moving-target trial. [Run evidence](evidence/2026-12-01-camera-throughput/README.md) · [Tracking plan](VECTOR-TRACKING-IMPLEMENTATION-PLAN.md)

## Future hardware correction path

- **Pending:** optional ST-4-style guide corrections through the guide-output
  connector on supported cameras such as applicable ZWO models. This is a
  correction-only transport, not a replacement for Celestron AUX/Wi-Fi motor
  control. The option must be capability-gated and remains electrically and
  mechanically unverified on this Alt-Az telescope. In this mode Celestron
  firmware must own tracking and anti-backlash; the dashboard emits bounded
  correction pulses only and disables application backlash compensation.

## Stabilization decisions first recorded November 30

This ledger captures requests made during the current stabilization run so they
are not lost while another fix is in progress. `Implemented` means code exists
and automated checks pass; it does not mean physical acceptance unless the row
explicitly says so.

| Request / defect | Status | Acceptance evidence or remaining work |
| --- | --- | --- |
| Distinguish a healthy Bridge heartbeat from a lost dashboard data client | Implemented and forced-client failure passed; P0 soak pending | Fresh Bridge-cached encoders now bypass the long full-failure cooldown and reconnect only the dashboard client. A controlled socket reset restored both live encoder streams in about three seconds with no Bridge restart. One-hour soak plus forced Bridge-process and telescope-network failures remains release-blocking. |
| Purple manual box | Implemented, live recheck pending | Hold freezes corrections; drag moves the manual point; release reseeds the feature tracker. Add explicit command/result status. |
| Center selected point | Backend command exists; physical result unverified | Last command was accepted during a motor-link disruption. Add visible commanded/waiting/correcting/failure state and retest with fresh encoders. |
| Finite mapped pixel-offset GoTo without continued feature recognition | Pending | Distinct from optical reseed/tracking; retain as an explicit future operation. |
| Keep vibration, lost-lock and optional session-origin travel bound in mainline | Verified in code and deployed | UI controls, backend setters, filtering/reacquisition and travel clamp remain wired under Settings → Dynamic Tracking Parameters. Physical tuning remains pending. |
| Group image curve with candidate detector controls | Implemented | Consolidated under Detection and tracking image processing. |
| Make Verify/Fine Tune behavior truthful | Implemented UI/dispatch; physical acceptance pending | Verify and ordinary Fine Tune use the adaptive probe; the preserved six-trial refinement is explicitly experimental. The UI names missing prerequisites and tracking-active lockout instead of silently ignoring Run. |
| Load and verify saved calibration profiles | Implemented; physical recheck pending | Latest profile auto-load and timestamped history selection exist. Verify does not silently replace the saved measurement. |
| Retain calibration history for ten days | Implemented | Timestamped calibration snapshots are retained and exposed to the UI; expiry/history behavior remains covered by tests. |
| Clarify Celestron slew levels 1–9 | Implemented | General Celestron scale; displayed degrees/second are labeled approximate implementation references that vary by mount and load. |
| Separate motor-link status from optical correction authorization | Implemented and deployed | Tracking state now requires a current credible visible lock; the motor/encoder link remains independently supervised. |
| Dynamic near-center response control | Implemented containment; physical acceptance pending | Finite-target taper, ramps, PD/deadband, vibration and backlash-phase status are deployed. A correction accumulates until fresh encoder motion, then rebases from feedback. A 20/30-pixel-equivalent capture/release brake now suppresses the observed extra final AZ/EL step. Native rate-band control and physical acceptance of the implemented drift estimate remain open. |
| Save/load complete Dynamic Tracking parameter profiles | Implemented; restart proof passed | Named JSON profiles round-trip controller, prediction, dominant-axis priority, vibration, lost-lock, rate-limit and travel-bound settings. The active name and exact Candidate B values restore after PositionController startup; loading an enabled bound rebases from fresh encoders. |
| Start independent-axis acquisition on the larger calibrated error | Implemented and deployed; physical A/B pending | Candidate B compares mount-space AZ/EL error, uses 1.15 switch hysteresis and initially suppresses the secondary axis. Current priority is exposed in telemetry. It is not coordinated-vector motion. |
| Retain/re-establish backlash position | Partial; release-quality behavior pending | Direction and fractional slack persist during the live process; each new correction requires fresh encoder movement before rebasing, so stale engagement cannot suppress take-up. Continuous post-Stop coast observation and Establish Backlash Position remain TODO; restart/power loss/unobserved manual movement must invalidate phase. |
| Keep image and jog orientation semantics separate | Implemented | Image orientation changes preview/click/tracking coordinates and invalidates the current lock; jog-button reversal changes only operator controls. |
| Make encoder-marker zero unambiguous | Implemented | The action is visual/session-relative only; it sends no motion and performs no telescope alignment. |
| Verify feature reaches frame edge | Release blocker | Deployed 10-pixel outward feature-ROI Stop guard. Full virtual fixed-box/centroid behavior and four-edge physical acceptance remain open. |
| Telescope temporarily leaves LAN | Persistent recovery implemented; soak remains release-blocking | The Bridge supervisor keeps management port 3000 alive, reports upstream endpoint/error/retry state and retries the existing AUX relay without a systemd loop. Two telescope resets restored the same RN-171 and both fresh encoders while the supervisor remained live. The deployed scope selector reuses companion discovery. The one-hour forced-failure soak remains open. |

