# Runtime requirements and capability verification

The authoritative machine-readable dependency manifest is
[`runtime-requirements.json`](../runtime-requirements.json). Do not infer a
working camera or tracker from a package name alone: the preflight tool checks
the actual import, OpenCV symbols and camera backends available to the running
Python interpreter.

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
- **USB/UVC:** a driver-created `/dev/video*` device accessible to the service
  user.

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
