"""Imaging operations on the device that already owns the acquisition ring."""

import math
import threading
import time

import numpy as np


class CameraImaging:
    def __init__(self, device_id, source, limits, initial=None):
        self.device_id = device_id
        self.source = source
        self.limits = limits
        self.settings = dict(initial or {})
        self.shot = threading.Lock()
        self.cancel = threading.Event()
        self.lens_shading_mode = None
        self.shading_profiles = {}

    def describe(self, image, metadata):
        color = image.ndim == 3 and image.shape[2] == 3
        awb = color and 'AwbEnable' in self.limits
        return {
            'device': self.device_id, 'color': color, 'busy': self.shot.locked(),
            'lens_shading': None if self.lens_shading_mode is None else self.lens_shading_mode != 'off',
            'lens_shading_mode': self.lens_shading_mode, 'shading_profiles': self.shading_profiles,
            'awb': self.settings.get('AwbEnable', True) if awb else None,
            'gains': metadata.get('ColourGains') if awb and 'ColourGains' in self.limits else None,
            'gain_range': self.limits.get('ColourGains') if awb else None,
            'saturation': self.limits.get('Saturation') if color else None,
            'saturation_value': self.settings.get('Saturation', 1),
            'exposure': self.limits.get('ExposureTime'),
        }

    def apply_color(self, ring, action, value=None):
        samples = ring.recent(1)
        if not samples or samples[0][2].ndim != 3 or self.shot.locked():
            raise ValueError('A live color frame is required. Wait for any still capture to finish.')
        controls = {}
        if action == 'auto' and 'AwbEnable' in self.limits:
            controls['AwbEnable'] = True
        elif action == 'lock' and {'AwbEnable', 'ColourGains'} <= self.limits.keys():
            gains = samples[0][3].get('ColourGains')
            if gains is None or len(gains) != 2 or not all(math.isfinite(g) and g > 0 for g in gains):
                raise ValueError('Wait for the camera to report valid red and blue gains.')
            controls.update(AwbEnable=False, ColourGains=tuple(gains))
        elif action == 'gains' and {'AwbEnable', 'ColourGains'} <= self.limits.keys():
            limit = self.limits['ColourGains']
            if not isinstance(value, (list, tuple)) or len(value) != 2:
                raise ValueError('Enter a red gain and a blue gain.')
            gains = tuple(float(v) for v in value)
            if not all(g > 0 and limit['minimum'] <= g <= limit['maximum'] for g in gains):
                raise ValueError('Red and blue gains must be positive and within the driver range.')
            controls.update(AwbEnable=False, ColourGains=gains)
        elif action == 'saturation' and 'Saturation' in self.limits:
            limit = self.limits['Saturation']
            if not limit['minimum'] <= float(value) <= limit['maximum']:
                raise ValueError('Saturation is outside the driver range.')
            controls['Saturation'] = float(value)
        else:
            raise ValueError('The selected camera does not expose this color control.')
        ring.control('set_controls', controls)

    def remember(self, controls):
        self.settings.update(controls)
        if controls.get('AwbEnable'):
            self.settings.pop('ColourGains', None)
        if controls.get('AeEnable'):
            self.settings.pop('ExposureTime', None)
            self.settings.pop('AnalogueGain', None)

    def timed_frame(self, ring, exposure):
        limit = self.limits.get('ExposureTime')
        if not limit or not limit['minimum'] <= exposure <= limit['maximum']:
            raise ValueError('Exposure is outside the range reported for this camera mode.')
        if self.source == 'picamera2':
            return self._pi_frame(ring, exposure)
        with ring.io_lock:
            if ring.stopping.is_set():
                raise ValueError('Camera is closing.')
            return self._asi_frame(ring, exposure)

    def _pi_frame(self, ring, exposure):
        # Leave libcamera streaming. Wait for a fresh frame whose metadata confirms
        # integration; changing sensor timing can take several queued requests.
        budget = self.limits['FrameDurationLimits']
        duration = min(budget['maximum'], max(budget['minimum'], exposure + 1000))
        with ring.io_lock:
            if ring.stopping.is_set():
                raise ValueError('Camera is closing.')
            saved = dict(self.settings)
            initial = ring.recent(1)
            if not initial:
                raise ValueError('Waiting for camera metadata.')
            seq = initial[0][0]
            original_duration = initial[0][3].get('FrameDuration')
            if original_duration:
                saved.setdefault('FrameDurationLimits', (original_duration, original_duration))
            settings = dict(AeEnable=False, ExposureTime=exposure,
                            FrameDurationLimits=(duration, duration),
                            AnalogueGain=initial[0][3].get('AnalogueGain', 1.0))
            ring.read_timeout = max(2., duration / 1e6 * 2 + 2)
            ring.read_timeout_until = None
            ring.device.set_controls(settings)
        try:
            deadline = time.monotonic() + 12 + duration / 1e6 * 7
            while time.monotonic() < deadline:
                if self.cancel.is_set() or ring.stopping.is_set():
                    raise RuntimeError('Still capture cancelled.')
                sample = ring.next_recording_sample(seq, timeout=.4)
                if sample is None:
                    continue
                seq, _, frame, metadata, _ = sample
                actual = metadata.get('ExposureTime')
                if actual is not None and abs(actual - exposure) <= max(100, exposure * .005):
                    return frame, actual
            raise RuntimeError('Camera did not confirm the requested exposure.')
        finally:
            with ring.io_lock:
                if not ring.stopping.is_set():
                    ring.device.set_controls(saved)
                # Long requests already queued in libcamera can finish after restore.
                ring.read_timeout_until = time.monotonic() + ring.read_timeout * 6

    def _asi_frame(self, ring, exposure):
        device = ring.device
        camera, asi = device.camera, device.asi
        prior = camera.get_control_value(asi.ASI_EXPOSURE)
        camera.stop_video_capture()
        started = False
        try:
            camera.set_control_value(asi.ASI_EXPOSURE, exposure, auto=False)
            camera.start_exposure()
            started = True
            deadline = time.monotonic() + exposure / 1e6 + 15
            while camera.get_exposure_status() == asi.ASI_EXP_WORKING:
                if self.cancel.wait(.1) or ring.stopping.is_set() or time.monotonic() > deadline:
                    raise RuntimeError('Exposure cancelled or timed out.')
            if camera.get_exposure_status() != asi.ASI_EXP_SUCCESS:
                raise RuntimeError('The ASI camera reported a failed exposure.')
            pixels = camera.get_data_after_exposure()
            image = np.frombuffer(pixels, np.uint8).reshape(device.height, device.width).copy()
            return image, camera.get_control_value(asi.ASI_EXPOSURE)[0]
        finally:
            try:
                if started and camera.get_exposure_status() == asi.ASI_EXP_WORKING:
                    camera.stop_exposure()
            finally:
                try:
                    camera.set_control_value(asi.ASI_EXPOSURE, prior[0], auto=prior[1])
                finally:
                    camera.start_video_capture()
