# Runtime requirements and capability verification

The authoritative machine-readable dependency manifest is
[`runtime-requirements.json`](../runtime-requirements.json). Do not infer a
working camera or tracker from a package name alone: the preflight tool checks
the actual import, OpenCV symbols and camera backends available to the running
Python interpreter.

The December 1 deployed build uses the existing Python threading, NumPy and OpenCV dependencies for acquisition buffering and preview. The operator menu requires JavaScript in the browser. For a runtime check, compare successive raw sequence numbers and processed frame IDs on `/api/status` while a viewer requests `/video_feed`. The [integrated Pi test](evidence/2026-12-01-camera-throughput/README.md) gives the camera mode, workload and measured rates.

## Required for every dashboard installation

- Supported Python: 3.10 or newer.
- FastAPI, Uvicorn, WebSockets and psutil.
- NumPy and OpenCV with the core capture, contour, template-matching and JPEG
  functions listed in the manifest.
- At least one usable camera backend: ZWO ASI SDK, Picamera2/libcamera, legacy
  Buster picamera/MMAL, or V4L2.

## Required for KCF, MOSSE or CSRT feature locks

The Python environment must expose at least one of `TrackerKCF_create`,
`TrackerMOSSE_create` or `TrackerCSRT_create`, either directly under `cv2` or
under `cv2.legacy`. These symbols normally come from an OpenCV-contrib build.

`opencv-contrib-python>=4.8` is the supported-installation recommendation, but
the runtime symbol check is authoritative. Current ARM32/Python 3.7 wheels may
not exist. Installing a random desktop wheel on the verified Buster Pi is not a
safe upgrade path; use the threshold fallback, build a compatible contrib
OpenCV, select the built-in Template tracker, use threshold-object tracking, or
migrate that host to a supported OS/Python combination.

The dashboard no longer treats missing contrib trackers as a camera failure.
It keeps frames live. The built-in Template tracker is portable and is used by
the deterministic textured-Moon test; threshold-object tracking remains the
automatic fallback when a requested contrib tracker is unavailable.

## Camera-specific requirements

- **ZWO ASI:** `zwoasi`, the native `libASICamera2` SDK (`.so` or vendor `.bin`),
  the repository udev rule, and USB access. `ZWO_ASI_LIB` may name the exact
  SDK file used by the service. Use `tools/install_zwo_asi_support.sh`.
- **Modern Raspberry Pi CSI:** Picamera2 and libcamera packages.
- **Buster CSI compatibility:** legacy `picamera` and enabled MMAL camera
  support. This is compatibility-only, not the supported new-install profile.
  Buster's system Python 3.7 must remain installed and unchanged. Run this
  application from a separately built Python 3.10 interpreter and a private
  application virtual environment. Do not repoint `/usr/bin/python3` or install
  replacement Python packages into the operating-system interpreter.
- **USB/UVC:** a driver-created `/dev/video*` device accessible to the service
  user.

## Buster runtime constraint

The Buster Pi 3B+ hardware path was tested successfully: ZWO continuous video,
legacy MMAL CSI capture, camera switching, dashboard service, Bridge service and
bounded motor motion all ran on that host. The historical deployment used a
pinned Python 3.7 environment, which is evidence for the hardware and backend
path only. The maintained application now requires Python 3.10 or newer.

For continued Buster use, install Python 3.10 side-by-side from source (or from
an equivalently isolated trusted package), then create only this application's
virtual environment with that interpreter. Preserve the system Python 3.7 for
Buster utilities. The Pi 3B+ source build is expected to be slow. The Python
3.10 Buster build, service migration and full regression run are still pending
physical validation; until they pass, describe Buster support as experimentally
validated hardware with a pending supported-runtime migration.

## Verify an installation

```console
.venv/bin/python tools/runtime_preflight.py --json
```

Require full feature tracking instead of accepting the threshold fallback:

```console
.venv/bin/python tools/runtime_preflight.py --json --require-feature-tracker
```

The managed Pi launcher runs the non-blocking preflight at every start and
writes `logs/runtime-preflight.json`. A degraded report permits a documented
fallback. A blocked report is printed before the dashboard attempts startup.

## Persistent application state

The dashboard data directory defaults to
`~/.telescope-optical-tracking-control` unless the service overrides it. Named
Dynamic Tracking parameter profiles are stored in
`dynamic-tracking-profiles.json` beneath that directory. Calibration/mapping,
camera and audit files remain separate. A missing profile file is not fatal; it
means no named dynamic-control profiles have been saved yet.

## Optional recording tools

Camera Capture Lab uses the FFmpeg executable for FFV1 recording. Its recording regression uses ffprobe to count decoded frames. Dashboard acquisition streaming uses the camera ring directly. Install FFmpeg on the receiving machine to save that stream as video.
