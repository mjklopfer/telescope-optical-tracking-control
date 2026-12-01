# Active work ledger

## Future hardware correction path

- **Pending:** optional ST-4-style guide corrections through the guide-output
  connector on supported cameras such as applicable ZWO models. This is a
  correction-only transport, not a replacement for Celestron AUX/Wi-Fi motor
  control. The option must be capability-gated and remains electrically and
  mechanically unverified on this Alt-Az telescope.

Updated: 2026-11-30

This ledger captures requests made during the current stabilization run so they
are not lost while another fix is in progress. `Implemented` means code exists
and automated checks pass; it does not mean physical acceptance unless the row
explicitly says so.

| Request / defect | Status | Acceptance evidence or remaining work |
| --- | --- | --- |
| Distinguish a healthy Bridge heartbeat from a lost dashboard data client | Implemented; P0 soak pending | Reconnects only the dashboard client first, preserves target/ON intent, and escalates only if fresh encoders do not return. 124 dashboard tests and Pi deployment pass; a one-hour soak plus forced client, Bridge-process and telescope-network failures remains release-blocking. |
| Purple manual box | Implemented, live recheck pending | Hold freezes corrections; drag moves the manual point; release reseeds the feature tracker. Add explicit command/result status. |
| Center selected point | Backend command exists; physical result unverified | Last command was accepted during a motor-link disruption. Add visible commanded/waiting/correcting/failure state and retest with fresh encoders. |
| Finite mapped pixel-offset GoTo without continued feature recognition | Pending | Distinct from optical reseed/tracking; retain as an explicit future operation. |
| Keep vibration, lost-lock and optional session-origin travel bound in mainline | Verified in code and deployed | UI controls, backend setters, filtering/reacquisition and travel clamp remain wired in the collapsed Dynamic Tracking Parameters menu. Physical tuning remains pending. |
| Group image curve with candidate detector controls | Implemented | Consolidated under Detection and tracking image processing. |
| Make Verify/Fine Tune behavior truthful | Implementing | Verify and ordinary Fine Tune use adaptive probe. Add separate known experimental six-trial Fine Tune choices. Tests pending. |
| Load and verify saved calibration profiles | Implementing | Latest profile auto-load exists. Add explicit reload plus timestamped ten-day history selector. Tests pending. |
| Retain calibration history for ten days | Implementing | Separate history file and snapshot loader in progress. Tests pending. |
| Clarify Celestron slew levels 1–9 | Implemented | General Celestron scale; displayed degrees/second identified as COSMOS 90GT measured references. |
| Separate motor-link status from optical correction authorization | Implemented and deployed | Tracking state now requires a current credible visible lock; the motor/encoder link remains independently supervised. |
| Dynamic near-center response control | Implemented; physical tuning pending | Finite-target taper, ramps, PD/deadband, vibration and backlash-phase status are deployed. Native rate-band hybrid remains TODO. |
| Save/load complete Dynamic Tracking parameter profiles | Implemented; physical comparison pending | Named JSON profiles round-trip controller, prediction, vibration, lost-lock, rate-limit and travel-bound settings. Loading an enabled bound rebases from fresh encoders. |
| Keep image and jog orientation semantics separate | Implemented | Image orientation changes preview/click/tracking coordinates and invalidates the current lock; jog-button reversal changes only operator controls. |
| Make encoder-marker zero unambiguous | Implemented | The action is visual/session-relative only; it sends no motion and performs no telescope alignment. |
| Verify feature reaches frame edge | Release blocker | Deployed 10-pixel outward feature-ROI Stop guard. Full virtual fixed-box/centroid behavior and four-edge physical acceptance remain open. |
| Telescope temporarily leaves LAN | Partial recovery; release blocker | Systemd/Bridge retry and dashboard client recovery work; existing discovery confirmed same-IP return without reset. Integrating bounded discovery into the recovery state machine remains open. |

