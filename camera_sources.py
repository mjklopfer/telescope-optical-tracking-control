"""Camera transport discovery plus ZWO and legacy Raspberry Pi capture.

Picamera2 and V4L2 remain owned by ``vision_dashboard.py``. This module keeps
the proprietary ASI SDK and Buster-era ``picamera`` stack optional, so systems
without either dependency still start normally.
"""

from __future__ import annotations

import glob
from collections import deque
from fractions import Fraction
import os
from pathlib import Path
import platform
import select
import subprocess
import threading
import time

import cv2
import numpy as np


class CameraFrameBuffer:
    """Continuously drain one device. Each consumer can skip to its newest frame."""

    def __init__(self, device, source, capacity=16, imaging=None):
        self.imaging = imaging
        self.read_timeout = 2.0
        self.read_timeout_until = None
        self.device = device
        self.source = source
        self.frames = deque(maxlen=self.validate_capacity(capacity))
        self.ready = threading.Condition()
        self.io_lock = threading.Lock()
        self.stopping = threading.Event()
        self.error = None
        self.worker = threading.Thread(target=self._run, name='camera-acquisition', daemon=True)
        self.worker.start()

    @staticmethod
    def validate_capacity(capacity):
        if capacity not in (8, 16, 24):
            raise ValueError('Select a buffer depth of 8, 16 or 24 frames')
        return capacity

    def resize(self, capacity):
        with self.ready:
            self.frames = deque(self.frames, maxlen=self.validate_capacity(capacity))

    def recent(self, count):
        """Return references to the newest samples, oldest first, without draining them."""
        with self.ready:
            return list(self.frames)[-count:] if count > 0 else []

    def status(self):
        with self.ready:
            info = {'capacity': self.frames.maxlen, 'stored': len(self.frames),
                    'sequence': 0, 'fps': None, 'age_ms': None}
            if self.frames:
                seq, stamp, image, _, fps = self.frames[-1]
                age = (time.monotonic_ns() - stamp) / 1e6
                fresh = fps and age <= max(3000., 3000. / fps)
                info.update(sequence=seq, fps=fps if fresh else None, age_ms=age,
                            shape=list(image.shape), dtype=str(image.dtype),
                            bytes=sum(sample[2].nbytes for sample in self.frames))
                if self.imaging and (fresh or self.imaging.shot.locked()):
                    info['imaging'] = self.imaging.describe(image, self.frames[-1][3])
            return info

    def _read(self):
        with self.io_lock:
            if self.source == 'picamera2':
                if self.read_timeout_until is not None and time.monotonic() > self.read_timeout_until:
                    self.read_timeout = 2.0
                    self.read_timeout_until = None
                request = self.device.capture_request(wait=self.read_timeout)
                try:
                    return request.make_array('main').copy(), dict(request.get_metadata())
                finally:
                    request.release()
            ok, frame = self.device.read()
            if not ok:
                raise OSError(getattr(self.device, 'last_error', None) or 'Camera returned no frame')
            metadata = dict(self.device.metadata) if self.source in ('zwoasi', 'picamera') else {}
            if self.source == 'zwoasi':
                metadata['sdk_read_ms'] = getattr(self.device, 'sdk_read_ms', None)
            return frame.copy(), metadata

    def _run(self):
        sequence = failures = 0
        times = deque(maxlen=256)
        try:
            while not self.stopping.is_set():
                try:
                    image, metadata = self._read()
                except OSError:
                    failures += 1
                    if self.source != 'zwoasi' or failures > 5:
                        raise
                    self.stopping.wait(.05)
                    continue
                failures = 0
                stamp = time.monotonic_ns()
                sequence += 1
                times.append(stamp)
                while len(times) > 2 and stamp - times[1] >= 3000000000:
                    times.popleft()
                fps = (len(times)-1)*1e9/(stamp-times[0]) if stamp > times[0] else None
                with self.ready:
                    if self.frames and (image.shape != self.frames[-1][2].shape or
                                        image.dtype != self.frames[-1][2].dtype):
                        self.frames.clear()
                        times.clear()
                        times.append(stamp)
                        fps = None
                    image.setflags(write=False)
                    self.frames.append((sequence, stamp, image, metadata, fps))
                    self.ready.notify_all()
        except Exception as error:
            with self.ready:
                self.error = error
                self.ready.notify_all()

    def next_recording_sample(self, after, timeout=.5):
        """Start at the live edge, then return each retained sample in order."""
        with self.ready:
            self.ready.wait_for(lambda: self.error is not None or self.stopping.is_set()
                                or (self.frames and (after is None or self.frames[-1][0] > after)),
                                timeout)
            if self.error is not None:
                raise self.error
            if self.stopping.is_set() or not self.frames:
                return None
            if after is None:
                return self.frames[-1]
            return next((s for s in self.frames if s[0] > after), None)

    def latest(self, after, timeout=.25):
        with self.ready:
            self.ready.wait_for(lambda: self.error is not None or self.stopping.is_set()
                                or (self.frames and self.frames[-1][0] > after), timeout)
            if self.error is not None:
                raise self.error
            if not self.stopping.is_set() and self.frames and self.frames[-1][0] > after:
                return self.frames[-1]
            return None

    def control(self, method, *args):
        if self.imaging and self.imaging.shot.locked():
            raise ValueError('Wait for the timed still before changing this camera.')
        with self.io_lock:
            if self.stopping.is_set():
                raise RuntimeError('Camera is closing')
            result = getattr(self.device, method)(*args)
            if self.imaging and method == 'set_controls':
                self.imaging.remember(args[0])
            return result

    def close(self):
        self.stopping.set()
        with self.ready:
            self.ready.notify_all()
        self.worker.join()
        with self.io_lock:
            if self.source == 'picamera2':
                try:
                    # A timed-out capture_request can remain queued in Picamera2.
                    # Detach our headless preview before stop() so the latter
                    # can stop directly without waiting behind that request.
                    if isinstance(self.error, TimeoutError) and getattr(self.device, '_preview', None) is not None:
                        self.device.stop_preview()
                    self.device.stop()
                finally:
                    self.device.close()
            else:
                self.device.release()


CAMERA_ROLES = (
    {'value': 'tracking', 'label': 'Primary tracking camera'},
    {'value': 'acquisition', 'label': 'Preview / acquisition camera'},
    {'value': 'recording', 'label': 'Imaging / recording camera'},
)

_ASI_MODULE = None
_ASI_LIBRARY = None


def find_asi_library():
    """Return an existing ASI SDK library, preferring an explicit override."""
    explicit = os.getenv('ZWO_ASI_LIB')
    candidates = [explicit] if explicit else []
    candidates.extend((
        '/usr/lib/libASICamera2.so',
        '/usr/local/lib/libASICamera2.so',
        '/usr/lib/arm-linux-gnueabihf/libASICamera2.so',
        '/usr/lib/aarch64-linux-gnu/libASICamera2.so',
    ))
    machine = platform.machine().lower()
    architecture = ('armv8' if machine in ('aarch64', 'arm64') else
                    'armv7' if machine.startswith('armv7') else
                    'armv6' if machine.startswith('armv6') else
                    'x64' if machine in ('x86_64', 'amd64') else 'x86')
    candidates.extend(glob.glob(
        str(Path.home() / 'src' / '*' / 'indi-3rdparty' / 'libasi' /
            architecture / 'libASICamera2.bin')))
    for candidate in candidates:
        if candidate and Path(candidate).is_file():
            return str(Path(candidate))
    return None


def load_zwoasi(module=None, library=None):
    """Initialize and return python-zwoasi, or raise an actionable error."""
    global _ASI_MODULE, _ASI_LIBRARY
    if module is None:
        if _ASI_MODULE is not None:
            return _ASI_MODULE
        try:
            import zwoasi as module  # type: ignore
        except ImportError as error:
            raise RuntimeError('Install the optional zwoasi Python package') from error
    library = library or find_asi_library()
    if not library:
        raise RuntimeError('ZWO ASI SDK library not found; set ZWO_ASI_LIB')
    if module is not _ASI_MODULE or library != _ASI_LIBRARY:
        module.init(library)
        _ASI_MODULE, _ASI_LIBRARY = module, library
    return module


def _usb_zwo_devices():
    devices = []
    for vendor_file in sorted(Path('/sys/bus/usb/devices').glob('*/idVendor')):
        try:
            if vendor_file.read_text(encoding='ascii').strip().lower() != '03c3':
                continue
            directory = vendor_file.parent
            product_file = directory / 'product'
            product = (product_file.read_text(encoding='utf-8').strip()
                       if product_file.exists() else 'ZWO ASI camera')
            devices.append(product)
        except OSError:
            continue
    return devices


def _recommended_settings(max_width=1280, max_height=960):
    settings = []
    for width, height, fps in ((640, 480, 30.0),
                               (1280, 960, 20.0),
                               (max_width, max_height, 15.0)):
        width, height = int(width), int(height)
        width -= width % 8
        height -= height % 2
        if width <= max_width and height <= max_height:
            value = {'width': width, 'height': height, 'fps': fps}
            if value not in settings:
                settings.append(value)
    return settings


def enumerate_legacy_picamera(module=None):
    """Return a detected Buster/MMAL CSI camera without opening the device."""
    try:
        if module is None:
            import picamera as module  # type: ignore
        result = subprocess.run(
            ['vcgencmd', 'get_camera'], capture_output=True, text=True,
            timeout=2, check=False)
        if 'detected=1' not in result.stdout:
            return []
        maximum = getattr(module.PiCamera, 'MAX_RESOLUTION', (2592, 1944))
        try:
            if hasattr(maximum, 'width') and hasattr(maximum, 'height'):
                max_width, max_height = int(maximum.width), int(maximum.height)
            else:
                max_width, max_height = int(maximum[0]), int(maximum[1])
        except (AttributeError, TypeError, ValueError):
            # picamera 1.13 on Buster exposes MAX_RESOLUTION as an opaque
            # descriptor until a PiCamera instance exists. Avoid opening the
            # CSI device during inventory and use the compatible legacy ceiling.
            max_width, max_height = 2592, 1944
        return [{
            'device': 'picamera:0',
            'name': 'Raspberry Pi CSI camera (legacy picamera/MMAL)',
            'transport': 'picamera-legacy', 'available': True,
            'roles': list(CAMERA_ROLES),
            'settings_source': (
                'Legacy picamera sensor dimensions with compatible application '
                'presets; this Buster stack does not advertise a mode table.'),
            'settings': [dict(item, mode_kind='legacy compatible preset')
                         for item in _recommended_settings(max_width, max_height)],
        }]
    except (ImportError, OSError, subprocess.SubprocessError, TypeError, ValueError):
        return []


class LegacyPiCapture:
    """OpenCV-like adapter for the Buster-era picamera/MMAL stack."""

    def __init__(self, device, width, height, fps, module=None, array_class=None):
        if module is None:
            import picamera as module  # type: ignore
        if array_class is None:
            from picamera.array import PiRGBArray as array_class  # type: ignore
        self.module = module
        self.array_class = array_class
        self.camera = module.PiCamera()
        self.width, self.height, self.fps = int(width), int(height), float(fps)
        self.raw = None
        self.stream = None
        self.metadata = {}
        self.last_error = None
        self.started = False
        self.exposure_strategy = 'integrate'
        self.auto_exposure_limit_us = None

    def control_ranges(self):
        maximum = int(getattr(self.module.PiCamera, 'MAX_SHUTTER_SPEED', 6000000))
        return {
            'ExposureValue': {'minimum': -4.0, 'maximum': 4.0, 'default': 0.0},
            'ExposureTime': {'minimum': 1, 'maximum': maximum, 'default': 10000},
            # MMAL reports analogue gain but does not provide a supported direct
            # gain setter through picamera 1.13.
            'AnalogueGain': {'minimum': 1.0, 'maximum': 16.0, 'default': 1.0},
        }

    def capabilities(self):
        return {
            'manual_exposure': True,
            'automatic_exposure': True,
            'manual_gain': False,
            'automatic_gain': True,
            'automatic_exposure_frame_limit': True,
            'resolution_source': 'legacy picamera sensor dimensions',
            'frame_rate_source': 'compatible requested presets',
        }

    def set_auto_exposure_strategy(self, strategy):
        if strategy not in ('integrate', 'frame-rate'):
            raise ValueError('Exposure strategy must be integrate or frame-rate')
        self.exposure_strategy = strategy
        frame_us = max(1, int(round(1000000 / self.fps)))
        if strategy == 'frame-rate':
            self.camera.framerate = self.fps
            self.auto_exposure_limit_us = frame_us
        else:
            maximum = int(self.control_ranges()['ExposureTime']['maximum'])
            self.auto_exposure_limit_us = maximum
            try:
                self.camera.framerate_range = (Fraction(1, 6), Fraction(self.fps))
            except (AttributeError, ValueError):
                self.camera.framerate = self.fps
        return self.auto_exposure_limit_us

    def set_exposure(self, automatic, exposure_us, gain=1, exposure_value=0):
        if automatic:
            self.camera.shutter_speed = 0
            self.camera.exposure_mode = 'auto'
            self.camera.exposure_compensation = int(max(-25, min(
                25, round(float(exposure_value) * 6))))
        else:
            self.camera.shutter_speed = int(exposure_us)
            self.camera.exposure_mode = 'off'

    def start(self, automatic=True, exposure_us=10000, gain=1,
              exposure_strategy='integrate', exposure_value=0):
        self.camera.resolution = (self.width, self.height)
        self.set_auto_exposure_strategy(exposure_strategy)
        self.set_exposure(automatic, exposure_us, gain, exposure_value)
        self.raw = self.array_class(self.camera, size=(self.width, self.height))
        self.stream = self.camera.capture_continuous(
            self.raw, format='bgr', use_video_port=True)
        self.started = True

    def read(self):
        try:
            captured = next(self.stream)
            frame = np.asarray(captured.array).copy()
            self.raw.truncate(0)
            try:
                self.raw.seek(0)
            except (AttributeError, OSError):
                pass
            self.metadata = {
                'ExposureTime': int(getattr(self.camera, 'exposure_speed', 0)),
                'AnalogueGain': float(getattr(self.camera, 'analog_gain', 1)),
                'DigitalGain': float(getattr(self.camera, 'digital_gain', 1)),
                'DroppedFrames': 0,
            }
            self.last_error = None
            return True, frame
        except Exception as error:
            self.last_error = f'{type(error).__name__}: {error}'
            return False, None

    def set_controls(self, controls):
        strategy = controls.get('ExposureStrategy')
        if strategy:
            self.set_auto_exposure_strategy(strategy)
        self.set_exposure(
            bool(controls.get('AeEnable', False)),
            controls.get('ExposureTime', self.metadata.get('ExposureTime', 10000)),
            controls.get('AnalogueGain', self.metadata.get('AnalogueGain', 1)),
            controls.get('ExposureValue', 0))

    def release(self):
        stream, self.stream = self.stream, None
        if stream is not None:
            try:
                stream.close()
            except (AttributeError, OSError):
                pass
        raw, self.raw = self.raw, None
        if raw is not None:
            raw.close()
        camera, self.camera = self.camera, None
        if camera is not None:
            camera.close()


def enumerate_zwo_cameras(module=None, library=None):
    """Return ASI SDK cameras, retaining USB-only devices as setup-required."""
    usb_devices = _usb_zwo_devices()
    try:
        asi = load_zwoasi(module=module, library=library)
        count = asi.get_num_cameras()
        names = asi.list_cameras()
        cameras = []
        for index in range(count):
            # python-zwoasi can read ASIGetCameraProperty without opening the
            # device.  Prefer that path so discovery never takes ownership
            # away from a continuous-video worker.  Retain the open/read/close
            # fallback for injected test modules and older wrappers.
            property_reader = getattr(asi, '_get_camera_property', None)
            if callable(property_reader):
                information = property_reader(index)
            else:
                camera = None
                try:
                    camera = asi.Camera(index)
                    information = camera.get_camera_property()
                finally:
                    if camera is not None:
                        camera.close()
            try:
                max_width = int(information.get('MaxWidth', 1280))
                max_height = int(information.get('MaxHeight', 960))
                name = information.get('Name') or names[index]
            except (AttributeError, TypeError, ValueError):
                max_width, max_height = 1280, 960
                name = names[index]
            cameras.append({
                'device': f'zwoasi:{index}',
                'name': f'{name} (ZWO ASI SDK)',
                'transport': 'zwoasi',
                'available': True,
                'roles': list(CAMERA_ROLES),
                'settings_source': (
                    'ZWO SDK sensor dimensions; tested application presets. '
                    'FPS values are requested processing caps because the SDK '
                    'does not advertise a definitive frame-rate table.'),
                'settings': _recommended_settings(max_width, max_height),
            })
        return cameras
    except Exception as error:
        return [{
            'device': f'zwoasi:{index}',
            'name': f'{name} (ZWO ASI — setup required)',
            'transport': 'zwoasi',
            'available': False,
            'error': str(error),
            'roles': list(CAMERA_ROLES),
            'settings_source': 'fallback until SDK access succeeds',
            'settings': _recommended_settings(),
        } for index, name in enumerate(usb_devices)]


class ZwoCapture:
    """Small OpenCV-like adapter around python-zwoasi video capture."""

    def __init__(self, device, width, height, fps, library=None, module=None):
        self.asi = load_zwoasi(module=module, library=library)
        self.index = int(str(device).split(':', 1)[1])
        self.camera = self.asi.Camera(self.index)
        self.width, self.height, self.fps = int(width), int(height), float(fps)
        self.information = self.camera.get_camera_property()
        max_width = int(self.information.get('MaxWidth', self.width))
        max_height = int(self.information.get('MaxHeight', self.height))
        # A smaller requested frame is an ROI by default, not sensor binning.
        # The tested 640x480/30 FPS ASI120MM Mini path uses bin 1.  Binning can
        # be exposed separately later without silently changing field of view.
        self.binning = 1
        self.controls = self.camera.get_controls()
        self.metadata = {}
        self.last_error = None
        self.started = False
        self.native_process = None
        self.native_buffer = bytearray()
        self.native_errors = []
        self.native_thread = None
        self.native_helper = Path(os.getenv(
            'ZWO_NATIVE_STREAM_HELPER',
            str(Path(__file__).resolve().parent / 'tools' /
                'zwo_native_stream')))
        self.allsky_capture = Path(os.getenv(
            'ZWO_ALLSKY_CAPTURE',
            str(Path.home() / 'allsky-zwo-test' / 'src' / 'capture_ZWO')))
        self.allsky_home = self.allsky_capture.parent.parent
        # Keep the proven direct SDK video backend as the default.  Merely
        # finding a prior Allsky installation must not silently replace live
        # capture: its single-frame compatibility process is slower and can
        # contend for the same SDK camera.  Allsky remains an explicit
        # diagnostic fallback.
        self.allsky_available = (module is None and
                                 os.getenv('ZWO_ALLSKY_CAPTURE_ENABLED') == '1' and
                                 self.allsky_capture.is_file() and
                                 (self.allsky_capture.parent / 'sunwait').is_file())
        # The minimal native helper remains an explicit development override;
        # it is never selected merely because a leftover test binary exists.
        self.native_available = (module is None and not self.allsky_available and
                                 bool(os.getenv('ZWO_NATIVE_STREAM_HELPER')) and
                                 self.native_helper.is_file())
        self.allsky_process = None
        self.allsky_log = None
        self.allsky_directory = None
        self.allsky_signature = None
        self.exposure_us = 10000
        self.gain = 0
        self.auto_exposure_limit_us = None

    def control_ranges(self):
        exposure = self.controls.get('Exposure', {})
        gain = self.controls.get('Gain', {})
        return {
            'ExposureValue': {'minimum': -4.0, 'maximum': 4.0, 'default': 0.0},
            'ExposureTime': {
                'minimum': exposure.get('MinValue', 32),
                'maximum': exposure.get('MaxValue', 2000000000),
                'default': exposure.get('DefaultValue', 10000)},
            'AnalogueGain': {
                'minimum': gain.get('MinValue', 0),
                'maximum': gain.get('MaxValue', 600),
                'default': gain.get('DefaultValue', 0)},
        }

    def capabilities(self):
        """Return controls the selected ASI camera says it can change."""
        exposure = self.controls.get('Exposure', {})
        gain = self.controls.get('Gain', {})
        auto_exposure_limit = self.controls.get('AutoExpMaxExpMS', {})
        writable = lambda value: bool(value) and value.get('IsWritable', True)
        automatic = lambda value: bool(value) and value.get('IsAutoSupported', False)
        return {
            'manual_exposure': writable(exposure),
            'automatic_exposure': automatic(exposure),
            'manual_gain': writable(gain),
            'automatic_gain': automatic(gain),
            'automatic_exposure_frame_limit': writable(auto_exposure_limit),
            'resolution_source': 'hardware sensor dimensions',
            'frame_rate_source': 'tested application presets / requested cap',
        }

    def set_auto_exposure_strategy(self, strategy):
        """Select long integration or cap automatic exposure to one frame."""
        if strategy not in ('integrate', 'frame-rate'):
            raise ValueError('Exposure strategy must be integrate or frame-rate')
        control = self.controls.get('AutoExpMaxExpMS')
        if not control:
            return None
        minimum_ms = int(control.get('MinValue', 1))
        maximum_ms = int(control.get('MaxValue', max(minimum_ms, 1000)))
        if strategy == 'frame-rate':
            value_ms = int(max(minimum_ms, min(maximum_ms, 1000.0 / self.fps)))
        else:
            value_ms = maximum_ms
        self.camera.set_control_value(control['ControlType'], value_ms, auto=False)
        # With exposure capped, permit the camera's automatic controller to use
        # its full advertised gain range rather than silently lowering FPS.
        auto_gain = self.controls.get('AutoExpMaxGain')
        if strategy == 'frame-rate' and auto_gain:
            self.camera.set_control_value(
                auto_gain['ControlType'], int(auto_gain.get('MaxValue', 100)), auto=False)
        self.auto_exposure_limit_us = value_ms * 1000
        return self.auto_exposure_limit_us

    def set_exposure(self, automatic, exposure_us, gain):
        self.camera.set_control_value(
            self.asi.ASI_EXPOSURE, int(exposure_us), auto=bool(automatic))
        self.camera.set_control_value(
            self.asi.ASI_GAIN, int(round(gain)), auto=bool(automatic))

    def start(self, automatic=True, exposure_us=10000, gain=0,
              exposure_strategy='integrate'):
        self.exposure_us = int(exposure_us)
        self.gain = int(round(gain))
        if self.allsky_available:
            self.camera.close()
            self.camera = None
            self._start_allsky()
            return
        if self.native_available:
            self.camera.close()
            self.camera = None
            self._start_native()
            return
        # Apply the exact ROI and conservative stream controls that pass on the
        # Pi 3B+/ASI120MM Mini reference host.  Leaving the SDK's previous ROI
        # active made a 640x480 UI selection continue transferring full frames.
        try:
            self.camera.stop_exposure()
        except Exception:
            pass
        try:
            self.camera.stop_video_capture()
        except Exception:
            pass
        bandwidth = self.controls.get('BandWidth')
        if bandwidth:
            value = int(os.getenv(
                'ZWO_ASI_BANDWIDTH', bandwidth.get('MinValue', 40)))
            value = max(value, int(bandwidth.get('MinValue', value)))
            value = min(value, int(bandwidth.get('MaxValue', value)))
            self.camera.set_control_value(bandwidth['ControlType'], value)
        high_speed = self.controls.get('HighSpeedMode')
        if high_speed and os.getenv('ZWO_ASI_HIGH_SPEED', '0') == '1':
            # The ASI120MM Mini reports this control writable but returns a
            # General error when redundantly writing the default zero value on
            # the tested Pi/SDK.  Only write it for an explicit opt-in.
            self.camera.set_control_value(high_speed['ControlType'], 1)
        # The ASI firmware samples its automatic ceilings when automatic
        # exposure is enabled. Apply the ceiling first, then enable/re-enable
        # automatic exposure so a changed strategy takes effect immediately.
        self.set_auto_exposure_strategy(exposure_strategy)
        self.set_exposure(automatic and exposure_strategy != 'frame-rate',
                          exposure_us, gain)
        self.camera.set_roi(
            width=self.width, height=self.height, bins=self.binning,
            image_type=self.asi.ASI_IMG_RAW8)
        self.camera.start_video_capture()
        self.started = True

    def _start_allsky(self):
        directory = (Path.home() / '.cache' / 'telescope-optical-tracking' /
                     f'zwo-{self.index}')
        directory.mkdir(parents=True, exist_ok=True)
        for old in directory.glob('dashboard-*.jpg'):
            old.unlink(missing_ok=True)
        bad_count = directory / 'bad-image-count'
        bad_count.touch()
        self.allsky_directory = directory
        max_width = int(self.information.get('MaxWidth', self.width * self.binning))
        max_height = int(self.information.get('MaxHeight', self.height * self.binning))
        exposure_ms = max(1, int(round(self.exposure_us / 1000)))
        model = str(self.information.get('Name', 'ASI camera'))
        if model.startswith('ZWO '):
            model = model[4:]
        command = [
            str(self.allsky_capture), '-cameramodel',
            model,
            '-takedaytimeimages', 'true', '-savedaytimeimages', 'true',
            '-dayautoexposure', 'false', '-dayautogain', 'false',
            '-dayexposure', str(exposure_ms), '-daygain', str(self.gain),
            '-daybin', str(self.binning), '-daydelay', '0',
            '-takenighttimeimages', 'true', '-savenighttimeimages', 'true',
            '-nightautoexposure', 'false', '-nightautogain', 'false',
            '-nightexposure', str(exposure_ms), '-nightgain', str(self.gain),
            '-nightbin', str(self.binning), '-nightdelay', '0',
            '-consistentdelays', 'false', '-width', str(max_width),
            '-height', str(max_height), '-type', '0', '-filename',
            'dashboard.jpg', '-save_dir', str(directory),
            '-zwoexposuretype', '2', '-autousb', 'false', '-usb', '40',
            '-latitude', '0', '-longitude', '0', '-imageremovebadlow', '0',
            '-imageremovebadhigh', '1', '-bad_image_count_file',
            str(bad_count), '-maxcaptureerrors', '20', '-maximages', '0',
            '-debuglevel', '1']
        environment = os.environ.copy()
        environment['ALLSKY_HOME'] = str(self.allsky_home)
        environment['ALLSKY_TMP'] = str(directory / 'tmp')
        environment['PATH'] = (str(self.allsky_capture.parent) + os.pathsep +
                               environment.get('PATH', ''))
        Path(environment['ALLSKY_TMP']).mkdir(parents=True, exist_ok=True)
        self.allsky_log = open(directory / 'capture.log', 'ab', buffering=0)
        self.allsky_process = subprocess.Popen(
            command, stdout=self.allsky_log, stderr=subprocess.STDOUT,
            env=environment, cwd=self.allsky_capture.parent)
        self.allsky_signature = None
        self.started = True

    def _read_allsky(self):
        # The ASI120MM Mini on the Pi 3 currently alternates a delivered frame
        # with an SDK timeout.  The native backend recovers without reopening
        # the camera, but a usable frame can therefore arrive about four seconds
        # later.  Keep this allowance local to the ZWO backend; CSI and V4L2
        # capture timing is unchanged.
        deadline = time.monotonic() + max(8.0, self.exposure_us / 500000 + 2.0)
        while time.monotonic() < deadline:
            if self.allsky_process.poll() is not None:
                raise RuntimeError(
                    f'Allsky ZWO capture exited {self.allsky_process.returncode}; '
                    f'see {self.allsky_directory / "capture.log"}')
            candidates = sorted(
                self.allsky_directory.glob('dashboard-*.jpg'),
                key=lambda path: path.stat().st_mtime_ns, reverse=True)
            if candidates:
                current = candidates[0]
                stat = current.stat()
                signature = (str(current), stat.st_mtime_ns, stat.st_size)
                if signature != self.allsky_signature and stat.st_size > 0:
                    frame = cv2.imread(str(current), cv2.IMREAD_GRAYSCALE)
                    if frame is not None and frame.size:
                        self.allsky_signature = signature
                        return frame
            time.sleep(.02)
        raise TimeoutError('Allsky ZWO frame timed out')

    def _start_native(self):
        bandwidth = self.controls.get('BandWidth', {})
        value = int(os.getenv(
            'ZWO_ASI_BANDWIDTH', bandwidth.get('DefaultValue', 50)))
        value = max(value, int(bandwidth.get('MinValue', value)))
        value = min(value, int(bandwidth.get('MaxValue', value)))
        self.native_process = subprocess.Popen(
            [str(self.native_helper), str(self.index), str(self.width),
             str(self.height), str(self.binning), str(self.exposure_us),
             str(self.gain), str(value)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=0)
        self.native_buffer.clear()
        self.native_errors.clear()

        def drain_errors():
            for raw in iter(self.native_process.stderr.readline, b''):
                message = raw.decode('utf-8', errors='replace').strip()
                if message:
                    self.native_errors.append(message)
                    del self.native_errors[:-20]

        self.native_thread = threading.Thread(
            target=drain_errors, name='zwo-native-errors', daemon=True)
        self.native_thread.start()
        self.started = True

    def _read_native(self):
        expected = self.width * self.height
        deadline = time.monotonic() + max(1.5, self.exposure_us / 500000 + 1.0)
        stream = self.native_process.stdout
        while len(self.native_buffer) < expected:
            if self.native_process.poll() is not None:
                detail = self.native_errors[-1] if self.native_errors else (
                    f'native helper exited {self.native_process.returncode}')
                raise RuntimeError(detail)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('native ZWO frame timed out')
            ready, _, _ = select.select([stream], [], [], remaining)
            if not ready:
                raise TimeoutError('native ZWO frame timed out')
            chunk = os.read(stream.fileno(), expected - len(self.native_buffer))
            if not chunk:
                raise RuntimeError('native ZWO stream closed')
            self.native_buffer.extend(chunk)
        raw = bytes(self.native_buffer[:expected])
        del self.native_buffer[:expected]
        return np.frombuffer(raw, dtype=np.uint8).reshape(
            (self.height, self.width))

    def read(self):
        try:
            if self.allsky_process is not None:
                frame = self._read_allsky()
                self.metadata = {
                    'ExposureTime': self.exposure_us,
                    'AnalogueGain': self.gain,
                    'DroppedFrames': 0,
                }
                self.last_error = None
                return True, frame
            if self.native_process is not None:
                frame = self._read_native()
                self.metadata = {
                    'ExposureTime': self.exposure_us,
                    'AnalogueGain': self.gain,
                    'DroppedFrames': 0,
                }
                self.last_error = None
                return True, frame
            read_started = time.monotonic()
            exposure = self.camera.get_control_value(self.asi.ASI_EXPOSURE)[0]
            timeout = max(750, int(exposure / 1000 * 2 + 500))
            wait_started = time.monotonic()
            frame = self.camera.capture_video_frame(timeout=timeout)
            wait_ended = time.monotonic()
            self.metadata = {
                'ExposureTime': exposure,
                'AnalogueGain': self.camera.get_control_value(self.asi.ASI_GAIN)[0],
                'DroppedFrames': self.camera.get_dropped_frames(),
            }
            self.sdk_read_ms = {
                'frame_wait': round((wait_ended - wait_started) * 1000, 3),
                'metadata': round(((wait_started - read_started) + (time.monotonic() - wait_ended)) * 1000, 3),
            }
            self.last_error = None
            return True, frame
        except Exception as error:
            self.last_error = f'{type(error).__name__}: {error}'
            return False, None

    def set_controls(self, controls):
        if self.allsky_process is not None:
            exposure = int(controls.get(
                'ExposureTime', self.metadata.get('ExposureTime', self.exposure_us)))
            gain = int(round(controls.get(
                'AnalogueGain', self.metadata.get('AnalogueGain', self.gain))))
            if exposure != self.exposure_us or gain != self.gain:
                self.exposure_us, self.gain = exposure, gain
                self._stop_allsky()
                self._start_allsky()
            return
        if self.native_process is not None:
            exposure = int(controls.get(
                'ExposureTime', self.metadata.get('ExposureTime', self.exposure_us)))
            gain = int(round(controls.get(
                'AnalogueGain', self.metadata.get('AnalogueGain', self.gain))))
            if exposure != self.exposure_us or gain != self.gain:
                self.exposure_us, self.gain = exposure, gain
                self._stop_native()
                self._start_native()
            return
        self.set_exposure(bool(controls.get('AeEnable', False)),
                          controls.get('ExposureTime', self.metadata.get('ExposureTime', 10000)),
                          controls.get('AnalogueGain', self.metadata.get('AnalogueGain', 0)))

    def release(self):
        if self.allsky_process is not None:
            self._stop_allsky()
            return
        if self.native_process is not None:
            self._stop_native()
            return
        camera, self.camera = self.camera, None
        if camera is None:
            return
        try:
            if self.started:
                camera.stop_video_capture()
        finally:
            self.started = False
            camera.close()

    def _stop_allsky(self):
        process, self.allsky_process = self.allsky_process, None
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
        if self.allsky_log is not None:
            self.allsky_log.close()
            self.allsky_log = None
        self.started = False

    def _stop_native(self):
        process, self.native_process = self.native_process, None
        if process is None:
            return
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)
        self.started = False
