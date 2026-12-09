import json
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock

import numpy as np

from camera_imaging import CameraImaging


class CameraImagingTests(unittest.TestCase):
    def test_pi_shading_override_is_per_sensor_and_preserves_other_tuning(self):
        from tools.vision_dashboard import open_pi_camera
        driver = Mock()
        driver.global_camera_info.return_value = [{'Id': 'sensor-a', 'Model': 'ov5647'}]
        stock = {'algorithms': [{'rpi.awb': {}}, {'rpi.alsc': {'omega': 1}}]}
        driver.load_tuning_file.return_value = stock
        _, key, mode, _ = open_pi_camera(driver, 0, {'sensor-b': 'off'})
        self.assertEqual(mode, 'base')
        driver.assert_called_with(0)
        _, _, mode, _ = open_pi_camera(driver, 0, {key: 'off'})
        self.assertEqual(mode, 'off')
        filename = driver.call_args.kwargs['tuning']
        self.assertEqual(json.loads(Path(filename).read_text()), {'algorithms': [{'rpi.awb': {}}]})
        driver._cm.reset.assert_called_once()
        self.assertIn('rpi.alsc', stock['algorithms'][1])
        driver.load_tuning_file.side_effect = RuntimeError('unknown sensor')
        self.assertIsNone(open_pi_camera(driver, 0, {key: 'off'})[2])
        self.assertEqual(driver._cm.reset.call_count, 2)
        driver.assert_called_with(0)

    def test_named_flat_only_replaces_alsc_for_its_sensor(self):
        import hashlib
        import tempfile
        from tools.vision_dashboard import open_pi_camera
        driver = Mock()
        driver.global_camera_info.return_value = [{'Id': 'a', 'Model': 'ov5647'}]
        stock = {'target': 'pisp', 'algorithms': [{'rpi.awb': {}}, {'rpi.alsc': {}}]}
        driver.load_tuning_file.return_value = stock
        row = [{'ct': 4000, 'table': [1.0] * 1024}]
        flat = {'calibrations_Cr': row, 'calibrations_Cb': row}
        with tempfile.TemporaryDirectory() as folder:
            sensor = Path(folder) / hashlib.sha256(b'a').hexdigest()
            sensor.mkdir()
            payload = json.dumps({'target': 'pisp', 'algorithms': [{'rpi.alsc': flat}]}).encode()
            digest = hashlib.sha256(payload).hexdigest()
            filename = digest + '.tuning.json'
            (sensor / filename).write_bytes(payload)
            manifest = dict(version=1, id='gray', name='Telescope gray flat', file=filename,
                            model='ov5647', sensor_id='a', target='pisp', sha256=digest)
            (sensor / 'gray.profile.json').write_text(json.dumps(manifest))
            _, _, mode, choices = open_pi_camera(driver, 0, {'a': 'gray'}, Path(folder))
            self.assertEqual((mode, choices), ('gray', {'gray': 'Telescope gray flat'}))
            loaded = json.loads(Path(driver.call_args.kwargs['tuning']).read_text())
            self.assertEqual(loaded['algorithms'], [{'rpi.awb': {}}, {'rpi.alsc': flat}])
            self.assertEqual(open_pi_camera(driver, 0, {'a': 'missing'}, Path(folder))[2], 'base')
            driver.assert_called_with(0)
            (sensor / filename).write_bytes(b'broken')
            self.assertEqual(open_pi_camera(driver, 0, {'a': 'gray'}, Path(folder))[2:], ('base', {}))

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
