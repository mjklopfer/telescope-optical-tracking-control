# Retained example profile exports

These JSON files preserve the format and measured settings used during the
November and December 2026 physical tracking work with a ZWO ASI120MM Mini and the
operator-reported 50 mm spotter scope. They are evidence and starting points,
not universal mount calibration values.

- `zwo-asi120mm-mini-50mm-measured-mapping.example.json` contains the measured
  640x480 camera-to-mount matrix, its inverse and the directional backlash
  priors available during that run. A different camera orientation, optical
  train or field of view requires Verify or Learn.
- [December 3 paired 1280×960 mapping](zwo-asi120mm-mini-50mm-1280x960-paired.json) combines the two native axis measurements taken at calibration slew ceiling 5. The positive/negative azimuth seeds are 0.16135° and 0.19665° from the earlier measured prior. Elevation contributed fresh paired reversal estimates of 0.10479° and 0.09180°. The export includes signed probe travel, both optical displacement vectors and the inverse matrix. In the installed dashboard history, select **December 3, 5:02:59 PM Pacific — Azimuth + Elevation — complete**. Physical centering with this combination remains to be checked.
- `candidate-b-dominant-first.example.json` is a loadable-format example of the
  experimental Dynamic Tracking profile. It preserves the controller values
  used for the retained Candidate B tests. Physical A/B acceptance and
  sustained moving-target acceptance remain open.

Runtime files live beneath the application's data directory as
`vision-orientation-profiles.json` and `dynamic-tracking-profiles.json`. Do not
blindly replace runtime files with these examples. Use the dashboard profile
controls, then Verify the camera-to-mount mapping on the installed hardware.
