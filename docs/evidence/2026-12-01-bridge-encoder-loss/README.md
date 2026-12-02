# Encoder traffic around the final upstream replies

In the 30 seconds ending at the last position reply the Bridge logged 116 position queries for each axis and 47 azimuth and 33 elevation replies. An earlier 30-second window also contained 113 queries per axis. In the subsequent 26.67 seconds the Bridge logged another 87 queries per axis and zero replies. The hand controller also became unresponsive during this incident. These counts establish what the Bridge sent and received. They cannot identify which command, device or link caused the freeze.

The dashboard now coalesces pending encoder reads per axis. Healthy encoders retain the scheduled 4 Hz cadence. For an unanswered query the retry interval grows from 0.5 s to 1 s and then 2 s. Motion commands and the other axis proceed independently. The current build still needs a long tracking run under comparable conditions.

Run `python tools/bridge_poll_analysis.py --help` for the analyzer and see [the window counts](poll-summary.json). AUX position replies have no per-query transaction ID. Unmatched counts within a time window are estimates and depend on replies crossing the window boundary.

## Live follow-up

With only position queries on the data link over a two-minute idle sample, the median interval between replies was 0.25 s on both axes. Both had an 8.17 s gap. The Bridge forwarded six reads per axis across that gap, at offsets of 0.06, 0.56, 1.56, 3.57, 5.57 and 7.57 seconds. During tracking a different interval had position reply gaps of 12.10 s on azimuth and 10.52 s on elevation. The Bridge forwarded eight and seven position queries respectively. The management endpoint reported the same live service and an upstream connection. These samples show delayed incoming position replies even with outgoing activity.

A separate [Precision Track observation](precision-observation.json) retained feature ID 1 across eight sampled snapshots with Y error around 186 px and no encoder count change. Physical centering and elevation repeatability remain open.
