import shutil
import subprocess
import tempfile
import time
import unittest

import numpy as np

from tools.camera_capture_lab import CaptureWorker, SyntheticSource


class FastSource:
    def open(self):
        return None

    def read(self, _timeout_ms):
        time.sleep(.001)
        return np.zeros((24, 32), dtype=np.uint8)

    def close(self):
        return None

    def controls(self):
        return {}


class CameraCaptureLabTests(unittest.TestCase):
    def test_producer_publishes_fresh_frames_without_consumer_gating(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = CaptureWorker(SyntheticSource(160, 120, 20), 20, directory, 3)
            worker.start()
            try:
                deadline = time.monotonic() + 2
                while worker.frame_count < 5 and time.monotonic() < deadline:
                    time.sleep(.02)
                status = worker.status()
                self.assertEqual(status['state'], 'streaming')
                self.assertGreaterEqual(status['frame_count'], 5)
                self.assertLessEqual(status['buffer_depth'], 3)
                first = worker.latest()
                second = worker.latest(first[0], timeout=.5)
                self.assertGreater(second[0], first[0])
            finally:
                worker.stop()

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg tools unavailable')
    def test_recording_writes_video_without_stopping_capture(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = CaptureWorker(SyntheticSource(160, 120, 15), 15, directory, 4)
            worker.start()
            try:
                path = worker.start_recording()
                deadline = time.monotonic() + 2
                while worker.recorded_frames < 5 and time.monotonic() < deadline:
                    time.sleep(.02)
                worker.stop_recording()
                counted = subprocess.check_output(['ffprobe', '-v', 'error', '-count_frames',
                    '-select_streams', 'v:0', '-show_entries', 'stream=nb_read_frames',
                    '-of', 'csv=p=0', path])
                self.assertEqual(int(counted.strip()), worker.recorded_frames)
                self.assertIsNone(worker.recording_error)
                self.assertGreaterEqual(worker.recorded_frames, 5)
                self.assertTrue(__import__('pathlib').Path(path).is_file())
                self.assertGreater(__import__('pathlib').Path(path).stat().st_size, 0)
            finally:
                worker.stop()

    def test_recording_can_be_disabled_for_incompatible_hosts(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = CaptureWorker(
                SyntheticSource(160, 120, 15), 15, directory, 4,
                recording_enabled=False)
            self.assertIsNone(worker.start_recording())
            status = worker.status()
            self.assertFalse(status['recording_available'])
            self.assertFalse(status['recording'])

    def test_fast_camera_is_drained_but_delivery_is_rate_limited(self):
        with tempfile.TemporaryDirectory() as directory:
            worker = CaptureWorker(FastSource(), 20, directory, 3)
            worker.start()
            try:
                time.sleep(.35)
                status = worker.status()
                self.assertGreater(status['camera_fps'], 100)
                self.assertLessEqual(status['measured_fps'], 22)
                self.assertGreater(
                    status['captured_frame_count'], status['frame_count'])
            finally:
                worker.stop()


if __name__ == '__main__':
    unittest.main()
