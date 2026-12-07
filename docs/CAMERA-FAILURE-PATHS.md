# Camera failure paths and recovery evidence

Updated December 7, 2026 (Pacific).

This file records observed camera failures, how to distinguish them, and the
least disruptive recovery. A running dashboard process is not proof of live
video. A cached recovery message is not proof either: the frame sequence must
advance across several reads.

## Pi 5 on the earlier Trixie 32-bit installation detected the ASI120MM Mini and then stopped delivering frames

The same camera subsequently streamed on fresh 64-bit Bookworm and Trixie installations on this Pi 5. Both used the same AArch64 ASI SDK 1.41 binary. The cause of the earlier failures remains open. [Pi 5 installation and measured results](PI5-CAMERA-INSTALL.md)

On December 4 the Pi 5 Model B Rev 1.1 booted Raspberry Pi OS Trixie with a 32-bit userspace. The migration carried over the pi-top's ARMv7 ZWO SDK (1.20.3), camera settings, orientation history and dynamic tracking profiles. On the Pi 5, 234 dashboard and camera software checks and 55 Bridge checks passed. These counts cover software checks run before connecting the camera.

With the camera attached, USB reported device `03c3:120c` on port `3-2` at 480 Mbit/s. The dashboard listed the camera and requested 640 × 480 at 30 FPS. Its raw frame sequence then stayed at 9 and the processed frame at 8 while automatic recovery retried. The SDK reported `ZWO_IOError: Timeout`. The kernel repeatedly logged high-speed USB resets, including before the operator refreshed the camera list. The Pi reported `get_throttled=0x0` at inspection. This identifies a failure in sustained acquisition. The cause of the resets is still open.

For a repeatable comparison, give one process exclusive camera access, record the kernel reset count, and use a fixed short exposure and identical ROI for each SDK trial. Compare successful reads, timeouts, and new resets with the dashboard stopped, then repeat the working configuration through the dashboard. A passing live test requires the raw and processed sequences to keep advancing.

The deployment branch records the Pi 5 application sources from before camera troubleshooting. Calibration data and machine backups are kept separately. [Dashboard checkpoint](https://github.com/mjklopfer/telescope-optical-tracking-control/commit/1c5f6f18ec98f04cd4e23090f5e6581569cbd101) · [Bridge checkpoint](https://github.com/mjklopfer/celestron-telescope-network-control/commit/3b273efe22ff98e549218e0cc95b4e4771970faf)

## White frame after restoring automatic exposure

The December 4 UTC Pi audit recorded automatic integration at 05:15:58.368. The filter rejected a fully saturated frame 0.587 seconds later. Its mean brightness was 255, up from 75.489. The historical control event did not identify why automatic exposure resumed. New target-lock restore events include a reason, such as `timed_expiry` or `grace_expired`. Compare their timestamps with raw frame statistics and the selected centroid before assigning a cause. The [open test](../TODO.md) calls for a steady scene and comparisons with both manual and automatic restore.

## Distinguishing acquisition, tracking and preview

On the selected hardware camera compare successive `raw_frame_sequence` and processed `frame` values from `GET /api/status`. A rising raw sequence with a slower processed sequence means acquisition is advancing. Inspect `pipeline_ms` and `frame_age_at_publication_ms` to locate processing delays. An increasing `raw_frames_skipped` counts buffered frames the consumer bypassed. SDK transport drops have their own counter. `preview_fps` can be empty when nobody requests JPEGs. Compare a single frame or an active viewer with these counters before attempting camera recovery. [Worked example](evidence/2026-12-01-camera-throughput/README.md)

## Common evidence

Use the existing dashboard rather than opening the camera from a second process:

```console
curl -fsS http://127.0.0.1:8000/api/status
curl -fsS -o raw.jpg http://127.0.0.1:8000/api/frame/raw.jpg
systemctl --user status telescope-vision-dashboard.service
journalctl --user -u telescope-vision-dashboard.service -n 200 --no-pager
```

Compare `frame` at least three times over several seconds. Check `capture_fps`,
`camera_recovery`, `camera_device`, `camera_auto`, and `audit_log.path`. The
verbose JSONL audit contains one-second luminance histograms, exposure/gain,
dropped-frame metadata, camera-control transitions and transient rejection.
Camera recovery must not restart the Control Bridge; confirm Bridge status and
both encoder ages separately.

## Failure matrix

| Backend / symptom | Evidence and likely boundary | Recovery order | Status |
| --- | --- | --- | --- |
| ZWO ASI SDK: frame counter stops while process stays live | `/api/status.frame` does not advance; service and Bridge remain live. Cached text may still say `Camera live`. | Press **Recover Camera** once. Require three advancing frames. If it advances only once or stalls again, restart only `telescope-vision-dashboard.service`. | Reproduced at frame 839. In-process recovery advanced one frame then stalled; dashboard-only restart restored sustained ~7 FPS. Root cause remains open. |
| ZWO ASI SDK: full-white flash | Audit shows mean 255, 100% saturated frames adjacent to an exposure-mode transition. This is not ambient illumination if exposure controls changed at the same timestamp. | Keep the last credible frame through every fully saturated frame. Do not accept an all-white third frame as a sustained scene change. Avoid toggling auto/manual exposure while a target lock remains active. | Cause correlated in audit. New filter implemented; physical idle/lock/Learn soak remains open. |
| ZWO startup transition | Browser may briefly show stale/no-video while the SDK initializes; the first hardware frames can be saturated. | Do not call the camera live until structured frames advance. Browser may reload after backend is ready. | Observed after dashboard restart; continuous frames subsequently advanced. |
| ZWO USB access denied after boot | Camera inventory missing or SDK open fails; USB node ownership/permissions show root-only access. | Install `deploy/99-zwo-asi.rules`, reload rules/replug or reboot, then verify the node and SDK capture. | Fixed and reboot-tested on Configuration B. |
| ZWO host-specific continuous-video failure | Single exposures work but continuous SDK video repeatedly times out on one Pi/USB host while the same camera/cable streams on another. | Preserve direct SDK backend; test camera/cable on the reference Pi before changing architecture. Check power, USB topology, firmware variant and bandwidth settings. | Configuration A remains host-incompatible; Configuration B proved the camera and cable at high rate. |
| Picamera2/libcamera frontend timeout | Dashboard and standalone `rpicam-still` both report camera frontend timeout. | Power down; inspect/reseat ribbon and sensor orientation. Test standalone capture before restarting dashboard. | Historical intermittent Configuration A fault; not root-caused. |
| Legacy MMAL/picamera absent | `picamera:0` is unavailable on a Buster-era host or imports fail. | Use the optional legacy dependency/profile only on hosts where Picamera2 is unavailable. Do not remove ZWO/V4L2 backends. | Legacy OV5647 switching with ZWO passed on Configuration B. |
| V4L2/UVC device disappears or changes node | Inventory marks device unavailable or open fails after unplug/replug. | Refresh cameras, select the newly enumerated node/mode, then **Use selected camera**. | Supported path; unplug/reconnect soak remains an open acceptance test. |
| Browser stale overlay but backend advances | Backend `frame` advances while browser does not; WebSocket/MJPEG connection has gone stale. | Reload the browser page before restarting services. | UI/network fault, distinct from capture stall. |

## November 30 ZWO incident

The later post-learning flash was correlated exactly with a forced restoration
of automatic exposure. Three 100%-saturated frames were rejected, but the first
structured recovery frame was still mean 215 with 43% saturated pixels and was
briefly accepted. The filter now restarts its structured-frame confirmation
after full-white rejection, so those white frames cannot satisfy the acceptance
count for the first still-overbright recovery frame.

The ASI120MM Mini dashboard reached frame 839 and stopped advancing. The
process, HTTP endpoint, Bridge and both encoder streams remained live. The
camera recovery text still said live because it was last written by the capture
loop and had no age check. **Recover Camera** caused one new frame but did not
restore sustained capture. Restarting only the dashboard service produced
frames 3, 19 and 34, then continued through 140, 164, 187, 209, 232 and 251 at
about 7 FPS. Bridge state stayed active and encoder feedback stayed fresh.

During the same session, audit evidence showed a transition from manual/frozen
exposure back to automatic exposure followed by frames with mean 255 and 100%
saturated pixels. The earlier filter rejected two frames but accepted the third
as a sustained change. The corrected filter never forwards a fully saturated
frame to preview or tracking; it retains the last credible structured frame
until detail returns.

## Remaining engineering work

1. Attach frame age to the backend camera status; never display `live` solely
   from a cached message.
2. Require three continuing frames before recovery reports success. Do not let
   the capture loop overwrite an in-progress recovery result.
3. Add a bounded camera-worker watchdog and dashboard-only service-restart
   fallback. Keep telescope Bridge ownership and motor state independent.
4. Determine why the ZWO continuous SDK stream occasionally stalls on the
   reference Pi despite remaining stable after service restart.
5. Soak the full-white filter through idle, target-lock exposure hold, Learn,
   lock loss/reacquisition and a genuine abrupt scene-brightness change.
6. Preserve independent ZWO, Picamera2, legacy MMAL and V4L2 roles; no backend
   failure may remove the others from discovery or configuration.

