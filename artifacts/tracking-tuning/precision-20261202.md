# Precision centering on a streetlight feature

On December 2, 2026, the final Pi build held the selected feature within the 3 px ring in 143 of 150 samples over 159.6 seconds. Median radial error was 1.45 px and the largest was 3.30 px. The camera was a ZWO ASI120MM Mini on the 50 mm spotter, configured at 1280 × 960 with a requested rate of 15 FPS. The dashboard used coordinated vector tracking, center aim, 3 px jitter tolerance and the optional post-move shake filter off.

The initial live run plateaued more than 180 px off center while fresh encoder replies and fast GoTo acknowledgements continued. After the first reload the original feature was matched against a saved raw frame and was about 223 px from the aim point before arming. Subsequent runs started from the position reached by the preceding build. The comparisons describe this sequence and do not establish relative acquisition times from identical starting positions.

| Recorded phase | Samples with a centroid | Median error (px) | Best (px) | Last (px) | Inside 3 px |
| --- | ---: | ---: | ---: | ---: | ---: |
| Finite slow GoTo on final approach (`retest`) | 36 | 63.38 | 61.25 | 64.99 | 0 |
| Increase request toward calibrated residual on stationary replies (`reach`) | 75 | 26.02 | 24.53 | 25.02 | 0 |
| Add bounded finite stopping-offset allowance (`offset`) | 214 | 5.66 | 4.00 | 5.66 | 0 |
| Check optical progress after gear engagement (`optical-progress`) | 100 | 3.86 | 2.36 | 2.62 | 26 |
| Same build, later hold window (`hold`) | 100 | 3.14 | 2.16 | 3.06 | 38 |
| Aim for inner 1.5 px during approach, release outside 3 px (`inner`) | 150 | 1.45 | <0.01 | 2.94 | 143 |

The [sample file](precision-20261202.jsonl) contains the selected centroid's X and Y errors from the active aim point, frame number, UTC time, lock state, motor status and finite command mode. Encoder counts have explicit axis labels where available. Radial error is the Euclidean length of the error pair. The offset phase includes two sampling windows and one reacquisition sample with no centroid. Use the sample timestamps for time-series analysis. The monitor began after arming, so its first saved value can be closer than the pre-arm position.

An independent template match over 49.5 seconds during the offset trial saw approximately 1 px of net scene translation while AZ advanced 348 counts and EL decreased 498 counts. Encoder travel alone therefore could not establish optical convergence in that interval. Backlash and firmware stopping behavior remain possible contributors. The tests do not identify the mechanical cause.

## Regression coverage

Run `python -m unittest test_position_control test_vision_dashboard` in the dashboard repository. The precision cases exercise opcode transitions, feedback freshness, axis-specific bounded assistance, optical progress on engaged axes, capture hysteresis and convergence of a simulated mount that stops 0.020° short. The companion Bridge test `test_bridge_mode.BridgeTests.test_fast_to_slow_goto_same_endpoint_reaches_both_axes` checks relay delivery of both GoTo commands to both axes.

Physical follow-up is to repeat from fresh offsets on both sides of center, compare the shake filter settings and measure sustained tracking of moving sky targets. These readings apply to the selected feature and camera configuration.
