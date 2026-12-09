import unittest
import threading
import numpy as np
from unittest.mock import Mock, call, patch

from camera_sources import (CameraFrameBuffer, LegacyPiCapture, ZwoCapture,
                            enumerate_legacy_picamera, enumerate_zwo_cameras)


class FakeCamera:
    def __init__(self, index):
        self.index = index
        self.closed = False
        self.started = False
        self.values = {0: 12, 1: 5000}

    def get_camera_property(self):
        return {'Name': 'ASI120MM Mini', 'MaxWidth': 1280, 'MaxHeight': 960}

    def get_controls(self):
        return {
            'Gain': {'MinValue': 0, 'MaxValue': 100, 'DefaultValue': 20,
                     'ControlType': 0, 'IsWritable': True,
                     'IsAutoSupported': True},
            'Exposure': {'MinValue': 32, 'MaxValue': 1000000,
                         'DefaultValue': 10000, 'ControlType': 1,
                         'IsWritable': True, 'IsAutoSupported': True},
            'BandWidth': {'MinValue': 40, 'MaxValue': 100,
                          'DefaultValue': 80, 'ControlType': 6},
            'AutoExpMaxExpMS': {'MinValue': 1, 'MaxValue': 2000000,
                                'DefaultValue': 100, 'ControlType': 7,
                                'IsWritable': True},
            'AutoExpMaxGain': {'MinValue': 0, 'MaxValue': 100,
                               'DefaultValue': 50, 'ControlType': 8,
                               'IsWritable': True},
        }

    def set_roi(self, **values):
        self.roi = values

    def set_control_value(self, control, value, auto=False):
        self.values[control] = value

    def get_control_value(self, control):
        return self.values[control], False

    def start_video_capture(self):
        self.started = True

    def capture_video_frame(self, timeout=None):
        import numpy as np
        return np.zeros((480, 640), dtype=np.uint8)

    def get_dropped_frames(self):
        return 0

    def stop_video_capture(self):
        self.started = False

    def close(self):
        self.closed = True


class FakeAsi:
    ASI_IMG_RAW8 = 0
    ASI_GAIN = 0
    ASI_EXPOSURE = 1

    def __init__(self):
        self.library = None

    def init(self, library):
        self.library = library

    def get_num_cameras(self):
        return 1

    def list_cameras(self):
        return ['ASI120MM Mini']

    Camera = FakeCamera


class FakeLegacyFrame:
    def __init__(self):
        import numpy as np
        self.array = np.zeros((480, 640, 3), dtype=np.uint8)


class FakeLegacyArray:
    def __init__(self, camera, size):
        self.camera, self.size, self.closed = camera, size, False

    def truncate(self, value):
        self.truncated = value

    def seek(self, value):
        self.position = value

    def close(self):
        self.closed = True


class FakeLegacyCamera:
    MAX_RESOLUTION = (2592, 1944)
    MAX_SHUTTER_SPEED = 6000000

    def __init__(self):
        self.resolution = None
        self.framerate = None
        self.framerate_range = None
        self.shutter_speed = 0
        self.exposure_mode = 'auto'
        self.exposure_compensation = 0
        self.exposure_speed = 25000
        self.analog_gain = 2
        self.digital_gain = 1
        self.closed = False

    def capture_continuous(self, raw, format, use_video_port):
        return iter([FakeLegacyFrame()])

    def close(self):
        self.closed = True


class FakeLegacyModule:
    PiCamera = FakeLegacyCamera


class CameraSourceTests(unittest.TestCase):
    def test_csi_timeout_detaches_preview_before_stopping(self):
        camera = Mock()
        camera.capture_request.side_effect = TimeoutError()
        ring = CameraFrameBuffer(camera, 'picamera2')
        ring.worker.join(timeout=2)
        self.assertIsInstance(ring.error, TimeoutError)
        ring.close()
        self.assertEqual(camera.method_calls[-3:], [call.stop_preview(), call.stop(), call.close()])

    def test_buffer_drains_camera_while_consumer_holds_an_older_frame(self):
        class Device:
            def __init__(self):
                self.image = np.zeros((8, 8), np.uint8)
                self.advance = threading.Semaphore(1)
                self.released = False

            def read(self):
                if not self.advance.acquire(timeout=1):
                    return False, None
                self.image += 1
                return True, self.image

            def release(self):
                self.released = True

        device = Device()
        buffer = CameraFrameBuffer(device, 'v4l2')
        try:
            first = buffer.latest(0, timeout=1)
            for _ in range(5):
                device.advance.release()
            last = buffer.latest(5, timeout=1)
            self.assertEqual((first[0], last[0]), (1, 6))
            # Distinct deliveries may share a monotonic clock tick on Windows.
            # The sequence and pixel contents above/below distinguish frames.
            self.assertGreaterEqual(last[1], first[1])
            self.assertEqual((int(first[2][0, 0]), int(last[2][0, 0])), (1, 6))
            self.assertEqual(buffer.status()['capacity'], 16)
            self.assertEqual(buffer.next_recording_sample(1)[0], 2)
            self.assertEqual(buffer.next_recording_sample(None)[0], 6)
            buffer.resize(8)
            self.assertEqual([f[0] for f in buffer.recent(2)], [5, 6])
            self.assertFalse(last[2].flags.writeable)
            self.assertEqual(buffer.latest(6, timeout=.001), None)
            device.image = np.zeros((4, 5, 3), dtype=np.uint8)
            device.advance.release()
            changed = buffer.latest(6, timeout=1)
            self.assertEqual(tuple(buffer.status()['shape']), changed[2].shape)
            self.assertEqual(len(buffer.recent(24)), 1)
        finally:
            device.advance.release()
            buffer.close()
        self.assertTrue(device.released)

    @patch('camera_sources.subprocess.run')
    def test_legacy_picamera_inventory_and_capture(self, run):
        run.return_value.stdout = 'supported=1 detected=1, libcamera interfaces=0\n'
        cameras = enumerate_legacy_picamera(module=FakeLegacyModule())
        self.assertEqual(cameras[0]['device'], 'picamera:0')
        self.assertEqual(cameras[0]['transport'], 'picamera-legacy')
        capture = LegacyPiCapture(
            'picamera:0', 640, 480, 30,
            module=FakeLegacyModule(), array_class=FakeLegacyArray)
        self.assertFalse(capture.capabilities()['manual_gain'])
        capture.start(True, 10000, 1, 'frame-rate', 0)
        self.assertEqual(capture.auto_exposure_limit_us, 33333)
        ok, frame = capture.read()
        self.assertTrue(ok)
        self.assertEqual(frame.shape, (480, 640, 3))
        self.assertEqual(capture.metadata['ExposureTime'], 25000)
        camera = capture.camera
        capture.release()
        self.assertTrue(camera.closed)

    def test_zwo_inventory_has_transport_roles_and_presets(self):
        fake = FakeAsi()
        cameras = enumerate_zwo_cameras(module=fake, library='fake-sdk.so')
        self.assertEqual(cameras[0]['device'], 'zwoasi:0')
        self.assertEqual(cameras[0]['transport'], 'zwoasi')
        self.assertTrue(cameras[0]['available'])
        self.assertEqual(cameras[0]['roles'][0]['value'], 'tracking')
        self.assertIn({'width': 640, 'height': 480, 'fps': 30.0},
                      cameras[0]['settings'])

    @patch('camera_sources._usb_zwo_devices', return_value=['ASI120MM Mini'])
    def test_usb_only_zwo_is_reported_as_setup_required(self, _usb):
        class BrokenAsi(FakeAsi):
            def list_cameras(self):
                raise PermissionError('USB access denied')

        cameras = enumerate_zwo_cameras(module=BrokenAsi(), library='fake-sdk.so')
        self.assertFalse(cameras[0]['available'])
        self.assertIn('setup required', cameras[0]['name'])
        self.assertIn('USB access denied', cameras[0]['error'])

    def test_zwo_capture_has_opencv_style_frame_and_controls(self):
        capture = ZwoCapture('zwoasi:0', 640, 480, 30,
                             library='fake-sdk.so', module=FakeAsi())
        capture.start(True, 5000, 12)
        ok, frame = capture.read()
        self.assertTrue(ok)
        self.assertEqual(frame.shape, (480, 640))
        self.assertEqual(capture.metadata['ExposureTime'], 5000)
        self.assertTrue(capture.capabilities()['automatic_exposure'])
        self.assertTrue(capture.capabilities()['manual_gain'])
        camera = capture.camera
        capture.release()
        self.assertIsNone(capture.camera)
        self.assertTrue(camera.closed)

    def test_zwo_auto_exposure_strategy_caps_or_restores_integration(self):
        capture = ZwoCapture('zwoasi:0', 640, 480, 30,
                             library='fake-sdk.so', module=FakeAsi())
        self.assertTrue(
            capture.capabilities()['automatic_exposure_frame_limit'])
        limit = capture.set_auto_exposure_strategy('frame-rate')
        self.assertEqual(limit, 33000)
        self.assertEqual(capture.camera.values[7], 33)
        self.assertEqual(capture.camera.values[8], 100)
        self.assertEqual(capture.set_auto_exposure_strategy('integrate'),
                         2000000000)
        self.assertEqual(capture.camera.values[7], 2000000)
        with self.assertRaisesRegex(ValueError, 'integrate or frame-rate'):
            capture.set_auto_exposure_strategy('invalid')
        capture.release()

    def test_native_helper_is_not_selected_for_injected_test_module(self):
        capture = ZwoCapture('zwoasi:0', 640, 480, 30,
                             library='fake-sdk.so', module=FakeAsi())
        self.assertFalse(capture.native_available)
        self.assertFalse(capture.allsky_available)
        capture.release()


if __name__ == '__main__':
    unittest.main()
