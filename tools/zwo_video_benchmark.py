#!/usr/bin/env python3
"""Benchmark a ZWO camera's continuous-video path without dashboard overhead.

This deliberately opens the camera once, starts video capture once, and then
reads successive frames.  It does not use still exposure calls, flush frames,
write image files, or change controls inside the capture loop.
"""

from __future__ import annotations

import argparse
import json
import time

import zwoasi as asi


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sdk", default="/usr/local/lib/libASICamera2.so")
    parser.add_argument("--camera", type=int, default=0)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--bin", type=int, default=1, dest="binning")
    parser.add_argument("--exposure-us", type=int, default=512)
    parser.add_argument("--gain", type=int, default=0)
    parser.add_argument("--bandwidth", type=int, default=40)
    parser.add_argument("--high-speed", type=int, choices=(0, 1), default=0)
    parser.add_argument("--seconds", type=float, default=15.0)
    parser.add_argument("--timeout-ms", type=int, default=750)
    parser.add_argument("--minimum-fps", type=float, default=8.0)
    parser.add_argument(
        "--controls-after-start",
        action="store_true",
        help="Match ZWO's Python demo by starting video before applying controls",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    asi.init(args.sdk)
    names = asi.list_cameras()
    if not names:
        raise RuntimeError("No ZWO camera found")
    if args.camera < 0 or args.camera >= len(names):
        raise ValueError(f"Camera index {args.camera} is outside 0..{len(names)-1}")

    camera = asi.Camera(args.camera)
    frames = 0
    timeouts = 0
    other_errors: list[str] = []
    first_frame_seconds = None
    dropped_start = None
    dropped_end = None
    started = None
    try:
        try:
            camera.stop_exposure()
        except Exception:
            pass
        try:
            camera.stop_video_capture()
        except Exception:
            pass

        controls = camera.get_controls()
        bandwidth = controls.get("BandWidth")
        if bandwidth:
            args.bandwidth = max(
                bandwidth["MinValue"], min(args.bandwidth, bandwidth["MaxValue"])
            )
        dropped_start = camera.get_dropped_frames()
        if not args.controls_after_start:
            if "HighSpeedMode" in controls and args.high_speed:
                camera.set_control_value(asi.ASI_HIGH_SPEED_MODE, 1)
            camera.set_control_value(asi.ASI_BANDWIDTHOVERLOAD, args.bandwidth)
            camera.set_control_value(asi.ASI_EXPOSURE, args.exposure_us, auto=False)
            camera.set_control_value(asi.ASI_GAIN, args.gain, auto=False)
        camera.set_roi(
            width=args.width,
            height=args.height,
            bins=args.binning,
            image_type=asi.ASI_IMG_RAW8,
        )
        camera.start_video_capture()
        if args.controls_after_start:
            camera.set_control_value(asi.ASI_BANDWIDTHOVERLOAD, args.bandwidth)
            if "HighSpeedMode" in controls and args.high_speed:
                camera.set_control_value(asi.ASI_HIGH_SPEED_MODE, 1)
            camera.set_control_value(asi.ASI_EXPOSURE, args.exposure_us, auto=False)
            camera.set_control_value(asi.ASI_GAIN, args.gain, auto=False)

        started = time.monotonic()
        deadline = started + args.seconds
        while time.monotonic() < deadline:
            try:
                frame = camera.capture_video_frame(timeout=args.timeout_ms)
                if frame.shape != (args.height, args.width):
                    other_errors.append(f"unexpected frame shape {frame.shape!r}")
                    break
                frames += 1
                if first_frame_seconds is None:
                    first_frame_seconds = time.monotonic() - started
            except asi.ZWO_IOError as exc:
                # ZWO timeout is error code 11. Preserve other SDK errors.
                if getattr(exc, "value", None) == 11 or "timeout" in str(exc).lower():
                    timeouts += 1
                else:
                    other_errors.append(repr(exc))
                    break
        elapsed = time.monotonic() - started
        dropped_end = camera.get_dropped_frames()
    finally:
        try:
            camera.stop_video_capture()
        except Exception:
            pass
        camera.close()

    fps = frames / elapsed if elapsed else 0.0
    result = {
        "camera": names[args.camera],
        "roi": [args.width, args.height],
        "binning": args.binning,
        "exposure_us": args.exposure_us,
        "gain": args.gain,
        "bandwidth": args.bandwidth,
        "high_speed": args.high_speed,
        "controls_after_start": args.controls_after_start,
        "elapsed_seconds": round(elapsed, 3),
        "frames": frames,
        "fps": round(fps, 3),
        "first_frame_seconds": (
            round(first_frame_seconds, 3) if first_frame_seconds is not None else None
        ),
        "timeouts": timeouts,
        "sdk_dropped_frames": (
            dropped_end - dropped_start
            if dropped_start is not None and dropped_end is not None
            else None
        ),
        "other_errors": other_errors,
        "minimum_fps": args.minimum_fps,
        "passed": fps >= args.minimum_fps and not other_errors,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
