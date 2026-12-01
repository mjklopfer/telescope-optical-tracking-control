# Candidate A follow-up tail — 2026-11-30

- Source: `candidate-a-tail-20261130T175505.jsonl`
- Samples: 260 over 59.74 seconds
- Camera/optics: ZWO ASI120MM Mini, native ZWO SDK, 640x480, operator-reported
  50 mm spotter scope
- Dynamic profile: `Independent Axis Candidate A`
- Feedback drops: 0

The run began at X -67.7 px/Y -2.2 px (67.74 px geometric error) and reached a
best pre-jump error of 17.05 px at 44.71 seconds. At 50.79 seconds, the optical
lock changed discontinuously from approximately X -16.5/Y -5.0 px to
X +106.5/Y +82.0 px (150.66 px geometric change). At that exact transition,
azimuth and elevation encoder-marker deltas were both zero and commanded-target
deltas were both zero. The discontinuity is therefore classified as an optical
target identity/reacquisition jump, not mount overshoot.

Encoder-following RMS/peak during the retained tail were 0.02177/0.07938 degrees
for azimuth and 0.02393/0.06618 degrees for elevation. The global braking flag
remained false and no feedback dropout occurred. Candidate A reduced the valid
pre-jump error substantially, but this dataset does not prove final mechanical
overshoot performance and must not be scored after the lock jump.
