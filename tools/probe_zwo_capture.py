#!/usr/bin/env python3
"""Measure one native ZWO ASI streaming configuration.

This diagnostic intentionally bypasses the dashboard.  It reports the exact
ROI, binning, USB bandwidth, high-speed mode, exposure, successful frames,
SDK errors, elapsed time and camera-reported dropped frames.
"""

import argparse
import json
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from camera_sources import load_zwoasi


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--bin', type=int, default=1, dest='binning')
    parser.add_argument('--bandwidth', type=int, default=50)
    parser.add_argument('--high-speed', type=int, choices=(0, 1), default=0)
    parser.add_argument('--exposure-us', type=int, default=10000)
    parser.add_argument('--gain', type=int, default=2)
    parser.add_argument('--frames', type=int, default=3)
    parser.add_argument('--timeout-ms', type=int, default=1000)
    parser.add_argument('--mode', choices=('video', 'still'), default='video')
    parser.add_argument('--full-frame', action='store_true')
    args = parser.parse_args()

    asi = load_zwoasi()
    camera = asi.Camera(0)
    result = vars(args).copy()
    result.update(successful_frames=0, errors=[], dropped_frames=None)
    started = time.monotonic()
    video_started = False
    try:
        if args.full_frame:
            camera.set_image_type(asi.ASI_IMG_RAW8)
        else:
            camera.set_roi(width=args.width, height=args.height,
                           bins=args.binning, image_type=asi.ASI_IMG_RAW8)
        try:
            camera.stop_exposure()
        except Exception:
            pass
        camera.set_control_value(asi.ASI_EXPOSURE, args.exposure_us, auto=False)
        camera.set_control_value(asi.ASI_GAIN, args.gain, auto=False)
        camera.set_control_value(asi.ASI_BANDWIDTHOVERLOAD,
                                 args.bandwidth, auto=False)
        if args.high_speed:
            camera.set_control_value(asi.ASI_HIGH_SPEED_MODE, 1, auto=False)
        if args.mode == 'video':
            camera.start_video_capture()
            video_started = True
        for _ in range(args.frames):
            try:
                frame = (camera.capture_video_frame(timeout=args.timeout_ms)
                         if args.mode == 'video' else camera.capture())
                result['successful_frames'] += 1
                result['shape'] = list(frame.shape)
                result['minimum'] = int(frame.min())
                result['maximum'] = int(frame.max())
            except Exception as error:
                result['errors'].append(
                    f'{type(error).__name__}: {error}')
        result['dropped_frames'] = camera.get_dropped_frames()
    except Exception as error:
        result['configuration_error'] = f'{type(error).__name__}: {error}'
    finally:
        if video_started:
            try:
                camera.stop_video_capture()
            except Exception:
                pass
        camera.close()
    result['elapsed_seconds'] = round(time.monotonic() - started, 3)
    print(json.dumps(result, sort_keys=True))
    return 0 if result['successful_frames'] == args.frames else 1


if __name__ == '__main__':
    raise SystemExit(main())
