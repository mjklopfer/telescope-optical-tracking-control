#!/usr/bin/env python3
"""Standalone low-latency camera capture and recording test service.

This deliberately excludes telescope motion.  One producer thread owns the
camera and continuously publishes the newest frame.  Browser preview and FFV1
recording consume copies without delaying the camera read loop.  The service
is intended to become the camera-worker boundary used by the tracking stack.
"""

from __future__ import annotations

import argparse
from collections import deque
from contextlib import asynccontextmanager
import json
import shutil
import subprocess
import uuid
from pathlib import Path
import threading
import time

import cv2
import numpy as np


class SyntheticSource:
    """Deterministic moving target used to test the service without hardware."""

    def __init__(self, width, height, fps):
        self.width, self.height, self.fps = width, height, fps
        self.period = 1.0 / max(0.1, fps)
        self.index = 0

    def open(self):
        return None

    def read(self, _timeout_ms):
        started = time.monotonic()
        frame = np.full((self.height, self.width), 18, dtype=np.uint8)
        x = int(self.width * (0.5 + 0.38 * np.sin(self.index / 30)))
        y = int(self.height * (0.5 + 0.25 * np.cos(self.index / 41)))
        cv2.circle(frame, (x, y), max(3, min(self.width, self.height) // 35), 235, -1)
        self.index += 1
        delay = self.period - (time.monotonic() - started)
        if delay > 0:
            time.sleep(delay)
        return frame

    def close(self):
        return None

    def controls(self):
        return {}


class ZwoSdkSource:
    """Continuous-video source using the documented ZWO ASICamera2 API."""

    def __init__(self, index, width, height, binning, exposure_us, gain,
                 bandwidth, high_speed, library=None):
        from camera_sources import load_zwoasi

        self.asi = load_zwoasi(library=library)
        self.index = index
        self.width, self.height = width, height
        self.binning = binning
        self.exposure_us, self.gain = exposure_us, gain
        self.bandwidth, self.high_speed = bandwidth, high_speed
        self.camera = None
        self.properties = {}
        self.control_caps = {}

    def _set_if_present(self, name, value, auto=False):
        control = self.control_caps.get(name)
        if not control:
            return False
        value = max(int(control['MinValue']), min(int(control['MaxValue']), int(value)))
        self.camera.set_control_value(control['ControlType'], value, auto=auto)
        return True

    def open(self):
        self.camera = self.asi.Camera(self.index)
        self.properties = self.camera.get_camera_property()
        self.control_caps = self.camera.get_controls()
        try:
            self.camera.stop_exposure()
        except Exception:
            pass

        # Apply timing controls before ROI, then reapply ROI after high-speed
        # mode as recommended for ASI120-family firmware.
        self._set_if_present('HighSpeedMode', int(self.high_speed))
        self._set_if_present('BandWidth', self.bandwidth)
        self._set_if_present('Exposure', self.exposure_us)
        self._set_if_present('Gain', self.gain)
        self.camera.set_roi(width=self.width, height=self.height,
                            bins=self.binning, image_type=self.asi.ASI_IMG_RAW8)
        self.camera.start_video_capture()

    def read(self, timeout_ms):
        return self.camera.capture_video_frame(timeout=timeout_ms)

    def close(self):
        if not self.camera:
            return
        try:
            self.camera.stop_video_capture()
        except Exception:
            pass
        self.camera.close()
        self.camera = None

    def controls(self):
        return self.control_caps


class ZwoAllskySource:
    """Compatibility capture through Allsky's native ZWO recovery loop.

    This path is intentionally separate from the direct SDK producer.  On the
    tested Pi 3B+/ASI120MM Mini it can deliver physical frames, but only at a
    preview-level rate while recovering repeated USB timeouts.
    """

    def __init__(self, index, width, height, fps, exposure_us, gain):
        from camera_sources import ZwoCapture

        self.capture = ZwoCapture(f'zwoasi:{index}', width, height, fps)
        self.exposure_us, self.gain = exposure_us, gain

    def open(self):
        if not self.capture.allsky_available:
            raise RuntimeError('Allsky capture_ZWO compatibility backend is unavailable')
        self.capture.start(False, self.exposure_us, self.gain)

    def read(self, _timeout_ms):
        ok, frame = self.capture.read()
        if not ok or frame is None:
            raise TimeoutError(self.capture.last_error or 'Allsky returned no frame')
        return frame

    def close(self):
        self.capture.release()

    def controls(self):
        return self.capture.control_ranges()


class CaptureWorker:
    """Continuously drain one source and publish a bounded newest-frame buffer."""

    def __init__(self, source, requested_fps, output_dir, buffer_frames=4,
                 recording_enabled=True):
        self.source = source
        self.requested_fps = float(requested_fps)
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.frames = deque(maxlen=max(2, int(buffer_frames)))
        self.condition = threading.Condition()
        self.stop_event = threading.Event()
        self.thread = None
        self.started_monotonic = None
        self.first_frame_monotonic = None
        self.last_frame_monotonic = None
        self.first_capture_monotonic = None
        self.last_capture_monotonic = None
        self.last_error = None
        self.state = 'stopped'
        self.frame_count = 0
        self.captured_frame_count = 0
        self.timeout_count = 0
        self.error_count = 0
        self.recording = False
        self.record_path = None
        self.recorder_lock = threading.Lock()
        self.record_thread = None
        self.encoder = None
        self.recording_error = None
        self.recording_skipped = 0
        self.recorded_frames = 0
        self.recording_enabled = bool(recording_enabled and shutil.which('ffmpeg'))
        self.sequence = 0

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name='camera-producer', daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        with self.condition:
            self.condition.notify_all()
        if self.thread:
            self.thread.join(5)
        self.stop_recording()

    def start_recording(self):
        with self.recorder_lock:
            if not self.recording_enabled:
                return None
            if self.record_thread and self.record_thread.is_alive():
                return str(self.record_path)
            self.record_path = self.output_dir / ('camera-capture-' + uuid.uuid4().hex + '.mkv')
            self.recording_error = None
            self.recording_skipped = self.recorded_frames = 0
            self.recording = True
            self.record_thread = threading.Thread(target=self._record_frames,
                                                  args=(self.sequence,), daemon=True)
            self.record_thread.start()
            return str(self.record_path)

    def stop_recording(self):
        with self.recorder_lock:
            with self.condition:
                self.recording = False
                self.condition.notify_all()
            if self.record_thread:
                self.record_thread.join(5)
                if self.record_thread.is_alive() and self.encoder is not None:
                    self.encoder.kill()
                    self.record_thread.join(2)
            return str(self.record_path) if self.record_path else None

    def _record_frames(self, after):
        encoder = None
        try:
            while self.recording:
                with self.condition:
                    self.condition.wait_for(lambda: not self.recording or
                        (self.frames and self.frames[-1][0] > after))
                    if not self.recording:
                        break
                    seq, _, frame = next(s for s in self.frames if s[0] > after)
                if encoder is None:
                    height, width = frame.shape[:2]
                    fmt = 'gray' if frame.ndim == 2 else 'bgr24'
                    encoder = subprocess.Popen([
                        'ffmpeg', '-nostdin', '-loglevel', 'error', '-f', 'rawvideo',
                        '-pixel_format', fmt, '-video_size', f'{width}x{height}',
                        '-framerate', str(max(1., self.requested_fps)), '-i', 'pipe:0',
                        '-an', '-c:v', 'ffv1', '-threads', '1', '-n', str(self.record_path)],
                        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL)
                    self.encoder = encoder
                encoder.stdin.write(frame.tobytes())
                self.recorded_frames += 1
                self.recording_skipped += seq - after - 1
                after = seq
        except (OSError, ValueError) as error:
            self.recording_error = str(error)
        finally:
            if encoder:
                try:
                    encoder.stdin.close()
                except OSError as error:
                    self.recording_error = str(error)
                try:
                    code = encoder.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    encoder.kill()
                    code = encoder.wait()
                if code:
                    self.recording_error = f'FFmpeg exited with code {code}'
            self.encoder = None
            self.recording = False

    def _run(self):
        self.started_monotonic = time.monotonic()
        self.state = 'opening'
        try:
            self.source.open()
            self.state = 'waiting_for_frames'
            while not self.stop_event.is_set():
                try:
                    frame = self.source.read(1000)
                    if frame is None or not getattr(frame, 'size', 0):
                        raise TimeoutError('source returned an empty frame')
                    now = time.monotonic()
                    self.captured_frame_count += 1
                    self.first_capture_monotonic = self.first_capture_monotonic or now
                    self.last_capture_monotonic = now
                    self.state = 'streaming'

                    # Always drain the hardware source, but publish only at the
                    # requested ceiling. This prevents SDK/USB buffers from
                    # backing up while keeping browser, tracker and recorder
                    # work bounded.
                    period = 1.0 / self.requested_fps if self.requested_fps > 0 else 0
                    if period and self.last_frame_monotonic is not None:
                        if now - self.last_frame_monotonic < period:
                            continue
                    self.sequence += 1
                    self.frame_count += 1
                    self.first_frame_monotonic = self.first_frame_monotonic or now
                    self.last_frame_monotonic = now
                    self.last_error = None
                    with self.condition:
                        self.frames.append((self.sequence, now, frame.copy()))
                        self.condition.notify_all()
                except TimeoutError as error:
                    self.timeout_count += 1
                    self.last_error = f'{type(error).__name__}: {error}'
                    self.state = 'waiting_for_frames'
                except Exception as error:
                    # SDK wrappers use their own timeout exception classes.
                    name = type(error).__name__
                    if 'timeout' in name.lower() or 'timeout' in str(error).lower():
                        self.timeout_count += 1
                        self.state = 'waiting_for_frames'
                    else:
                        self.error_count += 1
                        self.state = 'error'
                    self.last_error = f'{name}: {error}'
                    time.sleep(0.02)
        except Exception as error:
            self.error_count += 1
            self.last_error = f'{type(error).__name__}: {error}'
            self.state = 'error'
        finally:
            self.stop_recording()
            self.source.close()
            if self.state != 'error':
                self.state = 'stopped'
            with self.condition:
                self.condition.notify_all()

    def latest(self, after=-1, timeout=2.0):
        with self.condition:
            self.condition.wait_for(
                lambda: (self.frames and self.frames[-1][0] != after) or
                self.stop_event.is_set(), timeout=timeout)
            return self.frames[-1] if self.frames else None

    def status(self):
        now = time.monotonic()
        elapsed = max(0.001, now - self.started_monotonic) if self.started_monotonic else 0
        frame_elapsed = (max(0.001, self.last_frame_monotonic - self.first_frame_monotonic)
                         if self.first_frame_monotonic and self.last_frame_monotonic and
                         self.last_frame_monotonic > self.first_frame_monotonic else 0)
        measured_fps = ((self.frame_count - 1) / frame_elapsed if frame_elapsed else 0.0)
        capture_elapsed = (
            max(0.001, self.last_capture_monotonic - self.first_capture_monotonic)
            if self.first_capture_monotonic and self.last_capture_monotonic and
            self.last_capture_monotonic > self.first_capture_monotonic else 0)
        camera_fps = ((self.captured_frame_count - 1) / capture_elapsed
                      if capture_elapsed else 0.0)
        age = now - self.last_frame_monotonic if self.last_frame_monotonic else None
        return {
            'state': self.state,
            'frame_count': self.frame_count,
            'captured_frame_count': self.captured_frame_count,
            'camera_fps': round(camera_fps, 3),
            'measured_fps': round(measured_fps, 3),
            'requested_fps': self.requested_fps,
            'last_frame_age_s': round(age, 3) if age is not None else None,
            'timeouts': self.timeout_count,
            'errors': self.error_count,
            'last_error': self.last_error,
            'buffer_depth': len(self.frames),
            'buffer_capacity': self.frames.maxlen,
            'recording': self.recording,
            'recording_available': self.recording_enabled,
            'record_path': str(self.record_path) if self.record_path else None,
            'recorded_frames': self.recorded_frames,
            'recording_skipped': self.recording_skipped,
            'recording_error': self.recording_error,
            'uptime_s': round(elapsed, 3),
            'controls': self.source.controls(),
        }


HTML = """<!doctype html><html><head><meta charset='utf-8'>
<title>Camera Capture Lab</title><style>
body{font:15px system-ui;background:#0c131d;color:#e8f0fa;margin:0;padding:20px}
main{max-width:1100px;margin:auto}.panel{background:#142131;border:1px solid #42627e;
padding:16px;margin:12px 0;border-radius:8px}img{width:100%;max-height:70vh;object-fit:contain;
background:#02070b}button{padding:10px 16px;margin-right:8px;background:#164f78;color:white;
border:1px solid #79bff0;border-radius:5px}pre{white-space:pre-wrap;color:#bde0f7}
.good{color:#58df9a}.bad{color:#ff8585}</style></head><body><main>
<h1>Camera Capture Lab</h1><p>Standalone video-path test. No telescope motion.</p>
<div class='panel'><img id='video' src='/stream.mjpg'></div>
<div class='panel'><button id='recordStart' onclick="record(true)">Start recording</button>
<button id='recordStop' onclick="record(false)">Stop recording</button><span id='summary'></span><pre id='status'></pre></div>
<script>
async function record(enabled){await fetch('/api/record',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({enabled})});}
async function poll(){try{let r=await fetch('/api/status',{cache:'no-store'}),s=await r.json();
status.textContent=JSON.stringify(s,null,2);summary.className=s.state==='streaming'?'good':'bad';
summary.textContent=` ${s.state} | ${s.measured_fps} delivered FPS | ${s.camera_fps} camera FPS | ${s.frame_count} frames | ${s.timeouts} timeouts`;
recordStart.disabled=!s.recording_available;recordStop.disabled=!s.recording_available;
if(!s.recording_available){recordStart.title=recordStop.title='Recording is disabled on this host';}
}catch(e){summary.className='bad';summary.textContent=' status unavailable: '+e;}setTimeout(poll,500)}poll();
</script></main></body></html>"""


def create_app(worker):
    from fastapi import FastAPI
    from fastapi.responses import HTMLResponse, StreamingResponse

    @asynccontextmanager
    async def lifespan(_app):
        worker.start()
        yield
        worker.stop()

    app = FastAPI(title='Camera Capture Lab', lifespan=lifespan)

    @app.get('/')
    def index():
        return HTMLResponse(HTML)

    @app.get('/api/status')
    def status():
        return worker.status()

    @app.post('/api/record')
    def record(request: dict):
        path = (worker.start_recording() if request.get('enabled')
                else worker.stop_recording())
        return {'recording_available': worker.recording_enabled,
                'recording': worker.recording, 'path': path}

    def mjpeg():
        sequence = -1
        while not worker.stop_event.is_set():
            item = worker.latest(sequence, timeout=2.0)
            if not item or item[0] == sequence:
                continue
            sequence, _timestamp, frame = item
            ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 82])
            if ok:
                yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' +
                       encoded.tobytes() + b'\r\n')

    @app.get('/stream.mjpg')
    def stream():
        return StreamingResponse(mjpeg(),
                                 media_type='multipart/x-mixed-replace; boundary=frame')

    return app


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', choices=('synthetic', 'zwo', 'zwo-allsky'),
                        default='synthetic')
    parser.add_argument('--camera-index', type=int, default=0)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--fps', type=float, default=30)
    parser.add_argument('--binning', type=int, default=1)
    parser.add_argument('--exposure-us', type=int, default=512)
    parser.add_argument('--gain', type=int, default=0)
    parser.add_argument('--bandwidth', type=int, default=40)
    parser.add_argument('--high-speed', action='store_true')
    parser.add_argument('--asi-library')
    parser.add_argument('--buffer-frames', type=int, default=4)
    parser.add_argument('--disable-recording', action='store_true',
                        help='Disable recorder controls when the host encoder is unsafe')
    parser.add_argument('--output-dir', default='~/.local/share/telescope-optical-tracking/captures')
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8010)
    return parser.parse_args()


def main():
    args = parse_args()
    if args.width % 8 or args.height % 2:
        raise SystemExit('Width must be divisible by 8 and height by 2')
    if args.source == 'synthetic':
        source = SyntheticSource(args.width, args.height, args.fps)
    elif args.source == 'zwo-allsky':
        source = ZwoAllskySource(args.camera_index, args.width, args.height,
                                 args.fps, args.exposure_us, args.gain)
    else:
        source = ZwoSdkSource(args.camera_index, args.width, args.height,
                              args.binning, args.exposure_us, args.gain,
                              args.bandwidth, args.high_speed, args.asi_library)
    worker = CaptureWorker(source, args.fps, args.output_dir, args.buffer_frames,
                           recording_enabled=not args.disable_recording)
    app = create_app(worker)
    print(json.dumps({'url': f'http://{args.host}:{args.port}/',
                      'source': args.source, 'output_dir': str(worker.output_dir)}))
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, access_log=False)


if __name__ == '__main__':
    main()
