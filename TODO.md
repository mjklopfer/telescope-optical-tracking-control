# Development priorities

Status date: **November 29, 2026**

This is the authoritative list of unfinished work. Completed ZWO transport
experiments remain in the investigation log, not in this queue.

## Next release gates

- [ ] Run a 30-minute ASI120MM Mini camera-only soak on Configuration B at 640x480.
  Record achieved processing FPS, SDK dropped frames, stale-frame events and
  recovery count.
- [ ] Unplug/reconnect the ZWO camera during a supervised test and verify the
  dashboard remains available, reports the failure clearly and recovers without
  restarting the Control Bridge.
- [ ] Install and verify the dashboard user service on Configuration B with the ZWO
  environment profile. Confirm port 8000 and advancing frames within one minute
  of reboot without launching the port-8010 lab.
- [ ] Start the companion Control Bridge on the same host or a reachable LAN
  host and verify fresh encoder replies, manual jog/Stop and the dashboard's
  Bridge recovery controls before any closed-loop optical test.
- [ ] Perform a bounded terrestrial or below-70-degree celestial mapping and
  tracking test. Log pixel error, encoder motion, target confidence, reconnects,
  achieved command rate and overruns for both axes.

## Camera and recording work

- [ ] Replace Configuration B's incompatible OpenCV 3.2 AVI writer in Camera Capture
  Lab with a bounded FFmpeg recorder, then verify that the saved file decodes
  while preview and capture remain live.
- [ ] Give each enabled camera role an independently supervised capture worker
  so ZWO Primary tracking can run concurrently with CSI or V4L2 preview/imaging.
  A failure in one backend must not stop the others.
- [ ] Preserve the current direct SDK path as the normal ZWO backend. Keep
  Allsky opt-in and diagnostic only.
- [ ] Retest Configuration A only if that setup must use the ZWO
  camera. Its continuous-video failure remains host-specific and does not
  invalidate the working Configuration B path.

## Control architecture and tracking work

- [ ] Make the Control Bridge the authoritative persistent telescope-session
  owner and expose motion/status through its local management API. Avoid a
  second independent telescope TCP owner in the dashboard.
- [ ] Run a one-hour Bridge/encoder soak with representative rate and Stop
  commands, measured latency and deterministic recovery from an intentionally
  broken telescope socket.
- [ ] Validate bounded encoder-loss coasting and reconciliation away from the
  zenith keyhole. Explicit Stop/OFF must remain immediate.
- [ ] Characterize minimum effective slew rate and backlash before recommending
  or writing telescope backlash values.

## Completed in the current checkpoint

- [x] Verified the ASI120MM Mini and cable at approximately 97 FPS at 320x240,
  54 FPS at 640x480 and 13.5 FPS at 1280x960 in the isolated Configuration B benchmark.
- [x] Integrated the direct ZWO SDK backend into the full port-8000 dashboard.
  The verified 640x480 run processed approximately 24-25 FPS.
- [x] Fixed reboot-time ZWO access with `deploy/99-zwo-asi.rules`; the underlying
  failure was a `root:root 0664` USB node, not a camera or cable defect.
- [x] Read exposure/gain limits and automatic-control support from the selected
  ZWO hardware. Label FPS choices as tested requested caps rather than
  hardware-advertised modes.
- [x] Retained Camera Capture Lab as a separate port-8010 diagnostic. It does
  not auto-launch and must not compete with the full dashboard for camera
  ownership.

## Do not repeat as generic fixes

- Do not flash original full-size ASI120MM/MC compatibility firmware onto the
  ASI120MM Mini (`03c3:120c`).
- Do not treat absence from `/dev/video*` as a ZWO detection failure; the native
  ASI backend uses the vendor SDK/libusb path.
- Do not run Camera Capture Lab and the full dashboard against the same ASI
  camera simultaneously.
- Do not reintroduce an ad-hoc boot-time `chmod`; install the vendor-scoped udev
  rule instead.
