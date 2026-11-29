#!/usr/bin/env python3
"""Measure the currently selected ZWO backend used by the dashboard."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from camera_sources import ZwoCapture


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--frames", type=int, default=5)
    parser.add_argument("--width", type=int, default=640)
    parser.add_argument("--height", type=int, default=480)
    parser.add_argument("--fps", type=float, default=20.0)
    parser.add_argument("--exposure-us", type=int, default=10_000)
    parser.add_argument("--gain", type=int, default=0)
    args = parser.parse_args()

    capture = ZwoCapture("zwoasi:0", args.width, args.height, args.fps)
    successes = 0
    errors: list[str] = []
    intervals: list[float] = []
    started = time.monotonic()
    previous = started
    backend = "unknown"
    try:
        capture.start(False, args.exposure_us, args.gain)
        backend = (
            "allsky" if capture.allsky_process is not None else
            "native-helper" if capture.native_process is not None else
            "python-zwoasi"
        )
        for _ in range(args.frames):
            ok, frame = capture.read()
            now = time.monotonic()
            if ok and frame is not None:
                successes += 1
                intervals.append(now - previous)
                previous = now
            else:
                errors.append(capture.last_error or "unknown read error")
    finally:
        capture.release()

    elapsed = time.monotonic() - started
    fps = successes / elapsed if elapsed else 0.0
    result = {
        "backend": backend,
        "requested_frames": args.frames,
        "successful_frames": successes,
        "elapsed_seconds": round(elapsed, 3),
        "fps": round(fps, 3),
        "frame_intervals_seconds": [round(value, 3) for value in intervals],
        "errors": errors,
        "minimum_fps": 8.0,
        "passed": fps >= 8.0 and successes == args.frames,
    }
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
