import copy
import json
import math
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    import cv2
    import numpy as np
    from tools.vision_dashboard import (BrightObjectTracker, VisionDashboardEngine,
                                        camera_source_for_device,
                                        create_feature_tracker,
                                        estimate_backlash_breakpoint,
                                        hil_marker_from_status, hil_target_from_pixel,
                                        learn_pixel_mount_transform,
                                        learned_mount_delta, transfer_mount_delta,
                                        normalize_camera_controls,
                                        picamera_settings_from_modes,
                                        preferred_inward_direction,
                                        wrapped_encoder_delta)
    VISION_DEPS_AVAILABLE = True
except ImportError:
    cv2 = np = BrightObjectTracker = VisionDashboardEngine = create_feature_tracker = hil_marker_from_status = hil_target_from_pixel = normalize_camera_controls = None
    VISION_DEPS_AVAILABLE = False


@unittest.skipUnless(VISION_DEPS_AVAILABLE, 'optional OpenCV vision dependencies are not installed')
class VisionDashboardTests(unittest.TestCase):
    def test_recording_frame_uses_native_samples_and_reports_gaps(self):
        from tools.vision_dashboard import recording_pnm
        bgr = np.array([[[1, 2, 3], [4, 5, 6]]], dtype=np.uint8)
        header, pixels = recording_pnm((12, 345, bgr, {}, 30), 8)
        self.assertIn(b'sequence=12 acquired_ns=345 skipped=3', header)
        self.assertTrue(header.startswith(b'P6'))
        self.assertEqual(pixels, bytes((3, 2, 1, 6, 5, 4)))
        header, pixels = recording_pnm((13, 347, np.array([[258]], dtype=np.uint16), {}, 30), 12)
        self.assertTrue(header.endswith(b'65535\n'))
        self.assertEqual(pixels, bytes((1, 2)))

    def test_secondary_role_cannot_claim_current_camera(self):
        engine = VisionDashboardEngine(source='zwoasi', device='zwoasi:0')
        engine.cameras = [{'device': 'zwoasi:0', 'settings': [
            {'width': 640, 'height': 480, 'fps': 15}]}]
        with self.assertRaisesRegex(ValueError, 'already supplies'):
            engine.start_secondary_camera('zwoasi:0', 640, 480, 15, 'recording')
        self.assertEqual(engine.secondary_cameras, {})

    def test_live_camera_handoff_requires_matching_secondary_role(self):
        engine = VisionDashboardEngine(source='zwoasi', device='zwoasi:0')
        engine.cameras = [{'device': 'picamera2:0', 'settings': [
            {'width': 640, 'height': 480, 'fps': 30}]}]
        worker = MagicMock()
        worker.session.device = 'picamera2:0'
        worker.thread.is_alive.return_value = True
        engine.secondary_cameras['acquisition'] = worker
        args = ('picamera2:0', 640, 480, 30)
        with self.assertRaisesRegex(ValueError, 'Stop the acquisition'):
            engine.set_camera(*args, release_secondary='recording')
        worker.stopping.set.assert_not_called()
        with self.assertRaisesRegex(ValueError, 'still closing'):
            engine.set_camera(*args, release_secondary='acquisition')
        self.assertEqual(engine.device, 'zwoasi:0')
        worker.thread.is_alive.side_effect = [True, False]
        engine.set_camera(*args, release_secondary='acquisition')
        self.assertEqual(engine.device, 'picamera2:0')
        self.assertTrue(engine.camera_reopen_requested)

    def setUp(self):
        # Unit tests must never enumerate or open the Pi's physical CSI camera
        # while the live tracker owns it.  Hardware availability is covered by
        # the explicit operator-run camera probe, not this isolated suite.
        self.camera_inventory = patch(
            'tools.vision_dashboard.enumerate_cameras', return_value=[])
        self.camera_inventory.start()

    def tearDown(self):
        self.camera_inventory.stop()

    def test_dashboard_avoids_internal_engineering_jargon(self):
        dashboard = (Path(__file__).parent / 'tools' /
                     'vision_dashboard_static' / 'index.html').read_text(
                         encoding='utf-8').lower()
        for phrase in ('artificial optical plant', 'optical plant',
                       'hardware-loop test', 'outer-loop', 'plant offset'):
            self.assertNotIn(phrase, dashboard)
        self.assertIn("exposurevalue').oninput", dashboard)
        self.assertIn("e.target.dataset.pending='1'", dashboard)
        self.assertIn("manualexposure').oninput", dashboard)
        self.assertIn("manualgain').oninput", dashboard)
        self.assertIn('manual exposure request', dashboard)
        self.assertIn('id="manualexposure"', dashboard)
        self.assertIn('low-light integration', dashboard)
        self.assertIn('maintain requested frame rate', dashboard)
        self.assertIn('mirror left / right', dashboard)
        self.assertIn('flip top / bottom', dashboard)
        self.assertIn('maximum tracking slew rate', dashboard)
        self.assertIn('rate 1 — approximately 0.0023°/s', dashboard)
        self.assertIn('rate 9 — approximately 2.91°/s', dashboard)
        self.assertIn('reset encoder marker to center', dashboard)
        self.assertIn('manual — center here', dashboard)
        self.assertIn('image overlay', dashboard)
        self.assertIn('function drawobjectidentityoverlay', dashboard)
        self.assertIn('selected target — box, id and centroid cross', dashboard)
        self.assertIn("document.getelementbyid('gainlock').hidden=", dashboard)
        self.assertIn('orientationprofilehistory=array.isarray(', dashboard)
        self.assertNotIn(',history=array.isarray(data.orientation_profile_history)',
                         dashboard)
        self.assertIn('geometric error magnitude', dashboard)
        self.assertIn('combined geometric rms', dashboard)
        self.assertIn('static jitter — locked with no commanded or measured mount motion', dashboard)
        self.assertIn("const staticjitter=data.state==='locked'", dashboard)
        self.assertIn("staticsamples.reduce((sum,p)=>sum+p.x*p.x+p.y*p.y", dashboard)
        self.assertIn('combined static-jitter rms', dashboard)
        self.assertIn('x static-jitter rms', dashboard)
        self.assertIn('y static-jitter rms', dashboard)
        self.assertIn('tracking is active. click stop tracking before running verify or fine tune.', dashboard)
        self.assertIn('needs a recent close/decent verify candidate', dashboard)
        self.assertIn("learnorientation.disabled=boolean(operationblock)", dashboard)
        self.assertIn("rate:number(document.getelementbyid('manualjogspeed').value)", dashboard)
        self.assertIn('select the live camera', dashboard)
        self.assertIn('camera role', dashboard)
        self.assertIn('primary tracking camera', dashboard)
        self.assertIn('preview / acquisition camera', dashboard)
        self.assertIn('use selected camera as live camera', dashboard)
        self.assertIn('id="operatorsettings"', dashboard)
        self.assertIn('recover active camera', dashboard)
        self.assertIn("manualexposurestoragekey='telescopetracking.manualexposuretimeus'", dashboard)
        self.assertIn("exposurevalue.disabled=!cameraauto.available||autoexposure.checked", dashboard)
        self.assertIn("setexposureslider(cameraauto.exposure_time_us)", dashboard)
        self.assertIn('id="exposurevalue"', dashboard)
        self.assertIn('three expected frame periods', dashboard)
        self.assertIn('camera running faster than tracker', dashboard)
        self.assertIn('tracking ready (≥8 fps)', dashboard)
        self.assertNotIn('has not advanced for more than 1.5 seconds.`', dashboard)
        self.assertIn('white-space:nowrap', dashboard)
        self.assertNotIn('<label>optical tracking output', dashboard)
        self.assertIn('learning is paused because encoder replies are stale', dashboard)
        self.assertIn('encoder replies stale — jog is paused', dashboard)
        self.assertIn('template — built in / portable', dashboard)
        self.assertIn('click any image feature — default', dashboard)
        self.assertIn('pick from detected threshold objects', dashboard)
        self.assertIn("liveselectionmode').onchange", dashboard)
        self.assertIn('emergency stop', dashboard)
        self.assertIn("send({action:'manual_stop'})", dashboard)
        self.assertIn("hil.enabled?'tracking':'start tracking'",
                      dashboard)
        self.assertNotIn('divergence stop — corrections stopped', dashboard)
        self.assertIn("liveon=document.getelementbyid('topmotoron')", dashboard)
        self.assertIn('liveoff.disabled=!hil.available||!hil.enabled', dashboard)
        self.assertIn('countdown is an estimate', dashboard)
        self.assertIn('live learning telemetry — api/mcp observable', dashboard)
        self.assertIn('pixel difference', dashboard)
        self.assertIn('id="orientationoperationavailability"', dashboard)
        self.assertIn('stale-feedback auto-recoveries', dashboard)
        self.assertIn("hil.feedback_live===true", dashboard)
        self.assertIn('telescope upstream feedback', dashboard)
        self.assertIn('confirmed — both motor replies fresh', dashboard)

        self.assertIn('learn azimuth', dashboard)
        self.assertIn('learn elevation', dashboard)
        self.assertIn('learn both axes', dashboard)
        self.assertIn('verify saved azimuth', dashboard)
        self.assertIn('learn both axes', dashboard)
        self.assertIn('data-settings-page="mapping"', dashboard)
        self.assertIn('clear target removes the green lock', dashboard)
        self.assertIn("topclear.disabled=false", dashboard)
        self.assertIn('stop tracking', dashboard)
        self.assertIn('select target first', dashboard)
        self.assertIn('target locked — click start tracking', dashboard)
        self.assertIn('motor / encoder link unavailable', dashboard)
        self.assertNotIn('measured cosmos 90gt reference values', dashboard)
        self.assertIn('data-aim-page="aim"', dashboard)
        self.assertIn('data-aim-page="features"', dashboard)
        self.assertIn('data-aim-page="dynamic"', dashboard)
        self.assertIn('dynamic tracking parameters', dashboard)
        self.assertIn('saved dynamic tracking profile', dashboard)
        self.assertIn("action:'save_dynamic_tracking_profile'", dashboard)
        self.assertIn("action:'load_dynamic_tracking_profile'", dashboard)
        self.assertIn('slow finite target steps near center', dashboard)
        self.assertIn("action:'set_hil_approach_taper'", dashboard)
        self.assertIn('start with the axis having the greatest calibrated error',
                      dashboard)
        self.assertIn("action:'set_hil_axis_priority'", dashboard)
        self.assertIn('align encoder marker to target', dashboard)
        self.assertIn("action:'align_encoder_marker_to_selected_target'", dashboard)
        self.assertIn('recover telescope link', dashboard)
        self.assertIn("action:'recover_telescope_link'", dashboard)
        self.assertIn('automatic_recovery_wait_seconds', dashboard)

    def test_operator_recovery_starts_least_disruptive_chain(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        with patch.object(engine, '_start_bridge_client_recovery') as recover:
            engine.recover_telescope_link()
        recover.assert_called_once_with()
        self.assertEqual(engine.bridge_automatic_recovery_count, 1)
        self.assertIn('dashboard motor client first',
                      engine.bridge_service_restart_result)

    def test_divergence_sets_diagnostic_warning_without_stopping_motion(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        measured_inverse = [[-0.0022, 0.0003], [0.0006, 0.0060]]
        engine.orientation_calibration = {
            'valid': True,
            'inverse_degrees_per_pixel': [row[:] for row in measured_inverse],
        }
        engine.hil_enabled = True
        engine.orientation_history.append(
            (time.monotonic() - 2.0, 10.0, 0.0, 180.0, 0.0))

        engine._check_orientation_sanity(
            20.0, 0.0,
            {'marker': {'azimuth_degrees': 180.03,
                        'elevation_degrees': 0.0}})

        self.assertEqual(
            engine.orientation_calibration['inverse_degrees_per_pixel'],
            measured_inverse)
        self.assertEqual(
            engine.orientation_sanity['status'],
            'divergence-warning')
        self.assertTrue(engine.orientation_divergence_warning_active)
        engine.hil_controller.freeze.assert_not_called()
        self.assertIsNone(engine.hil_error)
        self.assertIn('DIVERGENCE WARNING',
                      engine.orientation_sanity['message'])

    def test_divergence_warning_does_not_block_future_optical_targets(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': True, 'armed': True,
            'motion': 'target_sent', 'local_reference_set': True,
            'positions': {
                'Azimuth': {'reference_degrees': 180.0},
                'Elevation': {'reference_degrees': 0.0}}}
        engine.hil_enabled = True
        engine.orientation_calibration = {
            'valid': True,
            'inverse_degrees_per_pixel': [[.001, 0], [0, .001]]}
        engine.orientation_divergence_warning_active = True
        engine.orientation_sanity = {
            'status': 'divergence-warning',
            'message': 'DIVERGENCE WARNING test'}

        status = engine._hil_update({'x': 500, 'y': 300}, 640, 480)

        engine.hil_controller.submit.assert_called()
        self.assertFalse(status['divergence_stop_latched'])
        self.assertTrue(status['divergence_warning_active'])
        self.assertNotEqual(status['error'], 'DIVERGENCE WARNING test')

        engine.set_hil_enabled(False)
        self.assertTrue(engine.orientation_divergence_warning_active)
        self.assertEqual(engine.orientation_sanity['status'],
                         'divergence-warning')

        engine.hil_controller.status.return_value['local_reference_set'] = True
        engine.set_hil_enabled(True)
        self.assertFalse(engine.orientation_divergence_warning_active)
        self.assertEqual(engine.orientation_sanity['status'], 'monitoring')

    def test_correct_direction_overshoot_does_not_latch_divergence_stop(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        now = time.monotonic()
        engine.orientation_history.extend([
            (now - 2.0, 20.0, 0.0, 180.0, 0.0),
            (now - 0.8, 3.0, 0.0, 180.02, 0.0),
        ])

        with patch('tools.vision_dashboard.time.monotonic', return_value=now):
            engine._check_orientation_sanity(
                -30.0, 0.0,
                {'marker': {'azimuth_degrees': 180.05,
                            'elevation_degrees': 0.0}})

        self.assertFalse(engine.orientation_divergence_warning_active)
        self.assertEqual(engine.orientation_sanity['status'],
                         'overshoot-observed')
        self.assertTrue(engine.orientation_sanity['crossed_aim_point'])
        engine.hil_controller.freeze.assert_not_called()
        self.assertGreater(engine.orientation_overshoot_grace_until, now)

    def test_clear_target_stops_corrections_but_retains_motor_link(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        engine.last_selected = {'x': 100, 'y': 100}
        engine.feature_selected_id = 1

        engine.clear_target()

        self.assertFalse(engine.hil_enabled)
        self.assertIsNone(engine.last_selected)
        self.assertIsNone(engine.feature_selected_id)
        self.assertEqual(engine.center_request['status'], 'cleared')
        self.assertIn('motor link remains connected',
                      engine.center_request['message'].lower())
        engine.hil_controller.pause.assert_called_once_with()
        engine.hil_controller.close.assert_not_called()

    def test_clear_target_reports_when_nothing_was_selected(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.clear_target()
        self.assertEqual(engine.center_request['status'], 'already-clear')
        self.assertIn('no target was selected',
                      engine.center_request['message'].lower())

    def test_load_profile_reconstructs_inverse_from_two_retained_axes(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {'TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR': directory}):
            engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
            profile = {
                'camera_device': engine.device,
                'width': engine.width, 'height': engine.height,
                'profile_source': 'camera',
                'axis_measurements': {
                    'azimuth': {'valid': True, 'vector_px': [-30.0, 3.0],
                                'step_degrees': .067},
                    'elevation': {'valid': True, 'vector_px': [1.5, 12.0],
                                  'step_degrees': .071}}}
            engine.orientation_profile_path.parent.mkdir(
                parents=True, exist_ok=True)
            engine.orientation_profile_path.write_text(
                __import__('json').dumps({engine._orientation_profile_key(): profile}),
                encoding='utf-8')
            engine._load_orientation_profile()
            self.assertTrue(engine.orientation_calibration['valid'])
            self.assertTrue(engine.orientation_calibration[
                'reconstructed_from_retained_axes'])
            self.assertEqual(len(engine.orientation_calibration[
                'inverse_degrees_per_pixel']), 2)

    def test_edge_aware_direction_uses_known_image_vector_to_move_inward(self):
        self.assertEqual(
            preferred_inward_direction((610, 240), (640, 480), (1, 0)), -1)
        self.assertEqual(
            preferred_inward_direction((30, 240), (640, 480), (1, 0)), 1)
        self.assertEqual(
            preferred_inward_direction((320, 20), (640, 480), (0, -1)), -1)

    def test_edge_aware_direction_accounts_for_rotated_camera_vector(self):
        # With the target at lower-right, a positive motor move up-left is the
        # inward choice even though it changes both image coordinates.
        self.assertEqual(
            preferred_inward_direction((600, 440), (640, 480), (-.6, -.8)), 1)

    def test_axis_loading_accumulates_until_optical_engagement(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        controller = MagicMock()

        def status_at(encoder):
            return {'connection': 'live', 'feedback_live': True,
                    'positions': {
                        'Elevation': {'encoder': encoder, 'live': True},
                        'Azimuth': {'encoder': 0, 'live': True}}}

        controller.status.side_effect = [
            status_at(1000), status_at(2864), status_at(4728),
            status_at(4728)]
        engine.hil_controller = controller
        with patch.object(engine, '_stable_feature_sample',
                          side_effect=[(100.0, 100.0), (105.0, 100.0)]), \
                patch.object(engine, '_learning_motion_response',
                             side_effect=[None,
                                          ((105.0, 100.0), 5.0, True)]), \
                patch('tools.vision_dashboard.time.sleep'):
            point, traveled = engine._load_axis_until_optically_engaged(
                1, -1, 5)
        self.assertEqual(point, (105.0, 100.0))
        self.assertAlmostEqual(traveled, 3728 * 360 / (1 << 24), places=6)
        controller.arm.assert_called_once_with()
        self.assertEqual(controller.slew_rate.call_args_list,
                         [unittest.mock.call(0x11, -1, 5)])
        self.assertGreaterEqual(controller.freeze.call_count, 1)

    def test_learning_visibility_requires_real_pixels_inside_frame(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.telemetry.update(width=100, height=100)
        engine.last_selected = {
            'bbox': [80, 35, 40, 30],
            'visible_bbox': [80, 35, 20, 30], 'x': 100, 'y': 50}
        self.assertTrue(engine._learning_target_has_visible_pixels())
        engine.last_selected = {
            'bbox': [110, 35, 40, 30],
            'visible_bbox': [110, 35, 0, 30], 'x': 130, 'y': 50}
        self.assertFalse(engine._learning_target_has_visible_pixels())

    @staticmethod
    def frame(points):
        image = np.zeros((200, 300), dtype=np.uint8)
        for x, y, radius, value in points:
            cv2.circle(image, (x, y), radius, value, -1)
        return image

    def test_multiple_objects_keep_ids_and_can_be_selected(self):
        tracker = BrightObjectTracker(threshold=100, match_distance=30)
        first = tracker.detect(self.frame(((50, 60, 6, 240), (220, 140, 9, 220))))
        self.assertEqual(len(first), 2)
        left = min(first, key=lambda item: item['x'])
        right = max(first, key=lambda item: item['x'])
        self.assertEqual(len(left['bbox']), 4)
        tracker.select_at(left['x'], left['y'])
        self.assertEqual(tracker.selected_id, left['track_id'])

        second = tracker.detect(self.frame(((54, 62, 6, 240), (216, 137, 9, 220))))
        self.assertEqual(min(second, key=lambda item: item['x'])['track_id'],
                         left['track_id'])
        tracker.select(right['track_id'])
        third = tracker.detect(self.frame(((56, 64, 6, 240), (214, 135, 9, 220))))
        self.assertTrue(next(item for item in third
                             if item['track_id'] == right['track_id'])['selected'])

    def test_selected_threshold_box_keeps_full_geometry_at_each_frame_edge(self):
        tracker = BrightObjectTracker(threshold=100, match_distance=80)
        tracker.selected_box_size = (40.0, 30.0)
        cases = [
            # visible box, expected virtual box; opposite visible edge anchors
            ({'x': 10, 'y': 50, 'bbox': [0, 35, 20, 30]},
             [-20.0, 35.0, 40.0, 30.0]),       # left hidden, right anchored
            ({'x': 90, 'y': 50, 'bbox': [80, 35, 20, 30]},
             [80.0, 35.0, 40.0, 30.0]),        # right hidden, left anchored
            ({'x': 50, 'y': 7.5, 'bbox': [30, 0, 40, 15]},
             [30.0, -15.0, 40.0, 30.0]),       # top hidden, bottom anchored
            ({'x': 50, 'y': 92.5, 'bbox': [30, 85, 40, 15]},
             [30.0, 85.0, 40.0, 30.0]),        # bottom hidden, top anchored
        ]
        for visible, expected in cases:
            with self.subTest(visible=visible['bbox']):
                restored = tracker._restore_selected_edge_geometry(
                    visible, 100, 100)
                self.assertEqual(restored['bbox'], expected)
                self.assertEqual(restored['x'], expected[0] + expected[2] / 2)
                self.assertEqual(restored['y'], expected[1] + expected[3] / 2)
                self.assertTrue(restored['edge_geometry_restored'])

    def test_selected_threshold_centroid_does_not_collapse_as_target_exits(self):
        tracker = BrightObjectTracker(threshold=100, match_distance=80)
        first_frame = np.zeros((100, 100), dtype=np.uint8)
        cv2.rectangle(first_frame, (55, 35), (94, 64), 240, -1)
        first = tracker.detect(first_frame)
        tracker.select(first[0]['track_id'])
        second_frame = np.zeros((100, 100), dtype=np.uint8)
        cv2.rectangle(second_frame, (80, 35), (99, 64), 240, -1)
        second = tracker.detect(second_frame)[0]
        self.assertEqual(second['bbox'], [80.0, 35.0, 40.0, 30.0])
        self.assertEqual(second['x'], 100.0)
        self.assertEqual(second['y'], 50.0)
        self.assertEqual(second['visible_bbox'], [80.0, 35.0, 20.0, 30.0])

    def test_threshold_and_missing_selection_guards(self):
        tracker = BrightObjectTracker()
        with self.assertRaises(ValueError):
            tracker.set_threshold(0)
        with self.assertRaises(ValueError):
            tracker.select(99)
        with self.assertRaises(ValueError):
            tracker.select_at(10, 10)

    def test_dark_objects_are_detected_and_polarity_resets_selection(self):
        image = np.full((200, 300), 245, dtype=np.uint8)
        cv2.circle(image, (80, 90), 8, 10, -1)
        tracker = BrightObjectTracker(threshold=100, polarity='dark')
        objects = tracker.detect(image)
        self.assertEqual(len(objects), 1)
        self.assertAlmostEqual(objects[0]['x'], 80, delta=1)
        tracker.select(objects[0]['track_id'])
        tracker.set_polarity('bright')
        self.assertIsNone(tracker.selected_id)
        with self.assertRaises(ValueError):
            tracker.set_polarity('invalid')

    def test_candidate_richness_controls_are_bounded_and_applied(self):
        tracker = BrightObjectTracker()
        tracker.configure_candidates(190, 'dark', 8, 6)
        self.assertEqual(tracker.threshold, 190)
        self.assertEqual(tracker.polarity, 'dark')
        self.assertEqual(tracker.min_area, 8)
        self.assertEqual(tracker.max_objects, 6)
        with self.assertRaises(ValueError):
            tracker.configure_candidates(190, 'dark', 0, 6)
        with self.assertRaises(ValueError):
            tracker.configure_candidates(190, 'dark', 8, 51)

    def test_hardware_loop_pixel_and_encoder_mapping(self):
        azimuth, elevation = hil_target_from_pixel(300, 0, 400, 200, 4)
        self.assertAlmostEqual(azimuth, 181.8)
        self.assertAlmostEqual(elevation, 3.6)
        marker = hil_marker_from_status({
            'positions': {
                'Azimuth': {'reference_degrees': azimuth},
                'Elevation': {'reference_degrees': elevation},
            }}, 400, 200, 4)
        self.assertAlmostEqual(marker['x'], 300)
        self.assertAlmostEqual(marker['y'], 0)
        self.assertIsNone(hil_marker_from_status({'positions': {}}, 400, 200, 4))

    def test_learned_camera_transform_handles_rotation_and_inversion(self):
        calibration = learn_pixel_mount_transform((0, -10), (20, 0), (.02, .02))
        azimuth, elevation = learned_mount_delta(20, -10, calibration)
        self.assertAlmostEqual(azimuth, -.02)
        self.assertAlmostEqual(elevation, -.02)
        self.assertEqual(wrapped_encoder_delta(3, (1 << 24) - 2), 5)
        self.assertEqual(wrapped_encoder_delta((1 << 24) - 2, 3), -5)
        coarse = learn_pixel_mount_transform((40, 5), (-3, 35), (.5, .48))
        self.assertEqual(coarse['measured_step_degrees'], [.5, .48])

    def test_transfer_mount_delta_inverts_known_artificial_plant(self):
        coefficients = {
            'azimuth_x_px_per_degree': 180,
            'azimuth_y_px_per_degree': 25,
            'elevation_x_px_per_degree': -18,
            'elevation_y_px_per_degree': -150,
        }
        azimuth, elevation = transfer_mount_delta(81, -62.5, coefficients)
        self.assertAlmostEqual(azimuth, .5)
        self.assertAlmostEqual(elevation, .5)

    def test_simulated_orientation_learning_recovers_transfer_without_motors(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='transfer')
        engine.orientation_calibration['backlash_seed'] = {
            'azimuth': {'positive_degrees': .16, 'negative_degrees': .20},
            'elevation': {'positive_degrees': .20, 'negative_degrees': .20}}
        with patch.object(engine, '_save_orientation_profile') as save:
            engine.simulate_orientation_learning()
        calibration = engine.orientation_calibration
        self.assertTrue(calibration['valid'])
        self.assertTrue(calibration['simulated'])
        self.assertEqual(set(calibration['axis_measurements']),
                         {'azimuth', 'elevation'})
        self.assertTrue(calibration['axis_measurements']['elevation']['simulated'])
        save.assert_called_once()
        with self.assertRaisesRegex(ValueError, 'singular'):
            transfer_mount_delta(1, 1, {
                'azimuth_x_px_per_degree': 1,
                'azimuth_y_px_per_degree': 2,
                'elevation_x_px_per_degree': 2,
                'elevation_y_px_per_degree': 4,
            })

    def test_learned_camera_transform_rejects_weak_or_parallel_probes(self):
        with self.assertRaises(ValueError):
            learn_pixel_mount_transform((1, 0), (0, 8), .01)
        with self.assertRaises(ValueError):
            learn_pixel_mount_transform((10, 0), (20, 0), .01)

    def test_backlash_breakpoint_uses_repeatable_flat_then_linear_trials(self):
        trials = []
        for offset in (-.002, .0, .003):
            samples = []
            for index in range(11):
                encoder = index * .02
                noise = (.15, -.10, .05)[index % 3]
                pixels = max(0, (encoder - (.06 + offset)) * 120) + noise
                samples.append((encoder, max(0, pixels)))
            trials.append(samples)
        result = estimate_backlash_breakpoint(trials)
        self.assertEqual(result['accepted_trials'], 3)
        self.assertAlmostEqual(result['degrees'], .06, delta=.025)
        self.assertLess(result['spread_degrees'], .015)

    def test_backlash_breakpoint_preserves_positive_and_negative_hysteresis(self):
        def trial(dead_travel):
            return [(index * .02,
                     max(0, (index * .02 - dead_travel) * 140))
                    for index in range(11)]
        result = estimate_backlash_breakpoint(
            [trial(.04), trial(.10), trial(.05), trial(.11)],
            minimum_trials=4, directions=[1, -1, 1, -1])
        self.assertAlmostEqual(result['positive_degrees'], .045, delta=.03)
        self.assertAlmostEqual(result['negative_degrees'], .105, delta=.03)
        self.assertEqual(result['directional']['positive']['accepted_trials'], 2)
        self.assertEqual(result['directional']['negative']['accepted_trials'], 2)

    def test_backlash_training_values_are_saved_as_nonfinal_priors(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        self.assertEqual(
            engine.orientation_calibration['backlash_seed']['elevation']['source'],
            'preliminary real-world estimate')
        with patch.object(engine, '_save_orientation_profile') as save:
            engine.set_backlash_seed(.161, .197, .20, .21)
        seed = engine.orientation_calibration['backlash_seed']
        self.assertAlmostEqual(seed['azimuth']['positive_degrees'], .16134570966850464)
        self.assertEqual(seed['azimuth']['source'], 'measured')
        self.assertEqual(seed['elevation']['source'], 'operator-provided prior')
        self.assertEqual(seed['elevation']['negative_degrees'], .21)
        self.assertFalse(engine.orientation_calibration.get('valid', False))
        save.assert_called_once()

    def test_learned_reversal_pair_becomes_next_seed_for_only_that_axis(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        azimuth = dict(engine.orientation_calibration['backlash_seed']['azimuth'])
        pair = {'positive_degrees': .104785, 'negative_degrees': .091796, 'measured': True}
        with patch.object(engine, '_save_orientation_profile'):
            engine._save_axis_measurement(1, [-1., 8.], 3000, .065, [], pair, persist=False)
            self.assertEqual(engine.orientation_calibration['backlash_seed']['elevation']['positive_degrees'], .2)
            engine._save_axis_measurement(1, [-1., 8.], 3000, .065, [], pair)
        prior = engine._directional_backlash_prior(1)
        self.assertEqual((prior['positive_degrees'], prior['negative_degrees']), (.104785, .091796))
        self.assertFalse(prior['measured'])
        self.assertEqual(engine.orientation_calibration['backlash_seed']['azimuth'], azimuth)

    def test_backlash_breakpoint_rejects_hunting_jump_trial(self):
        good = [(index * .02, max(0, (index * .02 - .06) * 120))
                for index in range(11)]
        jumped = [(index * .02, value) for index, value in enumerate(
            (0, .1, .2, 18, 2, 17, 3, 19, 4, 20, 5))]
        with self.assertRaisesRegex(ValueError, '3 consistent'):
            estimate_backlash_breakpoint([good, good, jumped])

    def test_selected_blinking_track_keeps_identity_by_predicted_motion(self):
        tracker = BrightObjectTracker(threshold=100, match_distance=35, max_missed=10)
        first = tracker.detect(self.frame(((40, 80, 5, 240), (240, 80, 9, 230))))
        selected = min(first, key=lambda item: item['x'])
        tracker.select(selected['track_id'])
        tracker.detect(self.frame(((50, 80, 5, 240), (240, 80, 9, 230))))
        tracker.detect(self.frame(((240, 80, 9, 230),)))
        tracker.detect(self.frame(((240, 80, 9, 230),)))
        returned = tracker.detect(self.frame(((78, 80, 5, 180), (240, 80, 9, 230))))
        reacquired = min(returned, key=lambda item: item['x'])
        self.assertEqual(reacquired['track_id'], selected['track_id'])
        self.assertTrue(reacquired['selected'])

    def test_synthetic_blink_timing_validation(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_synthetic_blink(True, .5, 1, .5, 4)
        self.assertTrue(engine.synthetic_blink['enabled'])
        with self.assertRaises(ValueError):
            engine.set_synthetic_blink(True, 1, 2, 1, 4)

    def test_textured_moon_scene_moves_with_known_feature_coordinates(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='demo',
                                       width=640, height=480, fps=20)
        engine.set_synthetic_scene('moon')
        first = engine._synthetic(0)
        first_feature = tuple(engine.synthetic_scene_state['suggested_feature'])
        later = engine._synthetic(100)
        later_feature = tuple(engine.synthetic_scene_state['suggested_feature'])
        self.assertEqual(first.shape, (480, 640))
        self.assertEqual(later.shape, (480, 640))
        self.assertNotEqual(first_feature, later_feature)
        self.assertGreater(float(first.max()), 180)
        self.assertLess(float(first.min()), 20)

    def test_moon_feature_selection_retains_ground_truth_offset(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='demo',
                                       width=640, height=480, fps=20)
        engine.set_synthetic_scene('moon')
        engine._synthetic(0)
        feature_x, feature_y = engine.synthetic_scene_state['suggested_feature']
        engine.tracking_mode = 'feature-roi'
        engine.set_feature_point(feature_x / 640, feature_y / 480, .08)
        engine._synthetic(20)
        truth = engine.synthetic_scene_state['ground_truth']
        suggested = engine.synthetic_scene_state['suggested_feature']
        self.assertAlmostEqual(truth[0], suggested[0], delta=1.0)
        self.assertAlmostEqual(truth[1], suggested[1], delta=1.0)

    def test_builtin_template_tracker_follows_synthetic_moon_feature(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='demo',
                                       width=640, height=480, fps=20)
        engine.set_synthetic_scene('moon')
        first = engine._synthetic(0)
        feature_x, feature_y = engine.synthetic_scene_state['suggested_feature']
        size = 38
        tracker = create_feature_tracker('TEMPLATE', lock_size=True)
        initialized = tracker.init(cv2.cvtColor(first, cv2.COLOR_GRAY2BGR),
                                   (feature_x - size / 2, feature_y - size / 2,
                                    size, size))
        self.assertTrue(initialized)
        frame = engine._synthetic(20)
        found, bbox = tracker.update(cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR))
        self.assertTrue(found)
        tracked = (bbox[0] + bbox[2] / 2, bbox[1] + bbox[3] / 2)
        truth = engine.synthetic_scene_state['suggested_feature']
        self.assertAlmostEqual(tracked[0], truth[0], delta=3.0)
        self.assertAlmostEqual(tracked[1], truth[1], delta=3.0)

    def test_initial_snapshot_is_safe_before_first_camera_frame(self):
        engine = VisionDashboardEngine(
            source='picamera2', device='picamera2:0', ui_mode='live')
        snapshot = engine.snapshot()
        self.assertEqual(snapshot['frame'], -1)
        self.assertEqual(snapshot['state'], 'STARTING')
        self.assertEqual(snapshot['objects'], [])
        self.assertIsNone(snapshot['selected_track_id'])
        self.assertFalse(snapshot['recording'])

    def test_missing_kcf_defaults_live_clicks_to_builtin_template(self):
        with patch('tools.vision_dashboard.create_feature_tracker',
                   side_effect=RuntimeError('KCF unavailable')):
            engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        self.assertEqual(engine.tracking_mode, 'feature-roi')
        self.assertEqual(engine.feature_algorithm, 'TEMPLATE')

        dashboard = (Path(__file__).parent / 'tools' /
                     'vision_dashboard_static' / 'index.html').read_text(
                         encoding='utf-8')
        self.assertIn('Array.isArray(data.objects)?data.objects:[]', dashboard)
        self.assertIn('<canvas id="video" aria-label="Live tracking camera"></canvas>', dashboard)
        self.assertIn("window.addEventListener('load'", dashboard)
        self.assertIn('CAMERA UNAVAILABLE — AUTOMATIC RECOVERY IS ATTEMPTED',
                      dashboard)
        self.assertIn('Tracking performance prerequisites', dashboard)

    def test_dashboard_index_disables_browser_caching(self):
        source = (Path(__file__).parent / 'tools' /
                  'vision_dashboard.py').read_text(encoding='utf-8')
        self.assertIn("'Cache-Control': 'no-store, no-cache, must-revalidate'",
                      source)

    def test_camera_transport_and_role_selection(self):
        self.assertEqual(camera_source_for_device('picamera2:0'), 'picamera2')
        self.assertEqual(camera_source_for_device('picamera:0'), 'picamera')
        self.assertEqual(camera_source_for_device('/dev/video0'), 'v4l2')
        self.assertEqual(camera_source_for_device('zwoasi:0'), 'zwoasi')
        engine = VisionDashboardEngine(source='synthetic')
        engine.cameras = [{
            'device': 'zwoasi:0', 'available': True,
            'roles': [{'value': 'tracking'}, {'value': 'acquisition'}],
            'settings': [{'width': 640, 'height': 480, 'fps': 30.0}],
        }]
        engine.set_camera('zwoasi:0', 640, 480, 30, 'acquisition')
        self.assertEqual(engine.desired_source, 'zwoasi')
        self.assertEqual(engine.camera_role, 'acquisition')
        engine.hil_controller = MagicMock()
        with self.assertRaisesRegex(ValueError, 'Primary tracking camera'):
            engine.set_hil_enabled(True)

    def test_motor_enable_rejects_singular_saved_center_mapping(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'local_reference_set': True}
        engine.orientation_calibration = {
            'status': 'learned', 'valid': True,
            'inverse_degrees_per_pixel': [[1.0, 2.0], [2.0, 4.0]]}
        with self.assertRaisesRegex(ValueError, 'mapping is missing or singular'):
            engine.set_hil_enabled(True)

    def test_motor_enable_rejects_untrained_live_mapping_instead_of_guessing(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {'TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR': directory}):
            engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
            engine.hil_controller = MagicMock()
            engine.hil_controller.status.return_value = {
                'connection': 'live', 'local_reference_set': True}
            with self.assertRaisesRegex(ValueError, 'requires a measured'):
                engine.set_hil_enabled(True)
            self.assertFalse(engine.hil_enabled)

    def test_native_partial_borrows_only_missing_axis_on_resolution_switch(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {
                'TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR': directory}):
            engine = VisionDashboardEngine(source='synthetic', device='zwoasi:0',
                                          width=640, height=480, ui_mode='live')
            def axis(x, y):
                return dict(valid=True, vector_px=[x, y], step_degrees=.1)
            engine._save_orientation_profile({'axis_measurements': {
                'azimuth': axis(8, 1), 'elevation': axis(2, 10)}})
            engine.width, engine.height = 1280, 960
            engine._save_orientation_profile({'axis_measurements': {'azimuth': axis(12, 1)}})
            engine._load_orientation_profile()
            profile = engine.orientation_calibration
            self.assertTrue(profile['valid'])
            self.assertEqual(profile['axis_measurements']['azimuth']['measured_resolution'], [1280, 960])
            self.assertEqual(profile['axis_measurements']['elevation']['measured_resolution'], [640, 480])
            self.assertEqual(profile['matrix_px_per_degree'], [[120, 20], [10, 100]])
            engine.width, engine.height = 640, 480
            engine._load_orientation_profile()
            self.assertEqual(engine.orientation_calibration['matrix_px_per_degree'][0][0], 80)

    def test_camera_mode_field_change_retains_native_pixel_mapping(self):
        engine = VisionDashboardEngine(
            source='synthetic', device='zwoasi:0', width=1280, height=960,
            ui_mode='live')
        profile = {
            'camera_device': 'zwoasi:0', 'width': 640, 'height': 480,
            'matrix_px_per_degree': [[-444.0, 21.6], [47.6, 165.1]],
            'inverse_degrees_per_pixel': [
                [-.00222, .000291], [.000641, .005974]],
            'azimuth_vector_px': [-29.9, 3.2],
            'elevation_vector_px': [1.5, 11.7],
        }

        scaled = engine._scale_orientation_profile_resolution(profile)

        self.assertEqual(scaled['matrix_px_per_degree'],
                         profile['matrix_px_per_degree'])
        self.assertEqual(scaled['inverse_degrees_per_pixel'],
                         profile['inverse_degrees_per_pixel'])
        self.assertEqual(scaled['rescaled_from_resolution'], [640, 480])
        self.assertEqual(scaled['field_of_view_scale_factors'], [2.0, 2.0])
        self.assertEqual(scaled['resolution_scale_factors'], [1.0, 1.0])
        self.assertTrue(scaled['mode_change_verify_required'])

    def test_mac_webcam_opens_once_before_capture_worker(self):
        engine = VisionDashboardEngine(source='v4l2', device='0', ui_mode='live')
        capture = MagicMock()
        with patch('tools.vision_dashboard.sys.platform', 'darwin'), \
                patch.object(engine, '_start_camera_inventory'), \
                patch('tools.vision_dashboard.threading.Thread.start'), \
                patch.object(engine, '_start_capture', return_value=capture) as open_camera:
            engine.start()
            self.assertIs(engine.capture, capture)
            engine.stop_event.set()
            engine._capture_once()
            open_camera.assert_called_once_with()
            capture.release.assert_called_once()

    def test_capture_retry_adopts_requested_camera_before_open(self):
        engine = VisionDashboardEngine(
            source='picamera2', device='picamera2:0', ui_mode='live')
        engine.desired_source = 'zwoasi'
        engine.device = 'zwoasi:0'
        opened_sources = []
        capture = MagicMock()

        def open_requested_source():
            opened_sources.append(engine.source)
            engine.stop_event.set()
            return capture

        engine._open_capture = open_requested_source
        engine._capture_once()
        self.assertEqual(opened_sources, ['zwoasi'])
        capture.release.assert_called_once()

    def test_hybrid_mode_keeps_camera_and_supplies_known_target(self):
        engine = VisionDashboardEngine(
            source='picamera2', device='picamera2:0', ui_mode='live',
            width=640, height=480)
        engine.set_operating_mode('hybrid')
        self.assertEqual(engine.ui_mode, 'hybrid')
        self.assertEqual(engine.desired_source, 'picamera2')
        frame = np.zeros((480, 640), dtype=np.uint8)
        target = engine._hybrid_target(frame, 10)
        self.assertTrue(target['synthetic'])
        self.assertEqual(target['track_id'], 1)
        self.assertGreater(frame.max(), 0)

    def test_transfer_function_uses_real_encoder_delta_to_move_dot(self):
        engine = VisionDashboardEngine(
            source='synthetic', ui_mode='transfer', width=640, height=480,
            hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine._transfer_path = MagicMock(return_value=(0.0, 0.0))
        origin = {
            'connection': 'live', 'positions': {
                'Azimuth': {'raw_degrees': 100.0},
                'Elevation': {'raw_degrees': 30.0}}}
        moved = {
            'connection': 'live', 'positions': {
                'Azimuth': {'raw_degrees': 101.0},
                'Elevation': {'raw_degrees': 32.0}}}
        engine.hil_controller.status.side_effect = [origin, moved]
        first = engine._transfer_target(np.zeros((480, 640), dtype=np.uint8))
        second = engine._transfer_target(np.zeros((480, 640), dtype=np.uint8))
        expected_x = 320 - (180 * 1 + -18 * 2)
        expected_y = 240 - (25 * 1 + -150 * 2)
        self.assertAlmostEqual(first['x'], 320)
        self.assertAlmostEqual(first['y'], 240)
        self.assertAlmostEqual(second['x'], expected_x)
        self.assertAlmostEqual(second['y'], expected_y)
        self.assertEqual(engine.transfer_state['encoder_delta_degrees'], [1.0, 2.0])

    def test_transfer_function_rejects_singular_matrix(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='transfer')
        with self.assertRaisesRegex(ValueError, 'singular'):
            engine.set_transfer_function(100, 50, 200, 100)
        engine.set_transfer_function(180, 25, -18, -150)
        self.assertEqual(engine.transfer_function['elevation_y_px_per_degree'], -150)

    def test_transfer_mode_has_separate_mapping_profile_key(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        camera_key = engine._orientation_profile_key()
        engine.ui_mode = 'transfer'
        transfer_key = engine._orientation_profile_key()
        self.assertNotEqual(camera_key, transfer_key)
        self.assertTrue(transfer_key.startswith('transfer-function-test|'))

    def test_transfer_mode_keeps_physical_camera_capture_active(self):
        engine = VisionDashboardEngine(
            source='picamera2', device='picamera2:0', ui_mode='live')
        engine.set_operating_mode('transfer')
        self.assertEqual(engine.ui_mode, 'transfer')
        self.assertEqual(engine.desired_source, 'picamera2')

    def test_transfer_path_pans_once_over_thirty_minutes(self):
        engine = VisionDashboardEngine(
            source='synthetic', ui_mode='transfer', width=640, height=480)
        with patch('tools.vision_dashboard.time.monotonic', return_value=1000):
            engine.transfer_path_started = 1000
            start = engine._transfer_path()
        with patch('tools.vision_dashboard.time.monotonic', return_value=1900):
            middle = engine._transfer_path()
        with patch('tools.vision_dashboard.time.monotonic', return_value=2800):
            end = engine._transfer_path()
        self.assertAlmostEqual(start[0], -102.4)
        self.assertAlmostEqual(middle[0], 0.0)
        self.assertAlmostEqual(end[0], 102.4)
        self.assertAlmostEqual(start[1], 0.0)
        self.assertAlmostEqual(middle[1], 38.4)
        self.assertAlmostEqual(end[1], 0.0, places=5)

    def test_camera_controls_are_normalized_and_enforced(self):
        controls = normalize_camera_controls({
            'ExposureValue': (-8.0, 8.0, 0.0),
            'ExposureTime': (1, 66666, 20000),
            'AnalogueGain': (1.0, 16.0, 1.0),
            'ScalerCrop': ((0, 0, 0, 0), (10, 20, 30, 40), None),
        })
        self.assertEqual(controls['ExposureTime']['maximum'], 66666)
        self.assertEqual(controls['ScalerCrop']['maximum'], [10, 20, 30, 40])
        engine = VisionDashboardEngine(source='synthetic')
        engine.camera_control_ranges = controls
        engine.set_camera_exposure(False, 8, 66666, 16)
        self.assertEqual(engine.camera_manual_exposure_us, 66666)
        self.assertEqual(engine.camera_manual_gain, 16)
        with self.assertRaisesRegex(ValueError, 'gain 1–16'):
            engine.set_camera_exposure(False, 0, 10000, 16.1)
        engine.set_camera_exposure(True, 0, 10000, 1, 'frame-rate')
        self.assertEqual(engine.camera_exposure_strategy, 'frame-rate')
        with self.assertRaisesRegex(ValueError, 'integrate or frame-rate'):
            engine.set_camera_exposure(True, 0, 10000, 1, 'invalid')

    def test_zwo_manual_gain_is_normalized_to_sdk_integer(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.source = 'zwoasi'
        engine.device = 'zwoasi:0'
        engine.camera_control_ranges = {
            'ExposureValue': {'minimum': -4, 'maximum': 4},
            'ExposureTime': {'minimum': 64, 'maximum': 2000000000},
            'AnalogueGain': {'minimum': 0, 'maximum': 100},
        }
        engine.set_camera_exposure(False, 0, 10000, 1.6)
        self.assertEqual(engine.camera_manual_gain, 2)

    def test_picamera_sensor_modes_and_exposure_strategies_are_normalized(self):
        settings = picamera_settings_from_modes([
            {'size': (640, 480), 'fps': 60.0},
            {'size': (1920, 1080), 'fps': 30.0},
        ], {'width': 640, 'height': 480, 'fps': 20.0})
        self.assertEqual(settings[0]['mode_kind'], 'current output')
        self.assertIn({'width': 1920, 'height': 1080, 'fps': 30.0,
                       'mode_kind': 'sensor mode'}, settings)
        engine = VisionDashboardEngine(source='synthetic', fps=20)
        engine.source = 'picamera2'
        engine.capture = MagicMock()
        engine.camera_capabilities = {'automatic_exposure_frame_limit': True}
        engine.camera_control_ranges = {
            'ExposureValue': {'minimum': -4, 'maximum': 4},
            'ExposureTime': {'minimum': 1, 'maximum': 1000000},
            'AnalogueGain': {'minimum': 1, 'maximum': 16},
        }
        engine.set_camera_exposure(True, 0, 10000, 1, 'frame-rate')
        controls = engine.capture.set_controls.call_args[0][0]
        self.assertEqual(controls['FrameDurationLimits'], (50000, 50000))
        engine.set_camera_exposure(True, 0, 10000, 1, 'integrate')
        controls = engine.capture.set_controls.call_args[0][0]
        self.assertEqual(controls['FrameDurationLimits'], (50000, 1000000))

    def test_bridge_service_restart_reconnects_motor_link(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target='192.168.1.231', bridge_recovery_quiet_seconds=0)
        engine.hil_controller = MagicMock()
        engine.hil_controller.thread = None
        recovered = MagicMock()
        recovered.status.return_value = {
            'connection': 'live', 'feedback_live': True,
            'positions': {
                'Azimuth': {'encoder': 10, 'live': True},
                'Elevation': {'encoder': 20, 'live': True}}}
        completed = MagicMock(returncode=0, stdout='', stderr='')
        with patch('tools.vision_dashboard.subprocess.run',
                   return_value=completed) as run, \
                patch.object(engine, '_poll_bridge_management',
                             return_value={'verified_proxy': True}), \
                patch.object(engine, '_refresh_bridge_host', return_value=False), \
                patch.object(engine, '_new_position_controller',
                             return_value=recovered):
            engine.restart_bridge_service()
            engine.bridge_service_restart_thread.join(2)
        self.assertFalse(engine.bridge_service_restart_in_progress)
        self.assertEqual(engine.bridge_service_restart_count, 1)
        self.assertIn('recovered successfully', engine.bridge_service_restart_result)
        self.assertEqual(engine.hil_controller, recovered)
        recovered.manual_stop.assert_called_once_with()
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0][0][0], [
            '/usr/bin/systemctl', '--user', 'stop', 'celestron-bridge.service'])
        self.assertEqual(run.call_args_list[1][0][0], [
            '/usr/bin/systemctl', '--user', 'start', 'celestron-bridge.service'])

    def test_bridge_recovery_does_not_accept_live_socket_with_stale_feedback(self):
        self.assertFalse(VisionDashboardEngine._motor_feedback_confirmed({
            'connection': 'live', 'feedback_live': False,
            'positions': {
                'Azimuth': {'encoder': 10, 'live': False},
                'Elevation': {'encoder': 20, 'live': False}}}))
        self.assertTrue(VisionDashboardEngine._motor_feedback_confirmed({
            'connection': 'live', 'feedback_live': True,
            'positions': {
                'Azimuth': {'encoder': 10, 'live': True},
                'Elevation': {'encoder': 20, 'live': True}}}))

    def test_bridge_monitor_automatically_recovers_sustained_stale_feedback(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': False}
        engine.bridge_feedback_stale_since = 1.0
        engine.bridge_last_automatic_recovery = 0.0
        engine.bridge_automatic_recovery_cooldown_seconds = 60.0
        engine.bridge_status = {
            'management_reachable': True, 'verified_proxy': True}
        calls = []
        engine._poll_bridge_management = lambda force=False: engine.bridge_status
        engine._start_bridge_client_recovery = lambda: calls.append('client')
        def stop_after_one_iteration(_seconds):
            engine.stop_event.set()
            return True
        with patch('tools.vision_dashboard.time.monotonic', return_value=100.0):
            # One monitor iteration, then stop_event.wait terminates the loop.
            engine.stop_event.wait = MagicMock(side_effect=stop_after_one_iteration)
            engine._bridge_monitor()
        self.assertEqual(calls, ['client'])
        self.assertEqual(engine.bridge_automatic_recovery_count, 1)

    def test_bridge_monitor_uses_client_recovery_before_first_heartbeat(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': False}
        engine.bridge_feedback_stale_since = 1.0
        engine.bridge_last_automatic_recovery = 0.0
        engine.bridge_status = {
            'management_reachable': False, 'verified_proxy': False}
        engine._poll_bridge_management = lambda force=False: engine.bridge_status
        calls = []
        engine._start_bridge_client_recovery = lambda: calls.append('client')
        engine.restart_bridge_service = lambda **kwargs: calls.append('restart')
        def stop_after_one_iteration(_seconds):
            engine.stop_event.set()
            return True
        with patch('tools.vision_dashboard.time.monotonic', return_value=100.0):
            engine.stop_event.wait = MagicMock(side_effect=stop_after_one_iteration)
            engine._bridge_monitor()
        self.assertEqual(calls, ['client'])

    def test_bridge_monitor_leaves_persistent_supervisor_retrying_upstream(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'disconnected', 'feedback_live': False}
        engine.bridge_status = {
            'management_reachable': True, 'verified_proxy': True,
            'ready': False, 'telescope_upstream_state': 'unreachable',
            'telescope_upstream_endpoint': '192.168.1.231:2000'}
        engine._poll_bridge_management = lambda force=False: engine.bridge_status
        calls = []
        engine._start_bridge_client_recovery = lambda: calls.append('client')
        engine.restart_bridge_service = lambda **kwargs: calls.append('restart')

        def stop_after_one_iteration(_seconds):
            engine.stop_event.set()
            return True

        engine.stop_event.wait = MagicMock(side_effect=stop_after_one_iteration)
        engine._bridge_monitor()

        self.assertEqual(calls, [])
        self.assertIn('will not restart it',
                      engine.bridge_service_restart_result)

    def test_persistent_heartbeat_retains_live_bridge_while_positions_age(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1', hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = dict(connection='live', feedback_live=False)
        engine.bridge_status = dict(management_reachable=True, verified_proxy=True,
                                    telescope_upstream_state='stale',
                                    background_reads=dict(heartbeat_enabled=True))
        engine._poll_bridge_management = MagicMock(return_value=engine.bridge_status)
        engine.bridge_feedback_stale_since = 0
        engine._start_bridge_client_recovery = MagicMock()
        engine.restart_bridge_service = MagicMock()
        engine.stop_event.wait = MagicMock(side_effect=lambda seconds: engine.stop_event.set())
        engine._bridge_monitor()
        engine._start_bridge_client_recovery.assert_not_called()
        engine.restart_bridge_service.assert_not_called()
        self.assertIn('awaiting upstream encoder replies', engine.bridge_service_restart_result)

    def test_bridge_monitor_bypasses_long_cooldown_for_disconnected_client_when_upstream_fresh(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'disconnected', 'feedback_live': None}
        engine.bridge_feedback_stale_since = 1.0
        # Eleven seconds is inside the normal 60-second recovery cooldown but
        # outside the client-only cooldown used when the independent Bridge
        # heartbeat proves both upstream encoders are fresh.
        engine.bridge_last_automatic_recovery = 89.0
        engine.bridge_status = {
            'management_reachable': True, 'verified_proxy': True,
            'ready': True, 'telescope_upstream_state': 'confirmed'}
        engine._poll_bridge_management = lambda force=False: engine.bridge_status
        calls = []
        engine._start_bridge_client_recovery = lambda: calls.append('client')

        def stop_after_one_iteration(_seconds):
            engine.stop_event.set()
            return True

        with patch('tools.vision_dashboard.time.monotonic', return_value=100.0):
            engine.stop_event.wait = MagicMock(side_effect=stop_after_one_iteration)
            engine._bridge_monitor()

        self.assertEqual(calls, ['client'])
        self.assertIn('upstream encoders are live',
                      engine.bridge_service_restart_result)

    def test_bridge_monitor_does_not_restart_after_one_missed_known_heartbeat(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='127.0.0.1',
            hil_route_target=None)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': False}
        engine.bridge_feedback_stale_since = 1.0
        engine.bridge_last_automatic_recovery = 0.0
        engine.bridge_management_ever_reachable = True
        engine.bridge_status = {
            'management_reachable': False, 'verified_proxy': False}
        engine._poll_bridge_management = lambda force=False: engine.bridge_status
        calls = []
        engine._start_bridge_client_recovery = lambda: calls.append('client')
        engine.restart_bridge_service = lambda **kwargs: calls.append('restart')
        def stop_after_one_iteration(_seconds):
            engine.stop_event.set()
            return True
        with patch('tools.vision_dashboard.time.monotonic', return_value=100.0):
            engine.stop_event.wait = MagicMock(side_effect=stop_after_one_iteration)
            engine._bridge_monitor()
        self.assertEqual(calls, ['client'])

    def test_bridge_host_refresh_uses_current_route_source(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='192.168.1.163',
            hil_route_target='192.168.1.231')
        with patch('tools.vision_dashboard.route_source_address',
                   return_value='192.168.1.149'):
            self.assertTrue(engine._refresh_bridge_host())
        self.assertEqual(engine.hil_host, '192.168.1.149')

    def test_failed_client_still_exposes_bridge_recovery(self):
        engine = VisionDashboardEngine(
            source='synthetic', hil_host='192.168.1.149',
            hil_route_target='192.168.1.231')
        engine.hil_controller = None
        engine.hil_error = 'previous recovery failed'
        status = engine._hil_update(None, 640, 480)
        self.assertTrue(status['available'])
        self.assertEqual(status['connection'], 'disconnected')
        self.assertIn('Recover Bridge', status['description'])

    def test_manual_jog_does_not_require_target_mapping_reference_or_arm(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.manual_jog('azimuth', 1, 3, 'press-1')
        engine.hil_controller.manual_jog.assert_called_once_with(
            0x10, 1, 3, .75, gesture_id='press-1', maximum_session_seconds=5.0)
        engine.manual_stop()
        engine.hil_controller.pause.assert_called_once_with()
        engine.hil_controller.manual_stop.assert_called_once_with()
        self.assertFalse(engine.hil_enabled)

    def test_zero_encoder_marker_rebases_relative_reference_without_disarming(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.side_effect = [
            {'connection': 'live', 'motion': 'target_sent'},
            {'connection': 'live', 'motion': 'paused'}]
        engine.hil_enabled = True
        engine.hil_current_target = {'azimuth_degrees': 181, 'elevation_degrees': 1}
        engine.hil_target_rate = {'azimuth_deg_s': .1, 'elevation_deg_s': .1}
        engine.zero_encoder_marker()
        engine.hil_controller.freeze.assert_called_once_with()
        engine.hil_controller.reference.assert_called_once_with(180, 0)
        self.assertTrue(engine.hil_enabled)
        self.assertIsNone(engine.hil_current_target)
        self.assertIsNone(engine.hil_target_rate)
        self.assertEqual(engine.hil_last_locked_marker['azimuth_degrees'], 180.0)
        self.assertFalse(engine.hil_reference_rebasing)

    def test_align_encoder_marker_to_target_is_visual_reference_only(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.side_effect = [
            {'connection': 'live', 'motion': 'idle'},
            {'connection': 'live', 'motion': 'paused'}]
        engine.last_selected = {'x': 480.0, 'y': 120.0}

        engine.align_encoder_marker_to_selected_target()

        engine.hil_controller.freeze.assert_called_once_with()
        engine.hil_controller.reference.assert_called_once_with(181.125, 1.125)
        engine.hil_controller.submit.assert_not_called()
        engine.hil_controller.slew_rate.assert_not_called()
        self.assertIn('No telescope motion', engine.hil_error)
        self.assertFalse(engine.hil_reference_rebasing)

    def test_align_encoder_marker_retains_active_tracking_request(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.side_effect = [
            {'connection': 'live', 'motion': 'idle'},
            {'connection': 'live', 'motion': 'paused'}]
        engine.hil_enabled = True
        engine.last_selected = {'x': 320.0, 'y': 240.0}
        engine.align_encoder_marker_to_selected_target()
        self.assertTrue(engine.hil_enabled)
        engine.hil_controller.freeze.assert_called_once_with()
        engine.hil_controller.reference.assert_called_once_with(180.0, 0.0)

    def test_feedback_interruption_retains_tracking_request(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'recovering', 'motion': 'idle', 'positions': {},
            'reconnections': 1, 'armed': False}
        engine.hil_enabled = True
        status = engine._hil_update(None, 640, 480)
        self.assertTrue(engine.hil_enabled)
        self.assertTrue(status['enabled'])
        self.assertIn('Tracking remains ON', status['error'])
        engine.hil_controller.freeze.assert_called_once_with()

    def test_snapshot_overlays_live_motor_state_on_stale_camera_frame(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': True,
            'motion': 'target_sent', 'armed': True,
            'positions': {'Azimuth': {'live': True},
                          'Elevation': {'live': True}},
            'cycle_count': 12, 'cycle_overruns': 0,
            'last_achieved_cycle_rate_hz': 4.0, 'last_error': None}
        engine.hil_enabled = True
        engine.telemetry = {
            'frame': 10, 'state': 'CAMERA RECOVERY',
            'motor_output': 'DISABLED',
            'hardware_loop': {'enabled': False, 'motion': 'paused'}}
        snapshot = engine.snapshot()
        self.assertEqual(snapshot['motor_output'], 'ENABLED')
        self.assertTrue(snapshot['hardware_loop']['enabled'])
        self.assertTrue(snapshot['hardware_loop']['feedback_live'])
        self.assertEqual(snapshot['hardware_loop']['motion'], 'target_sent')

    def test_warm_link_with_stale_encoders_freezes_motion_but_retains_on(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': False, 'motion': 'paused',
            'positions': {
                'Azimuth': {'reference_degrees': 180.0},
                'Elevation': {'reference_degrees': 0.0}},
            'reconnections': 0, 'armed': True,
            'local_reference_set': True}
        engine.hil_controller.freeze.return_value = False
        engine.hil_enabled = True
        engine.orientation_calibration = {
            'valid': True,
            'inverse_degrees_per_pixel': [[.001, 0], [0, .001]]}
        status = engine._hil_update({'x': 330, 'y': 240}, 640, 480)
        self.assertTrue(status['enabled'])
        self.assertFalse(status['feedback_live'])
        self.assertIn('Motion is frozen', status['error'])
        engine.hil_controller.freeze.assert_called_once_with()
        engine.hil_controller.submit.assert_not_called()

    def test_reconnect_restores_last_optical_reference(self):
        engine = VisionDashboardEngine(source='synthetic', hil_host='127.0.0.1')
        engine.hil_controller = MagicMock()
        positions = {
            'Azimuth': {'reference_degrees': None},
            'Elevation': {'reference_degrees': None}}
        restored = {
            'connection': 'live', 'motion': 'paused', 'positions': positions,
            'reconnections': 1, 'armed': True, 'local_reference_set': False}
        live_positions = {
            'Azimuth': {'reference_degrees': 181.25},
            'Elevation': {'reference_degrees': 42.5}}
        live = dict(restored, positions=live_positions, local_reference_set=True)
        engine.hil_controller.status.side_effect = [restored, live]
        engine.hil_enabled = True
        engine.hil_last_locked_marker = {
            'azimuth_degrees': 181.25, 'elevation_degrees': 42.5}
        engine._hil_update(None, 640, 480)
        engine.hil_controller.reference.assert_called_once_with(181.25, 42.5)
        self.assertTrue(engine.hil_enabled)

    def test_feature_roi_mode_and_bounds(self):
        try:
            self.assertIsNotNone(create_feature_tracker('CSRT', lock_size=True))
        except RuntimeError:
            self.skipTest('OpenCV contrib CSRT tracker is not installed')
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_tracking_mode('feature-roi', 'CSRT')
        self.assertTrue(engine.feature_lock_size)
        engine.telemetry.update(width=640, height=480)
        engine.set_feature_roi(.2, .3, .1, .15)
        self.assertEqual(len(engine.feature_roi_pending), 4)
        with self.assertRaises(ValueError):
            engine.set_feature_roi(.95, .3, .1, .15)

    def test_severely_clipped_feature_is_not_a_credible_lock(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=640, height=480)
        engine.telemetry.update(width=640, height=480)
        clipped = {'x': 2.5, 'y': 31.0, 'bbox': [-36, 2, 77, 58]}
        self.assertIsNone(engine._filter_selected(clipped))
        mildly_clipped = {'x': 20, 'y': 31, 'bbox': [-5, 2, 50, 58]}
        self.assertIsNotNone(engine._filter_selected(mildly_clipped))

    def test_learning_preserves_original_lock_when_tracker_jumps_to_a_copy(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.tracking_mode = 'feature-roi'
        engine.orientation_calibration_thread = MagicMock()
        original = (20, 20, 20, 20)
        duplicate = (80, 20, 20, 20)
        image = np.zeros((100, 120), dtype=np.uint8)
        template = np.random.RandomState(7).randint(0, 256, (20, 20)).astype(np.uint8)
        image[20:40, 20:40] = image[20:40, 80:100] = template
        engine.feature_reference_patch = template
        first = engine._feature_detection(original)
        moved = engine._feature_detection(duplicate)
        self.assertIsNotNone(engine._filter_selected(first, 1., image))
        self.assertIsNone(engine._filter_selected(moved, 2., image))
        self.assertEqual(engine.learning_identity_anchor, (1., original))
        self.assertTrue(engine.feature_reacquiring)
        self.assertIs(engine.feature_reference_patch, template)
        # When the scene actually translates, the original feature is at the new location.
        image[20:40, 20:40] = 0
        self.assertIsNotNone(engine._filter_selected(moved, 3., image))
        self.assertEqual(engine.learning_identity_anchor, (3., duplicate))

    def test_feature_similarity_rejects_blank_or_unrelated_roi(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        image = np.zeros((100, 100), dtype=np.uint8)
        cv2.line(image, (20, 20), (39, 39), 255, 2)
        engine.feature_reference_patch = image[20:40, 20:40].copy()
        self.assertGreater(engine._feature_similarity(image, (20, 20, 20, 20)), .95)
        self.assertEqual(engine._feature_similarity(image, (50, 50, 20, 20)), 0.0)

    def test_reacquisition_keeps_original_region_when_distant_copy_persists(self):
        engine = VisionDashboardEngine(source='synthetic', width=160, height=100)
        engine.hil_enabled = True
        engine.vector_image_sample = (10., 40., 40.)
        engine.vector_image_rate = (20., 0.)
        patch = np.random.RandomState(1).randint(0, 255, (12, 12)).astype(np.uint8)
        engine.feature_reference_patch = patch
        gray = np.zeros((100, 160), np.uint8)
        gray[34:46, 114:126] = patch
        for now in (10.1, 10.4, 13.):
            self.assertIsNone(engine._feature_reacquisition_match(gray, now))
        gray[34:46, 39:51] = patch
        bbox, score = engine._feature_reacquisition_match(gray, 13.)
        self.assertEqual(bbox[:2], (39., 34.))
        self.assertGreater(score, .99)
        gray[34:46, 26:38] = patch
        # Two equally good candidates in the search region cannot identify
        # which feature was originally selected.
        engine.vibration_threshold_px = 7.
        self.assertIsNone(engine._feature_reacquisition_match(gray, 13.))

    def test_repeated_stationary_displacement_does_not_take_over_lock(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_enabled = True
        def observe(x, now):
            return engine._filter_selected(engine._feature_detection((x - 20, 80, 40, 40)), now)
        self.assertIsNotNone(observe(100, 5.))
        for frame in range(1, 14):
            self.assertIsNone(observe(121, 5. + frame * .1))
            self.assertEqual(engine.vector_image_sample, (5., 100., 100.))
        self.assertIsNotNone(observe(101, 6.4))

    def test_generic_candidate_assignment_cannot_steal_reserved_id(self):
        tracker = BrightObjectTracker()
        tracker.match_distance = 60
        gray = np.zeros((100, 140), np.uint8)
        cv2.circle(gray, (40, 50), 4, 255, -1)
        selected_id = tracker.detect(gray)[0]['track_id']
        tracker.select(selected_id)
        gray.fill(0)
        cv2.circle(gray, (84, 50), 4, 255, -1)
        for _ in range(4):
            visible = tracker.detect(gray)
            self.assertNotEqual(visible[0]['track_id'], selected_id)
        cv2.circle(gray, (42, 50), 4, 255, -1)
        selected = next(item for item in tracker.detect(gray) if item['selected'])
        self.assertEqual(selected['track_id'], selected_id)
        self.assertAlmostEqual(selected['x'], 42.)

    def test_feature_credibility_rejects_correlation_loss_and_teleport(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.feature_similarity_baseline = .90
        engine.feature_last_confirmed = (30, 30, 10.0)
        self.assertFalse(engine._feature_candidate_is_credible(
            (22, 22, 16, 16), .20, now=10.1))
        self.assertFalse(engine._feature_candidate_is_credible(
            (250, 150, 16, 16), .95, now=10.1))
        self.assertTrue(engine._feature_candidate_is_credible(
            (26, 24, 16, 16), .80, now=10.1))

    def test_lost_feature_requires_two_consistent_matches_before_reacquiring(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        reference = np.zeros((18, 22), dtype=np.uint8)
        cv2.line(reference, (2, 2), (19, 15), 240, 2)
        cv2.circle(reference, (6, 13), 3, 160, -1)
        frame = np.full((120, 180), 18, dtype=np.uint8)
        frame[62:80, 103:125] = reference
        feature_frame = cv2.cvtColor(frame, cv2.COLOR_GRAY2BGR)
        engine.feature_reference_patch = reference.copy()
        engine.feature_selected_id = 1
        engine.feature_reacquiring = True
        tracker = MagicMock()
        tracker.init.return_value = True
        with patch('tools.vision_dashboard.create_feature_tracker',
                   return_value=tracker):
            self.assertIsNone(engine._attempt_feature_reacquisition(
                frame, feature_frame))
            detection = engine._attempt_feature_reacquisition(
                frame, feature_frame)
        self.assertIsNotNone(detection)
        self.assertAlmostEqual(detection['x'], 114, delta=1)
        self.assertAlmostEqual(detection['y'], 71, delta=1)
        self.assertFalse(engine.feature_reacquiring)
        self.assertIs(engine.feature_tracker, tracker)
        self.assertEqual(tracker.init.call_count, 1)

    def test_live_mode_click_lock_and_hold_anchor(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='demo')
        engine.telemetry.update(width=640, height=480)
        engine.set_operating_mode('live')
        self.assertEqual(engine.ui_mode, 'live')

        self.assertEqual(engine.desired_source, 'v4l2')
        engine.set_aim_mode('hold')
        engine.set_feature_point(.25, .75, .12)
        self.assertEqual(engine.tracking_mode, 'feature-roi')
        self.assertEqual(engine.aim_point, (.25, .75))
        self.assertEqual(engine.feature_roi_pending, (122, 331, 77, 58))
        engine.set_image_orientation('reversed', 'normal')
        self.assertTrue(engine.image_horizontal_reversed)
        source = np.array([[1, 2], [3, 4]], dtype=np.uint8)
        np.testing.assert_array_equal(
            engine._apply_image_orientation(source), np.array([[2, 1], [4, 3]]))
        engine.set_hil_max_tracking_slew(3)
        self.assertEqual(engine.hil_max_tracking_slew_deg_s, 3)
        with self.assertRaisesRegex(ValueError, '0.001–5'):
            engine.set_hil_max_tracking_slew(6)
        engine.reset_live_view()
        self.assertIsNone(engine.feature_selected_id)
        self.assertEqual(engine.aim_mode, 'center')
        self.assertFalse(engine.image_horizontal_reversed)
        self.assertTrue(engine.camera_reopen_requested)

    def test_feature_frame_clearance_uses_fixed_selection_size(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.telemetry.update(width=640, height=480)
        engine.feature_initial_size = (80, 60)
        engine.last_selected = {'x': 55, 'y': 200, 'bbox': [20, 170, 70, 60]}
        self.assertEqual(engine._selected_feature_frame_clearance(), 15)

    def test_orientation_learning_locks_and_restores_camera_exposure(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.source = 'zwoasi'
        engine.capture = MagicMock()
        engine.camera_metadata = {'ExposureTime': 43210, 'AnalogueGain': 7.5}
        engine.camera_auto_exposure = True
        engine.camera_gain_locked = False
        engine.camera_exposure_value = .5
        engine.camera_manual_exposure_us = 12000
        engine.camera_manual_gain = 2.0
        engine.camera_exposure_strategy = 'integrate'
        with patch.object(engine, 'set_camera_exposure') as set_exposure:
            previous = engine._lock_orientation_exposure()
            engine._restore_orientation_exposure(previous)
        self.assertEqual(previous['locked_exposure_us'], 43210)
        self.assertEqual(previous['locked_gain'], 7.5)
        self.assertEqual(set_exposure.call_args_list[0][0],
                         (False, .5, 43210, 7.5, 'integrate'))
        self.assertEqual(set_exposure.call_args_list[1][0],
                         (True, .5, 12000, 2.0, 'integrate'))

    def test_orientation_learning_can_leave_exposure_unchanged(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'local_reference_set': True,
            'positions': {
                'Azimuth': {'reference_degrees': 123.0, 'encoder': 1000},
                'Elevation': {'reference_degrees': 25.0, 'encoder': 2000}}}
        engine.hil_controller = controller
        with patch.object(engine, '_lock_orientation_exposure') as exposure_lock, \
                patch.object(engine, '_restore_orientation_exposure') as exposure_restore, \
                patch.object(engine, '_stable_feature_sample',
                             side_effect=RuntimeError('test stop')), \
                patch.object(engine, '_return_to_probe_start_rate'):
            engine._learn_orientation_worker(.05, 5, False)
        exposure_lock.assert_not_called()
        exposure_restore.assert_not_called()
        self.assertFalse(engine.orientation_calibration['freeze_exposure'])
        self.assertFalse(engine.orientation_calibration['exposure_locked'])
        self.assertFalse(engine.orientation_calibration['exposure_restored'])

    def test_target_lock_exposure_freezes_expires_and_rearms(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        previous = {
            'automatic': True, 'gain_locked': False, 'exposure_value': 0,
            'manual_exposure_us': 10000, 'manual_gain': 1,
            'strategy': 'integrate'}
        with patch.object(engine, '_lock_orientation_exposure',
                          return_value=previous) as exposure_lock, \
                patch.object(engine, '_restore_orientation_exposure') as restore:
            engine._update_target_lock_exposure(True, now=100)
            self.assertTrue(engine._target_lock_exposure_snapshot(105)['active'])
            self.assertAlmostEqual(
                engine._target_lock_exposure_snapshot(105)['remaining_seconds'], 25)
            engine._update_target_lock_exposure(True, now=131)
            self.assertFalse(engine._target_lock_exposure_snapshot(131)['active'])
            self.assertTrue(engine._target_lock_exposure_snapshot(131)['expired'])
            restore.assert_called_once_with(previous)
            engine._update_target_lock_exposure(False, now=132)
            engine._update_target_lock_exposure(True, now=133)
        self.assertEqual(exposure_lock.call_count, 2)
        self.assertTrue(engine._target_lock_exposure_snapshot(134)['active'])

    def test_target_lock_exposure_can_be_disabled_and_blocks_manual_changes(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.target_lock_exposure_state = {'automatic': True}
        with self.assertRaisesRegex(ValueError, 'frozen'):
            engine.set_camera_exposure(False, 0, 10000, 1)
        with patch.object(engine, '_restore_orientation_exposure') as restore:
            engine.configure_target_lock_exposure(False, 45)
        restore.assert_called_once_with({'automatic': True})
        self.assertFalse(engine.target_lock_exposure_enabled)
        self.assertEqual(engine.target_lock_exposure_timeout_seconds, 45)

    def test_persistent_exposure_reacquisition_uses_one_camera_hold(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.configure_target_lock_exposure(True, 1, persistent=True)
        previous = {'automatic': True}
        with patch.object(engine, '_lock_orientation_exposure', return_value=previous) as freeze, \
                patch.object(engine, '_restore_orientation_exposure') as restore:
            engine._update_target_lock_exposure(True, now=10)
            engine._update_target_lock_exposure(True, now=40)
            engine._update_target_lock_exposure(False, now=41)
            self.assertEqual(engine._target_lock_exposure_snapshot(41.25)['grace_remaining_seconds'], .5)
            engine._update_target_lock_exposure(True, now=41.5)
            self.assertIsNone(engine._target_lock_exposure_snapshot(41.5)['grace_remaining_seconds'])
            freeze.assert_called_once()
            restore.assert_not_called()
            engine._update_target_lock_exposure(False, now=42)
            engine._update_target_lock_exposure(False, now=42.75)
            engine._update_target_lock_exposure(False, now=43)
            restore.assert_called_once_with(previous)
            engine._update_target_lock_exposure(True, now=44)
            self.assertEqual(freeze.call_count, 2)

    def test_persistent_exposure_clear_and_zero_grace_release_immediately(self):
        for grace, clear in ((.75, True), (0, False)):
            with self.subTest(grace=grace):
                engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
                engine.configure_target_lock_exposure(True, persistent=True, grace_seconds=grace)
                with patch.object(engine, '_lock_orientation_exposure', return_value={'automatic': True}), \
                        patch.object(engine, '_restore_orientation_exposure') as restore:
                    engine._update_target_lock_exposure(True, now=1)
                    engine._update_target_lock_exposure(False, now=2, clear=clear)
                    restore.assert_called_once_with({'automatic': True})

    def test_orientation_exposure_match_uses_camera_metadata_tolerance(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.source = 'zwoasi'
        engine.orientation_exposure_expected = (10000.0, 2.0)
        engine.camera_metadata = {'ExposureTime': 10050, 'AnalogueGain': 2.02}
        self.assertTrue(engine._orientation_exposure_matches())
        engine.camera_metadata['ExposureTime'] = 12000
        self.assertFalse(engine._orientation_exposure_matches())

    def test_aborted_orientation_learning_attempts_final_encoder_return(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'local_reference_set': True,
            'positions': {
                'Azimuth': {'reference_degrees': 123.0, 'encoder': 1000},
                'Elevation': {'reference_degrees': 25.0, 'encoder': 2000}}}
        engine.hil_controller = controller

        def cancel_during_sample(*_args, **_kwargs):
            engine.orientation_cancel.set()
            raise RuntimeError('operator abort')

        with patch.object(engine, '_lock_orientation_exposure', return_value={
                'automatic': True, 'gain_locked': False, 'exposure_value': 0,
                'manual_exposure_us': 10000, 'manual_gain': 1,
                'strategy': 'integrate'}) as exposure_lock, \
                patch.object(engine, '_restore_orientation_exposure') as exposure_restore, \
                patch.object(engine, '_stable_feature_sample',
                             side_effect=cancel_during_sample), \
                patch.object(engine, '_return_to_probe_start_rate') as return_to_start:
            engine._learn_orientation_worker(.05, 5)
        exposure_lock.assert_called_once()
        exposure_restore.assert_called_once()
        return_to_start.assert_called_once_with((123.0, 25.0), (160.0, 120.0), 5,
                                               strategies={}, sample_after_return=False)
        self.assertTrue(engine.orientation_calibration['return_to_start_attempted'])
        self.assertTrue(engine.orientation_calibration['return_to_start_succeeded'])
        self.assertTrue(engine.orientation_calibration['exposure_restored'])

    def test_aborted_orientation_learning_retains_completed_partial_axis(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'feedback_live': True,
            'positions': {
                'Azimuth': {'reference_degrees': 123.0, 'encoder': 1000},
                'Elevation': {'reference_degrees': 25.0, 'encoder': 2000}}}
        engine.hil_controller = controller
        saved_azimuth = {
            'valid': True, 'vector_px': [12.0, -3.0],
            'encoder_delta_counts': 2400, 'step_degrees': .0515}

        def cancel_during_sample(*_args, **_kwargs):
            engine.orientation_cancel.set()
            raise RuntimeError('operator abort')

        def load_partial_profile():
            engine.orientation_calibration = {
                'status': 'partial', 'valid': False,
                'axis_measurements': {'azimuth': dict(saved_azimuth)},
                'azimuth_vector_px': [12.0, -3.0]}

        with patch.object(engine, '_stable_feature_sample',
                          side_effect=cancel_during_sample), \
                patch.object(engine, '_load_orientation_profile',
                             side_effect=load_partial_profile), \
                patch.object(engine, '_return_to_probe_start_rate'):
            engine._learn_orientation_worker(.05, 5, False)

        calibration = engine.orientation_calibration
        self.assertEqual(calibration['status'], 'partial')
        self.assertFalse(calibration['valid'])
        self.assertEqual(calibration['axis_measurements']['azimuth'], saved_azimuth)
        self.assertEqual(calibration['azimuth_vector_px'], [12.0, -3.0])
        self.assertIn('completed axis measurement retained: Azimuth',
                      calibration['message'])
        self.assertIn('Resume will measure only the missing axis',
                      calibration['message'])

    def test_return_does_not_create_backlash_motion_when_already_home(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live',
            'positions': {
                'Azimuth': {'reference_degrees': 123.005, 'encoder': 1000},
                'Elevation': {'reference_degrees': 24.995, 'encoder': 2000}}}
        engine.hil_controller = controller
        strategies = {
            0: {'approach_direction': 1,
                'backlash': {'positive_degrees': .16}},
            1: {'approach_direction': -1,
                'backlash': {'negative_degrees': .20}}}
        tracker = engine.feature_tracker = object()
        reference = engine.feature_reference_patch = np.zeros((20, 20), dtype=np.uint8)
        with patch.object(engine, '_slew_axis_to_encoder_reference') as move, \
                patch.object(engine, '_stable_feature_sample',
                             return_value=(160.0, 120.0)):
            result = engine._return_to_probe_start_rate(
                (123.0, 25.0), (160.0, 120.0), 5, strategies)
        move.assert_not_called()
        self.assertIs(engine.feature_tracker, tracker)
        self.assertIs(engine.feature_reference_patch, reference)
        self.assertIsNone(engine.feature_roi_pending)
        self.assertEqual(result, (160.0, 120.0))

    def test_encoder_return_uses_selected_rate_as_ceiling_and_slows_near_target(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        controller = MagicMock()
        controller.status.side_effect = [
            {'connection': 'live', 'positions': {
                'Elevation': {'reference_degrees': 24.970}}},
            {'connection': 'live', 'positions': {
                'Elevation': {'reference_degrees': 24.995}}}]
        engine.hil_controller = controller
        with patch('tools.vision_dashboard.time.sleep'):
            residual = engine._slew_axis_to_encoder_reference(1, 25.0, 5)
        self.assertAlmostEqual(residual, .005, places=5)
        controller.slew_rate.assert_called_once_with(0x11, 1, 1)
        controller.freeze.assert_called_once()

    def test_encoder_return_promotes_slow_level_when_static_load_does_not_move(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        controller = MagicMock()
        controller.status.side_effect = [
            {'connection': 'live', 'feedback_live': True, 'positions': {
                'Elevation': {'reference_degrees': 24.970, 'live': True}}},
            {'connection': 'live', 'feedback_live': True, 'positions': {
                'Elevation': {'reference_degrees': 24.970, 'live': True}}},
            {'connection': 'live', 'feedback_live': True, 'positions': {
                'Elevation': {'reference_degrees': 24.995, 'live': True}}}]
        engine.hil_controller = controller
        with patch('tools.vision_dashboard.time.monotonic',
                   side_effect=[0, 0, 5, 5, 5, 5.1]), \
                patch('tools.vision_dashboard.time.sleep'):
            residual = engine._slew_axis_to_encoder_reference(1, 25.0, 5)
        self.assertAlmostEqual(residual, .005, places=5)
        self.assertEqual(
            [call[0][2] for call in controller.slew_rate.call_args_list],
            [1, 2])
        controller.freeze.assert_called_once()

    def test_backlash_refinement_creeps_near_expected_takeup(self):
        chooser = VisionDashboardEngine._backlash_refinement_rate
        self.assertEqual(chooser(7, .02, .16), 7)
        self.assertEqual(chooser(7, .12, .16), 3)
        self.assertEqual(chooser(5, .03, None), 5)
        self.assertEqual(chooser(5, .30, None, .2), 5)
        self.assertEqual(chooser(5, .30, None, 1.2), 5)
        self.assertEqual(chooser(5, .30, None, 3.2), 3)

    def test_backlash_sweep_extends_until_optical_motion_is_coherent(self):
        complete = VisionDashboardEngine._backlash_sweep_has_motion
        samples = [(index * .02, 0.2) for index in range(11)]
        self.assertFalse(complete(samples))
        samples.extend([(.22, .5), (.24, 2.0), (.26, 5.0), (.28, 9.0)])
        self.assertTrue(complete(samples))

    def test_learning_rate_probe_refuses_stale_encoder_feedback(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'feedback_live': False,
            'positions': {'Azimuth': {
                'encoder': 1000, 'reference_degrees': 10.0, 'live': False}}}
        engine.hil_controller = controller
        with self.assertRaisesRegex(ConnectionError, 'stale during learning'):
            engine._rate_axis_displacement(0, 1, .05, 5, False)
        controller.arm.assert_not_called()
        controller.slew_rate.assert_not_called()

    def test_learning_feedback_loss_is_not_a_retryable_optical_failure(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': True,
            'positions': {
                'Azimuth': {'encoder': 1000, 'live': True},
                'Elevation': {'encoder': 2000, 'live': True}}}
        engine.hil_controller.slew_rate.side_effect = ConnectionError(
            'feedback stale')
        with patch.object(engine, '_stable_feature_sample',
                             return_value=(160.0, 120.0)), \
                patch.object(engine, '_return_to_probe_start_rate') as returned:
            with self.assertRaisesRegex(ConnectionError, 'feedback stale'):
                engine._characterize_axis_backlash(
                    0, (10.0, 20.0), (160.0, 120.0), 5)
        engine.hil_controller.slew_rate.assert_called_once()
        returned.assert_not_called()
        engine.hil_controller.freeze.assert_called_once()

    def test_validation_compares_signed_pixels_per_degree(self):
        base = {'vector_px': [4., -20.], 'step_degrees': -.2}
        candidate = {'vector_px': [-1., 5.], 'step_degrees': .05}
        result = VisionDashboardEngine._verification_comparison(base, candidate)
        self.assertEqual(result['classification'], 'good')
        self.assertAlmostEqual(result['vector_scale_ratio'], 1.)

    def test_elevation_reversals_measure_slack_in_both_directions(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.side_effect = [
            {'connection': 'live', 'positions': {'Elevation': {'encoder': round(d * (1 << 24) / 360)}}}
            for d in (1.0, .78, .78, 1.05)]
        measurement = {'return_approach_direction': 1, 'step_degrees': .05,
                       'vector_px': [3., 4.], 'backlash_characterization': {
                           'positive_degrees': .2, 'negative_degrees': .2}}
        with patch.object(engine, '_stable_feature_sample', side_effect=[
                (100, 100), (94, 92), (94, 92), (100, 100)]), patch.object(
                    engine, '_rate_axis_displacement') as move, patch.object(engine, '_audit'):
            result = engine._measure_axis_reversals(1, measurement, 5)
        self.assertEqual([call[0][1] for call in move.call_args_list], [-1, 1])
        self.assertAlmostEqual(result['positive_degrees'], .17, places=4)
        self.assertAlmostEqual(result['negative_degrees'], .12, places=4)
        self.assertTrue(result['measured'])

    def test_elevation_failure_retains_completed_azimuth_mapping(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'local_reference_set': True,
            'positions': {
                'Azimuth': {'reference_degrees': 123.0, 'encoder': 1000},
                'Elevation': {'reference_degrees': 25.0, 'encoder': 2000}}}
        engine.hil_controller = controller
        az_backlash = {'degrees': .02, 'trials': []}
        az_probe = (controller.status.return_value, (12.0, -3.0), 2400,
                    .0515, [{'result': 'accepted'}])
        with patch.object(engine, '_stable_feature_sample',
                          return_value=(160.0, 120.0)), \
                patch.object(engine, '_directional_backlash_prior',
                             side_effect=[az_backlash, {'degrees': .03}]), \
                patch.object(engine, '_adaptive_axis_probe',
                             side_effect=[az_probe,
                                          RuntimeError('elevation test failure')]), \
                patch.object(engine, '_return_to_probe_start_rate'), \
                patch.object(engine, '_save_orientation_profile') as save_profile:
            engine._learn_orientation_worker(.05, 5, False)
        calibration = engine.orientation_calibration
        self.assertEqual(calibration['status'], 'failed')
        self.assertFalse(calibration['valid'])
        self.assertEqual(calibration['azimuth_vector_px'], [12.0, -3.0])
        self.assertTrue(calibration['axis_measurements']['azimuth']['valid'])
        self.assertNotIn('elevation', calibration['axis_measurements'])
        self.assertIn('Azimuth', calibration['message'])
        save_profile.assert_called_once()

    def test_partial_azimuth_mapping_resumes_with_elevation_only(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        controller = MagicMock()
        controller.status.return_value = {
            'connection': 'live', 'local_reference_set': True,
            'positions': {
                'Azimuth': {'reference_degrees': 123.0, 'encoder': 1000},
                'Elevation': {'reference_degrees': 25.0, 'encoder': 2000}}}
        engine.hil_controller = controller
        engine.orientation_calibration = {
            'status': 'partial', 'valid': False,
            'axis_measurements': {'azimuth': {
                'valid': True, 'vector_px': [12.0, -3.0],
                'encoder_delta_counts': 2400, 'step_degrees': .0515,
                'adaptive_probe_attempts': [],
                'backlash_characterization': {'degrees': .02}}}}
        el_probe = (controller.status.return_value, (2.0, 15.0), 2500,
                    .0536, [{'result': 'accepted'}])
        with patch.object(engine, '_stable_feature_sample',
                          return_value=(160.0, 120.0)), \
                patch.object(engine, '_directional_backlash_prior',
                             return_value={'degrees': .03, 'trials': []}) as backlash, \
                patch.object(engine, '_adaptive_axis_probe',
                             return_value=el_probe) as probe, \
                patch.object(engine, '_measure_axis_reversals', return_value={'degrees': .03, 'measured': True}), \
                patch.object(engine, '_return_to_probe_start_rate'), \
                patch.object(engine, '_save_orientation_profile'):
            engine._learn_orientation_worker(.05, 5, False, measure_backlash=True)
        el = engine.orientation_calibration['axis_measurements']['elevation']
        self.assertTrue(el['backlash_characterization']['measured'])
        self.assertEqual(el['calibration_slew_ceiling'], 5)
        self.assertEqual(el['measured_resolution'], [320, 240])
        backlash.assert_called_once()
        self.assertEqual(backlash.call_args[0][0], 1)
        self.assertEqual(probe.call_args[0][0], 1)
        self.assertTrue(engine.orientation_calibration['valid'])
        self.assertEqual(set(engine.orientation_calibration['axis_measurements']),
                         {'azimuth', 'elevation'})

    def test_public_learning_start_preserves_partial_axis_for_resume(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.last_selected = {'x': 160, 'y': 120}
        saved_azimuth = {
            'valid': True, 'vector_px': [12.0, -3.0],
            'encoder_delta_counts': 2400, 'step_degrees': .0515,
            'backlash_characterization': {
                'degrees': .05, 'positive_degrees': .06,
                'negative_degrees': .04}}
        engine.orientation_calibration = {
            'status': 'partial', 'valid': False,
            'axis_measurements': {'azimuth': saved_azimuth}}
        with patch('tools.vision_dashboard.threading.Thread') as thread:
            engine.start_orientation_learning(.05, 5, True, force_full=False)
        self.assertEqual(
            engine.orientation_calibration['axis_measurements']['azimuth'],
            saved_azimuth)
        self.assertEqual(engine.orientation_calibration['learning_scope'], 'resume')
        thread.return_value.start.assert_called_once_with()

    def test_explicit_azimuth_learn_preserves_saved_elevation(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.last_selected = {'x': 160, 'y': 120, 'bbox': [140, 100, 40, 40]}
        saved_azimuth = {'valid': True, 'vector_px': [12.0, -3.0]}
        saved_elevation = {'valid': True, 'vector_px': [2.0, 15.0]}
        engine.orientation_calibration = {
            'status': 'learned', 'valid': True,
            'axis_measurements': {'azimuth': saved_azimuth,
                                  'elevation': saved_elevation}}
        with patch('tools.vision_dashboard.threading.Thread') as thread:
            engine.start_orientation_learning(
                .05, 5, True, axes=['azimuth'])
        self.assertNotIn('azimuth', engine.orientation_calibration['axis_measurements'])
        self.assertEqual(engine.orientation_calibration[
            'axis_measurements']['elevation'], saved_elevation)
        self.assertEqual(engine.orientation_calibration['requested_axes'], ['azimuth'])
        worker_args = thread.call_args[1]['args']
        self.assertEqual(worker_args[3], ('azimuth',))

    def test_simple_directional_backlash_measures_both_directions(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        samples = iter([(100.0, 100.0)] * 4)
        motions = [
            ((95.0, 101.0), .205), ((95.0, 101.0), .197),
            ((106.0, 98.0), .170), ((106.0, 98.0), .161),
        ]
        with patch.object(engine, '_stable_feature_sample',
                          side_effect=lambda *args, **kwargs: next(samples)), \
                patch.object(engine, '_load_axis_until_optically_engaged',
                             side_effect=motions) as load, \
                patch.object(engine, '_return_to_probe_start_rate') as returned:
            result = engine._simple_directional_backlash(
                0, (180.0, 0.0), (100.0, 100.0), 5)
        self.assertAlmostEqual(result['positive_degrees'], .161)
        self.assertAlmostEqual(result['negative_degrees'], .197)
        self.assertEqual(result['method'], 'simple-two-direction-optical-onset')
        self.assertEqual(load.call_count, 4)
        self.assertEqual(returned.call_count, 4)
        self.assertEqual(result['passes']['positive_degrees']['used'], 'refined')

    def test_restored_mapper_uses_distinct_directional_backlash_priors(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration['backlash_seed']['azimuth'].update(
            positive_degrees=.161, negative_degrees=.197,
            source='measured early run')
        prior = engine._directional_backlash_prior(0)
        self.assertEqual(prior['positive_degrees'], .161)
        self.assertEqual(prior['negative_degrees'], .197)
        self.assertFalse(prior['measured'])
        self.assertEqual(
            prior['method'], 'directional-prior-assisted-adaptive-probe')

    def test_axis_verification_classifies_good_close_and_major(self):
        base = {'vector_px': [100.0, 0.0],
                'backlash_characterization': {
                    'positive_degrees': .16, 'negative_degrees': .20}}
        good = VisionDashboardEngine._verification_comparison(
            base, {'vector_px': [102.0, 2.0],
                   'backlash_characterization': {
                       'positive_degrees': .165, 'negative_degrees': .195}})
        close = VisionDashboardEngine._verification_comparison(
            base, {'vector_px': [115.0, 12.0],
                   'backlash_characterization': {
                       'positive_degrees': .20, 'negative_degrees': .23}})
        major = VisionDashboardEngine._verification_comparison(
            base, {'vector_px': [-100.0, 0.0],
                   'backlash_characterization': {
                       'positive_degrees': .16, 'negative_degrees': .20}})
        self.assertEqual(good['classification'], 'good')
        self.assertEqual(close['classification'], 'close')
        self.assertEqual(major['classification'], 'major')

    def test_fine_tune_rolls_back_when_candidate_does_not_improve_closeout(self):
        engine = VisionDashboardEngine(source='synthetic')
        candidate = {'valid': True, 'vector_px': [115.0, 12.0],
                     'backlash_characterization': {
                         'positive_degrees': .20, 'negative_degrees': .23}}
        saved = {'valid': True, 'vector_px': [100.0, 0.0],
                 'backlash_characterization': {
                     'positive_degrees': .16, 'negative_degrees': .20},
                 'last_verification': {
                     'classification': 'close',
                     'candidate_measurement': candidate}}
        closeout = {'valid': True, 'vector_px': [101.0, 1.0],
                    'backlash_characterization': {
                        'positive_degrees': .16, 'negative_degrees': .20}}
        resolved, rejection = engine._resolve_axis_check(
            'azimuth', saved, closeout, fine_tune=True)
        self.assertIsNone(rejection)
        self.assertEqual(resolved['vector_px'], [100.0, 0.0])
        self.assertTrue(resolved['last_fine_tune']['rolled_back'])

    def test_public_learning_resume_replaces_provisional_mapping_without_clear(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.last_selected = {'x': 160, 'y': 120, 'bbox': [140, 100, 40, 40]}
        engine.orientation_calibration = {
            'status': 'provisional', 'valid': True, 'provisional': True,
            'inverse_degrees_per_pixel': [[.01, 0], [0, .01]],
            'backlash_seed': {'azimuth': {'positive_degrees': .161}}}
        with patch('tools.vision_dashboard.threading.Thread') as thread:
            engine.start_orientation_learning(.05, 5, True, force_full=False)
        self.assertEqual(engine.orientation_calibration['status'], 'running')
        self.assertEqual(engine.orientation_calibration['learning_scope'], 'resume')
        self.assertFalse(engine.orientation_calibration['valid'])
        self.assertEqual(
            engine.orientation_calibration['backlash_seed']['azimuth'][
                'positive_degrees'], .161)
        thread.return_value.start.assert_called_once_with()

    def test_full_relearn_starts_without_retaining_saved_axes(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.last_selected = {'x': 160, 'y': 120}
        engine.orientation_calibration = {
            'status': 'learned', 'valid': True,
            'axis_measurements': {'azimuth': {'valid': True},
                                  'elevation': {'valid': True}}}
        with patch('tools.vision_dashboard.threading.Thread') as thread:
            engine.start_orientation_learning(.05, 5, True, force_full=True)
        self.assertEqual(engine.orientation_calibration['axis_measurements'], {})
        self.assertEqual(engine.orientation_calibration['learning_scope'], 'full')
        thread.return_value.start.assert_called_once_with()

    def test_learning_reconstructs_virtual_center_from_clipped_box(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.telemetry.update(width=320, height=240)
        engine.orientation_feature_box_size = (80, 50)
        engine.last_selected = {'bbox': [0, 80, 60, 50],
                                'x': 30, 'y': 105}
        engine.feature_samples.extend([
            (100 + index * .01, 30.0, 105.0) for index in range(6)])
        point = engine._stable_feature_sample(99)
        self.assertEqual(point, (20.0, 105.0))

    def test_learning_averages_wobble_and_rejects_isolated_centroid_jumps(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.telemetry.update(width=320, height=240)
        engine.orientation_feature_box_size = (60, 40)
        engine.last_selected = {'bbox': [130, 100, 60, 40],
                                'x': 160, 'y': 120}
        stable = [(159.0, 120.0), (161.0, 119.0), (160.0, 121.0),
                  (159.5, 119.5), (160.5, 120.5), (160.0, 120.0),
                  (161.0, 121.0), (159.0, 119.0)]
        points = stable + [(190.0, 150.0), (130.0, 90.0)]
        engine.feature_samples.extend(
            (100 + index * .01, x, y)
            for index, (x, y) in enumerate(points))
        point = engine._stable_feature_sample(99)
        self.assertAlmostEqual(point[0], 160.0, places=5)
        self.assertAlmostEqual(point[1], 120.0, places=5)
        self.assertEqual(engine.orientation_calibration['last_sample_count'], 8)
        self.assertLessEqual(
            engine.orientation_calibration['last_sample_jitter_px'], 1.5)

    def test_learning_uses_centroid_continuity_across_both_frame_edges(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        engine.telemetry.update(width=320, height=240)
        engine.orientation_feature_box_size = (350, 50)
        engine.last_selected = {'bbox': [0, 80, 320, 50],
                                'x': 160, 'y': 105}
        engine.feature_samples.extend([
            (100 + index * .01, 160.0, 105.0) for index in range(6)])
        point = engine._stable_feature_sample(99)
        self.assertEqual(point, (160.0, 105.0))
        self.assertTrue(
            engine.orientation_calibration['both_edge_centroid_continuity'])

    def test_return_preloads_then_approaches_from_measured_direction(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240)
        positions = {'Azimuth': 10.08, 'Elevation': 20.0}
        controller = MagicMock()

        def status():
            return {'connection': 'live', 'positions': {
                name: {'reference_degrees': value, 'encoder': 1000}
                for name, value in positions.items()}}

        controller.status.side_effect = status
        engine.hil_controller = controller

        def move(axis, target, maximum_rate, tolerance=None):
            name = 'Azimuth' if axis == 0 else 'Elevation'
            positions[name] = float(target)
            return 0.0

        strategy = {0: {'approach_direction': 1, 'backlash': {
            'degrees': .05, 'positive_degrees': .06,
            'negative_degrees': .04}}}
        with patch.object(engine, '_slew_axis_to_encoder_reference',
                          side_effect=move) as displacement, \
                patch.object(engine, '_stable_feature_sample',
                             return_value=(160.0, 120.0)):
            engine._return_to_probe_start_rate(
                (10.0, 20.0), (160.0, 120.0), 5, strategy)
        calls = displacement.call_args_list
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(calls[0][0][0], 0)
        self.assertAlmostEqual(calls[0][0][1], 9.93, places=5)
        self.assertEqual(calls[1][0][0], 0)
        self.assertAlmostEqual(calls[1][0][1], 10.0, places=5)
        self.assertAlmostEqual(positions['Azimuth'], 10.0, places=5)

    def test_missing_feature_tracker_falls_back_without_stopping_camera(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=320, height=240, fps=15)
        engine.set_feature_point(.5, .5, .12)
        try:
            with patch('tools.vision_dashboard.create_feature_tracker',
                       side_effect=RuntimeError('KCF unavailable')):
                engine.start()
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    snapshot = engine.snapshot()
                    if snapshot.get('frame', -1) >= 2:
                        break
                    time.sleep(.02)
            self.assertGreaterEqual(snapshot.get('frame', -1), 2)
            self.assertNotEqual(snapshot.get('state'), 'CAMERA OFFLINE')
            self.assertEqual(snapshot.get('tracking_mode'), 'threshold')
            self.assertIn('without interrupting the camera',
                          snapshot.get('tracking_error', ''))
        finally:
            engine.stop()

    def test_repeated_live_clicks_do_not_shrink_frame_dimensions(self):
        try:
            create_feature_tracker('CSRT', lock_size=True)
        except RuntimeError:
            self.skipTest('OpenCV contrib CSRT tracker is not installed')
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=640, height=480, fps=10)
        try:
            engine.set_feature_point(.30, .45, .12)
            engine.start()
            for _click in range(3):
                previous_frame = engine.snapshot().get('frame', -1)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    snapshot = engine.snapshot()
                    if snapshot.get('frame', -1) >= previous_frame + 2:
                        break
                    time.sleep(.02)
                self.assertEqual(snapshot.get('width'), 640)
                self.assertEqual(snapshot.get('height'), 480)
                engine.set_feature_point(.30, .45, .12)
        finally:
            engine.stop()

    def test_live_target_can_be_reselected_while_motor_output_remains_armed(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=640, height=480)
        engine.telemetry.update(width=640, height=480)
        engine.hil_enabled = True
        engine.feature_selected_id = 1
        engine.hil_previous_target = (180.0, 10.0)
        engine.set_aim_mode('center')
        engine.set_feature_point(.60, .40, .12)
        self.assertTrue(engine.hil_enabled)
        self.assertIsNone(engine.feature_selected_id)
        self.assertEqual(engine.feature_roi_pending, (346, 163, 77, 58))
        self.assertIsNone(engine.hil_previous_target)
        self.assertIn('initializing feature lock', engine.hil_error)

    def test_manual_lock_hold_freezes_then_reseeds_without_disarming(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live',
                                       width=640, height=480)
        engine.telemetry.update(width=640, height=480)
        engine.hil_enabled = True
        engine.hil_controller = MagicMock()
        engine.set_manual_lock_hold(True, .25, .75, .12)
        self.assertTrue(engine.hil_enabled)
        engine.hil_controller.freeze.assert_called()
        self.assertTrue(engine.manual_lock_hold['active'])
        engine.set_manual_lock_hold(False, .30, .70, .12)
        self.assertTrue(engine.hil_enabled)
        self.assertFalse(engine.manual_lock_hold['active'])
        self.assertTrue(engine.manual_lock_hold['release_pending'])
        time.sleep(1.1)
        self.assertIsNone(engine.manual_lock_hold)
        self.assertEqual(engine.feature_roi_pending, (154, 307, 77, 58))
        self.assertEqual(engine.aim_mode, 'center')

    def test_center_selected_commits_stranded_manual_hold_and_enables(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.manual_lock_hold = {
            'active': True, 'x': .25, 'y': .75,
            'box_fraction': .12, 'started_monotonic': time.monotonic()}
        engine.manual_lock_hold_generation = 3
        with patch.object(engine, 'set_feature_point') as set_point, \
                patch.object(engine, 'request_hil_enable') as enable:
            engine.center_selected_and_enable()
        self.assertIsNone(engine.manual_lock_hold)
        self.assertEqual(engine.manual_lock_hold_generation, 4)
        set_point.assert_called_once_with(.25, .75, .12)
        enable.assert_called_once_with()

    def test_rate_capped_center_step_is_not_zeroed_by_deadband_twice(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_correction_deadband = .02
        engine.hil_target_rate = None
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        # A valid capped correction step can be smaller than the full-error
        # deadband. The raw error was already admitted by the damped controller;
        # the outer loop must forward this finite step rather than snap to zero.
        commanded = engine._apply_outer_loop((180.0019, .0188), marker)
        self.assertAlmostEqual(commanded[0], 180.0019, places=6)
        self.assertAlmostEqual(commanded[1], .0188, places=6)

    def test_rate_limited_optical_target_accumulates_through_backlash(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = .08
        engine.hil_dispatch_rate_hz = 4
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        first = engine._rate_limited_optical_target(marker, .5, 0.0)
        engine.hil_current_target = {
            'azimuth_degrees': first[0], 'elevation_degrees': first[1]}
        second = engine._rate_limited_optical_target(marker, .5, 0.0)
        self.assertGreater(first[0], 180.0)
        self.assertGreater(second[0], first[0])
        self.assertLessEqual(first[0] - 180.0, .020001)
        self.assertLessEqual(second[0] - first[0], .020001)
        self.assertAlmostEqual(first[1], 0.0, places=6)
        self.assertAlmostEqual(second[1], 0.0, places=6)

    def test_rate_limited_target_accumulates_despite_stale_engaged_flag(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = .08
        engine.hil_dispatch_rate_hz = 4
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        engine.hil_current_target = {
            'azimuth_degrees': 180.10, 'elevation_degrees': 0.10}
        engine.hil_backlash_state['azimuth']['engaged'] = True
        engine.hil_backlash_state['elevation']['engaged'] = True

        target = engine._rate_limited_optical_target(marker, .5, .5)

        # An old engaged flag cannot suppress accumulation when the current
        # correction has not produced fresh encoder movement.
        component = .02 / math.sqrt(2)
        self.assertGreater(target[0], 180.10)
        self.assertGreater(target[1], .10)
        self.assertLessEqual(target[0] - 180.10, component + 1e-6)
        self.assertLessEqual(target[1] - .10, component + 1e-6)

    def test_rate_limited_target_rebases_after_fresh_encoder_motion(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = .08
        engine.hil_dispatch_rate_hz = 4
        first_marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        engine.hil_current_target = {
            'azimuth_degrees': 180.10, 'elevation_degrees': 0.10}
        engine._rate_limited_optical_target(first_marker, .5, .5)
        moved_marker = {'azimuth_degrees': 180.01,
                        'elevation_degrees': -0.01}

        target = engine._rate_limited_optical_target(moved_marker, .5, .5)

        # Measurable motion on each encoder proves the current request is
        # moving hardware, so both targets immediately rebase from feedback.
        self.assertGreater(target[0], 180.01)
        self.assertGreater(target[1], -0.01)
        self.assertLessEqual(target[0] - 180.01, .02 / math.sqrt(2))
        self.assertLessEqual(target[1] + .01, .02 / math.sqrt(2))
        self.assertLess(target[0], 180.10)
        self.assertLess(target[1], .10)

    def test_stationary_vector_preserves_only_bounded_forward_waypoint(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = .08
        engine.motion_coordination = 'vector'
        for error, feedback_age, expected in [(100., .1, .01), (10., .1, 0.),
                                                (100., 1., 0.)]:
            marker = {'azimuth_degrees': 359.99, 'elevation_degrees': 5.,
                      'age_seconds': feedback_age}
            engine.hil_backlash_state['azimuth']['finite_target_marker_degrees'] = 359.98
            engine.hil_motion_profile_direction = (1., 0.)
            engine.hil_motion_profile_last_update = 10.
            engine.hil_motion_profile_speed_deg_s = .08
            engine.hil_current_target = {'azimuth_degrees': 0., 'elevation_degrees': 5.}
            with patch('tools.vision_dashboard.time.monotonic', return_value=10.25):
                az, el = engine._rate_limited_optical_target(marker, 1., 0., pixel_error=error)
            self.assertAlmostEqual(engine.hil_motion_profile_state['carried_waypoint_degrees'], expected)
            self.assertAlmostEqual(az, .01 + expected)
            self.assertEqual(el, 5.)

    def test_final_return_uses_fresh_encoders_even_after_camera_lock_loss(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        controller = engine.hil_controller = MagicMock()
        status = {'connection': 'live', 'feedback_live': True, 'positions': {
            'Azimuth': {'reference_degrees': 180.}, 'Elevation': {'reference_degrees': 0.}}}
        controller.status.return_value = status
        with patch.object(engine, '_stable_feature_sample', side_effect=AssertionError):
            engine._return_to_probe_start_rate((180., 0.), (10., 10.), 5, sample_after_return=False)
            status['feedback_live'] = False
            with self.assertRaisesRegex(ConnectionError, 'stale'):
                engine._return_to_probe_start_rate((180., 0.), (10., 10.), 5, sample_after_return=False)
        controller.slew_rate.assert_not_called()

    def test_approach_taper_reduces_finite_target_step_near_center(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = .08
        engine.hil_dispatch_rate_hz = 4
        engine.set_hil_approach_taper(True, 100, .10, 1.0)
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}

        starting_scale = engine._approach_taper_scale(
            100, .5, 0.0, now=10.0)
        far_scale = engine._approach_taper_scale(
            100, .5, 0.0, now=11.0)
        near_scale = engine._approach_taper_scale(
            10, .5, 0.0, now=11.25)
        far = engine._rate_limited_optical_target(
            marker, .5, 0.0, far_scale)
        near = engine._rate_limited_optical_target(
            marker, .5, 0.0, near_scale)

        self.assertAlmostEqual(starting_scale, .10, places=6)
        self.assertAlmostEqual(far_scale, 1.0, places=6)
        self.assertAlmostEqual(near_scale, .19, places=6)
        self.assertGreater(far[0], 180.0)
        self.assertGreater(near[0], 180.0)
        self.assertLess(near[0] - 180, far[0] - 180)

    def test_reapplying_active_slew_ceiling_keeps_the_pending_target(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_hil_max_tracking_slew(2.908309)
        engine.hil_enabled = True
        engine.hil_controller = MagicMock()
        target = engine.hil_current_target = {'azimuth_degrees': 180., 'elevation_degrees': .05}
        engine.set_hil_max_tracking_slew(2.908309)
        engine.hil_controller.freeze.assert_not_called()
        self.assertIs(engine.hil_current_target, target)
        engine.set_hil_max_tracking_slew(.0753)
        engine.hil_controller.freeze.assert_called_once()

    def test_high_tracking_rate_is_ceiling_not_one_cycle_position_step(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_max_tracking_slew_deg_s = 1.010633
        engine.hil_dispatch_rate_hz = 4
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}

        target = engine._rate_limited_optical_target(marker, 1.0, 0.0)

        # Native level 7 permits about .253 degrees in one 4 Hz period. Fast
        # approach is allowed, but the first correction remains below that
        # blind full-ceiling step and then becomes pixel-bounded in live use.
        self.assertGreater(target[0] - 180.0, .0753 / 4)
        self.assertLess(target[0] - 180.0, 1.010633 / 4)
        self.assertEqual(engine.hil_motion_profile_state['phase'], 'accelerating')
        self.assertAlmostEqual(
            engine.hil_motion_profile_state['requested_ceiling_deg_s'],
            1.010633)

    def test_field_guard_limits_high_rate_step_in_image_coordinates(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration.update({
            'valid': True,
            'matrix_px_per_degree': [[1000.0, 0.0], [0.0, 1000.0]],
            'inverse_degrees_per_pixel': [[.001, 0.0], [0.0, .001]],
        })
        engine.hil_max_tracking_slew_deg_s = 2.908309
        engine.hil_motion_profile_speed_deg_s = 2.0
        engine.hil_motion_profile_direction = (1.0, 0.0)
        engine.hil_motion_profile_last_update = 99.75
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}

        with patch('tools.vision_dashboard.time.monotonic', return_value=100.0):
            target = engine._rate_limited_optical_target(
                marker, 2.0, 0.0, pixel_error=200.0)

        # 35% of the remaining 200-pixel error is 70 pixels. Rate 9 remains
        # available on later cycles, but this dispatch cannot consume more.
        self.assertAlmostEqual(target[0], 180.07, places=6)
        self.assertTrue(engine.hil_field_guard_state['limited'])
        self.assertAlmostEqual(
            engine.hil_field_guard_state['predicted_step_pixels'], 70.0)

    def test_approach_taper_settings_require_tracking_off(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_enabled = True
        with self.assertRaisesRegex(ValueError, 'Stop tracking'):
            engine.set_hil_approach_taper(True, 100, .1, 1.5)
        engine.hil_enabled = False
        with self.assertRaises(ValueError):
            engine.set_hil_approach_taper(True, 5, .1, 1.5)

    def test_vector_capture_brake_resets_ramp_and_retains_backlash(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.hil_controller = MagicMock()
        engine.hil_motion_profile_speed_deg_s = .24
        engine.hil_backlash_state['elevation']['slack_fraction'] = .35
        marker = {'azimuth_degrees': 30., 'elevation_degrees': 5.}
        self.assertIsNone(engine._apply_shared_dynamic_tracking(marker, 2., .001, .001, 10.))
        engine.hil_controller.freeze.assert_called_once()
        self.assertEqual(engine.hil_motion_profile_speed_deg_s, 0.)
        self.assertEqual(engine.hil_motion_profile_state['effective_speed_deg_s'], 0.)
        self.assertEqual(engine.hil_backlash_state['elevation']['slack_fraction'], .35)

    def test_full_resolution_template_refines_large_diagonal_move(self):
        rng = np.random.RandomState(18)
        before = cv2.GaussianBlur(rng.randint(0, 256, (960, 1280), dtype=np.uint8), (13, 13), 3)
        tracker = create_feature_tracker('TEMPLATE', True)
        self.assertTrue(tracker.init(before, (424, 400, 154, 115)))
        found, box = tracker.update(np.roll(before, (107, -129), axis=(0, 1)))
        self.assertTrue(found)
        self.assertEqual(box, (295, 507, 154, 115))

    def test_closeout_capture_brake_suppresses_only_close_axis(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')

        corrections, priority_errors, capture_started = engine._apply_closeout_capture_brake(
            100, .08, .01, .04, .005)

        self.assertAlmostEqual(corrections[0], .04)
        self.assertEqual(corrections[1], 0.0)
        self.assertAlmostEqual(priority_errors[0], .08)
        self.assertEqual(priority_errors[1], 0.0)
        self.assertEqual(engine.hil_closeout_axis_latched, [False, True])
        self.assertTrue(capture_started)

    def test_closeout_capture_brake_uses_release_hysteresis(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine._apply_closeout_capture_brake(15, .08, 0.0, .04, 0.0)

        held, _errors, held_started = engine._apply_closeout_capture_brake(
            25, .08, 0.0, .04, 0.0)
        released, _errors, released_started = engine._apply_closeout_capture_brake(
            35, .08, 0.0, .04, 0.0)

        self.assertEqual(held[0], 0.0)
        self.assertAlmostEqual(released[0], .04)
        self.assertFalse(engine.hil_closeout_axis_latched[0])
        self.assertFalse(held_started)
        self.assertFalse(released_started)

    def test_dynamic_tracking_profile_round_trip_persists_complete_menu(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {'TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR': directory}):
            engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
            engine.hil_controller = MagicMock()
            engine.hil_controller.envelope = 2.5
            engine.set_hil_control_strategy('custom', .2, .4, .12, .03)
            engine.set_hil_approach_taper(True, 90, .2, 1.2, .5, .3)
            engine.set_hil_axis_priority(True, 1.25, .10)
            engine.set_motion_coordination('independent')
            engine.set_hil_max_tracking_slew(.272472)
            engine.set_vibration_filter(True, 4.5)
            engine.set_hil_loss_behavior('return-last-lock', 1)
            engine.hil_envelope_degrees = 2.5
            measured_mapping = {
                'valid': True, 'status': 'loaded',
                'inverse_degrees_per_pixel': [[.01, .002], [-.003, .02]],
                'matrix_px_per_degree': [[97.1, -9.7], [14.6, 48.5]],
            }
            engine.orientation_calibration = copy.deepcopy(measured_mapping)
            engine.save_dynamic_tracking_profile('Gentle test')

            self.assertTrue(engine.dynamic_tracking_profile_path.exists())
            engine.hil_control_preset = 'off'
            engine.hil_max_tracking_slew_deg_s = .01
            engine.load_dynamic_tracking_profile('Gentle test')

            self.assertEqual(engine.active_dynamic_tracking_profile, 'Gentle test')
            self.assertEqual(engine.hil_control_preset, 'custom')
            self.assertAlmostEqual(engine.hil_proportional_lead, .4)
            self.assertAlmostEqual(engine.hil_max_tracking_slew_deg_s, .272472)
            self.assertTrue(engine.hil_dominant_axis_priority_enabled)
            self.assertAlmostEqual(engine.hil_dominant_axis_ratio, 1.25)
            self.assertAlmostEqual(engine.hil_secondary_axis_scale, .10)
            self.assertAlmostEqual(engine.vibration_threshold_px, 4.5)
            self.assertEqual(engine.hil_loss_mode, 'return-last-lock')
            engine.hil_controller.set_travel_envelope.assert_called_with(True, 2.5)
            self.assertEqual(engine.orientation_calibration, measured_mapping)

            restored = VisionDashboardEngine(source='synthetic', ui_mode='live')
            self.assertIn('Gentle test', restored.dynamic_tracking_profiles)
            self.assertEqual(restored.active_dynamic_tracking_profile,
                             'Gentle test')
            restored.hil_controller = MagicMock()
            restored.hil_controller.envelope = 2.5
            restored._restore_active_dynamic_tracking_profile()
            self.assertEqual(restored.hil_control_preset, 'custom')
            self.assertAlmostEqual(restored.hil_proportional_lead, .4)
            self.assertTrue(restored.hil_dominant_axis_priority_enabled)
            self.assertEqual(restored.motion_coordination, 'independent')
            self.assertEqual(restored.vector_path, 'observed-arc')
            del restored.dynamic_tracking_profiles['Gentle test']['vector_path']
            del restored.dynamic_tracking_profiles['Gentle test']['motion_coordination']
            restored._restore_active_dynamic_tracking_profile()
            self.assertEqual(restored.motion_coordination, 'vector')
            self.assertEqual(restored.vector_path, 'straight')
            restored.load_dynamic_tracking_profile('Gentle test')
            self.assertEqual(restored.motion_coordination, 'independent')

    def test_live_backlash_takeup_tracks_direction_and_encoder_onset(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration['backlash_seed'] = {
            'azimuth': {'positive_degrees': .16,
                        'negative_degrees': .20, 'source': 'test'},
            'elevation': {'positive_degrees': .21,
                          'negative_degrees': .22, 'source': 'test'}}
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        adjusted = engine._apply_live_backlash_takeup(marker, .01, 0.0)
        self.assertGreater(adjusted[0], .01)
        self.assertLessEqual(adjusted[0], .03)
        self.assertFalse(engine.hil_backlash_state['azimuth']['engaged'])
        engine.orientation_calibration['matrix_px_per_degree'] = [
            [100.0, 0.0], [0.0, 100.0]]
        for sample_index in range(3):
            engine.frame_motion_state = {
                'available': True, 'shift_px': [1.2, 0.0],
                'response': .8, 'monotonic': 10.0 + sample_index}
            marker['azimuth_degrees'] += .003
            adjusted = engine._apply_live_backlash_takeup(
                marker, .01, 0.0)
        state = engine.hil_backlash_state['azimuth']
        self.assertTrue(state['engaged'])
        self.assertEqual(state['engagement_confidence'], 'optically-confirmed')
        self.assertAlmostEqual(adjusted[0], .01, places=6)
        reversed_delta = engine._apply_live_backlash_takeup(
            marker, -.01, 0.0)
        self.assertGreater(reversed_delta[0], -.04)
        self.assertLess(reversed_delta[0], -.01)
        self.assertEqual(engine.hil_backlash_state['azimuth']['direction'], -1)

    def test_partial_backlash_phase_is_retained_across_reversal(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration['backlash_seed'] = {
            'azimuth': {'positive_degrees': .16,
                        'negative_degrees': .20, 'source': 'test'}}
        marker = {'azimuth_degrees': 180.0, 'elevation_degrees': 0.0}
        engine._apply_live_backlash_takeup(marker, .01, 0.0)
        engine.hil_current_target = {
            'azimuth_degrees': 180.08, 'elevation_degrees': 0.0}
        engine._apply_live_backlash_takeup(marker, .01, 0.0)
        state = engine.hil_backlash_state['azimuth']
        # Command history contributes to the estimate but cannot consume the
        # whole band without encoder or optical evidence.
        self.assertAlmostEqual(state['slack_fraction'], .125, places=6)
        reversed_delta = engine._apply_live_backlash_takeup(
            marker, -.01, 0.0)
        self.assertGreater(reversed_delta[0], -.04)
        self.assertLess(reversed_delta[0], -.01)
        self.assertAlmostEqual(
            engine.hil_backlash_state['azimuth']['slack_fraction'], .125,
            places=6)

    def test_manual_jog_orientation_reverses_only_selected_human_axis(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.hil_controller = MagicMock()
        engine.set_manual_jog_orientation(True, False)
        engine.manual_jog('azimuth', 1, 5, gesture_id='az')
        engine.manual_jog('elevation', 1, 5, gesture_id='el')
        calls = engine.hil_controller.manual_jog.call_args_list
        self.assertEqual(calls[0][0][1], -1)
        self.assertEqual(calls[1][0][1], 1)

    def test_profile_history_retains_and_loads_timestamped_snapshot(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
                os.environ,
                {'TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR': directory}):
            engine = VisionDashboardEngine(source='synthetic')
            calibration = {
                'valid': True,
                'inverse_degrees_per_pixel': [[.01, 0], [0, .02]],
                'axis_measurements': {
                    'azimuth': {'valid': True},
                    'elevation': {'valid': True}}}
            engine._save_orientation_profile(calibration)
            self.assertEqual(len(engine.orientation_profile_history), 1)
            saved = engine.orientation_profile_history[0][
                'saved_utc_epoch_s']
            engine.orientation_calibration = {'valid': False}
            engine.load_orientation_profile_snapshot(saved)
            self.assertTrue(engine.orientation_calibration['valid'])
            self.assertEqual(
                engine.orientation_calibration['loaded_history_utc_epoch_s'],
                saved)

    def test_advanced_fine_tune_is_distinct_thread_operation(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_controller.status.return_value = {'connection': 'live'}
        engine.last_selected = {'x': 100, 'y': 100,
                                'bbox': [80, 80, 40, 40]}
        candidate = {'valid': True, 'vector_px': [11.0, 1.0]}
        engine.orientation_calibration = {
            'valid': True,
            'axis_measurements': {
                'azimuth': {
                    'valid': True, 'vector_px': [10.0, 1.0],
                    'last_verification': {
                        'classification': 'close',
                        'candidate_measurement': candidate}},
                'elevation': {'valid': True, 'vector_px': [1.0, 10.0]}}}
        with patch('tools.vision_dashboard.threading.Thread') as thread:
            engine.start_orientation_learning(
                .05, 5, True, axes=['azimuth'], fine_tune=True,
                advanced_fine_tune=True)
        self.assertEqual(
            engine.orientation_calibration['operation'],
            'advanced-fine-tune')
        self.assertTrue(thread.call_args[1]['args'][-2])

    def test_initial_slow_trajectory_regresses_pixel_drift_to_mount_rate(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration = {
            'valid': True,
            'inverse_degrees_per_pixel': [[.01, 0], [0, .01]]}
        engine.hil_initial_trajectory_enabled = True
        engine.hil_initial_trajectory_window = 2.0
        for index in range(21):
            timestamp = 100 + index * .1
            engine.feature_samples.append(
                (timestamp, 200 + 2 * (timestamp - 100),
                 150 - 1 * (timestamp - 100)))
        engine._update_initial_trajectory({'x': 204, 'y': 148}, 102.0)
        trajectory = engine.hil_initial_trajectory
        self.assertTrue(trajectory['valid'])
        self.assertAlmostEqual(
            trajectory['mount_rate']['azimuth_deg_s'], -.02, places=3)
        self.assertAlmostEqual(
            trajectory['mount_rate']['elevation_deg_s'], .01, places=3)

    def test_outer_loop_presets_and_envelope_clamp(self):
        engine = VisionDashboardEngine(source='synthetic', hil_envelope_degrees=5)
        engine.set_hil_control_strategy('balanced')
        engine.hil_target_rate = {'azimuth_deg_s': 5, 'elevation_deg_s': 5}
        command = engine._apply_outer_loop((184.5, 4.5), {
            'azimuth_degrees': 180, 'elevation_degrees': 0})
        self.assertLessEqual(abs((command[0] - 180 + 180) % 360 - 180), 4.75)
        self.assertLessEqual(abs(command[1]), 4.75)
        with self.assertRaises(ValueError):
            engine.set_hil_control_strategy('custom', 2, .2)
        engine.set_hil_control_strategy('custom', 0, 0, 0, .1)
        correction = engine._damped_mount_correction(.05, .05, time.monotonic())
        held = engine._apply_outer_loop((180 + correction[0], correction[1]), {
            'azimuth_degrees': 180, 'elevation_degrees': 0})
        self.assertAlmostEqual(held[0], 180)
        self.assertAlmostEqual(held[1], 0)

    def test_balanced_pd_response_reduces_correction_and_brakes_closing_error(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_hil_control_strategy('balanced')
        first = engine._damped_mount_correction(.20, -.10, 10.0)
        second = engine._damped_mount_correction(.10, -.05, 10.25)
        self.assertGreater(first[0], 0)
        self.assertLess(first[1], 0)
        self.assertGreaterEqual(second[0], 0)
        self.assertLess(second[0], first[0])
        self.assertLessEqual(abs(second[1]), abs(first[1]))

    def test_vector_waypoints_converge_on_shallow_diagonal_with_both_axes(self):
        engine = VisionDashboardEngine(source='synthetic')
        self.assertEqual(engine.motion_coordination, 'vector')
        engine.hil_controller = MagicMock()
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 0.}
        # Model engaged gears and an ideal mount that reaches each waypoint.
        for name in ('azimuth', 'elevation'):
            engine.hil_backlash_state[name].update(direction=1, confirmed_direction=1)
        for tick in range(200):
            az = 180.4 - marker['azimuth_degrees']
            el = .04 - marker['elevation_degrees']
            distance_px = 500 * math.hypot(az, el)
            now = 10. + tick * .25
            with patch('tools.vision_dashboard.time.monotonic', return_value=now):
                target = engine._apply_shared_dynamic_tracking(marker, distance_px, az, el, now)
            if target is None:
                break
            az_step = target[0] - marker['azimuth_degrees']
            el_step = target[1] - marker['elevation_degrees']
            self.assertGreater(az_step, 0)
            self.assertAlmostEqual(el_step, az_step / 10, places=9)
            marker.update(azimuth_degrees=target[0], elevation_degrees=target[1])
            engine.hil_current_target = marker.copy()
        self.assertLessEqual(distance_px, engine.hil_closeout_capture_px)
        self.assertEqual(engine.hil_closeout_axis_latched, [True, True])

    def test_vector_and_legacy_choose_different_small_axis_response(self):
        engine = VisionDashboardEngine(source='synthetic')
        az, el = engine._damped_mount_correction(-.20, .01, 1.)
        self.assertAlmostEqual(el / az, -.05)
        engine.set_motion_coordination('independent')
        self.assertEqual(engine._damped_mount_correction(-.20, .01, 2.)[1], 0.)
        self.assertEqual(engine._dynamic_tracking_settings()['motion_coordination'], 'independent')
        with self.assertRaises(ValueError):
            engine.set_motion_coordination('typo')

    def test_large_field_search_recovers_mount_shift_at_slow_frame_cadence(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live', width=1280, height=960)
        engine.hil_enabled = True
        engine.hil_controller = MagicMock()
        engine.feature_algorithm = 'TEMPLATE'
        engine.tracking_mode = 'feature-roi'
        engine.hil_last_submit = 11.4
        image = np.random.RandomState(33).randint(0, 255, (960, 1280)).astype(np.uint8)
        bbox = (820, 370, 154, 116)
        x, y, w, h = bbox
        engine.feature_reference_patch = image[y:y+h, x:x+w].copy()
        engine.feature_selected_id = 1
        feature = engine._feature_detection(bbox)
        with engine.frame_ready, patch('tools.vision_dashboard.threading.Timer'), patch(
                'tools.vision_dashboard.time.monotonic', return_value=12.1):
            for t in (10., 10.7, 11.4):
                engine._resolve_optical_lock(engine._filter_selected(feature, t, image), t)
            engine._resolve_optical_lock(None, 12.1)
            self.assertAlmostEqual(engine._optical_recovery_seconds(), 4.2)
            self.assertEqual(engine.hil_coast_seconds, .25)
            moved = np.roll(image, (-88, 112), axis=(0, 1))
            self.assertIsNone(engine._attempt_feature_reacquisition(moved, moved))
            result = engine._attempt_feature_reacquisition(moved, moved)
            self.assertIsNotNone(result)
            self.assertEqual(result['bbox'], [932, 282, w, h])
            self.assertIsNotNone(engine._resolve_optical_lock(result, 12.8))

    def test_histogram_statistics_match_pixel_reductions(self):
        rng = np.random.RandomState(31)
        for gray in (np.array([[0, 255]], dtype=np.uint8), np.full((50, 30), 248, np.uint8),
                     rng.randint(0, 256, (121, 203)).astype(np.uint8)[:, ::2]):
            stats = VisionDashboardEngine._image_statistics(gray)
            self.assertEqual(stats['median'], float(np.median(gray)))
            self.assertEqual(stats['mean'], round(float(gray.mean()), 3))
            self.assertEqual(stats['stddev'], round(float(gray.std()), 3))
            self.assertEqual((stats['minimum'], stats['maximum']), (gray.min(), gray.max()))
            self.assertEqual(stats['dark_percent'], round(100. * np.count_nonzero(gray <= 7) / gray.size, 4))
            self.assertEqual(stats['saturated_percent'], round(100. * np.count_nonzero(gray >= 248) / gray.size, 4))
            self.assertEqual(stats['histogram_16_bins'], np.histogram(gray, bins=16, range=(0, 256))[0].tolist())
            self.assertAlmostEqual(float(cv2.meanStdDev(cv2.Laplacian(gray, cv2.CV_16S))[1][0, 0]**2),
                                   cv2.Laplacian(gray, cv2.CV_64F).var(), places=7)

    def test_precision_finishes_approach_inside_ring_before_holding(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_precision_track(True, 3., False)
        for i, (x, correcting) in enumerate([(6., True), (2.8, True), (1.4, False),
                                               (2.9, False), (3.1, True)]):
            for j in range(3):
                delta = engine._precision_error(x, 0., 10. + (i * 3 + j) * .1)
            self.assertEqual(delta, (x, 0.) if correcting else (0., 0.))

    def test_precision_radius_and_finite_target_adjustment(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.set_precision_track(True, 3., False)
        apply = engine._apply_closeout_capture_brake
        apply(2.9, .01, .01, .01, .01)
        corrections, _, _ = apply(3.2, .01, .01, .01, .01)
        self.assertEqual(corrections, (.01, .01))
        from unittest.mock import Mock
        engine.hil_controller = Mock()
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 0.}
        engine._rate_limited_optical_target(marker, 0., -.05)
        engine.hil_current_target = dict(azimuth_degrees=180., elevation_degrees=-.05)
        engine._rate_limited_optical_target(marker, 0., -.0499)
        engine.hil_controller.freeze.assert_not_called()
        engine._rate_limited_optical_target(marker, 0., .05)
        engine.hil_controller.freeze.assert_called_once()

    def test_precision_dispatch_uses_calibrated_distance_for_slow_goto(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': True, 'armed': True, 'local_reference_set': True,
            'positions': {'Azimuth': {'reference_degrees': 180., 'age_seconds': .1},
                          'Elevation': {'reference_degrees': 0., 'age_seconds': .1}}}
        engine.orientation_calibration = {
            'valid': True, 'inverse_degrees_per_pixel': [[.001, 0.], [0., .001]]}
        engine.set_precision_track(True, 3., False)
        # Isolate the dispatch decision from the separate three-frame jitter filter.
        for i, (offset, slow) in enumerate([(185, False), (43, False), (11, True),
                                             (17, True), (19, False), (14, False), (10, True)]):
            with patch.object(engine, '_precision_error', side_effect=lambda x, y, now: (x, y)), \
                    patch('tools.vision_dashboard.time.monotonic', return_value=10. + i):
                engine._hil_update({'x': 320 + offset, 'y': 240}, 640, 480)
            self.assertEqual(engine.hil_controller.submit.call_args[1]['slow'], slow)
        engine.set_precision_track(False, 3., False)
        with patch('tools.vision_dashboard.time.monotonic', return_value=18.):
            engine._hil_update({'x': 505, 'y': 240}, 640, 480)
        self.assertFalse(engine.hil_controller.submit.call_args[1]['slow'])

    def test_precision_stationary_axis_uses_fresh_feedback_and_bounds_final_offset(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        marker = dict(azimuth_degrees=180., elevation_degrees=0., reply_times=[0., 0.])
        engine.orientation_calibration['matrix_px_per_degree'] = [[650., 0.], [0., 1200.]]
        errors = (.03, -.05)
        correction = (.012, -.02)
        for i in range(33):
            now = i / 4.
            marker.update(azimuth_degrees=180. + i * .002, reply_times=[now, now])
            engine.hil_current_target = dict(azimuth_degrees=180.015 + i * .002, elevation_degrees=-.02)
            out = engine._precision_stationary_axes(marker, errors, correction, now)
            self.assertAlmostEqual(out[0], correction[0])
            self.assertGreaterEqual(out[1], errors[1])
        self.assertAlmostEqual(out[1], errors[1])
        engine.hil_current_target['elevation_degrees'] = errors[1]
        for i in range(33, 80):
            now = i / 4.
            marker.update(azimuth_degrees=180. + i * .002, reply_times=[now, now])
            out = engine._precision_stationary_axes(marker, errors, correction, now)
        self.assertAlmostEqual(out[1], errors[1] - .020)
        marker['elevation_degrees'] -= .002
        self.assertEqual(engine._precision_stationary_axes(marker, errors, correction, now), list(correction))
        for i in range(1, 33):
            self.assertEqual(engine._precision_stationary_axes(marker, errors, correction, now+i/4.), list(correction))
        self.assertFalse(engine.precision_progress)

    def test_engaged_encoder_motion_needs_optical_progress(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration['matrix_px_per_degree'] = [[1000., 0.], [0., 1000.]]
        engine.hil_backlash_state['azimuth']['confirmed_direction'] = 1
        marker = dict(azimuth_degrees=180., elevation_degrees=0.)
        for i in range(32):
            now = .25 * i
            marker.update(azimuth_degrees=180. + .0015 * i, reply_times=[now, now])
            engine.hil_current_target = dict(azimuth_degrees=marker['azimuth_degrees'] + .005,
                                             elevation_degrees=0.)
            out = engine._precision_stationary_axes(marker, (.006, 0.), (.0024, 0.), now)
        self.assertGreater(out[0], .006)
        self.assertEqual(engine.precision_progress['azimuth']['stationary_seconds'], 0.)
        out = engine._precision_stationary_axes(marker, (.002, 0.), (.0008, 0.), now)
        self.assertEqual(out, [.0008, 0.])

    def test_precision_centers_static_feature_with_finite_motor_stopping_offset(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live', width=640, height=480)
        engine.hil_enabled = True
        engine.hil_controller = MagicMock()
        engine.set_precision_track(True, 3., False)
        engine.orientation_calibration = {'valid': True,
            'matrix_px_per_degree': [[-1000., 0.], [0., -1000.]],
            'inverse_degrees_per_pixel': [[-.001, 0.], [0., -.001]]}
        az, el = 180., 0.
        # This simulated mount stops 0.020 degrees short of a finite destination.
        # Encoder replies continue even while the axes are stationary.
        for frame in range(600):
            x = 320. + (180.035 - az) * 1000.
            y = 240. + (.050 - el) * 1000.
            engine.hil_controller.status.return_value = {
                'connection': 'live', 'feedback_live': True, 'armed': True, 'local_reference_set': True,
                'positions': {'Azimuth': {'reference_degrees': az, 'age_seconds': .05},
                              'Elevation': {'reference_degrees': el, 'age_seconds': .05}}}
            with patch('tools.vision_dashboard.time.monotonic', return_value=10. + frame * .25):
                engine._hil_update({'x': x, 'y': y}, 640, 480)
            if engine.hil_controller.submit.called:
                dest = engine.hil_controller.submit.call_args[0]
                def travel(gap):
                    return math.copysign(min(.005, max(0., abs(gap) - .020)), gap)
                az += travel(dest[0] - az)
                el += travel(dest[1] - el)
                engine.hil_controller.submit.reset_mock()
            if frame >= 590:
                self.assertLessEqual(math.hypot(x - 320., y - 240.), 3.)

    def test_precision_takeup_extends_only_on_new_feedback_and_stays_bounded(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.set_precision_track(True, 3., False)
        engine.hil_current_target = dict(azimuth_degrees=180., elevation_degrees=-.01)
        marker = dict(azimuth_degrees=180., elevation_degrees=0., age_seconds=.1)
        engine.orientation_calibration['matrix_px_per_degree'] = [[100., 0.], [0., 100.]]
        amounts = []
        for i in range(125):
            engine.frame_motion_state = {'available': True, 'monotonic': i, 'shift_px': [0., -4.]}
            marker['reply_times'] = [i * .25, i * .25]
            amounts.append(abs(engine._apply_live_backlash_takeup(marker, 0., -.01)[1]))
        self.assertGreater(amounts[-1], amounts[0] + .02)
        self.assertLessEqual(max(amounts), .210001)
        repeated = engine._apply_live_backlash_takeup(marker, 0., -.01)[1]
        self.assertAlmostEqual(abs(repeated), amounts[-1])

    def test_precision_takeup_uses_selected_ceiling_only_after_stationary_replies(self):
        def reach(ceiling):
            engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
            engine.set_precision_track(True, 3., False)
            engine.set_hil_max_tracking_slew(ceiling)
            engine.hil_current_target = dict(azimuth_degrees=180., elevation_degrees=-.01)
            marker = dict(azimuth_degrees=180., elevation_degrees=0., age_seconds=.1)
            samples = []
            for reply in (1., 1.25, 1.25):
                marker['reply_times'] = [reply, reply]
                samples.append(abs(engine._apply_live_backlash_takeup(marker, 0., -.01)[1]))
            return samples
        low, high = reach(.004234), reach(2.908309)
        self.assertEqual(low[0], high[0])
        self.assertGreater(high[1], low[1])
        self.assertLessEqual(high[1] - high[0], .020001)
        self.assertEqual(high[1], high[2])

    def test_precision_servo_follows_small_offset_and_ignores_post_move_shake(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.set_precision_track(True, 3., True)
        engine.hil_enabled = True
        engine.hil_last_submit = 9.9
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 0., 'age_seconds': 0.}
        for tick, x in enumerate((8., -8., 8.)):
            filtered = engine._precision_error(x, 0., 10 + tick * .1)
            self.assertEqual(filtered, (0., 0.))
        self.assertIn('shake', engine.precision_state)
        for tick in range(3):
            filtered = engine._precision_error(8., 0., 10.3 + tick * .1)
        self.assertEqual(filtered, (8., 0.))
        delta = engine._mount_delta_from_pixels(*filtered, 640, 480)
        target = engine._apply_shared_dynamic_tracking(marker, 8., *delta, 10.6)
        self.assertIsNotNone(target)
        for x in (2., -1., 1.):
            filtered = engine._precision_error(x, 0., 11.)
        self.assertEqual(filtered, (0., 0.))
        self.assertIsNone(engine._apply_shared_dynamic_tracking(marker, 0., 0., 0., 11.))
        engine.set_precision_track(True, 3., False)
        for i, x in enumerate((10., 18., 10.)):
            filtered = engine._precision_error(x, 0., 11.1+i*.1)
        self.assertEqual(filtered, (10., 0.))
        self.assertTrue(engine._dynamic_tracking_settings()['precision_track'])

    def test_drawn_heading_biases_only_vector_acquisition_and_expires(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.last_selected = engine._feature_detection((100, 100, 32, 32))
        engine.command({'action': 'set_heading_hint', 'dx': 0., 'dy': 25.})
        self.assertEqual(engine.heading_hint['dy'], 1.)
        self.assertFalse(engine.hil_enabled)
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 0.}
        target = engine._apply_shared_dynamic_tracking(marker, 100., .1, 0., 10.)
        self.assertLess(target[1], 0.)
        engine._apply_shared_dynamic_tracking(marker, 100., .1, 0., 11.)
        self.assertIsNone(engine.heading_hint)

    def test_vector_dispatch_catches_drift_and_coasts_only_for_configured_loss_window(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        engine.hil_display_span_degrees = 1.
        engine.hil_coast_seconds = .5
        engine.set_hil_max_tracking_slew(1.)
        engine.hil_controller.reset_mock()
        az = 180.
        waypoint = az
        errors = []
        px_per_degree = 320 / .9
        for tick in range(151):
            now = 10 + tick * .05
            az += max(-.05, min(.05, waypoint - az))
            error = (180.25 + tick * .05 * .12 - az) * px_per_degree
            errors.append(error)
            x = 570 if 90 <= tick < 97 else 320 + error
            candidate = engine._feature_detection((x - 20, 220, 40, 40))
            selected = engine._filter_selected(candidate, now)
            engine.hil_controller.status.return_value = {
                'connection': 'live', 'feedback_live': True, 'armed': True,
                'motion': 'target_sent', 'local_reference_set': True,
                'positions': {'Azimuth': {'reference_degrees': az, 'age_seconds': .05},
                              'Elevation': {'reference_degrees': 0., 'age_seconds': .05}}}
            with patch('tools.vision_dashboard.time.monotonic', return_value=now):
                with engine.frame_ready:
                    selected = engine._resolve_optical_lock(selected, now)
                status = engine._hil_update(selected, 640, 480)
            if 90 <= tick < 97:
                self.assertIsNone(selected)
                if tick == 94:
                    self.assertIn('Predictive coast', status['error'])
                    self.assertLessEqual(abs(waypoint - az), .12)
            if engine.hil_controller.submit.called:
                waypoint = engine.hil_controller.submit.call_args[0][0]
            engine.hil_controller.submit.reset_mock()
        self.assertGreater(errors[0], 80)
        self.assertLess(max(map(abs, errors[75:90])), engine.hil_closeout_capture_px)
        self.assertLess(abs(errors[-1]), engine.hil_closeout_capture_px)
        self.assertTrue(engine.hil_enabled)
        self.assertFalse(engine.optical_selection_expired)

    def test_static_precision_intercept_continues_finite_move_across_rejected_frames(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.set_hil_loss_behavior('predictive-coast', .75)
        engine.hil_enabled = True
        engine.set_precision_track(True, 3., False)
        engine.hil_controller.status.return_value = {
            'connection': 'live', 'feedback_live': True, 'armed': True,
            'motion': 'target_sent', 'local_reference_set': True,
            'positions': {'Azimuth': {'reference_degrees': 180., 'age_seconds': .04},
                          'Elevation': {'reference_degrees': 0., 'age_seconds': .04}}}
        engine.hil_display_span_degrees = .5
        detection = engine._feature_detection((405, 220, 40, 40))
        def frame(selected, now):
            with engine.frame_ready, patch('tools.vision_dashboard.time.monotonic', return_value=now):
                return engine._hil_update(engine._resolve_optical_lock(selected, now), 640, 480)
        with patch('tools.vision_dashboard.threading.Timer'):
            for now in (10., 10.08, 10.16):
                frame(detection, now)
            original = engine.hil_controller.submit.call_args
            self.assertFalse(original[1]['slow'])  # 105 px from center, still acquiring.
            self.assertIsNone(engine.hil_target_rate)
            samples = list(engine.precision_samples)
            engine.hil_controller.reset_mock()
            frame(None, 10.22)
            self.assertEqual(list(engine.precision_samples), samples)
            frame(None, 10.33)
            coast = engine.hil_controller.submit.call_args
            self.assertEqual(coast[0][:2], original[0][:2])
            self.assertEqual(coast[1]['slow'], original[1]['slow'])
            frame(None, 10.84)
            frame(detection, 10.86)
            engine.hil_controller.freeze.assert_not_called()
            frame(None, 11.62)
            engine.hil_controller.freeze.assert_called_once()
            self.assertTrue(engine.hil_enabled)
            self.assertFalse(engine.precision_samples)

    def test_slow_camera_can_recover_after_motor_coast_ends(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        detection = engine._feature_detection((100, 80, 32, 32))
        with engine.frame_ready, patch('tools.vision_dashboard.threading.Timer') as timers:
            engine._resolve_optical_lock(detection, 10.)
            engine._resolve_optical_lock(None, 10.16)
            motor_delay, stop_coast = timers.call_args_list[0][0]
            self.assertAlmostEqual(motor_delay, .09)
            stop_coast()
            engine.hil_controller.freeze.assert_called_once()
            for frame in (10.32, 10.48, 10.64):
                self.assertIsNone(engine._resolve_optical_lock(None, frame))
            self.assertEqual(engine._resolve_optical_lock(detection, 10.80), detection)
            self.assertTrue(engine.hil_enabled)
            self.assertFalse(engine.optical_selection_expired)
            stop_coast()
            engine.hil_controller.freeze.assert_called_once()

    def test_expired_lock_discards_even_a_perfect_late_match(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        detection = engine._feature_detection((100, 80, 32, 32))
        engine.feature_selected_id = 1
        engine.feature_reference_patch = np.ones((32, 32), np.uint8)
        with engine.frame_ready, patch('tools.vision_dashboard.threading.Timer') as timer:
            engine._resolve_optical_lock(detection, 10.)
            engine._resolve_optical_lock(None, 10.1)
            callback = timer.call_args[0][1]
            self.assertIsNone(engine._resolve_optical_lock(detection, 11.0))
            self.assertTrue(engine.snapshot()['target_reselection_required'])
            self.assertIsNone(engine.feature_reference_patch)
            self.assertIsNone(engine.feature_selected_id)
            self.assertIsNone(engine._resolve_optical_lock(detection, 11.))
            engine.set_feature_point(.5, .5)
            callback()  # An old callback cannot expire the user's new choice.
            self.assertEqual(engine._resolve_optical_lock(detection, 11.1), detection)
            self.assertFalse(engine.snapshot()['target_reselection_required'])

    def test_loss_timeout_stops_optical_output_when_no_more_frames_arrive(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_controller = MagicMock()
        engine.hil_enabled = True
        engine.feature_selected_id = 1
        with engine.frame_ready:
            engine._resolve_optical_lock(engine._feature_detection((10, 10, 20, 20)), time.monotonic())
            engine._resolve_optical_lock(None, time.monotonic())
            self.assertIsNotNone(engine.snapshot()['target_recovery'])
            self.assertTrue(engine.frame_ready.wait_for(lambda: engine.optical_selection_expired, timeout=2.))
        snapshot = engine.snapshot()
        self.assertIsNone(snapshot['target_recovery'])
        self.assertIsNone(snapshot['selected_track_id'])
        self.assertEqual(snapshot['state'], 'LOST')
        engine.hil_controller.pause.assert_called_once()
        engine.hil_controller.stop.assert_not_called()
        self.assertFalse(engine.hil_enabled)

    def test_threshold_selection_survives_missed_frame_limit_during_recovery_window(self):
        tracker = BrightObjectTracker(max_missed=1)
        gray = np.zeros((100, 140), np.uint8)
        cv2.circle(gray, (40, 50), 4, 255, -1)
        target_id = tracker.detect(gray)[0]['track_id']
        tracker.select(target_id)
        for _ in range(4):
            self.assertEqual(tracker.detect(np.zeros_like(gray), retain_selected=True), [])
        returned = tracker.detect(gray)
        self.assertEqual(returned[0]['track_id'], target_id)
        self.assertTrue(returned[0]['selected'])

    def test_static_feature_follows_mount_step_only_with_shifted_neighbors(self):
        before = np.random.RandomState(42).randint(0, 255, (480, 640)).astype(np.uint8)
        for dx, dy in ((10, -64), (62, 0), (40, 45)):
            for scene_moves in (True, False):
                engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
                engine.hil_enabled = True
                engine.hil_current_target = {'azimuth_degrees': 180, 'elevation_degrees': 0}
                engine.tracking_mode = 'feature-roi'
                x, y, w, h = 224, 205, 77, 58
                if scene_moves:
                    after = np.roll(before, (dy, dx), axis=(0, 1))
                else:
                    after = before.copy()
                    after[y + dy:y + dy + h, x + dx:x + dx + w] = before[y:y+h, x:x+w]
                obj = engine._feature_detection((x, y, w, h))
                engine._filter_selected(obj, 10., before)
                obj = engine._feature_detection((x + dx, y + dy, w, h))
                self.assertEqual(bool(engine._filter_selected(obj, 10.27, after)), scene_moves)
                if scene_moves:
                    self.assertEqual(engine.vector_image_rate, (0., 0.))

    def test_slow_full_resolution_lock_uses_only_matching_scene_frame_pair(self):
        before = np.random.RandomState(24).randint(0, 256, (960, 1280), dtype=np.uint8)
        after = np.roll(before, (20, 40), axis=(0, 1))
        for intervening in (False, True):
            engine = VisionDashboardEngine(source='synthetic', width=1280, height=960)
            engine.hil_enabled = True
            engine._update_frame_motion(before, 10.)
            engine._filter_selected(engine._feature_detection((400, 400, 50, 50)), 10.)
            if intervening:
                engine._update_frame_motion(before, 10.35)
            engine._update_frame_motion(after, 10.7)
            moved = engine._filter_selected(engine._feature_detection((440, 420, 50, 50)), 10.7)
            self.assertEqual(bool(moved), not intervening)

    def test_moving_centroid_passes_shake_filter_and_discards_remote_impostor(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_enabled = True
        def sample(x, tick):
            detection = engine._feature_detection((x - 20, 80, 40, 40))
            return engine._filter_selected(detection, 5 + tick * .1)
        self.assertEqual(sample(100, 0)['x'], 100)
        self.assertIsNone(sample(110, 1))
        for tick in range(2, 7):
            self.assertEqual(sample(100 + tick * 10, tick)['x'], 100 + tick * 10)
        for tick in (7, 8):
            self.assertIsNone(sample(440, tick))
        self.assertEqual(sample(190, 9)['x'], 190)
        engine._manual_target_changed('operator chose another point')
        self.assertEqual(sample(440, 10)['x'], 440)
        engine.frame_motion_state = {'available': True, 'response': .8,
                                     'shift_px': (-55., 0.), 'monotonic': 6.1,
                                     'previous_monotonic': 6.0}
        self.assertEqual(sample(385, 11)['x'], 385)

    def test_vector_speed_ignores_mount_motion_and_discounts_direction_on_turns(self):
        engine = VisionDashboardEngine(source='synthetic')
        marker = {'azimuth_degrees': 359.95, 'elevation_degrees': 5.}
        for tick in range(4):
            marker['azimuth_degrees'] = (359.95 + .1 * tick) % 360
            motion = engine._observe_vector_motion(marker, -.1 * tick, 0., 5 + .25 * tick)
        self.assertEqual(motion['speed_deg_s'], 0.)
        engine._reset_vector_observations()
        for tick, (az, el) in enumerate(((0., 0.), (.2, 0.), (.2, .2))):
            motion = engine._observe_vector_motion(marker, az, el, 10 + .25 * tick)
        self.assertAlmostEqual(motion['speed_deg_s'], .8)
        self.assertEqual(motion['state'], 'turning')
        self.assertEqual(motion['rate_deg_s'], (0., 0.))
        marker['age_seconds'] = 2.
        stale = engine._observe_vector_motion(marker, .4, .2, 10.75)
        self.assertEqual(stale['speed_deg_s'], 0.)
        self.assertIn('encoder', stale['state'])
        marker['age_seconds'] = .05
        self.assertEqual(engine._observe_vector_motion(marker, 2., 1., 20.)['speed_deg_s'], 0.)

    def test_firmware_only_keeps_optical_correction_without_adding_gear_takeup(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.command({'action': 'set_backlash_control', 'mode': 'firmware'})
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 5.}
        for sign in (1, -1, 1):
            step = (sign * .002, sign * -.004)
            self.assertEqual(engine._apply_live_backlash_takeup(marker, *step), step)
        self.assertEqual(engine._dynamic_tracking_settings()['backlash_control'], 'firmware')
        engine.hil_enabled = True
        with self.assertRaises(ValueError):
            engine.set_backlash_control('adaptive')
        with self.assertRaises(ValueError):
            engine.set_vector_path('straight')

    def test_vector_observer_uses_two_intervals_at_uneven_camera_cadence(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_hil_max_tracking_slew(1.)
        marker = {'azimuth_degrees': 120., 'elevation_degrees': 5.}
        for elapsed in (0., .46, 1.03, 1.49):
            motion = engine._observe_vector_motion(marker, .16 * elapsed, 0., 10 + elapsed)
        self.assertAlmostEqual(motion['rate_deg_s'][0], .16)
        self.assertEqual(motion['state'], 'moving')
        lost = engine._observe_vector_motion(marker, 1., 0., 14.)
        self.assertEqual(lost['speed_deg_s'], 0.)

    def test_arc_prediction_uses_held_out_sample_and_rejects_jump(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_hil_max_tracking_slew(2.)
        engine.hil_display_span_degrees = 1.
        samples = [(t, (359.8 + .4*t) % 360, 2. + .16*t*t)
                   for t in (0., .25, .5, .75, 1., 1.25)]
        rate = engine._observed_arc_rate(samples, .25, (.4, .36))
        self.assertAlmostEqual(rate[0], .4)
        self.assertAlmostEqual(rate[1], .44)
        samples[-1] = (1.25, .3, 3.)
        self.assertIsNone(engine._observed_arc_rate(samples, .25, (.4, .36)))

    def test_straight_acceleration_and_stale_encoders_do_not_qualify_as_arc(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.hil_display_span_degrees = 1.
        marker = {'azimuth_degrees': 54., 'elevation_degrees': 2.}
        for tick in range(12):
            t = tick * .25
            distance = .25 * t + .07 * t * t
            motion = engine._observe_vector_motion(marker, distance, .5 * distance, t)
            self.assertNotEqual(motion['state'], 'following arc')
        self.assertEqual(motion['state'], 'moving')
        marker['age_seconds'] = 2.
        self.assertEqual(engine._observe_vector_motion(marker, 1., .5, 3.)['rate_deg_s'], (0., 0.))
        self.assertFalse(engine.vector_mount_samples)

    def test_precision_hold_preserves_measured_motion_and_rejects_shake(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.set_precision_track(True, 3., True)
        engine.hil_display_span_degrees = 1.
        engine.hil_controller = MagicMock()
        for tick in range(8):
            marker = {'azimuth_degrees': 180. + tick * .02, 'elevation_degrees': 5.}
            engine._apply_shared_dynamic_tracking(marker, 0., 0., 0., 10 + .25*tick, (.001, 0.))
        self.assertAlmostEqual(engine.vector_observation['observed_rate_deg_s'][0], .08)
        engine.precision_state = 'holding through post-move shake'
        engine._apply_shared_dynamic_tracking(marker, 0., 0., 0., 12., (.03, -.04))
        self.assertEqual(engine.vector_observation['rate_deg_s'], (0., 0.))
        self.assertFalse(engine.vector_mount_samples)

    def test_live_vector_dispatch_turns_with_a_circular_camera_track(self):
        steps, arc_error, arc_residual, freezes = self._replay_circular_track('observed-arc')
        straight_steps, straight_error, straight_residual, _ = self._replay_circular_track('straight')
        self.assertGreaterEqual(len(steps), 12)
        self.assertGreater(steps[0][0], 0.)
        self.assertLess(steps[-1][0], 0.)
        self.assertEqual(freezes, 0)
        self.assertEqual(straight_steps, [])
        self.assertLess(arc_error, straight_error)
        self.assertLess(arc_residual, straight_residual)
        for index in range(1, len(steps)):
            before, after = steps[index - 1], steps[index]
            dot = sum(a*b for a, b in zip(before, after))
            self.assertGreater(dot / (math.hypot(*before) * math.hypot(*after)), math.cos(math.radians(30)))

    def _replay_circular_track(self, path):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live', width=640, height=480)
        engine.hil_controller = MagicMock()
        engine.set_hil_max_tracking_slew(1.)
        engine.set_vector_path(path)
        engine.hil_enabled = True
        engine.orientation_calibration = {
            'valid': True, 'matrix_px_per_degree': [[-1000., 0.], [0., -1000.]],
            'inverse_degrees_per_pixel': [[-.001, 0.], [0., -.001]]}
        az, el = 180., 0.
        arc_steps = []
        misses = []
        residuals = []
        for tick in range(24):
            phase = .15 * tick
            obj_az = 180.08 + .2 * math.sin(phase)
            obj_el = .2 * (1. - math.cos(phase))
            engine.hil_controller.status.return_value = {
                'connection': 'live', 'feedback_live': True, 'armed': True,
                'local_reference_set': True,
                'positions': {'Azimuth': {'reference_degrees': az, 'age_seconds': .03},
                              'Elevation': {'reference_degrees': el, 'age_seconds': .03}}}
            selected = {'x': 320. + 1000. * (obj_az - az),
                        'y': 240. + 1000. * (obj_el - el)}
            with patch('tools.vision_dashboard.time.monotonic', return_value=10. + .25 * tick):
                engine._hil_update(selected, 640, 480)
            submitted = engine.hil_controller.submit.call_args
            if engine.vector_observation['state'] == 'following arc':
                self.assertTrue(submitted.kwargs['coordinated'])
                next_az, next_el = submitted.args[:2]
                step = (next_az - az, next_el - el)
                arc_steps.append(step)
                # The actual waypoint should advance along this target's tangent.
                self.assertGreater(step[0]*math.cos(phase) + step[1]*math.sin(phase), 0.)
            if tick >= 6:
                residuals.append(math.hypot(selected['x'] - 320., selected['y'] - 240.))
                da, de = engine.vector_observation['rate_deg_s']
                future = phase + .15
                misses.append(1000. * math.hypot(
                    obj_az + .25 * da - (180.08 + .2 * math.sin(future)),
                    obj_el + .25 * de - .2 * (1. - math.cos(future))))
            if submitted:
                az, el = submitted.args[:2]  # Ideal encoder response to the last command.
            engine.hil_controller.submit.reset_mock()
        return arc_steps, np.mean(misses), np.mean(residuals), engine.hil_controller.freeze.call_count

    def test_vector_matches_drifting_target_inside_capture_radius(self):
        engine = VisionDashboardEngine(source='synthetic', width=640, height=480)
        engine.hil_display_span_degrees = 1.
        engine.hil_controller = MagicMock()
        engine.set_hil_max_tracking_slew(1.)
        marker = {'azimuth_degrees': 180., 'elevation_degrees': 0.}
        errors = []
        for tick in range(32):
            now = 20 + .25 * tick
            az_error = 180. + .04 * tick - marker['azimuth_degrees']
            px = engine._pixel_magnitude_from_mount_step(az_error, 0.)
            errors.append(px)
            with patch('tools.vision_dashboard.time.monotonic', return_value=now):
                waypoint = engine._apply_shared_dynamic_tracking(marker, px, az_error, 0., now)
            if waypoint:
                self.assertLessEqual(abs(waypoint[0] - marker['azimuth_degrees']), .25 + 1e-9)
                marker.update(azimuth_degrees=waypoint[0], elevation_degrees=waypoint[1])
                engine.hil_current_target = marker.copy()
        self.assertAlmostEqual(engine.vector_observation['rate_deg_s'][0], .16)
        self.assertLess(max(errors[-8:]), engine.hil_closeout_capture_px)
        self.assertFalse(any(engine.hil_closeout_axis_latched))

    def test_dominant_axis_priority_starts_larger_and_switches_with_hysteresis(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.set_hil_axis_priority(True, 1.15, 0.0)

        first = engine._prioritize_independent_axis(.08, .04, .20, .10)
        held = engine._prioritize_independent_axis(.05, .05, .10, .11)
        switched = engine._prioritize_independent_axis(.03, .06, .05, .10)

        self.assertEqual(first, (.08, 0.0))
        self.assertEqual(held, (.05, 0.0))
        self.assertEqual(switched, (0.0, .06))
        self.assertEqual(engine.hil_axis_priority_state['active_axis'],
                         'elevation')

    def test_dominant_axis_priority_settings_require_tracking_off(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.hil_enabled = True
        with self.assertRaisesRegex(ValueError, 'Stop tracking'):
            engine.set_hil_axis_priority(True)
        engine.hil_enabled = False
        with self.assertRaises(ValueError):
            engine.set_hil_axis_priority(True, .5, 0)

    def test_agc_lock_freezes_current_camera_metadata_and_unlocks(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.source = 'picamera2'
        engine.capture = MagicMock()
        engine.camera_control_ranges = {
            'ExposureValue': {'minimum': -8, 'maximum': 8},
            'ExposureTime': {'minimum': 1, 'maximum': 66666},
            'AnalogueGain': {'minimum': 1, 'maximum': 16},
        }
        engine.camera_metadata = {'ExposureTime': 321, 'AnalogueGain': 1.75}
        engine.hil_enabled = True
        engine.set_camera_agc_lock(True)
        self.assertFalse(engine.camera_auto_exposure)
        self.assertEqual(engine.camera_manual_exposure_us, 321)
        self.assertEqual(engine.camera_manual_gain, 1.75)
        engine.capture.set_controls.assert_called_with(
            {'AeEnable': False, 'ExposureTime': 321, 'AnalogueGain': 1.75})
        engine.set_camera_agc_lock(False)
        self.assertTrue(engine.camera_auto_exposure)
        engine.capture.set_controls.assert_called_with(
            {'AeEnable': True, 'ExposureValue': engine.camera_exposure_value})

    def test_gain_lock_holds_gain_and_software_adjusts_exposure(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.source = 'picamera2'
        engine.capture = MagicMock()
        engine.camera_control_ranges = {
            'ExposureValue': {'minimum': -8, 'maximum': 8},
            'ExposureTime': {'minimum': 1, 'maximum': 66666},
            'AnalogueGain': {'minimum': 1, 'maximum': 16},
        }
        engine.camera_metadata = {'ExposureTime': 1000, 'AnalogueGain': 2.5}
        engine.set_camera_gain_lock(True)
        self.assertTrue(engine.camera_gain_locked)
        self.assertFalse(engine.camera_auto_exposure)
        engine.capture.reset_mock()
        engine._adjust_locked_gain_exposure(
            np.full((40, 40), 30, dtype=np.uint8), now=1.0)
        controls = engine.capture.set_controls.call_args[0][0]
        self.assertFalse(controls['AeEnable'])
        self.assertGreater(controls['ExposureTime'], 1000)
        self.assertEqual(controls['AnalogueGain'], 2.5)
        engine.set_camera_gain_lock(False)
        self.assertFalse(engine.camera_gain_locked)
        self.assertTrue(engine.camera_auto_exposure)

    def test_frame_limited_auto_caps_exposure_and_raises_gain(self):
        engine = VisionDashboardEngine(source='synthetic', fps=30)
        engine.source = 'zwoasi'
        engine.capture = MagicMock()
        engine.camera_auto_exposure = True
        engine.camera_exposure_strategy = 'frame-rate'
        engine.camera_exposure_limit_us = 33000
        engine.camera_control_ranges = {
            'ExposureTime': {'minimum': 64, 'maximum': 2000000000},
            'AnalogueGain': {'minimum': 0, 'maximum': 100},
        }
        engine.camera_metadata = {'ExposureTime': 10000, 'AnalogueGain': 10}
        dark = np.full((40, 40), 4, dtype=np.uint8)
        engine._adjust_frame_limited_auto(dark, now=1.0)
        first = engine.capture.set_exposure.call_args[0]
        self.assertFalse(first[0])
        self.assertLessEqual(first[1], 33000)
        engine.camera_metadata = {'ExposureTime': 33000, 'AnalogueGain': 10}
        engine._adjust_frame_limited_auto(dark, now=2.0)
        second = engine.capture.set_exposure.call_args[0]
        self.assertEqual(second[1], 33000)
        self.assertGreater(second[2], 10)

    def test_training_diagnostics_retain_trials_and_are_json_safe(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.orientation_calibration = {
            'status': 'running',
            'training_diagnostics': {
                'azimuth': {'trials': [{'accepted': False,
                                        'error': 'feature jump'}]}}}
        engine._update_training_diagnostics(
            'Azimuth', phase='reversal sweep', state='sampling',
            attempt=2, reference_pixel=[10.0, 20.0],
            current_pixel=[13.5, 18.0], delta_pixels=[3.5, -2.0],
            pixel_distance=4.031, encoder_travel_degrees=.04,
            slew_level=5)
        diagnostic = engine.orientation_calibration[
            'training_diagnostics']['azimuth']
        self.assertEqual(diagnostic['trials'][0]['error'], 'feature jump')
        self.assertEqual(diagnostic['delta_pixels'], [3.5, -2.0])
        json.dumps(engine.orientation_calibration)

    def test_learning_status_is_compact_and_reports_live_pixel_delta(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.orientation_calibration = {
            'status': 'running', 'phase': 'azimuth backlash',
            'training_diagnostics': {'azimuth': {
                'delta_pixels': [2.0, -1.0], 'updated_monotonic': 12.0}}}
        engine.telemetry = {
            'state': 'LOCKED', 'frame': 7, 'objects': [],
            'selected_track_id': None, 'error_x_px': 2.0,
            'error_y_px': -1.0}
        status = engine.learning_status()
        self.assertTrue(status['running'])
        self.assertEqual(status['training_diagnostics']['azimuth'][
            'delta_pixels'], [2.0, -1.0])
        self.assertIn('motor_link', status)

    def test_two_stage_motion_resize_preserves_diagonal_native_pixel_shift(self):
        rng = np.random.RandomState(7)
        coarse = rng.randint(0, 256, (120, 160), dtype=np.uint8)
        frame = cv2.resize(coarse, (1280, 960), interpolation=cv2.INTER_LINEAR)
        moved = np.roll(frame, (16, -24), axis=(0, 1))
        engine = VisionDashboardEngine(source='synthetic')
        engine._update_frame_motion(frame, 10.)
        engine._update_frame_motion(moved, 10.1)
        self.assertTrue(engine.frame_motion_state['available'])
        def original_sample(image):
            small = cv2.resize(image, (192, 144), interpolation=cv2.INTER_AREA).astype(np.float32)
            return small - small.mean()
        original, _ = cv2.phaseCorrelate(original_sample(frame), original_sample(moved))
        measured = engine.frame_motion_state['shift_px']
        # A correlation-grid pixel spans 6.67 native pixels here. Match the
        # original subpixel estimate and also bound absolute native-image error.
        np.testing.assert_allclose(measured, np.asarray(original) / .15, atol=.5)
        np.testing.assert_allclose(measured, [-24, 16], atol=2.)

    def test_focus_sampling_and_compact_preview_preserve_full_frame(self):
        engine = VisionDashboardEngine(source='synthetic')
        pattern = np.random.RandomState(42).randint(0, 256, (960, 1280), dtype=np.uint8)
        self.assertGreater(engine._focus_score(pattern),
                           engine._focus_score(cv2.GaussianBlur(pattern, (7, 7), 2)))
        engine.preview_frame = pattern
        engine.telemetry['frame'] = 3
        for compact, expected in ((True, (480, 640)), (False, (960, 1280))):
            jpeg, seq = engine.frame_snapshot(compact=compact)
            self.assertEqual(seq, 3)
            self.assertEqual(cv2.imdecode(np.frombuffer(jpeg, np.uint8), 0).shape, expected)
        self.assertEqual(len(engine.preview_times), 1)

    def test_preview_jpegs_preserve_color_channels(self):
        engine = VisionDashboardEngine(source='synthetic')
        engine.preview_frame = np.full((480, 800, 3), (30, 90, 200), np.uint8)
        for annotated, compact in ((False, False), (False, True), (True, False)):
            jpeg, _ = engine.frame_snapshot(annotated=annotated, compact=compact)
            decoded = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_UNCHANGED)
            self.assertEqual(decoded.shape, (384, 640, 3) if compact else (480, 800, 3))
            np.testing.assert_allclose(decoded[10, 10], [30, 90, 200], atol=3)

    def test_one_shot_raw_and_annotated_frames_are_jpegs(self):
        engine = VisionDashboardEngine(source='synthetic')
        image = np.zeros((48, 64), dtype=np.uint8)
        encoded, jpeg = cv2.imencode('.jpg', image)
        self.assertTrue(encoded)
        engine.jpeg = jpeg.tobytes()
        engine.telemetry = {
            'frame': 4, 'width': 64, 'height': 48, 'objects': [{
                'track_id': 1, 'x': 24.0, 'y': 20.0,
                'bbox': [18, 14, 12, 12], 'confidence': .9}],
            'selected_track_id': 1, 'aim_point': {'x': .5, 'y': .5}}
        raw, raw_frame = engine.frame_snapshot(False)
        annotated, annotated_frame = engine.frame_snapshot(True)
        self.assertEqual((raw_frame, annotated_frame), (4, 4))
        self.assertTrue(raw.startswith(b'\xff\xd8'))
        self.assertTrue(annotated.startswith(b'\xff\xd8'))
        self.assertNotEqual(raw, annotated)

    def test_isolated_white_frames_are_held_before_tracking(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = VisionDashboardEngine(source='synthetic', log_directory=directory)
            credible = np.full((24, 32), 80, dtype=np.uint8)
            white = np.full((24, 32), 255, dtype=np.uint8)
            first, filtered = engine._filter_camera_transient(credible)
            self.assertFalse(filtered)
            self.assertTrue(np.array_equal(first, credible))
            held, filtered = engine._filter_camera_transient(white)
            self.assertTrue(filtered)
            self.assertTrue(np.array_equal(held, credible))
            held, filtered = engine._filter_camera_transient(white)
            self.assertTrue(filtered)
            held, filtered = engine._filter_camera_transient(white)
            self.assertTrue(filtered)
            self.assertTrue(np.array_equal(held, credible))
            # The first structured but still overbright recovery frame is also
            # held. Rejected full-white frames must not make it look sustained.
            structured_flash = np.full((24, 32), 200, dtype=np.uint8)
            structured_flash[:, :8] = 255
            held, filtered = engine._filter_camera_transient(structured_flash)
            self.assertTrue(filtered)
            self.assertTrue(np.array_equal(held, credible))
            changed = np.full((24, 32), 150, dtype=np.uint8)
            accepted, filtered = engine._filter_camera_transient(changed)
            self.assertFalse(filtered)
            self.assertTrue(np.array_equal(accepted, changed))
            self.assertEqual(engine.camera_transient_rejected_count, 4)
            entries = [json.loads(line) for line in
                       Path(engine.audit_path).read_text(encoding='utf-8').splitlines()]
            rejected = [entry for entry in entries if entry['event'] ==
                        'camera_full_whiteout_rejected']
            self.assertEqual(len(rejected), 3)
            self.assertEqual(rejected[0]['observed']['mean'], 255.0)
            self.assertEqual(len(rejected[0]['observed']['histogram_16_bins']), 16)

    def test_verbose_audit_records_commands_settings_and_redacts_secrets(self):
        with tempfile.TemporaryDirectory() as directory:
            engine = VisionDashboardEngine(source='synthetic', log_directory=directory)
            engine.command({'action': 'set_threshold', 'value': 123,
                            'password': 'never-log-this'}, origin='test-client')
            entries = [json.loads(line) for line in
                       Path(engine.audit_path).read_text(encoding='utf-8').splitlines()]
            self.assertEqual([entry['event'] for entry in entries],
                             ['command_requested', 'command_completed'])
            self.assertEqual(entries[0]['origin'], 'test-client')
            self.assertEqual(entries[0]['parameters']['value'], 123)
            self.assertEqual(entries[0]['parameters']['password'], '[REDACTED]')
            self.assertEqual(entries[1]['settings']['threshold'], 123)

    def test_latest_bridge_report_identifies_missing_aux_replies(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'logs' / 'run-1' / 'report.json'
            report.parent.mkdir(parents=True)
            report.write_text(json.dumps({
                'errors': [
                    'Bridge not ready: encoder replies missing; disconnect other telescope clients']
            }), encoding='utf-8')
            with patch.dict(os.environ, {'COSMOS90GT_DATA_DIR': directory}):
                failure = VisionDashboardEngine._latest_bridge_startup_failure()
            self.assertEqual(failure['kind'], 'aux_replies_missing')
            self.assertIn('encoder replies missing', failure['errors'][0])

    def test_latest_bridge_timeout_identifies_temporarily_unreachable_telescope(self):
        with tempfile.TemporaryDirectory() as directory:
            report = Path(directory) / 'logs' / 'run-2' / 'report.json'
            report.parent.mkdir(parents=True)
            report.write_text(json.dumps({'errors': ['timed out']}),
                              encoding='utf-8')
            with patch.dict(os.environ, {'COSMOS90GT_DATA_DIR': directory}):
                failure = VisionDashboardEngine._latest_bridge_startup_failure()
            self.assertEqual(failure['kind'], 'telescope_unreachable')

    def test_manual_target_change_cancels_active_learning(self):
        engine = VisionDashboardEngine(source='synthetic', ui_mode='live')
        engine.orientation_calibration_thread = MagicMock()
        engine.orientation_calibration_thread.is_alive.return_value = True
        engine.hil_controller = MagicMock()
        engine.set_feature_roi(.2, .2, .1, .1)
        self.assertTrue(engine.orientation_cancel.is_set())
        engine.hil_controller.pause.assert_called_once()
        self.assertIn('manually changed during learning', engine.hil_error)


if __name__ == '__main__':
    unittest.main()
