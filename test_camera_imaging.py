import threading
import unittest
from unittest.mock import Mock

import numpy as np

from camera_imaging import CameraImaging


class CameraImagingTests(unittest.TestCase):
    def test_mono_and_color_controls_follow_delivered_frame(self):
        limits = {'AwbEnable': {}, 'ColourGains': {'minimum': 0, 'maximum': 32}}
        imaging = CameraImaging('camera:1', 'picamera2', limits)
        mono = np.zeros((10, 12), np.uint8)
        color = np.zeros((10, 12, 3), np.uint8)
        md = {'ColourGains': (1.5, .95)}
        self.assertIsNone(imaging.describe(mono, md)['awb'])
        ring = Mock()
        ring.recent.return_value = [(1, 0, color, md, 30)]
        imaging.apply_color(ring, 'lock')
        ring.control.assert_called_once_with('set_controls', {'AwbEnable': False, 'ColourGains': (1.5, .95)})
        ring.recent.return_value = [(2, 0, mono, md, 30)]
        with self.assertRaises(ValueError):
            imaging.apply_color(ring, 'lock')

    def test_pi_exposure_skips_old_frame_and_restores_live_controls(self):
        limits = {'ExposureTime': {'minimum': 100, 'maximum': 1000000},
                  'FrameDurationLimits': {'minimum': 5000, 'maximum': 1100000}}
        imaging = CameraImaging('pi:0', 'picamera2', limits, {'AeEnable': True})
        ring = Mock()
        ring.io_lock = threading.Lock()
        ring.stopping = threading.Event()
        image = np.zeros((3, 4, 3), np.uint8)
        early = (2, 0, image, {'ExposureTime': 4000, 'FrameDuration': 33000}, 30)
        ring.recent.return_value = [early]
        ring.next_recording_sample.side_effect = [early, (3, 0, image, {'ExposureTime': 199980}, 5)]
        result, actual = imaging.timed_frame(ring, 200000)
        self.assertIs(result, image)
        self.assertEqual(actual, 199980)
        ring.device.set_controls.assert_called_with({'AeEnable': True, 'FrameDurationLimits': (33000, 33000)})
        with self.assertRaises(ValueError):
            imaging.timed_frame(ring, 1000001)
