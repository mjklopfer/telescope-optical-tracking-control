# Instrumented Intercept Run - 2026-11-30 17:45 Pacific

Raw data: `intercept-20261130T174520.jsonl`

This was a real-camera, real-mount, diagonal intercept observed through the
read-only dashboard status API. The operator selected the target and controlled
START/STOP; the recorder issued no motor commands.

Test optics and camera:

- **Camera:** ZWO ASI120MM Mini through the native ZWO ASI SDK (`zwoasi:0`).
- **Capture:** 640x480; requested processing cap 30 FPS. Actual live FPS was
  exposure/scene dependent and approximately 5.4 FPS near the end of the run.
- **Optics:** operator-reported 50 mm spotter scope.

## Capture

- 638 synchronized samples over 147.67 seconds.
- 205 pre-intercept locked/OFF samples, 314 active locked samples and 119
  post-Stop locked/OFF samples.
- Tracking-active interval: 71.71 seconds.
- Bridge/encoder feedback-drop samples during tracking: 0.
- Post-Stop encoder movement over the explicit eight-second check: AZ 0.0000
  degrees, EL 0.0000 degrees. Stop did not leave latched motion in this run.

The broad pre-intercept set includes the operator moving the selection and must
not be used as static jitter. The final ten settled seconds immediately before
START contained 41 samples:

- image-X jitter spread RMS: 0.0716 px;
- image-Y jitter spread RMS: 0.3713 px;
- combined spread RMS: approximately 0.3781 px.

## Intercept response

- Initial optical error: X +191.51 px, Y +165.98 px; magnitude 253.43 px.
- Best observed magnitude: 6.18 px at 22.55 seconds.
- Final active error: X +3.96 px, Y +12.10 px; magnitude 12.73 px.
- X zero crossings above the one-pixel exclusion band: 2, at approximately
  18.21 and 19.29 seconds.
- Y zero crossings: 2, at approximately 9.86 and 18.21 seconds.
- AZ encoder-following RMS/peak: 0.02199/0.07517 degrees.
- EL encoder-following RMS/peak: 0.03199/0.08152 degrees.
- Approach scale ranged from 1.00 down to approximately 0.13.
- Global braking samples: 0.

After Stop, the optical point changed by about +0.54 px X and +2.94 px Y across
the broader recorded OFF interval even though the explicit encoder check showed
no encoder movement. Treat this as optical/scene/settling evidence, not commanded
mount movement.

## Active settings

- proportional lead: 0.55;
- derivative damping: 0.10 seconds;
- correction deadband: 0.02 degrees;
- approach zone: 120 px;
- minimum step scale: 0.12;
- taper exponent: 1.5.

The original settings were saved on the Pi as Dynamic Tracking profile
`Baseline 2026-11-30 Intercept A`.

## Independent-axis Candidate A

Candidate A was applied and saved as `Independent Axis Candidate A`. It changes
only the existing independent-axis convergence controller; coordinated vector
motion is not enabled or evaluated by this profile.

| Parameter | Baseline | Candidate A |
| --- | ---: | ---: |
| Prediction horizon | 0.05 s | 0.05 s |
| Position gain | 0.55 | 0.40 |
| Derivative braking | 0.10 s | 0.20 s |
| Center deadband | 0.020 degrees | 0.010 degrees |
| Approach zone | 120 px | 180 px |
| Minimum step scale | 12% | 8% |
| Taper exponent | 1.5 | 2.0 |
| Acceleration ramp | 0.75 s | 0.75 s |
| Deceleration ramp | 0.25 s | 0.75 s |

Rationale: the run had a sub-pixel static noise floor, two zero crossings on
each image axis, a best intercept that degraded afterward, and higher elevation
following error. Candidate A reduces the finite correction, begins tapering
earlier, increases damping and permits a smaller residual before entering the
deadband. It is a provisional A/B candidate, not an accepted new default.

## Interpretation

The correction reached a good six-pixel intercept, crossed twice on both image
axes and then degraded to a larger residual instead of holding the best result.
Elevation dominated encoder error and remained active after azimuth was
effectively settled. The global `braking` flag is true only when both corrected
motor-axis values become zero simultaneously; therefore it did not describe
per-axis braking in this run.

Before changing control behavior, add per-axis braking/settled telemetry and log
every target dispatch. A conservative A/B candidate should reduce approach gain,
begin taper earlier, add derivative damping and lower the deadband based on the
measured sub-pixel static floor. It remains a provisional candidate until replay
and a second bounded physical run show lower RMS/overshoot without materially
slower acquisition.
