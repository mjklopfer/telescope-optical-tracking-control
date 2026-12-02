# Pi 3B+ dashboard frame-rate investigation, December 1

The live dashboard advanced five frame IDs in 3.06 seconds with the ASI120MM Mini
at 1280×960, a 15 FPS request, a selected template, and motor output off.
Exposure read back at 1.65 ms. The dashboard reported 529 ms for its integrated
cycle. In that build the timer ended before focus scoring and publication.
The displayed FPS also included earlier camera settings in its average.

## Isolated processing comparison on the same Pi

The running dashboard kept exclusive camera ownership. A separate process
decoded one JPEG from its raw-frame endpoint and passed the grayscale array
to the normal dashboard frame loop through an in-memory capture adapter.
Both builds used the same frame, template, frame-motion estimation and JPEG
publication. The 640×480 replay used a resized copy and proportionally smaller
box. The 1280×960 box was 154×115 pixels. No motor endpoint was configured.
Twelve frames per condition were processed, and throughput used the final nine
inter-publication intervals. The live dashboard continued to share the Pi CPU.
These are short processing comparisons. The replay excludes USB wait, live
SDK metadata reads, scene changes and physical mount motion.

| Replay condition | Installed build, FPS | Optimized build, FPS |
| --- | ---: | ---: |
| 1280×960, template locked | 1.38 | 3.05 |
| 1280×960, no target | 1.94 | 7.49 |
| 640×480, template locked | 5.25 | 11.28 |
| 640×480, no target | 6.85 | 21.94 |

A separate five-sample median measured 184 ms for one original brightness
statistics pass at 1280×960. The installed dashboard performed two passes.
The histogram prototype took 4.2 ms. The update derives mean, median,
standard deviation, brightness bins, extremes and saturation counts from
one 256-bin histogram and reuses the previous credible frame's statistics
when rejecting a whiteout. It also computes the same Laplacian focus variance
using a 16-bit intermediate and keeps template inputs grayscale.

In the optimized full-resolution locked replay, median tracking and lock time
was 191 ms, focus 47 ms, frame motion and camera audit 42 ms, and preview JPEG
36 ms. JPEG encoding runs even with no browser consuming preview. The API now
has per-frame stage timings in `pipeline_ms`; direct Python ZWO SDK capture
also reports `zwo_sdk_read_ms` for wait and metadata within capture time.
Processed FPS uses recent publication times. Actual hardware acquisition FPS
requires independent acquisition instrumentation.

This replay isolated tracking and preview costs. The subsequent buffered live
runs below measured camera acquisition, tracking and delivered preview independently.

[Per-condition timing data](replay-results.json) · [Standalone SDK measurements](../../CAMERA-CAPTURE-LAB.md)

### Full-resolution motion and reacquisition

The live audit for 21:17:26–21:17:40 UTC recorded three transitions into
optical recovery during vector tracking with the template tracker. Each
transition occurred 0.70–0.72 s after the last accepted observation, with zero
invalid template frames. The operator selected a new point during this
interval. The audit contained no target-expired event through 21:19:50 UTC.
A subsequent status sample showed 1280×960, 1.48 processed FPS and a live lock.
The older audit did not record which continuity check rejected each sample.

The whole-frame translation check previously required less than 0.25 s between
observations. The candidate compares the two image timestamps that produced
the scene shift with the two used for the centroid displacement. This admits
corroborated slow-frame moves and excludes scene shifts measured across a
different pair. Recovery events now include the vector decision and its
evidence. Three focused tests passed on the Pi, including a full-resolution
diagonal step at a 0.70 s interval and a mismatched image pair. Physical
validation followed in two 30-second runs.

### Buffered live runs on the ZWO ASI120MM Mini, 50 mm spotter

Both runs used 1280×960, a request of 15 FPS, the template tracker, vector
motion and a 1.010633°/s slew ceiling. A desktop client consumed MJPEG and
sampled the status API. Rates below are median rolling rates reported by the
dashboard. Preview throughput was measured independently at the client.

| 30-second run | Raw camera FPS | Processed FPS | Delivered preview FPS | Median frame age at publication |
| --- | ---: | ---: | ---: | ---: |
| Acquisition buffer and on-demand JPEG | 13.99 | 3.06 | 3.02 | 368 ms |
| Buffer, coarse template search with full-resolution confirmation, 2 Hz focus sampling, brake reset | 13.99 | 8.47 | 8.43 | 145 ms |

In the first run Y error fell from +82.5 to +9.6 px and stayed positive.
All 87 sampled frames were locked. The speed readout retained the last ramp
value after closeout requested Stop. The second build resets the speed ramp
on a capture brake and retains the backlash estimate.

The second run restored a different selected feature. Initial image error was
(−72.6, −40.7) px and final error was (−76, −38) px. Of 151 sampled frames,
143 reported LOCKED and eight reported REACQUIRING. This run demonstrated
the frame-rate improvement under live motion and failed the centering check.
The differing target and approach directions preclude a braking A/B conclusion.
Further tests must correlate relative image motion, finite motor targets and
time-aligned encoder movement on both calibrated axes.

[First run samples](buffered-intercept.json) · [Second run samples](buffered-intercept-refined.json)

### Live buffer resizing and browser display check

On the same Pi and ZWO, the running buffer filled at both 8 and 24 frames at
640×480. Switching the camera to 1280×960 retained the selected 24-frame
depth, populated all slots with 960×1280 uint8 arrays, and used 29,491,200
bytes of image storage. Changing back to 16 retained the most recent samples
and used 19,660,800 bytes. The camera reached about 14 FPS. Reconfiguring
the camera entails a driver reopen. The tracker consumes the newest complete
sample after the switch.

In a desktop Chrome check the prior feature selection was reapplied with
motor output off. Each browser mode had four seconds to settle followed by
12 one-second status samples. Full and reduced previews used the same
1280×960 tracking input and 15 FPS request.

| Browser preview | Raw camera FPS | Processed FPS | Browser draw FPS | Frame age at publication |
| --- | ---: | ---: | ---: | ---: |
| Full width | 14.00 | 3.87 | 2.57 | 304 ms |
| 640 px wide | 14.00 | 3.76 | 3.75 | 297 ms |
| Off | 14.00 | 3.92 | Off | 299 ms |

The target was locked at the end of all three windows. One live sample put
210 ms in tracking and lock checks. The camera kept advancing in each
window, including with the preview off. These runs measure different layers
and do not establish an improvement in locked processing FPS over the earlier
8.47 FPS run. Investigate the template search and full-resolution fallback
on matched frames next.

An isolated Pi timing comparison on a full-size image measured 46.5 ms
for full-frame focus and 6.9 ms for sampled focus. A 160×120 motion grid
failed the slow diagonal continuity regression. The deployed implementation
retains the 192×144 correlation grid and uses an integer area reduction
before the final resize. On the diagonal fixture, preparation took 11.3 ms
versus 31.0 ms in the original single resize, and both recovered the applied
40-by-20-pixel translation.

## Recording from the integrated acquisition ring

The active ZWO ASI120MM Mini stayed at 1280×960, with 15 FPS requested. A Pi-local reader received 30 consecutive frames spanning 2.071 seconds (14.0 FPS). The tracking pipeline processed 31 frames during that check. A Windows receiver decoded 16 FFV1 frames and observed 41 skipped source frames. A secondary 640×480 CSI recording on the same dashboard decoded eight frames with zero skips while the primary processed 39 more frames. These tests exercised camera acquisition and processing with motor output idle. See the [per-stream measurements](external-recording.json).

The source timestamp and sequence identify gaps independently of the recorder's playback frame rate. Sustained full-rate delivery over Wi-Fi remains open.

A second Windows recording used the same Pi-local reader with software H.264 lossless encoding before SSH transfer. At 1280×960 with two encoder threads, ultrafast preset and QP 0, FFmpeg delivered 42 decodable frames and the reader skipped 30 source frames over 5.096 s. This short test did not reach the 14 FPS source rate. Compare local disk recording and a lower-bandwidth preview codec under the same scene before selecting a production remote recording path. [Encoded run measurements](encoded-recording.json)
