#!/usr/bin/env python3
"""Browser dashboard for live optical tracking and guarded synthetic evaluation.

The dashboard deliberately has no telescope or motor-control imports. It captures
one camera/video source, detects multiple bright or dark objects, assigns short-lived track
IDs, serves an MJPEG preview and sends timestamped telemetry over a WebSocket.

Examples:
  python tools/vision_dashboard.py --source synthetic --polarity dark
  python tools/vision_dashboard.py --source v4l2 --device /dev/video1
  ssh -L 8000:127.0.0.1:8000 <pi-user>@raspberrypi.local

Then open http://127.0.0.1:8000. The server binds to loopback by default.
"""

import argparse
import asyncio
from collections import deque
from contextlib import asynccontextmanager
import csv
import glob
import json
import math
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time

import cv2
import numpy as np

from flat_field_profiles import camera_profiles
from camera_imaging import CameraImaging
from camera_sources import (CameraFrameBuffer, CAMERA_ROLES, LegacyPiCapture, ZwoCapture,
                            enumerate_legacy_picamera, enumerate_zwo_cameras)
from network_info import route_source_address


def picamera_settings_from_modes(sensor_modes, current=None):
    """Normalize Picamera2 sensor modes into selectable camera settings."""
    settings = []

    def add(width, height, fps, kind):
        try:
            value = {'width': int(width), 'height': int(height),
                     'fps': float(fps), 'mode_kind': kind}
        except (TypeError, ValueError):
            return
        if value['width'] <= 0 or value['height'] <= 0 or value['fps'] <= 0:
            return
        signature = (value['width'], value['height'], round(value['fps'], 3))
        if not any((item['width'], item['height'], round(item['fps'], 3)) == signature
                   for item in settings):
            settings.append(value)

    if current:
        add(current['width'], current['height'], current['fps'], 'current output')
    for mode in sensor_modes or []:
        size = mode.get('size') if isinstance(mode, dict) else None
        if not size or len(size) != 2:
            continue
        add(size[0], size[1], mode.get('fps', 30), 'sensor mode')
    return settings


def camera_source_for_device(device):
    device = str(device)
    if device.startswith('picamera2:'):
        return 'picamera2'
    if device.startswith('picamera:'):
        return 'picamera'
    if device.startswith('zwoasi:'):
        return 'zwoasi'
    return 'v4l2'


def enumerate_cameras():
    """Return Pi/libcamera, Linux V4L2 and ZWO ASI capture devices."""
    cameras = []
    try:
        from picamera2 import Picamera2
        with _picamera_open_lock:
            pi_cameras = Picamera2.global_camera_info()
        for index, info in enumerate(pi_cameras):
            cameras.append({
                'device': f'picamera2:{index}',
                'name': f"{info.get('Model', 'Raspberry Pi CSI camera')} (Picamera2)",
                'transport': 'picamera2', 'available': True,
                'roles': list(CAMERA_ROLES),
                'settings_source': (
                    'Temporary output presets until the selected Picamera2 device '
                    'opens and reports its sensor modes.'),
                'settings': [
                    {'width': 640, 'height': 480, 'fps': 30.0},
                    {'width': 640, 'height': 480, 'fps': 20.0},
                    {'width': 1280, 'height': 720, 'fps': 15.0},
                ],
            })
    except (ImportError, RuntimeError):
        pass
    if not any(camera.get('transport') == 'picamera2' for camera in cameras):
        cameras.extend(enumerate_legacy_picamera())
    for device in sorted(glob.glob('/dev/video*'),
                         key=lambda value: int(re.search(r'(\d+)$', value).group(1))):
        number = re.search(r'(\d+)$', device).group(1)
        name_path = Path('/sys/class/video4linux') / f'video{number}' / 'name'
        try:
            name = name_path.read_text(encoding='utf-8').strip()
        except OSError:
            name = Path(device).name
        settings = []
        try:
            result = subprocess.run(
                ['v4l2-ctl', '-d', device, '--list-formats-ext'],
                capture_output=True, text=True, timeout=2, check=False)
            current_size = None
            for line in result.stdout.splitlines():
                size_match = re.search(r'Size: Discrete (\d+)x(\d+)', line)
                if size_match:
                    current_size = (int(size_match.group(1)), int(size_match.group(2)))
                    continue
                rate_match = re.search(r'Interval: Discrete [^(]+\(([0-9.]+) fps\)', line)
                if current_size and rate_match:
                    setting = {'width': current_size[0], 'height': current_size[1],
                               'fps': float(rate_match.group(1))}
                    if setting not in settings:
                        settings.append(setting)
        except (OSError, subprocess.SubprocessError):
            pass
        if settings:
            cameras.append({
                'device': device, 'name': f'{name} (USB / V4L2)',
                'transport': 'v4l2', 'available': True,
                'roles': list(CAMERA_ROLES),
                'settings_source': 'V4L2 advertised modes',
                'settings': settings})
    cameras.extend(enumerate_zwo_cameras())
    return cameras


class TemplateFeatureTracker:
    """Small fixed-size tracker for builds without OpenCV-contrib trackers."""

    def __init__(self):
        self.template = None
        self.bbox = None

    def init(self, frame, bbox):
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, width, height = (int(round(value)) for value in bbox)
        x, y = max(0, x), max(0, y)
        width = min(width, gray.shape[1] - x)
        height = min(height, gray.shape[0] - y)
        if width < 5 or height < 5:
            return False
        self.template = gray[y:y + height, x:x + width].copy()
        self.small_template = (cv2.resize(self.template, None, fx=.25, fy=.25,
                                          interpolation=cv2.INTER_AREA)
                               if min(height, width) >= 64 else None)
        self.bbox = (float(x), float(y), float(width), float(height))
        return bool(float(self.template.std()) >= 2.0)

    def update(self, frame):
        if self.template is None or self.bbox is None:
            return False, None
        gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        x, y, width, height = self.bbox
        padding = max(18, round(max(width, height) * 1.5))
        left = max(0, round(x) - padding)
        top = max(0, round(y) - padding)
        right = min(gray.shape[1], round(x + width) + padding)
        bottom = min(gray.shape[0], round(y + height) + padding)
        search = gray[top:bottom, left:right]
        template_height, template_width = self.template.shape[:2]
        if search.shape[0] < template_height or search.shape[1] < template_width:
            return False, None
        # Locate large features over the original search area cheaply. Refine
        # only an unambiguous coarse peak and confirm it at sensor resolution.
        if self.small_template is not None:
            small = cv2.resize(search, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
            scores = cv2.matchTemplate(small, self.small_template, cv2.TM_CCOEFF_NORMED)
            _, peak, _, (sx, sy) = cv2.minMaxLoc(scores)
            rx, ry = max(2, template_width // 8), max(2, template_height // 8)
            scores[max(0, sy-ry):sy+ry+1, max(0, sx-rx):sx+rx+1] = -1
            if peak >= .82 and peak - float(scores.max()) >= .06:
                lx, ly = max(0, 4*sx-7), max(0, 4*sy-7)
                region = search[ly:4*sy+template_height+8, lx:4*sx+template_width+8]
                if region.shape[0] >= template_height and region.shape[1] >= template_width:
                    refined = cv2.matchTemplate(region, self.template, cv2.TM_CCOEFF_NORMED)
                    _, quality, _, (px, py) = cv2.minMaxLoc(refined)
                    if quality >= .85:
                        self.bbox = (float(left+lx+px), float(top+ly+py),
                                     float(template_width), float(template_height))
                        return True, self.bbox
        result = cv2.matchTemplate(search, self.template, cv2.TM_CCOEFF_NORMED)
        _, score, _, location = cv2.minMaxLoc(result)
        if not math.isfinite(score) or score < .35:
            return False, None
        self.bbox = (float(left + location[0]), float(top + location[1]),
                     float(template_width), float(template_height))
        return True, self.bbox


def create_feature_tracker(name, lock_size=False):
    """Create an OpenCV single-object tracker across main/legacy namespaces."""
    name = str(name).upper()
    if name not in ('CSRT', 'KCF', 'MOSSE', 'TEMPLATE'):
        raise ValueError('Feature tracker must be CSRT, KCF, MOSSE, or TEMPLATE')
    if name == 'TEMPLATE':
        return TemplateFeatureTracker()
    factory_name = f'Tracker{name}_create'
    factory = getattr(cv2, factory_name, None)
    if name == 'CSRT' and lock_size and factory and hasattr(cv2, 'TrackerCSRT_Params'):
        params = cv2.TrackerCSRT_Params()
        if hasattr(params, 'number_of_scales'):
            params.number_of_scales = 1
        if hasattr(params, 'scale_lr'):
            params.scale_lr = 0.0
        return factory(params)
    if factory is None and hasattr(cv2, 'legacy'):
        factory = getattr(cv2.legacy, factory_name, None)
    if factory is None:
        raise RuntimeError(f'OpenCV {name} tracker is not available in this environment')
    return factory()


def _json_camera_control_value(value):
    """Convert libcamera scalar, tuple and rectangle values to JSON-safe data."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (tuple, list)):
        return [_json_camera_control_value(item) for item in value]
    if all(hasattr(value, field) for field in ('x', 'y', 'width', 'height')):
        return [int(value.x), int(value.y), int(value.width), int(value.height)]
    enum_value = getattr(value, 'value', None)
    if isinstance(enum_value, (bool, int, float, str)):
        return enum_value
    return str(value)


def normalize_camera_controls(controls):
    """Return driver-advertised minimum, maximum and default camera controls."""
    normalized = {}
    for name, information in (controls or {}).items():
        try:
            minimum, maximum, default = tuple(information)
        except (TypeError, ValueError):
            continue
        normalized[str(name)] = {
            'minimum': _json_camera_control_value(minimum),
            'maximum': _json_camera_control_value(maximum),
            'default': _json_camera_control_value(default),
        }
    return normalized


def hil_target_from_pixel(x, y, width, height, envelope_degrees):
    """Map a synthetic screen point into a bounded local azimuth/elevation target."""
    scale = float(envelope_degrees) * .9
    azimuth = (180 + (float(x) - width / 2) / (width / 2) * scale) % 360
    elevation = -(float(y) - height / 2) / (height / 2) * scale
    return azimuth, elevation


def hil_marker_from_status(status, width, height, envelope_degrees):
    """Map encoder positions in the local test reference back into screen pixels."""
    positions = status.get('positions', {})
    azimuth = positions.get('Azimuth', {}).get('reference_degrees')
    elevation = positions.get('Elevation', {}).get('reference_degrees')
    if azimuth is None or elevation is None:
        return None
    azimuth_delta = (float(azimuth) - 180 + 180) % 360 - 180
    scale = float(envelope_degrees) * .9
    return {'x': width / 2 + azimuth_delta / scale * width / 2,
            'y': height / 2 - float(elevation) / scale * height / 2,
            'azimuth_degrees': float(azimuth),
            'elevation_degrees': float(elevation)}


def learn_pixel_mount_transform(azimuth_vector, elevation_vector, step_degrees):
    """Build pixel/degree and degree/pixel matrices from two axis probes."""
    if isinstance(step_degrees, (tuple, list)):
        azimuth_step, elevation_step = map(float, step_degrees)
    else:
        azimuth_step = elevation_step = float(step_degrees)
    if not all(.003 <= abs(value) <= 1.2
               for value in (azimuth_step, elevation_step)):
        raise ValueError('Measured mapping movement must be 0.003–1.2 degrees')
    az_dx, az_dy = map(float, azimuth_vector)
    el_dx, el_dy = map(float, elevation_vector)
    if min(math.hypot(az_dx, az_dy), math.hypot(el_dx, el_dy)) < 4:
        raise ValueError('Probe motion was under 4 pixels; select a larger safe probe')
    a, c = az_dx / azimuth_step, az_dy / azimuth_step
    b, d = el_dx / elevation_step, el_dy / elevation_step
    determinant = a * d - b * c
    if abs(determinant) < .15 * math.hypot(a, c) * math.hypot(b, d):
        raise ValueError('Measured axis vectors are nearly parallel; lock a stable feature and retry')
    inverse = [[d / determinant, -b / determinant],
               [-c / determinant, a / determinant]]
    return {'matrix_px_per_degree': [[a, b], [c, d]],
            'inverse_degrees_per_pixel': inverse,
            'azimuth_vector_px': [az_dx, az_dy],
            'elevation_vector_px': [el_dx, el_dy],
            'requested_step_degrees': max(abs(azimuth_step), abs(elevation_step)),
            'measured_step_degrees': [azimuth_step, elevation_step]}


def wrapped_encoder_delta(current, baseline):
    """Return the shortest signed delta between two 24-bit encoder readings."""
    modulus = 1 << 24
    return (int(current) - int(baseline) + modulus // 2) % modulus - modulus // 2


def preferred_inward_direction(point, frame_size, positive_image_vector):
    """Choose the motor sign whose known image motion points toward center."""
    if not positive_image_vector or math.hypot(*positive_image_vector) < 1e-9:
        return 1
    toward_center = (float(frame_size[0]) / 2 - float(point[0]),
                     float(frame_size[1]) / 2 - float(point[1]))
    projection = (toward_center[0] * float(positive_image_vector[0]) +
                  toward_center[1] * float(positive_image_vector[1]))
    return 1 if projection >= 0 else -1


def estimate_backlash_breakpoint(trials, minimum_trials=3, directions=None):
    """Estimate repeatable encoder dead travel before coherent image motion.

    Each trial contains ``(encoder_degrees, pixel_distance)`` samples acquired
    after reversing an already-loaded axis.  Candidate breakpoints are scored
    as a flat pre-motion region followed by a positive linear response.  The
    median of accepted trial breakpoints rejects vibration and tracker jitter;
    spread is returned so callers can refuse an inconsistent measurement.
    """
    estimates = []
    diagnostics = []
    if directions is not None and len(directions) != len(trials):
        raise ValueError('Backlash directions must match the trial count')
    accepted_directions = []
    for trial_index, samples in enumerate(trials):
        clean = sorted((float(x), float(y)) for x, y in samples
                       if math.isfinite(float(x)) and math.isfinite(float(y)))
        if len(clean) < 6:
            diagnostics.append({'accepted': False, 'reason': 'fewer than 6 samples'})
            continue
        x = np.asarray([item[0] for item in clean], dtype=float)
        y = np.asarray([item[1] for item in clean], dtype=float)
        baseline_values = y[:min(3, len(y))]
        baseline = float(np.median(baseline_values))
        noise = float(np.median(np.abs(baseline_values - baseline)))
        activation = baseline + max(1.5, noise * 4)
        best = None
        for index in range(2, len(clean) - 3):
            tail_x, tail_y = x[index:], y[index:]
            slope, intercept = np.polyfit(tail_x, tail_y, 1)
            if slope <= 0:
                continue
            breakpoint = (activation - intercept) / slope
            if not 0 <= breakpoint <= x[-1]:
                continue
            pre_residual = float(np.mean((y[:index] - baseline) ** 2))
            predicted = slope * tail_x + intercept
            post_residual = float(np.mean((tail_y - predicted) ** 2))
            total_variance = float(np.sum((tail_y - np.mean(tail_y)) ** 2))
            r_squared = (1.0 - float(np.sum((tail_y - predicted) ** 2)) /
                         total_variance) if total_variance > 1e-9 else 0.0
            score = pre_residual + post_residual
            candidate = (score, float(breakpoint), float(slope), index,
                         float(r_squared))
            if best is None or candidate[0] < best[0]:
                best = candidate
        if (best is None or best[4] < .75 or
                float(np.max(y) - baseline) < 3):
            diagnostics.append({'accepted': False,
                                'reason': ('poor linear response or probable '
                                           'tracker jump')})
            continue
        estimates.append(best[1])
        accepted_directions.append(
            int(directions[trial_index]) if directions is not None else None)
        diagnostics.append({'accepted': True, 'breakpoint_degrees': best[1],
                            'slope_pixels_per_degree': best[2],
                            'fit_score': best[0], 'fit_start_index': best[3],
                            'r_squared': best[4],
                            'direction': accepted_directions[-1]})
    minimum_trials = int(minimum_trials)
    if len(estimates) < minimum_trials:
        raise ValueError(
            f'Backlash characterization needs {minimum_trials} consistent '
            'reversals; '
            'reacquire a distinctive feature and retry')
    median = float(np.median(estimates))
    spread = float(np.median(np.abs(np.asarray(estimates) - median)))
    if spread > max(.025, median * .5):
        raise ValueError(
            f'Backlash reversals were inconsistent (median {median:.3f}\u00b0, '
            f'spread {spread:.3f}\u00b0)')
    result = {'degrees': median, 'spread_degrees': spread,
              'accepted_trials': len(estimates), 'trial_fits': diagnostics}
    if directions is not None:
        directional = {}
        for direction, label in ((1, 'positive'), (-1, 'negative')):
            values = [value for value, accepted_direction in
                      zip(estimates, accepted_directions)
                      if accepted_direction == direction]
            if not values:
                raise ValueError(
                    f'Backlash characterization needs an accepted {label}-going '
                    'reversal; retry the axis measurement')
            direction_median = float(np.median(values))
            direction_spread = float(np.median(np.abs(
                np.asarray(values) - direction_median)))
            directional[label] = {
                'degrees': direction_median,
                'spread_degrees': direction_spread,
                'accepted_trials': len(values),
            }
            result[f'{label}_degrees'] = direction_median
            result[f'{label}_spread_degrees'] = direction_spread
        result['directional'] = directional
    return result


def learned_mount_delta(error_x, error_y, calibration):
    """Return mount movement needed to drive the measured pixel error to zero."""
    inverse = calibration['inverse_degrees_per_pixel']
    return (-(inverse[0][0] * error_x + inverse[0][1] * error_y),
            -(inverse[1][0] * error_x + inverse[1][1] * error_y))


def transfer_mount_delta(error_x, error_y, coefficients):
    """Invert the known null-optical-input encoder-to-pixel model.

    Transfer mode renders ``pixel = path - M * encoder_delta``.  The encoder
    correction which cancels the current pixel error is therefore
    ``M^-1 * error``.  This intentionally does not use a saved camera mapping:
    a stale real-camera profile would make the synthetic transfer test a test of
    the wrong matrix and can reduce valid commands below the mount's backlash.
    """
    a = float(coefficients['azimuth_x_px_per_degree'])
    b = float(coefficients['elevation_x_px_per_degree'])
    c = float(coefficients['azimuth_y_px_per_degree'])
    d = float(coefficients['elevation_y_px_per_degree'])
    determinant = a * d - b * c
    if abs(determinant) < 1e-9:
        raise ValueError('Artificial transfer matrix is singular')
    return ((d * error_x - b * error_y) / determinant,
            (-c * error_x + a * error_y) / determinant)


class BrightObjectTracker:
    """Detect bright/dark contours and associate them with temporary track IDs."""

    def __init__(self, threshold=160, min_area=2, max_objects=20,
                 match_distance=80, max_missed=8, polarity='bright'):
        self.threshold = int(threshold)
        self.min_area = float(min_area)
        self.max_objects = int(max_objects)
        self.match_distance = float(match_distance)
        self.max_missed = int(max_missed)
        self.tracks = {}
        self.next_id = 1
        self.selected_id = None
        # Geometry captured when the operator selects a threshold object.
        # OpenCV contours contain only the visible pixels, so a contour that
        # crosses a frame edge becomes narrower/shorter and its reported
        # centroid falsely moves toward the image.  Keep the original box and
        # reconstruct the hidden edge from the opposite visible edge instead.
        self.selected_box_size = None
        self.last_detections = []
        self.set_polarity(polarity)

    def set_threshold(self, value):
        value = int(value)
        if not 1 <= value <= 254:
            raise ValueError('Threshold must be between 1 and 254')
        self.threshold = value

    def set_polarity(self, value):
        value = str(value).lower()
        if value not in ('bright', 'dark'):
            raise ValueError('Polarity must be bright or dark')
        self.polarity = value
        self.tracks.clear()
        self.selected_id = None
        self.selected_box_size = None
        self.last_detections = []

    def configure_candidates(self, threshold, polarity, min_area, max_objects):
        min_area = float(min_area)
        max_objects = int(max_objects)
        if not 1 <= min_area <= 100000:
            raise ValueError('Minimum candidate area must be 1–100000 pixels')
        if not 1 <= max_objects <= 50:
            raise ValueError('Maximum candidates must be 1–50')
        self.set_threshold(threshold)
        self.set_polarity(polarity)
        self.min_area = min_area
        self.max_objects = max_objects

    def _candidates(self, gray):
        threshold_mode = (cv2.THRESH_BINARY if self.polarity == 'bright'
                          else cv2.THRESH_BINARY_INV)
        _level, mask = cv2.threshold(gray, self.threshold, 255, threshold_mode)
        contours = cv2.findContours(mask, cv2.RETR_EXTERNAL,
                                    cv2.CHAIN_APPROX_SIMPLE)[-2]
        found = []
        for contour in contours:
            area = float(cv2.contourArea(contour))
            if area < self.min_area:
                continue
            moments = cv2.moments(contour)
            if moments['m00'] <= 0:
                continue
            x = float(moments['m10'] / moments['m00'])
            y = float(moments['m01'] / moments['m00'])
            bx, by, width, height = cv2.boundingRect(contour)
            brightness = float(cv2.mean(gray, mask=cv2.drawContours(
                np.zeros_like(gray), [contour], -1, 255, -1))[0])
            contrast = ((brightness - self.threshold) / max(1, 255 - self.threshold)
                        if self.polarity == 'bright'
                        else (self.threshold - brightness) / max(1, self.threshold))
            confidence = min(1.0, max(0.0, contrast) *
                             min(1.0, area / 20.0))
            found.append(dict(x=x, y=y, bbox=[int(bx), int(by), int(width), int(height)],
                              area=area, brightness=brightness, confidence=confidence))
        found.sort(key=lambda item: item['area'], reverse=True)
        return found[:self.max_objects]

    def detect(self, gray, selected_prediction=None, retain_selected=False):
        candidates = self._candidates(gray)
        frame_height, frame_width = gray.shape[:2]
        available = set(self.tracks)
        assignments = []
        remaining = list(candidates)

        def assign(candidate, track_id):
            if track_id == self.selected_id:
                candidate = self._restore_selected_edge_geometry(
                    candidate, frame_width, frame_height)
            prior = self.tracks.get(track_id)
            if prior:
                observed_dx = candidate['x'] - prior['x']
                observed_dy = candidate['y'] - prior['y']
                candidate['vx'] = .75 * prior.get('vx', 0) + .25 * observed_dx
                candidate['vy'] = .75 * prior.get('vy', 0) + .25 * observed_dy
            else:
                candidate['vx'] = candidate['vy'] = 0.0
            candidate['track_id'] = track_id
            candidate['missed'] = 0
            assignments.append(candidate)

        # Reserve the selected ID first. This prevents a larger distractor from
        # stealing it when a blinking target reappears near its predicted path.
        if self.selected_id in available and remaining:
            track = self.tracks[self.selected_id]
            expected_x, expected_y = selected_prediction or (track['x'], track['y'])
            gate = min(self.match_distance, 30) * (1 + min(track.get('missed', 0), 8) * .05)
            candidate = min(remaining, key=lambda item: math.hypot(
                self._restore_selected_edge_geometry(
                    item, frame_width, frame_height)['x'] - expected_x,
                self._restore_selected_edge_geometry(
                    item, frame_width, frame_height)['y'] - expected_y))
            restored_candidate = self._restore_selected_edge_geometry(
                candidate, frame_width, frame_height)
            distance = math.hypot(restored_candidate['x'] - expected_x,
                                  restored_candidate['y'] - expected_y)
            available.remove(self.selected_id)
            if distance <= gate:
                assign(candidate, self.selected_id)
                remaining.remove(candidate)

        for candidate in remaining:
            nearest = None
            nearest_distance = self.match_distance
            for track_id in available:
                track = self.tracks[track_id]
                distance = math.hypot(candidate['x'] - track['x'],
                                      candidate['y'] - track['y'])
                if distance <= nearest_distance:
                    nearest, nearest_distance = track_id, distance
            if nearest is None:
                nearest = self.next_id
                self.next_id += 1
            else:
                available.remove(nearest)
            assign(candidate, nearest)

        for track_id, track in list(self.tracks.items()):
            if not any(item['track_id'] == track_id for item in assignments):
                track = dict(track)
                track['missed'] = track.get('missed', 0) + 1
                if track['missed'] <= self.max_missed or (retain_selected and track_id == self.selected_id):
                    track['x'] += track.get('vx', 0)
                    track['y'] += track.get('vy', 0)
                    track['bbox'][0] = round(track['bbox'][0] + track.get('vx', 0))
                    track['bbox'][1] = round(track['bbox'][1] + track.get('vy', 0))
                    self.tracks[track_id] = track
                else:
                    del self.tracks[track_id]
        for item in assignments:
            self.tracks[item['track_id']] = dict(item)

        self.last_detections = assignments
        return [dict(item, selected=item['track_id'] == self.selected_id)
                for item in assignments]

    def select(self, track_id):
        track_id = int(track_id)
        if not any(item['track_id'] == track_id for item in self.last_detections):
            raise ValueError('That object is no longer visible')
        self.selected_id = track_id
        selected = next(item for item in self.last_detections
                        if item['track_id'] == track_id)
        self.selected_box_size = tuple(map(float, selected['bbox'][2:4]))
        return track_id

    def select_at(self, x, y):
        x, y = float(x), float(y)
        if not self.last_detections:
            raise ValueError('No visible objects to select')
        inside = []
        for item in self.last_detections:
            bx, by, width, height = item['bbox']
            if bx <= x <= bx + width and by <= y <= by + height:
                inside.append(item)
        choices = inside or self.last_detections
        selected = min(choices, key=lambda item: math.hypot(item['x'] - x,
                                                             item['y'] - y))
        self.selected_id = selected['track_id']
        self.selected_box_size = tuple(map(float, selected['bbox'][2:4]))
        return self.selected_id

    def clear_selection(self):
        self.selected_id = None
        self.selected_box_size = None

    def _restore_selected_edge_geometry(self, candidate, frame_width,
                                        frame_height):
        """Preserve a selected contour's box and center at image boundaries.

        A threshold contour is clipped to the sensor frame.  When exactly one
        side is clipped, the opposite side is still a trustworthy anchor.  We
        therefore retain the selection-time width/height and reconstruct the
        hidden side and centroid from that opposite visible side:

        * left hidden -> anchor the visible right edge;
        * right hidden -> anchor the visible left edge;
        * top hidden -> anchor the visible bottom edge;
        * bottom hidden -> anchor the visible top edge.

        The resulting virtual box may extend outside the frame.  That is
        intentional: telemetry and control must follow the unchanged target
        geometry, not the shrinking visible fragment.
        """
        if not self.selected_box_size:
            return candidate
        expected_width, expected_height = self.selected_box_size
        box_x, box_y, box_width, box_height = map(float, candidate['bbox'])
        edge_margin = max(1.0, round(min(frame_width, frame_height) * .01))
        left_clipped = box_x <= edge_margin
        right_clipped = box_x + box_width >= frame_width - edge_margin
        top_clipped = box_y <= edge_margin
        bottom_clipped = box_y + box_height >= frame_height - edge_margin

        virtual_x, virtual_y = box_x, box_y
        virtual_width, virtual_height = box_width, box_height
        if expected_width > box_width:
            if left_clipped and not right_clipped:
                # The detected right edge is visible and remains fixed.
                virtual_x = box_x + box_width - expected_width
                virtual_width = expected_width
            elif right_clipped and not left_clipped:
                # The detected left edge is visible and remains fixed.
                virtual_width = expected_width
        if expected_height > box_height:
            if top_clipped and not bottom_clipped:
                # The detected bottom edge is visible and remains fixed.
                virtual_y = box_y + box_height - expected_height
                virtual_height = expected_height
            elif bottom_clipped and not top_clipped:
                # The detected top edge is visible and remains fixed.
                virtual_height = expected_height

        if ((virtual_x, virtual_y, virtual_width, virtual_height) ==
                (box_x, box_y, box_width, box_height)):
            return candidate
        restored = dict(candidate)
        restored['bbox'] = [virtual_x, virtual_y,
                            virtual_width, virtual_height]
        restored['x'] = virtual_x + virtual_width / 2
        restored['y'] = virtual_y + virtual_height / 2
        restored['edge_geometry_restored'] = True
        restored['visible_bbox'] = [box_x, box_y, box_width, box_height]
        return restored


_picamera_open_lock = threading.Lock()
_pi_tuning_dir = None


def open_pi_camera(driver, index, shading_modes, profiles_root=None):
    # Picamera2 selects the tuning file with a process-wide environment variable.
    global _pi_tuning_dir
    with _picamera_open_lock:
        inventory = driver.global_camera_info()
        info = inventory[index]
        model = info.get('Model', '')
        key = info.get('Id') or f'{model}:{index}'
        tuning = None
        if re.fullmatch(r'[a-zA-Z0-9_-]+', model):
            try:
                tuning = driver.load_tuning_file(model + '.json')
            except (RuntimeError, OSError, ValueError):
                pass
        algorithms = (tuning or {}).get('algorithms', [])
        manager = getattr(driver, '_cm', None)
        # The IPA reads tuning when the camera manager enumerates its sensors.
        # Only override a single CSI sensor; USB cameras use a different pipeline.
        single_csi = sum('/usb' not in cam.get('Id', '') for cam in inventory) == 1
        supported = (single_csi and callable(getattr(manager, 'reset', None)) and
                     any('rpi.alsc' in entry for entry in algorithms))
        profiles = {}
        if supported and profiles_root:
            profiles = camera_profiles(profiles_root, key, model, tuning.get('target'))
        mode = shading_modes.get(key, 'base')
        if supported and (mode == 'off' or mode in profiles):
            if mode == 'off':
                updated = [entry for entry in algorithms if 'rpi.alsc' not in entry]
            else:
                updated = [{'rpi.alsc': profiles[mode][1]} if 'rpi.alsc' in entry else entry
                           for entry in algorithms]
            modified = dict(tuning, algorithms=updated)
            if _pi_tuning_dir is None:
                _pi_tuning_dir = tempfile.TemporaryDirectory(prefix='telescope-camera-tuning-')
            filename = str(Path(_pi_tuning_dir.name) / (model + '.json'))
            Path(filename).write_text(json.dumps(modified), encoding='utf-8')
            os.environ['LIBCAMERA_RPI_TUNING_FILE'] = filename
            manager.reset()
            return driver(index, tuning=filename), key, mode, {pid: data[0] for pid, data in profiles.items()}
        if _pi_tuning_dir and Path(os.getenv('LIBCAMERA_RPI_TUNING_FILE', '')).parent == Path(_pi_tuning_dir.name):
            os.environ.pop('LIBCAMERA_RPI_TUNING_FILE', None)
            manager.reset()
        return driver(index), key, 'base' if supported else None, {pid: data[0] for pid, data in profiles.items()}


class CameraSession:
    """Settings for one hardware open, shared by primary and secondary roles."""

    def __init__(self, device, width, height, fps, source=None):
        self.device = device
        self.source = source or camera_source_for_device(device)
        self.width, self.height, self.requested_fps = width, height, fps
        self.camera_auto_exposure = True
        self.camera_manual_exposure_us = 10000
        self.camera_manual_gain = 1.
        self.camera_exposure_strategy = 'frame-rate'
        self.camera_exposure_value = 0
        self.camera_exposure_limit_us = None
        self.camera_control_ranges = {}
        self.camera_capabilities = {}
        self.detected_settings = []
        self.imaging = CameraImaging(device, self.source, {})
        self.shading_modes = {}
        self.profiles_root = None
        self.color_controls = {}

    def open(self):
        if self.source == 'synthetic':
            return None
        if self.source == 'picamera2':
            from picamera2 import Picamera2
            index = int(str(self.device).split(':', 1)[1])
            capture, shading_key, shading, profiles = open_pi_camera(
                Picamera2, index, self.shading_modes, self.profiles_root)
            self.camera_control_ranges = normalize_camera_controls(
                capture.camera_controls)
            self.camera_capabilities = {
                'manual_exposure': 'ExposureTime' in capture.camera_controls,
                'automatic_exposure': 'AeEnable' in capture.camera_controls,
                'manual_gain': 'AnalogueGain' in capture.camera_controls,
                'automatic_gain': 'AeEnable' in capture.camera_controls,
                'automatic_exposure_frame_limit': (
                    'AeEnable' in capture.camera_controls and
                    'FrameDurationLimits' in capture.camera_controls),
                'resolution_source': 'Picamera2 advertised configuration',
                'frame_rate_source': 'Picamera2 requested frame rate',
            }
            detected_settings = picamera_settings_from_modes(
                getattr(capture, 'sensor_modes', []),
                {'width': self.width, 'height': self.height,
                 'fps': self.requested_fps})
            self.detected_settings = detected_settings
            configuration = capture.create_video_configuration(
                main={'size': (self.width, self.height), 'format': 'RGB888'},
                controls={'FrameRate': self.requested_fps})
            capture.configure(configuration)
            controls = {'AeEnable': self.camera_auto_exposure,
                        'ExposureValue': self.camera_exposure_value}
            if 'AwbEnable' in capture.camera_controls:
                controls['AwbEnable'] = True
            if self.camera_auto_exposure and self.camera_capabilities.get(
                    'automatic_exposure_frame_limit'):
                frame_us = max(1, int(round(1000000 / self.requested_fps)))
                exposure_max = int(self.camera_control_ranges.get(
                    'ExposureTime', {}).get('maximum', frame_us))
                self.camera_exposure_limit_us = (
                    frame_us if self.camera_exposure_strategy == 'frame-rate'
                    else max(frame_us, exposure_max))
                controls['FrameDurationLimits'] = (
                    frame_us, self.camera_exposure_limit_us)
            if not self.camera_auto_exposure:
                controls.update(ExposureTime=self.camera_manual_exposure_us,
                                AnalogueGain=self.camera_manual_gain)
            controls.update(self.color_controls)
            self.imaging = CameraImaging(self.device, self.source,
                                         normalize_camera_controls(capture.camera_controls), controls)
            self.imaging.lens_shading_mode = shading
            self.imaging.shading_profiles = profiles
            self.imaging.shading_key = shading_key
            capture.set_controls(controls)
            capture.start()
            return capture
        if self.source == 'picamera':
            capture = LegacyPiCapture(
                self.device, self.width, self.height, self.requested_fps)
            self.camera_control_ranges = capture.control_ranges()
            self.camera_capabilities = capture.capabilities()
            capture.start(self.camera_auto_exposure,
                          self.camera_manual_exposure_us,
                          self.camera_manual_gain,
                          self.camera_exposure_strategy,
                          self.camera_exposure_value)
            self.camera_exposure_limit_us = capture.auto_exposure_limit_us
            return capture
        if self.source == 'zwoasi':
            capture = ZwoCapture(
                self.device, self.width, self.height, self.requested_fps)
            self.camera_control_ranges = capture.control_ranges()
            self.camera_capabilities = capture.capabilities()
            capture.start(self.camera_auto_exposure,
                          self.camera_manual_exposure_us,
                          self.camera_manual_gain,
                          self.camera_exposure_strategy)
            self.camera_exposure_limit_us = capture.auto_exposure_limit_us
            if capture.camera is not None and 'Exposure' in capture.controls:
                self.imaging = CameraImaging(self.device, self.source, capture.control_ranges())
            return capture
        self.camera_control_ranges = {}
        self.camera_capabilities = {
            'manual_exposure': False, 'automatic_exposure': False,
            'manual_gain': False, 'automatic_gain': False,
            'resolution_source': 'V4L2 advertised modes',
            'frame_rate_source': 'V4L2 advertised modes',
        }
        device = int(self.device) if str(self.device).isdigit() else self.device
        capture = cv2.VideoCapture(device)
        capture.set(cv2.CAP_PROP_FRAME_WIDTH, self.width)
        capture.set(cv2.CAP_PROP_FRAME_HEIGHT, self.height)
        capture.set(cv2.CAP_PROP_FPS, self.requested_fps)
        if not capture.isOpened():
            raise RuntimeError('Camera/video source could not be opened: ' + str(self.device))
        return capture

class SecondaryCamera:
    """Supervise one secondary device without taking the tracking engine lock."""

    def __init__(self, session, capacity):
        self.session = session
        self.capacity = capacity
        self.ring = None
        self.stopping = threading.Event()
        self.reopen = threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self.run, name='secondary-camera', daemon=True)

    def run(self):
        while not self.stopping.is_set():
            try:
                self.reopen.clear()
                device = self.session.open()
                self.ring = CameraFrameBuffer(device, self.session.source, self.capacity, self.session.imaging)
                self.error = None
                while self.ring.error is None and not self.reopen.is_set() and not self.stopping.wait(.25):
                    pass
                if self.ring.error:
                    self.error = str(self.ring.error)
            except Exception as error:
                self.error = str(error)
            finally:
                if self.ring is not None:
                    self.ring.close()
                    self.ring = None
            if not self.reopen.is_set():
                self.stopping.wait(2)

    def status(self):
        ring = self.ring
        state = ('stopping' if self.stopping.is_set() else 'retrying' if self.error else
                 'streaming' if ring and ring.recent(1) else 'opening')
        return {'device': self.session.device, 'state': state, 'error': self.error,
                'buffer': ring.status() if ring else None}


def camera_owner_key(device):
    device = str(device)
    if device.startswith(('picamera:', 'picamera2:')):
        return 'csi:' + device.split(':')[-1]
    if device.startswith('/dev/video'):
        name = Path('/sys/class/video4linux') / Path(device).name / 'name'
        try:
            if 'mmal' in name.read_text().lower():
                return 'csi:0'
        except OSError:
            pass
    return os.path.realpath(device) if device.startswith('/') else device


class VisionDashboardEngine:
    ORIENTATION_RETURN_TOLERANCE_DEGREES = .01

    def __init__(self, source='synthetic', device='/dev/video0', width=640,
                 height=480, fps=20, threshold=160, jpeg_quality=65,
                 log_directory='vision-dashboard-logs', polarity='bright',
                 hil_host=None, hil_port=2000, hil_envelope_degrees=4,
                 hil_dispatch_rate_hz=4, hil_feedback_timeout_seconds=10,
                 hil_display_span_degrees=5,
                 ui_mode='demo', hil_route_target=None,
                 bridge_recovery_quiet_seconds=8):
        self.source, self.device = source, device
        self.desired_source = source
        self.camera_role = 'tracking'
        self.ui_mode = ui_mode
        self.aim_mode = 'center'
        self.aim_point = (.5, .5)
        self.center_request = {
            'status': 'idle',
            'message': 'Select and lock a feature before requesting centering.'}
        self.live_lock_box_fraction = .12
        self.image_horizontal_reversed = False
        self.image_vertical_reversed = False
        self.last_selected = None
        self.feature_samples = deque(maxlen=240)
        self.orientation_history = deque(maxlen=120)
        self.orientation_sanity = {'status': 'idle', 'message': None}
        # A growing image error after confirmed encoder motion is treated as a
        # control fault, not as permission to guess a new matrix sign.  The
        # latch keeps the Bridge and encoder polling alive while preventing
        # any further optical targets until the operator deliberately turns
        # tracking OFF, corrects/reloads the mapping or target, and starts it.
        # Diagnostic only: this warning never gates or stops tracking.  A
        # moving target can legitimately outrun the current correction, so
        # error growth plus encoder motion is not proof of a reversed map.
        # It remains visible for the run and clears on the next deliberate
        # OFF -> ON tracking restart.
        self.orientation_divergence_warning_active = False
        self.orientation_overshoot_grace_until = 0.0
        self.orientation_calibration = {
            'status': 'not learned', 'valid': False,
            'message': 'Lock a stable feature, then turn tracking ON to run soft start.',
            'backlash_seed': {
                'azimuth': {
                    'positive_degrees': .16134570966850464,
                    'negative_degrees': .19665007598273387,
                    'source': 'measured'},
                'elevation': {
                    'positive_degrees': .20,
                    'negative_degrees': .20,
                    'source': 'preliminary real-world estimate'}}}
        self.orientation_calibration_thread = None
        self.learning_identity_anchor = None
        self.orientation_feature_box_size = None
        self.orientation_cancel = threading.Event()
        self.soft_start_step_degrees = .05
        self.soft_start_slew_rate = 5
        self.soft_start_ramp_started = None
        data_root = os.getenv('TELESCOPE_OPTICAL_TRACKING_CONTROL_DATA_DIR', os.getenv(
            'TELESCOPE_CONTROL_DATA_DIR', os.getenv(
                'COSMOS90GT_DATA_DIR', Path.home() / '.telescope-optical-tracking-control')))
        self.scope_profile_id = os.getenv('CELESTRON_PROFILE_ID', 'installed')
        if self.scope_profile_id != 'installed':
            if not re.fullmatch('[0-9a-f]{32}', self.scope_profile_id):
                raise ValueError('Invalid telescope profile identifier')
            data_root = Path(data_root) / 'telescopes' / self.scope_profile_id
        self.orientation_profile_path = (Path(data_root) /
            'vision-orientation-profiles.json')
        self.orientation_profile_history_path = (Path(data_root) /
            'vision-orientation-profile-history.json')
        self.shading_path = Path(data_root) / 'camera-shading-disabled.json'
        try:
            saved = json.loads(self.shading_path.read_text(encoding='utf-8'))
            self.shading_modes = ({key: 'off' for key in saved} if isinstance(saved, list) else dict(saved))
        except (OSError, TypeError, ValueError):
            self.shading_modes = {}
        self.reopen_color_controls = {}
        self.dynamic_tracking_profile_path = (Path(data_root) /
            'dynamic-tracking-profiles.json')
        self.dynamic_tracking_profiles = {}
        self.active_dynamic_tracking_profile = None
        self.orientation_profile_history = []
        self.bridge_status = {'management_reachable': False, 'verified_proxy': False,
                              'activation_state': 'not_checked',
                              'message': 'Bridge status endpoint not checked yet.'}
        self.bridge_management_ever_reachable = False
        self.bridge_management_seen_since_restart = False
        self.bridge_status_next_poll = 0.0
        self.bridge_monitor_thread = None
        self.bridge_manual_reconnects = 0
        self.bridge_service_restart_thread = None
        self.bridge_service_restart_in_progress = False
        self.bridge_client_recovery_thread = None
        self.bridge_client_recovery_in_progress = False
        self.bridge_service_restart_count = 0
        self.bridge_service_restart_result = None
        self.bridge_service_restart_started = None
        self.bridge_service_restart_estimate_seconds = max(
            20.0, max(0.0, float(bridge_recovery_quiet_seconds)) + 20.0)
        self.bridge_service_last_restart_duration = None
        self.bridge_feedback_stale_since = None
        self.bridge_automatic_recovery_count = 0
        self.bridge_last_automatic_recovery = 0.0
        self.bridge_automatic_recovery_cooldown_seconds = 60.0
        # When the independent Bridge heartbeat proves both upstream encoders
        # are fresh, a disconnected dashboard client is a local socket fault.
        # Repair that path promptly instead of inheriting the much longer
        # cooldown used to protect an actually absent telescope from restart
        # loops.
        self.bridge_client_only_recovery_cooldown_seconds = 10.0
        # Camera enumeration can take tens of seconds on a Pi with many V4L2
        # nodes or a slow CSI frontend. Never hold HTTP startup behind it.
        self.cameras = []
        self.camera_inventory_thread = None
        self.camera_inventory_status = 'Camera discovery has not started.'
        self.camera_device_auto = str(self.device).lower() == 'auto'
        if str(self.device).startswith('picamera2:'):
            self.source = self.desired_source = 'picamera2'
        elif str(self.device).startswith('picamera:'):
            self.source = self.desired_source = 'picamera'
        elif str(self.device).startswith('zwoasi:'):
            self.source = self.desired_source = 'zwoasi'
        self.camera_reopen_requested = False
        self.camera_recovery_requested = False
        self.camera_recovery_count = 0
        self.camera_recovery_thread = None
        self.camera_recovery_in_progress = False
        self.camera_recovery_status = 'Camera recovery has not been requested.'
        self.camera_recovery_result = None
        self.camera_metadata = {}
        self.camera_control_ranges = {}
        self.camera_capabilities = {}
        self.camera_auto_exposure = True
        self.camera_exposure_strategy = 'integrate'
        self.camera_exposure_limit_us = None
        self.camera_gain_locked = False
        self.camera_software_ae_last = 0.0
        self.camera_exposure_value = 0.0
        self.camera_manual_exposure_us = 10000
        self.camera_manual_gain = 1.0
        self.target_lock_exposure_enabled = True
        self.target_lock_exposure_timeout_seconds = 30.0
        self.target_lock_exposure_persistent = False
        self.target_lock_exposure_grace_seconds = 0.75
        self.target_lock_exposure_lost_at = None
        self.target_lock_exposure_state = None
        self.target_lock_exposure_started = None
        self.target_lock_exposure_was_active = False
        self.target_lock_exposure_expired = False
        self.target_lock_exposure_status = (
            'Ready — exposure will freeze when a credible target lock begins.')
        self.orientation_exposure_expected = None
        self.curve_black = 0
        self.curve_white = 255
        self.curve_gamma = 1.0
        self.width, self.height, self.requested_fps = int(width), int(height), float(fps)
        self.jpeg_quality = int(jpeg_quality)
        self.tracker = BrightObjectTracker(threshold=threshold, polarity=polarity,
                                           max_missed=max(8, round(float(fps) * 2.5)))
        self.tracking_mode = 'feature-roi' if ui_mode == 'live' else 'threshold'
        # Prefer KCF where OpenCV-contrib actually provides it.  Legacy ARM
        # builds frequently omit all contrib trackers; selecting a missing KCF
        # used to make the first arbitrary click fall back to contour/object
        # mode after every restart.  The built-in Template tracker preserves
        # point-to-feature click behavior on those hosts.
        try:
            create_feature_tracker('KCF')
            self.feature_algorithm = 'KCF'
        except (cv2.error, RuntimeError, TypeError, ValueError):
            self.feature_algorithm = 'TEMPLATE'
        self.feature_lock_size = True
        self.feature_initial_size = None
        self.feature_reference_patch = None
        self.feature_similarity_threshold = .22
        self.feature_similarity_baseline = 1.0
        self.feature_invalid_frames = 0
        self.feature_reacquiring = False
        self.feature_reacquire_candidate = None
        self.feature_reacquire_confirmations = 0
        self.manual_lock_hold = None
        self.manual_lock_hold_generation = 0
        self.hil_reference_rebasing = False
        self.feature_last_confirmed = None
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self.feature_error = None
        self.log_directory = Path(log_directory).expanduser()
        self.lock = threading.RLock()
        self.audit_lock = threading.Lock()
        self.audit_verbose = True
        self.audit_path = None
        self.audit_last_camera_sample = 0.0
        self.frame_ready = threading.Condition(self.lock)
        self.stop_event = threading.Event()
        self.thread = None
        self.capture = None
        self.jpeg = None
        self.preview_frame = None
        self.compact_preview = (None, None)
        self.secondary_cameras = {}
        self.buffer_depth = 16
        self.preview_encoded_frame = None
        self.preview_lock = threading.Lock()
        self.last_preview_stamp = None
        self.preview_times = deque(maxlen=120)
        self.camera_last_credible_gray = None
        self.camera_last_credible_mean = None
        self.camera_last_credible_statistics = None
        self.camera_transient_candidate_count = 0
        self.camera_transient_rejected_count = 0
        self.camera_transient_last = None
        # Independent whole-frame translation is the output-side evidence for
        # backlash engagement. Motor encoders can move while gears consume
        # slack; coherent image translation proves the optical axis moved.
        self.frame_motion_reference = None
        self.frame_motion_state = {
            'available': False, 'shift_px': [0.0, 0.0],
            'response': 0.0, 'monotonic': None,
        }
        self.target_selection_generation = 0
        self.optical_frame_periods = deque(maxlen=7)
        self.optical_last_seen = None
        self.optical_loss_deadline = None
        self.optical_loss_timer = None
        self.optical_motion_timer = None
        self.optical_selection_expired = False
        self.optical_last_box = None
        # Keep the first WebSocket snapshot schema complete even when camera
        # discovery or CSI recovery has not produced a frame yet.  The browser
        # must remain usable for Bridge status and recovery controls.
        self.telemetry = {
            'frame': -1,
            'state': 'STARTING',
            'motor_output': 'DISABLED',
            'objects': [],
            'selected_track_id': None,
            'error_x_px': None,
            'error_y_px': None,
            'capture_fps': None,
            'processing_ms': None,
            'recording': False,
            'record_path': None,
        }
        self.record_requested = False
        self.record_path = None
        self.record_stream = None
        self.record_writer = None
        self.errors = deque(maxlen=1200)
        self.hil_host = hil_host
        self.hil_route_target = hil_route_target
        self.hil_port = int(hil_port)
        self.bridge_recovery_quiet_seconds = max(
            0.0, float(bridge_recovery_quiet_seconds))
        self.hil_envelope_degrees = float(hil_envelope_degrees)
        self.hil_dispatch_rate_hz = float(hil_dispatch_rate_hz)
        # Implementation reference for native Celestron slew level 5. Actual
        # angular rate varies by mount, loading and supply voltage; the UI
        # exposes all native levels 1-9 without making this model-specific.
        self.hil_max_tracking_slew_deg_s = .0753
        self.hil_feedback_timeout_seconds = float(hil_feedback_timeout_seconds)
        self.hil_display_span_degrees = float(hil_display_span_degrees)
        if not .1 <= self.hil_display_span_degrees <= 10:
            raise ValueError('Display span must be 0.1–10 degrees')
        self.hil_controller = None
        self.hil_enabled = False
        self.manual_jog_horizontal_reversed = False
        self.manual_jog_vertical_reversed = False
        self.hil_link_action = None
        self.hil_link_action_thread = None
        self.hil_link_action_cancel = threading.Event()
        self.hil_sequence = 0
        self.hil_last_submit = 0.0
        self.hil_previous_target = None
        self.hil_target_rate = None
        self.hil_last_visible_target = None
        self.hil_current_target = None
        # Development default: keep following the last measured trajectory
        # through a temporary visual dropout instead of freezing the mount.
        self.hil_loss_mode = 'predictive-coast'
        self.hil_coast_seconds = .25
        self.hil_last_locked_marker = None
        self.hil_return_started = None
        # High-magnification images commonly ring for several seconds after a
        # quick mount command. Keep the live filter on by default; persistent
        # displacement is still accepted, while oscillatory excursions are not
        # immediately converted into a new motor target.
        self.vibration_filter_enabled = True
        self.vibration_threshold_px = 3.0
        self.vibration_filtered_point = None
        self.vibration_candidate = None
        self.vibration_candidate_frames = 0
        self.hil_control_preset = 'balanced'
        self.hil_prediction_horizon = .05
        self.hil_proportional_lead = .55
        self.hil_derivative_damping = .10
        self.hil_correction_deadband = .02
        # Basic close-in controller: progressively shorten each finite encoder
        # target step as the optical error approaches center.  This retains the
        # finite GoTo behavior; it is intentionally separate
        # from the future hybrid native-rate controller cataloged in TODO.md.
        self.hil_approach_taper_enabled = True
        self.hil_approach_zone_px = 120.0
        self.hil_approach_minimum_scale = .12
        self.hil_approach_exponent = 1.5
        self.hil_approach_ramp_up_seconds = .75
        self.hil_approach_ramp_down_seconds = .25
        self.hil_approach_current_scale = self.hil_approach_minimum_scale
        self.hil_approach_last_update = None
        self.hil_approach_last_direction = (0, 0)
        # The selected tracking slew is a velocity ceiling, never a requested
        # position step. This state accelerates toward that ceiling and brakes
        # from the remaining mapped distance.
        self.hil_motion_profile_speed_deg_s = 0.0
        self.hil_motion_profile_direction = (0.0, 0.0)
        self.hil_motion_profile_last_update = None
        self.hil_motion_profile_state = {
            'requested_ceiling_deg_s': self.hil_max_tracking_slew_deg_s,
            'effective_speed_deg_s': 0.0,
            'phase': 'idle',
        }
        self.hil_field_guard_state = {
            'enabled': True, 'limited': False,
            'maximum_step_pixels': None, 'predicted_step_pixels': 0.0,
        }
        self.hil_approach_taper_state = {
            'enabled': True, 'error_px': None, 'scale': 1.0,
            'zone_px': self.hil_approach_zone_px,
            'minimum_scale': self.hil_approach_minimum_scale,
            'exponent': self.hil_approach_exponent,
            'ramp_up_seconds': self.hil_approach_ramp_up_seconds,
            'ramp_down_seconds': self.hil_approach_ramp_down_seconds}
        # A finite MC_GOTO_FAST correction can be smaller than the mount's
        # useful motion onset, accumulate, and then release as one last coarse
        # step after the image is already acceptably close. Capture braking
        # holds each calibrated mount axis once its pixel-equivalent residual
        # enters the inner radius. Hysteresis prevents immediate correction in
        # the opposite direction while the tripod/mount settles.
        self.hil_closeout_capture_px = 20.0
        self.hil_closeout_release_px = 30.0
        self.hil_closeout_axis_latched = [False, False]
        self.hil_closeout_state = {
            'capture_radius_px': self.hil_closeout_capture_px,
            'release_radius_px': self.hil_closeout_release_px,
            'axis_error_px': [None, None],
            'latched_axes': [False, False],
            'braking': False}
        # Optional independent-axis acquisition policy. It compares the two
        # calibrated mount-space errors, starts with the larger error, and
        # retains that axis until the other is larger by the hysteresis ratio.
        # These priority settings apply only to the independent-axis fallback.
        self.motion_coordination = 'vector'
        self.vector_path = 'observed-arc'
        self.precision_track = False
        self.precision_progress = {}
        self.precision_jitter_px = 3.0
        self.precision_shake_filter = True
        self.precision_samples = deque(maxlen=3)
        self.precision_holding = True
        self.precision_state = 'ready'
        self.heading_hint = None
        self._reset_vector_observations()
        self.hil_dominant_axis_priority_enabled = False
        self.hil_dominant_axis_ratio = 1.15
        self.hil_secondary_axis_scale = 0.0
        self.hil_dominant_axis = None
        self.hil_axis_priority_state = {
            'enabled': False, 'active_axis': None,
            'switch_ratio': self.hil_dominant_axis_ratio,
            'secondary_axis_scale': self.hil_secondary_axis_scale,
            'raw_error_degrees': [0.0, 0.0],
            'input_correction_degrees': [0.0, 0.0],
            'output_correction_degrees': [0.0, 0.0]}
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0.0, 0.0)
        self.hil_control_terms = None
        self.hil_initial_trajectory_enabled = False
        self.hil_initial_trajectory_window = 2.0
        self.hil_initial_trajectory = {
            'valid': False, 'message': 'Initial trajectory learning is OFF.'}
        self.hil_auto_horizon = .1
        self.hil_commanded_target = None
        # Per-axis gear-side state for live optical correction. A reversal
        # first advances through directional slack until encoder motion proves
        # that the new gear face is engaged. This is separate from the saved
        # training evidence: session observations are logged and reported but
        # do not silently rewrite mount firmware backlash settings.
        self.backlash_control = 'adaptive'
        self.hil_backlash_state = {
            'azimuth': {'direction': 0, 'engaged': False},
            'elevation': {'direction': 0, 'engaged': False}}
        self.hil_error = None
        self.synthetic_blink = {'enabled': False, 'fade_out_seconds': .5,
                                'hidden_seconds': .5, 'fade_in_seconds': .5,
                                'period_seconds': 4.0, 'phase': 'steady',
                                'intensity': None}
        self.synthetic_scene = 'objects'
        self.synthetic_scene_state = {}
        self.synthetic_lock_offset = None
        # Transfer-Function Test simulates the camera response from the
        # real mount encoders. The cross-axis terms force the learner to
        # identify a full 2x2 transform instead of assuming orthogonal axes.
        self.transfer_function = {
            'azimuth_x_px_per_degree': 180.0,
            'azimuth_y_px_per_degree': 25.0,
            'elevation_x_px_per_degree': -18.0,
            'elevation_y_px_per_degree': -150.0,
        }
        self.transfer_encoder_origin = None
        self.transfer_path_started = time.monotonic()
        self.transfer_pan_duration_seconds = 30 * 60
        self.transfer_frozen_path = None
        self.transfer_state = {
            'encoder_live': False, 'encoder_delta_degrees': None,
            'path_offset_pixels': None, 'plant_offset_pixels': None}
        self._load_orientation_profile()
        self._load_dynamic_tracking_profiles()

    @staticmethod
    def _audit_safe(value, key=''):
        """Return JSON-safe audit data without retaining credentials."""
        lowered = str(key).lower()
        if any(secret in lowered for secret in
               ('password', 'passwd', 'secret', 'token', 'credential')):
            return '[REDACTED]'
        if isinstance(value, dict):
            return {str(item_key): VisionDashboardEngine._audit_safe(
                    item_value, item_key) for item_key, item_value in value.items()}
        if isinstance(value, (list, tuple)):
            return [VisionDashboardEngine._audit_safe(item) for item in value]
        if isinstance(value, np.generic):
            return value.item()
        if isinstance(value, Path):
            return str(value)
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return str(value)

    def _audit(self, event, origin='system', **fields):
        """Append one durable JSONL operator/system audit event.

        Audit logging is deliberately independent of optional frame telemetry.
        A logging failure must never block camera, motor, Stop, or recovery work.
        """
        if not self.audit_verbose:
            return
        try:
            if self.audit_path is None:
                self.log_directory.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
                self.audit_path = self.log_directory / f'vision-audit-{stamp}-{os.getpid()}.jsonl'
            payload = {
                'utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'utc_epoch_s': time.time(),
                'monotonic_ns': time.monotonic_ns(),
                'event': str(event),
                'origin': str(origin),
                **self._audit_safe(fields),
            }
            line = json.dumps(payload, sort_keys=True, separators=(',', ':'))
            with self.audit_lock:
                with self.audit_path.open('a', encoding='utf-8') as stream:
                    stream.write(line + '\n')
        except Exception:
            # An audit disk/path problem is diagnostic, never a control gate.
            pass

    @staticmethod
    def _image_statistics(gray):
        """Compact luminance evidence suitable for logs and the live API."""
        # Derive all statistics from a single pass over the 8-bit image.
        # OpenCV's float32 bin counts are exact up to 2**24 pixels per tile.
        tile_rows = max(1, (1 << 24) // gray.shape[1])
        counts = np.zeros(256, dtype=np.int64)
        for start in range(0, gray.shape[0], tile_rows):
            tile = gray[start:start + tile_rows]
            counts += cv2.calcHist([tile], [0], None, [256], [0, 256]).ravel().astype(np.int64)
        levels = np.arange(256, dtype=np.float64)
        n = gray.size
        mean = np.dot(counts, levels) / n
        midpoint = np.searchsorted(counts.cumsum(), [(n + 1) // 2, (n + 2) // 2])
        occupied = np.flatnonzero(counts)
        return {
            'mean': round(float(mean), 3),
            'median': round(float(midpoint.mean()), 3),
            'stddev': round(float(np.sqrt(np.dot(counts, (levels - mean)**2) / n)), 3),
            'minimum': int(occupied[0]),
            'maximum': int(occupied[-1]),
            'saturated_percent': round(100.0 * float(counts[248:].sum()) / n, 4),
            'dark_percent': round(100.0 * float(counts[:8].sum()) / n, 4),
            'histogram_16_bins': counts.reshape(16, 16).sum(axis=1).tolist(),
            'histogram_bin_width': 16,
        }

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        self.stop_event.clear()
        self._audit(
            'application_started', source=self.source, device=self.device,
            requested_width=self.width, requested_height=self.height,
            requested_fps=self.requested_fps, ui_mode=self.ui_mode,
            hil_host=self.hil_host, hil_port=self.hil_port,
            settings=self._audit_settings_snapshot())
        # Motor/link state is independent of camera health.  Establish it
        # first so a failed CSI open still leaves a usable dashboard shell and
        # an active Recover Camera action.
        if self.hil_host and not self.hil_controller:
            self.hil_controller = self._new_position_controller()
            self._restore_active_dynamic_tracking_profile()
        if self.hil_host and not (self.bridge_monitor_thread and
                                  self.bridge_monitor_thread.is_alive()):
            self.bridge_monitor_thread = threading.Thread(
                target=self._bridge_monitor, name='bridge-status', daemon=True)
            self.bridge_monitor_thread.start()
        self._start_camera_inventory()
        # The ZWO SDK exposes process-global camera state.  Opening a camera
        # during discovery while the capture worker opens the same device can
        # let the discovery close invalidate the live capture handle.  Finish
        # the initial inventory before assigning the camera to its single
        # long-lived capture owner.
        if (self.desired_source == 'zwoasi' and
                self.camera_inventory_thread is not None):
            self.camera_inventory_thread.join(timeout=10.0)
        self.camera_recovery_requested = False
        # AVFoundation presents first-use camera consent on the main thread.
        # Give the worker this open capture so it does not reopen the webcam.
        if (sys.platform == 'darwin' and self.source == 'v4l2'
                and str(self.device).isdigit()
                and threading.current_thread() is threading.main_thread()):
            try:
                self.capture = self._start_capture()
            except (RuntimeError, cv2.error) as error:
                self.camera_recovery_status = str(error)
        self.thread = threading.Thread(target=self._run, name='vision-capture', daemon=True)
        self.thread.start()

    def _start_camera_inventory(self):
        if self.camera_inventory_thread and self.camera_inventory_thread.is_alive():
            return

        def worker():
            self.camera_inventory_status = 'Searching for CSI and USB cameras.'
            try:
                cameras = enumerate_cameras()
                with self.lock:
                    self.cameras = cameras
                    if self.camera_device_auto and cameras:
                        available = [camera for camera in cameras
                                     if camera.get('available', True)]
                        preferred = next((camera for camera in available
                                          if camera.get('transport') == 'v4l2'),
                                         available[0] if available else cameras[0])
                        self.device = preferred['device']
                        self.desired_source = camera_source_for_device(self.device)
                        self.camera_reopen_requested = True
                self.camera_inventory_status = (
                    f'Camera discovery complete: {len(cameras)} capture device(s) found.')
            except Exception as error:
                self.camera_inventory_status = f'Camera discovery failed: {error}'

        self.camera_inventory_thread = threading.Thread(
            target=worker, name='camera-inventory', daemon=True)
        self.camera_inventory_thread.start()

    def _new_position_controller(self):
        from position_control import PositionController
        controller = PositionController(
            self.hil_host, self.hil_port,
            envelope_degrees=self.hil_envelope_degrees,
            feedback_timeout=self.hil_feedback_timeout_seconds,
            dispatch_rate_hz=self.hil_dispatch_rate_hz,
            stop_on_divergence=False)
        controller.start()
        return controller

    def _current_bridge_host(self):
        """Return the current local route address used to reach the telescope.

        The bridge listener runs on the Pi's LAN address. DHCP can briefly
        assign one address during boot and then replace it. When a route target
        is configured, re-resolve that local address instead of retaining the
        stale launch-time value.
        """
        if not self.hil_route_target:
            return self.hil_host
        return route_source_address(self.hil_route_target, self.hil_port)

    def _refresh_bridge_host(self):
        current = self._current_bridge_host()
        if not current:
            raise ConnectionError('No routed local IPv4 address is available for the telescope.')
        changed = current != self.hil_host
        self.hil_host = current
        if changed:
            self.bridge_status_next_poll = 0.0
        return changed

    def _stop_position_controller(self):
        controller = self.hil_controller
        if not controller:
            return
        controller.pause()
        controller.stop()
        if controller.thread:
            controller.thread.join(5)
        if controller.thread and controller.thread.is_alive():
            raise RuntimeError('Previous dashboard connection did not close; retry after it stops')
        self.hil_controller = None

    def stop(self):
        self._audit('application_stopping')
        self.orientation_cancel.set()
        self.stop_event.set()
        with self.frame_ready:
            self._cancel_optical_loss_timer()
            self.frame_ready.notify_all()
        if self.thread:
            self.thread.join(3)
        if self.hil_controller:
            self.hil_controller.stop()
            if self.hil_controller.thread:
                self.hil_controller.thread.join(4)
        if self.bridge_monitor_thread:
            self.bridge_monitor_thread.join(2)
        if not self.thread or not self.thread.is_alive():
            self._close_capture()
            self._close_recording()
        for worker in list(self.secondary_cameras.values()):
            worker.stopping.set()
            worker.thread.join(3)
        self._audit('application_stopped')

    def _audit_settings_snapshot(self):
        return {
            'tracking_mode': self.tracking_mode,
            'feature_algorithm': self.feature_algorithm,
            'threshold': self.tracker.threshold,
            'polarity': self.tracker.polarity,
            'minimum_contour_area': self.tracker.min_area,
            'maximum_candidates': self.tracker.max_objects,
            'image_curve': {'black': self.curve_black,
                            'white': self.curve_white,
                            'gamma': self.curve_gamma},
            'image_orientation': {
                'horizontal_reversed': self.image_horizontal_reversed,
                'vertical_reversed': self.image_vertical_reversed},
            'camera_auto_exposure': self.camera_auto_exposure,
            'camera_exposure_strategy': self.camera_exposure_strategy,
            'camera_manual_exposure_us': self.camera_manual_exposure_us,
            'camera_manual_gain': self.camera_manual_gain,
            'target_lock_exposure_enabled': self.target_lock_exposure_enabled,
            'target_lock_exposure_persistent': self.target_lock_exposure_persistent,
            'target_lock_exposure_grace_seconds': self.target_lock_exposure_grace_seconds,
            'target_lock_exposure_timeout_seconds': (
                self.target_lock_exposure_timeout_seconds),
            'hil_feedback_timeout_seconds': self.hil_feedback_timeout_seconds,
            'hil_dispatch_rate_hz': self.hil_dispatch_rate_hz,
            'hil_max_tracking_slew_deg_s': self.hil_max_tracking_slew_deg_s,
        }

    def _orientation_profile_key(self):
        telescope = self.hil_route_target or self.hil_host or 'display-only'
        source = 'transfer-function-test' if self.ui_mode == 'transfer' else 'camera'
        return (f'{source}|{telescope}|{self.device}|{self.width}x{self.height}|'
                f'hrev{int(self.image_horizontal_reversed)}|'
                f'vrev{int(self.image_vertical_reversed)}')

    def _scale_orientation_profile_resolution(self, profile):
        """Scale a measured pixel-space mapping to the active resolution.

        Camera rotation and mount geometry do not change when the same sensor
        switches between equal-aspect-ratio modes. Resampled modes scale pixel
        vectors; native ZWO ROI modes change field of view while retaining the
        same pixels-per-degree plate scale.
        """
        profile = json.loads(json.dumps(profile))
        old_width = float(profile.get('width') or 0)
        old_height = float(profile.get('height') or 0)
        if old_width <= 0 or old_height <= 0:
            return profile
        frame_scale_x = float(self.width) / old_width
        frame_scale_y = float(self.height) / old_height
        if (abs(frame_scale_x - 1.0) < 1e-9 and
                abs(frame_scale_y - 1.0) < 1e-9):
            return profile
        # Camera resolution is modeled as field geometry, not an automatic
        # image resize. Until a backend explicitly advertises binning or
        # resampling metadata, retain the measured native-pixel plate scale and
        # mark the mode-derived profile Verify-required. This is correct for
        # ZWO ROI and avoids silently inventing a scale for CSI/UVC modes.
        native_field_change = True
        scale_x = 1.0
        scale_y = 1.0
        matrix = profile.get('matrix_px_per_degree')
        inverse = profile.get('inverse_degrees_per_pixel')
        if matrix:
            profile['matrix_px_per_degree'] = [
                [float(value) * scale_x for value in matrix[0]],
                [float(value) * scale_y for value in matrix[1]],
            ]
        if inverse:
            profile['inverse_degrees_per_pixel'] = [
                [float(row[0]) / scale_x, float(row[1]) / scale_y]
                for row in inverse]
        for vector_name in ('azimuth_vector_px', 'elevation_vector_px'):
            vector = profile.get(vector_name)
            if vector:
                profile[vector_name] = [float(vector[0]) * scale_x,
                                        float(vector[1]) * scale_y]
        for measurement in (profile.get('axis_measurements') or {}).values():
            vector = measurement.get('vector_px')
            if vector:
                measurement['vector_px'] = [float(vector[0]) * scale_x,
                                            float(vector[1]) * scale_y]
        profile['rescaled_from_resolution'] = [int(old_width), int(old_height)]
        profile['resolution_scale_factors'] = [scale_x, scale_y]
        profile['resolution_mapping_kind'] = (
            'native-pixel-field-change-unverified')
        profile['field_of_view_scale_factors'] = [frame_scale_x, frame_scale_y]
        profile['mode_change_verify_required'] = bool(native_field_change)
        profile['width'] = self.width
        profile['height'] = self.height
        return profile

    def _select_orientation_profile(self, payload):
        """Prefer a native measurement for each axis of the same camera setup."""
        key = self._orientation_profile_key()
        family, mount, device, size, horizontal, vertical = key.split('|')
        compatible = []
        for saved_key, item in payload.items():
            parts = saved_key.split('|')
            if (len(parts) == 6 and parts[:3] == [family, mount, device]
                    and parts[4:] == [horizontal, vertical]
                    and not item.get('provisional')):
                compatible.append(item)
        if not compatible:
            return None
        current = [self.width, self.height]
        compatible.sort(key=lambda item: (
            [item.get('width'), item.get('height')] == current,
            item.get('saved_utc_epoch_s', 0)), reverse=True)
        profile = dict(compatible[0])
        axes = {}
        for name in ('azimuth', 'elevation'):
            choices = []
            for item in compatible:
                axis = (item.get('axis_measurements') or {}).get(name) or {}
                if not axis.get('valid'):
                    continue
                source = axis.get('measured_resolution') or item.get(
                    'rescaled_from_resolution') or [item.get('width'), item.get('height')]
                choices.append((source == current, axis.get('saved_utc_epoch_s', 0),
                                dict(axis, measured_resolution=source)))
            if choices:
                axes[name] = max(choices, key=lambda choice: choice[:2])[2]
        if len(axes) == 2:
            # Always rebuild a mixed pair so an older inverse cannot override
            # the newly selected native column.
            original = profile.get('axis_measurements') or {}
            if any(original.get(name, {}).get('vector_px') != axis.get('vector_px')
                   or original.get(name, {}).get('step_degrees') != axis.get('step_degrees')
                   for name, axis in axes.items()):
                profile.pop('inverse_degrees_per_pixel', None)
            profile['axis_measurements'] = axes
        elif not profile.get('inverse_degrees_per_pixel'):
            complete = next((item for item in compatible
                             if item.get('inverse_degrees_per_pixel')), None)
            if complete:
                profile = dict(complete)
            elif axes:
                profile['axis_measurements'] = axes
        return profile

    def _load_orientation_profile(self):
        try:
            profile_path = self.orientation_profile_path
            if not profile_path.exists() and self.scope_profile_id == 'installed':
                legacy_path = Path.home() / '.cosmos90gt' / 'vision-orientation-profiles.json'
                if legacy_path.exists():
                    profile_path = legacy_path
            payload = json.loads(profile_path.read_text(encoding='utf-8'))
            profile = self._select_orientation_profile(payload)
            if profile:
                profile = dict(profile)
                profile.setdefault('backlash_seed', dict(
                    self.orientation_calibration.get('backlash_seed') or {}))
                inverse = profile.get('inverse_degrees_per_pixel')
                usable = (isinstance(inverse, list) and len(inverse) == 2
                          and all(isinstance(row, list) and len(row) == 2
                                  for row in inverse))
                axes = profile.get('axis_measurements') or {}
                measured_axes = [name for name in ('azimuth', 'elevation')
                                 if (axes.get(name) or {}).get('valid')]
                # Older/partial saves can contain two independently completed
                # axis measurements without the derived inverse matrix. Those
                # measurements are not "missing". Reconstruct the 2x2 mapping
                # in memory, clearly mark its provenance, and recommend Verify
                # instead of forcing the operator through another full Learn.
                if not usable and len(measured_axes) == 2:
                    try:
                        azimuth = axes['azimuth']
                        elevation = axes['elevation']
                        reconstructed = learn_pixel_mount_transform(
                            azimuth['vector_px'], elevation['vector_px'],
                            (azimuth['step_degrees'], elevation['step_degrees']))
                        profile.update(reconstructed)
                        profile['reconstructed_from_retained_axes'] = True
                        inverse = profile.get('inverse_degrees_per_pixel')
                        usable = (isinstance(inverse, list) and len(inverse) == 2
                                  and all(isinstance(row, list) and len(row) == 2
                                          for row in inverse))
                    except (KeyError, TypeError, ValueError):
                        usable = False
                if usable:
                    profile = self._scale_orientation_profile_resolution(profile)
                    inverse = profile.get('inverse_degrees_per_pixel')
                partial = bool(measured_axes) and not usable
                if usable and profile.get('reconstructed_from_retained_axes'):
                    loaded_message = (
                        'Saved azimuth and elevation measurements were combined '
                        'into a working 2x2 mapping. Verify is recommended before '
                        'precision tracking.')
                elif usable and profile.get('rescaled_from_resolution'):
                    source_resolution = 'x'.join(map(
                        str, profile['rescaled_from_resolution']))
                    loaded_message = (
                        'Saved measured camera-to-mount mapping loaded for the '
                        f'current field from {source_resolution}; Verify is '
                        'recommended after a camera-mode change.')
                elif usable:
                    loaded_message = (
                        'Saved measured camera-to-mount mapping loaded and ready.')
                elif partial:
                    loaded_message = (
                        'Saved both axis measurements retained, but the combined '
                        'inverse mapping is not armed. Run Verify or relearn an '
                        'axis to rebuild/validate the profile.'
                        if len(measured_axes) == 2 else
                        'Saved ' + ', '.join(measured_axes) +
                        ' axis measurement retained; Learn will measure only the '
                        'missing axis.')
                else:
                    loaded_message = (
                        'Saved camera-to-mount mapping is incomplete; run Learn once.')
                profile.update(status=('loaded' if usable else
                                       'partial' if partial else 'invalid'), valid=usable,
                               warm_profile=True,
                               message=loaded_message)
                self.orientation_calibration = profile
                # Seed the new rolling history with the already-current saved
                # profile. Profiles overwritten before history existed cannot
                # be reconstructed, but the latest measured state is not lost.
                self._archive_orientation_profile(
                    self._orientation_profile_key(),
                    {key: value for key, value in profile.items()
                     if key not in ('status', 'valid', 'message',
                                    'phase', 'warm_profile')})
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            pass
        self._refresh_orientation_profile_history()

    def _refresh_orientation_profile_history(self):
        """Expose compatible calibration snapshots retained for ten days."""
        try:
            entries = json.loads(self.orientation_profile_history_path.read_text(
                encoding='utf-8'))
            if not isinstance(entries, list):
                entries = []
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            entries = []
        cutoff = time.time() - 10 * 24 * 60 * 60
        current_key = self._orientation_profile_key()
        matching = []
        for entry in entries:
            profile = (entry or {}).get('profile') or {}
            saved = float((entry or {}).get('saved_utc_epoch_s', 0) or 0)
            if saved < cutoff:
                continue
            exact = entry.get('profile_key') == current_key
            compatible = (
                profile.get('camera_device') == self.device and
                profile.get('width') and profile.get('height') and
                abs((float(profile.get('width')) /
                     float(profile.get('height'))) -
                    (float(self.width) / float(self.height))) < .02 and
                bool(profile.get('image_horizontal_reversed', False)) ==
                self.image_horizontal_reversed and
                bool(profile.get('image_vertical_reversed', False)) ==
                self.image_vertical_reversed and
                profile.get('profile_source', 'camera') ==
                ('transfer-function-test' if self.ui_mode == 'transfer' else 'camera'))
            if exact or compatible:
                matching.append({
                    'saved_utc_epoch_s': saved,
                    'valid': bool(profile.get('inverse_degrees_per_pixel')),
                    'measured_axes': [name for name in ('azimuth', 'elevation')
                                      if ((profile.get('axis_measurements') or {})
                                          .get(name) or {}).get('valid')]})
        self.orientation_profile_history = sorted(
            matching, key=lambda item: item['saved_utc_epoch_s'], reverse=True)

    def _archive_orientation_profile(self, profile_key, profile):
        """Retain changed measured profile snapshots for ten rolling days."""
        if not (profile.get('inverse_degrees_per_pixel') or
                profile.get('axis_measurements')):
            self._refresh_orientation_profile_history()
            return
        try:
            entries = json.loads(self.orientation_profile_history_path.read_text(
                encoding='utf-8'))
            if not isinstance(entries, list):
                entries = []
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            entries = []
        now = time.time()
        cutoff = now - 10 * 24 * 60 * 60
        entries = [entry for entry in entries
                   if float((entry or {}).get('saved_utc_epoch_s', 0) or 0) >= cutoff]
        fingerprint = json.dumps(
            {key: value for key, value in profile.items()
             if key != 'saved_utc_epoch_s'},
            sort_keys=True, separators=(',', ':'))
        duplicate = any(
            entry.get('profile_key') == profile_key and
            json.dumps({key: value for key, value in
                        ((entry.get('profile') or {}).items())
                        if key != 'saved_utc_epoch_s'},
                       sort_keys=True, separators=(',', ':')) == fingerprint
            for entry in entries[-3:])
        if not duplicate:
            entries.append({
                'saved_utc_epoch_s': now, 'profile_key': profile_key,
                'profile': dict(profile)})
        self.orientation_profile_history_path.parent.mkdir(
            parents=True, exist_ok=True)
        temporary = self.orientation_profile_history_path.with_suffix('.tmp')
        temporary.write_text(
            json.dumps(entries, indent=2, sort_keys=True), encoding='utf-8')
        temporary.replace(self.orientation_profile_history_path)
        self._refresh_orientation_profile_history()

    def _save_orientation_profile(self, calibration):
        self.orientation_profile_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            payload = json.loads(self.orientation_profile_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, json.JSONDecodeError):
            payload = {}
        profile = {key: value for key, value in calibration.items()
                   if key not in ('status', 'valid', 'message', 'phase', 'warm_profile')}
        profile.update(camera_device=self.device, width=self.width, height=self.height,
                       telescope_host=self.hil_route_target or self.hil_host,
                       image_horizontal_reversed=self.image_horizontal_reversed,
                       image_vertical_reversed=self.image_vertical_reversed,
                       profile_source=('transfer-function-test'
                                       if self.ui_mode == 'transfer' else 'camera'),
                       saved_utc_epoch_s=time.time())
        profile_key = self._orientation_profile_key()
        payload[profile_key] = profile
        temporary = self.orientation_profile_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding='utf-8')
        temporary.replace(self.orientation_profile_path)
        self._archive_orientation_profile(profile_key, profile)
        self._audit('orientation_mapping_saved', profile_key=profile_key,
                    resolution=[self.width, self.height],
                    axis_measurements=profile.get('axis_measurements'),
                    matrix_px_per_degree=profile.get('matrix_px_per_degree'),
                    inverse_degrees_per_pixel=profile.get('inverse_degrees_per_pixel'))

    def set_backlash_seed(self, azimuth_positive, azimuth_negative,
                          elevation_positive, elevation_negative):
        """Save directional priors; a live measurement still replaces them."""
        if (self.orientation_calibration_thread and
                self.orientation_calibration_thread.is_alive()):
            raise ValueError('Wait for learning to finish or abort it before applying training values')
        values = [float(azimuth_positive), float(azimuth_negative),
                  float(elevation_positive), float(elevation_negative)]
        if any(not math.isfinite(value) or value < 0 or value > 1.0
               for value in values):
            raise ValueError('Backlash training values must be 0.000 to 1.000 degrees')
        prior = self.orientation_calibration.get('backlash_seed') or {}
        seed = {}
        for name, positive, negative in (('azimuth', *values[:2]),
                                         ('elevation', *values[2:])):
            previous = prior.get(name) or {}
            # The GUI displays three decimals. Applying the other axis should
            # retain the precision and provenance of an unchanged measured pair.
            if all(previous.get(key) is not None and
                   (value == previous[key] or value == round(previous[key], 3))
                   for key, value in (('positive_degrees', positive),
                                      ('negative_degrees', negative))):
                seed[name] = dict(previous)
            else:
                seed[name] = {'positive_degrees': positive,
                              'negative_degrees': negative,
                              'source': 'operator-provided prior'}
        calibration = dict(self.orientation_calibration)
        calibration['backlash_seed'] = seed
        calibration['message'] = (
            'Directional backlash training values saved. Learn will use them '
            'as starting estimates and replace them with measured results.')
        self.orientation_calibration = calibration
        self._save_orientation_profile(calibration)

    def clear_orientation_profile(self):
        if self.hil_enabled or (self.orientation_calibration_thread
                                and self.orientation_calibration_thread.is_alive()):
            raise ValueError('Turn tracking output OFF and wait for soft start to finish')
        try:
            payload = json.loads(self.orientation_profile_path.read_text(encoding='utf-8'))
        except (OSError, ValueError, json.JSONDecodeError):
            payload = {}
        payload.pop(self._orientation_profile_key(), None)
        self.orientation_profile_path.parent.mkdir(parents=True, exist_ok=True)
        self.orientation_profile_path.write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding='utf-8')
        self._invalidate_orientation('Saved mapping cleared; run soft start before tracking.')

    def reload_orientation_profile(self):
        """Explicitly restore this camera/orientation's persisted mapping."""
        if self.hil_enabled or (self.orientation_calibration_thread and
                                self.orientation_calibration_thread.is_alive()):
            raise ValueError(
                'Turn tracking output OFF and wait for learning to finish '
                'before reloading a saved mapping')
        prior = self.orientation_calibration
        self._load_orientation_profile()
        if not self.orientation_calibration.get('warm_profile'):
            self.orientation_calibration = prior
            raise ValueError(
                'No saved mapping matches this camera, resolution and image orientation')
        self.orientation_calibration['message'] = (
            'Saved mapping reloaded. Select Verify to check it without '
            'replacing the stored measurements.')

    def load_orientation_profile_snapshot(self, saved_utc_epoch_s):
        """Load one timestamped calibration snapshot from ten-day history."""
        if self.hil_enabled or (self.orientation_calibration_thread and
                                self.orientation_calibration_thread.is_alive()):
            raise ValueError(
                'Turn tracking output OFF and wait for learning to finish '
                'before loading a historical mapping')
        requested = float(saved_utc_epoch_s)
        try:
            entries = json.loads(self.orientation_profile_history_path.read_text(
                encoding='utf-8'))
        except (OSError, TypeError, ValueError, json.JSONDecodeError):
            entries = []
        entry = next((item for item in entries
                      if abs(float(item.get('saved_utc_epoch_s', 0)) - requested) < .01),
                     None)
        if not entry:
            raise ValueError('The selected saved calibration is no longer available')
        profile = dict(entry.get('profile') or {})
        inverse = profile.get('inverse_degrees_per_pixel')
        axes = profile.get('axis_measurements') or {}
        usable = (isinstance(inverse, list) and len(inverse) == 2 and
                  all(isinstance(row, list) and len(row) == 2 for row in inverse))
        measured_axes = [name for name in ('azimuth', 'elevation')
                         if (axes.get(name) or {}).get('valid')]
        if not usable and len(measured_axes) == 2:
            try:
                azimuth = axes['azimuth']
                elevation = axes['elevation']
                profile.update(learn_pixel_mount_transform(
                    azimuth['vector_px'], elevation['vector_px'],
                    (azimuth['step_degrees'], elevation['step_degrees'])))
                profile['reconstructed_from_retained_axes'] = True
                inverse = profile.get('inverse_degrees_per_pixel')
                usable = (isinstance(inverse, list) and len(inverse) == 2 and
                          all(isinstance(row, list) and len(row) == 2
                              for row in inverse))
            except (KeyError, TypeError, ValueError):
                usable = False
        if usable:
            profile = self._scale_orientation_profile_resolution(profile)
        profile.update(
            status='loaded' if usable else 'partial', valid=usable,
            warm_profile=True, loaded_history_utc_epoch_s=requested,
            message=(
                'Historical mapping loaded. Run Verify to check it without '
                'replacing the archived snapshot.' if usable else
                'Historical partial mapping loaded for ' +
                ', '.join(measured_axes) + '; verify or learn the selected axis.'))
        self.orientation_calibration = profile

    def _discard_saved_orientation(self):
        try:
            payload = json.loads(self.orientation_profile_path.read_text(encoding='utf-8'))
            payload.pop(self._orientation_profile_key(), None)
            self.orientation_profile_path.write_text(
                json.dumps(payload, indent=2, sort_keys=True), encoding='utf-8')
        except (OSError, ValueError, json.JSONDecodeError):
            pass

    def _return_to_last_lock_after_fault(self):
        marker = self.hil_last_locked_marker
        if not marker or not self.hil_controller:
            return
        try:
            self.orientation_cancel.clear()
            self._probe_target(marker['azimuth_degrees'], marker['elevation_degrees'], timeout=4)
            self.hil_controller.pause()
        except (ConnectionError, RuntimeError, ValueError):
            self.hil_controller.pause()

    def _poll_bridge_management(self, force=False):
        now = time.monotonic()
        if not self.hil_host or (not force and now < self.bridge_status_next_poll):
            return self.bridge_status
        previous_status = dict(self.bridge_status)
        self.bridge_status_next_poll = now + 2.0
        sock = None
        try:
            sock = socket.create_connection((self.hil_host, 3000), .35)
            sock.settimeout(.35)

            def read(command):
                sock.sendall(command.encode('ascii') + b'\n')
                data = bytearray()
                deadline = time.monotonic() + .7
                while len(data) < 16384 and time.monotonic() < deadline:
                    chunk = sock.recv(min(4096, 16384 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if b'\n> ' in data:
                        break
                return data.decode('utf-8', 'replace').strip().rstrip('>').strip()

            version = read('version')
            if not version.startswith('COSMOSBridge-AMW007-'):
                self.bridge_management_ever_reachable = True
                self.bridge_management_seen_since_restart = True
                self.bridge_status = {
                    'management_reachable': True, 'verified_proxy': False,
                    'activation_state': 'identity_unverified',
                    'version': version,
                    'message': 'Endpoint answered on management port but is not the verified Control Bridge.'}
            else:
                self.bridge_management_ever_reachable = True
                self.bridge_management_seen_since_restart = True
                identity = json.loads(read('get cosmos.proxy'))
                telemetry = json.loads(read('get cosmos.telemetry'))
                cached_positions = telemetry.get('positions', {})
                cached_ages = [float(item.get('age_seconds'))
                               for item in cached_positions.values()
                               if item.get('age_seconds') is not None]
                reported_upstream = str(
                    identity.get('upstream_state') or '').lower()
                if reported_upstream in ('unreachable', 'disconnected'):
                    upstream_state = 'unreachable'
                elif reported_upstream in ('starting', 'connecting'):
                    upstream_state = 'connecting'
                elif len(cached_ages) >= 2:
                    upstream_state = ('confirmed' if
                        max(cached_ages) <= self.hil_feedback_timeout_seconds
                        else 'stale')
                else:
                    upstream_state = 'unknown'
                self.bridge_status = {
                    'management_reachable': True, 'verified_proxy': True,
                    'activation_state': 'active',
                    'version': version, 'ready': bool(identity.get('ready')),
                    'data_port': identity.get('data_port'),
                    'transport': identity.get('transport'),
                    'scope_profile_id': identity.get('profile_id'),
                    'background_reads': identity.get('background_reads'),
                    'background_read_defaults': identity.get('background_read_defaults'),
                    'background_read_error': identity.get('background_read_error'),
                    'management_port': identity.get('management_port'),
                    'cached_positions': cached_positions,
                    'telescope_upstream_state': upstream_state,
                    'telescope_upstream_endpoint': identity.get(
                        'upstream_endpoint'),
                    'telescope_upstream_last_error': identity.get(
                        'last_upstream_error'),
                    'telescope_upstream_retry_count': identity.get(
                        'retry_count'),
                    'telescope_upstream_next_retry_seconds': identity.get(
                        'next_retry_seconds'),
                    'telescope_upstream_max_age_seconds': (
                        max(cached_ages) if cached_ages else None),
                    'message': (
                        'Bridge management API verified.'
                        if identity.get('ready') else
                        (f'Bridge is live; telescope endpoint '
                         f'{identity.get("upstream_endpoint") or "unknown"} '
                         f'is unreachable and automatic retries continue: '
                         f'{identity.get("last_upstream_error") or "no reply"}'
                         if upstream_state == 'unreachable' else
                         'Bridge is live and is connecting to the telescope endpoint.'))}
                if (upstream_state == 'confirmed' and
                        not self.bridge_service_restart_in_progress and
                        self.bridge_service_restart_result and
                        ('did not return' in self.bridge_service_restart_result or
                         'never became active' in self.bridge_service_restart_result.lower())):
                    self.bridge_service_restart_result = None
        except (OSError, ValueError, json.JSONDecodeError) as error:
            service_state = None
            try:
                service = subprocess.run(
                    ['/usr/bin/systemctl', '--user', 'is-active',
                     'celestron-bridge.service'],
                    capture_output=True, text=True, timeout=.75, check=False)
                service_state = service.stdout.strip() or None
            except (OSError, subprocess.SubprocessError):
                pass
            startup_failure = self._latest_bridge_startup_failure()
            if self.bridge_service_restart_in_progress:
                activation_state = 'restarting'
                message = (
                    'Bridge restarted; its management connection is not '
                    'initialized yet. Automatic recovery is waiting for the '
                    'status endpoint and fresh motor replies.')
            elif startup_failure.get('kind') == 'telescope_unreachable':
                activation_state = 'telescope_unreachable'
                message = (
                    f'TELESCOPE NETWORK ENDPOINT {self.hil_route_target or self.hil_host} '
                    'IS TEMPORARILY UNREACHABLE — automatic Bridge retries continue. '
                    'The module may rejoin at the same address without a reset. If '
                    'retries continue to fail, verify telescope power and Wi-Fi, '
                    'then use Recover Telescope Link.')
            elif startup_failure.get('kind') == 'aux_replies_missing':
                activation_state = 'startup_failed'
                message = (
                    'BRIDGE STARTUP FAILED — telescope accepted the network '
                    'connection but returned no motor/encoder replies. Disconnect '
                    'other telescope apps; verify telescope/AUX power, then press '
                    'Retry Bridge Startup.')
            elif self.bridge_management_ever_reachable:
                activation_state = 'lost_after_active'
                message = (
                    'Bridge status endpoint was previously live but is now lost. '
                    'Use Retry Bridge Startup; if it repeats, verify telescope/AUX '
                    'power and disconnect other telescope clients.')
            elif (self.bridge_service_restart_count > 0 and
                    not self.bridge_management_seen_since_restart):
                activation_state = 'startup_failed'
                message = (
                    'Bridge startup did not complete after the latest restart: '
                    'the status endpoint did not appear. The telescope network '
                    'endpoint may accept TCP while returning no AUX motor replies. '
                    'Disconnect other telescope apps, verify telescope/AUX power, '
                    'then use Retry Bridge Startup.')
            else:
                activation_state = 'never_active'
                message = (
                    'Bridge has not become active: its status endpoint has never '
                    'responded during this dashboard run.')
            if service_state in ('active', 'activating'):
                message += (f' The service is {service_state} and is retrying '
                            'startup verification.')
            self.bridge_status = {
                'management_reachable': False, 'verified_proxy': False,
                'activation_state': activation_state,
                'startup_failure': startup_failure,
                'service_state': service_state, 'message': message}
        finally:
            if sock:
                sock.close()
        previous_signature = (
            previous_status.get('management_reachable'),
            previous_status.get('verified_proxy'),
            previous_status.get('ready'),
            previous_status.get('telescope_upstream_state'),
            previous_status.get('service_state'))
        current_signature = (
            self.bridge_status.get('management_reachable'),
            self.bridge_status.get('verified_proxy'),
            self.bridge_status.get('ready'),
            self.bridge_status.get('telescope_upstream_state'),
            self.bridge_status.get('service_state'))
        if current_signature != previous_signature:
            self._audit('bridge_status_changed', origin='bridge-monitor',
                        previous=previous_status, current=self.bridge_status)
        return self.bridge_status

    @staticmethod
    def _latest_bridge_startup_failure():
        """Decode the newest failed Bridge report when management never starts."""
        data_root = Path(os.getenv(
            'COSMOS90GT_DATA_DIR', Path.home() / '.cosmos90gt'))
        try:
            reports = sorted(
                (data_root / 'logs').glob('*/report.json'),
                key=lambda item: item.stat().st_mtime, reverse=True)
            if not reports:
                return {}
            newest = reports[0]
            # Do not present an old historical fault as the cause of a new run.
            age_seconds = max(0.0, time.time() - newest.stat().st_mtime)
            if age_seconds > 300:
                return {}
            payload = json.loads(newest.read_text(encoding='utf-8'))
            errors = [str(item) for item in payload.get('errors', []) if item]
            combined = ' '.join(errors).lower()
            if 'encoder replies missing' in combined:
                kind = 'aux_replies_missing'
            elif ('refused' in combined or 'unreachable' in combined or
                  'timed out' in combined or 'timeout' in combined):
                kind = 'telescope_unreachable'
            elif errors:
                kind = 'bridge_startup_error'
            else:
                return {}
            return {'kind': kind, 'errors': errors,
                    'age_seconds': age_seconds, 'report': str(newest)}
        except (OSError, ValueError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _bridge_owns_persistent_link(bridge):
        return bool(bridge.get('verified_proxy') and bridge.get('management_reachable')
                    and (bridge.get('background_reads') or {}).get('heartbeat_enabled'))

    def _bridge_monitor(self):
        while not self.stop_event.is_set():
            if self.hil_route_target and not self.bridge_service_restart_in_progress:
                try:
                    if self._current_bridge_host() != self.hil_host:
                        self.bridge_service_restart_result = (
                            'The Pi LAN address changed; automatic Bridge recovery started.')
                        self.restart_bridge_service(
                            automatic=True, resume_tracking=self.hil_enabled)
                except OSError:
                    pass
            # Refresh the independent management heartbeat before deciding
            # whether a dashboard data-link fault warrants touching the
            # Bridge process. A live management endpoint means the cheaper,
            # less disruptive correction is to rebuild only this dashboard's
            # client socket first.
            self._poll_bridge_management(force=True)
            # An open dashboard socket is not proof that the Bridge is still
            # receiving telescope replies.  PositionController declares
            # feedback stale only after its configured watchdog expires.  If
            # that state persists, use management and upstream evidence to choose
            # between waiting for the relay and reconnecting the dashboard client.
            controller = self.hil_controller
            if (controller and not self.bridge_service_restart_in_progress and
                    not self.bridge_client_recovery_in_progress):
                status = controller.status()
                if (status.get('connection') != 'live' or
                        status.get('feedback_live') is False):
                    now = time.monotonic()
                    persistent_upstream_wait = bool(
                        self.bridge_status.get('management_reachable') and
                        self.bridge_status.get('verified_proxy') and
                        self.bridge_status.get('telescope_upstream_state') in
                        ('connecting', 'unreachable'))
                    if (self._bridge_owns_persistent_link(self.bridge_status)
                            and status.get('connection') == 'live'
                            and self.bridge_status.get('telescope_upstream_state') in ('stale', 'unknown')):
                        self.bridge_service_restart_result = 'Bridge is polling the telescope; awaiting upstream encoder replies.'
                        self.bridge_feedback_stale_since = None
                        self.stop_event.wait(2.)
                        continue
                    if persistent_upstream_wait:
                        endpoint = self.bridge_status.get(
                            'telescope_upstream_endpoint') or 'configured endpoint'
                        self.bridge_service_restart_result = (
                            f'Bridge management is live; telescope endpoint '
                            f'{endpoint} is '
                            f'{self.bridge_status.get("telescope_upstream_state")}. '
                            'The persistent Bridge is retrying upstream; the '
                            'dashboard will not restart it.')
                        self.bridge_feedback_stale_since = None
                        self.stop_event.wait(2.0)
                        continue
                    bridge_upstream_confirmed = bool(
                        self.bridge_status.get('management_reachable') and
                        self.bridge_status.get('verified_proxy') and
                        self.bridge_status.get('ready') and
                        self.bridge_status.get('telescope_upstream_state') ==
                        'confirmed')
                    dashboard_client_disconnected = (
                        status.get('connection') != 'live')
                    if self.bridge_feedback_stale_since is None:
                        self.bridge_feedback_stale_since = now
                    elif (now - self.bridge_feedback_stale_since >= 2.0 and
                          now - self.bridge_last_automatic_recovery >= (
                              self.bridge_client_only_recovery_cooldown_seconds
                              if (bridge_upstream_confirmed and
                                  dashboard_client_disconnected) else
                              self.bridge_automatic_recovery_cooldown_seconds)):
                        self.bridge_last_automatic_recovery = now
                        self.bridge_automatic_recovery_count += 1
                        # A single missed management poll is not proof that a
                        # previously verified Bridge process died. Always try
                        # the cheap dashboard-client reconnect first after we
                        # have ever verified this Bridge during the run. The
                        # client-recovery worker has its own 15-second deadline
                        # and checks supervisor ownership before escalating.
                        # This keeps the Bridge heartbeat/upstream TCP
                        # ownership intact through ordinary scheduler or socket
                        # gaps instead of manufacturing a full restart outage.
                        heartbeat_known = bool(
                            self.bridge_status.get('management_reachable') and
                            self.bridge_status.get('verified_proxy'))
                        self.bridge_service_restart_result = (
                            ('Bridge and upstream encoders are live; reconnecting '
                             'the disconnected dashboard motor client. '
                             if (bridge_upstream_confirmed and
                                 dashboard_client_disconnected) else
                             'Bridge heartbeat is live; ' if heartbeat_known else
                             'Bridge heartbeat is not yet confirmed; ') +
                            ('' if (bridge_upstream_confirmed and
                                    dashboard_client_disconnected) else
                             'reconnecting only the dashboard motor client first. ')
                            +
                            'Automatic recovery does not restart the Bridge from '
                            'one missing or startup-delayed heartbeat sample.')
                        self._start_bridge_client_recovery()
                else:
                    self.bridge_feedback_stale_since = None
            self.stop_event.wait(2.0)

    def reconnect_bridge_client(self, preserve_tracking=False):
        """Restart this dashboard's motor link without restarting Control Bridge."""
        if not self.hil_host and not self.hil_route_target:
            raise ValueError('No bridge endpoint was configured at launch')
        if self.hil_enabled:
            # Pause the old command producer, but allow automatic recovery to
            # retain the user's ON intent and selected feature for re-arming
            # after both encoders become fresh on the replacement socket.
            self.hil_controller.pause()
            self.hil_enabled = False
        self._stop_position_controller()
        self._refresh_bridge_host()
        self.hil_controller = self._new_position_controller()
        # Queue Stop even before the replacement client has completed its
        # socket handshake.  PositionController also sends a Stop burst as its
        # first AUX motor command, preventing a lost/stale prior command from
        # resuming during recovery.
        self.hil_controller.manual_stop()
        self.bridge_manual_reconnects += 1
        if not preserve_tracking:
            self.hil_previous_target = None
            self.hil_last_visible_target = None
            self.hil_current_target = None
            self.hil_commanded_target = None
        self.hil_error = 'Dashboard bridge connection restarted; waiting for both fresh encoders.'
        self.bridge_status_next_poll = 0.0
        return self.hil_controller.status()

    def _start_bridge_client_recovery(self):
        """Recover a lost dashboard data socket before restarting the Bridge.

        The management endpoint is an independent heartbeat. When it remains
        live, restarting the Bridge needlessly tears down a healthy upstream
        telescope connection. Preserve the selected target and operator's ON
        request, rebuild only PositionController, and re-arm after both motor
        replies are current. Escalate to a service restart only if this route
        cannot restore fresh feedback.
        """
        if (self.bridge_client_recovery_thread and
                self.bridge_client_recovery_thread.is_alive()):
            return
        resume_tracking = bool(self.hil_enabled and self.last_selected)
        selection_generation = self.target_selection_generation
        self.bridge_client_recovery_in_progress = True

        def worker():
            try:
                self.reconnect_bridge_client(
                    preserve_tracking=resume_tracking)
                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline:
                    status = self.hil_controller.status()
                    if self._motor_feedback_confirmed(status):
                        with self.lock:
                            resume = (resume_tracking and selection_generation == self.target_selection_generation
                                      and not self.optical_selection_expired)
                            if resume:
                                self.set_hil_enabled(True)
                        self.bridge_service_restart_result = (
                            'Dashboard motor client recovered; the Control '
                            'Bridge was not restarted.' +
                            (' Tracking resumed automatically.'
                             if resume else ''))
                        self.hil_error = None
                        self.bridge_feedback_stale_since = None
                        return
                    if self.stop_event.wait(.1):
                        return
                self.bridge_service_restart_result = (
                    'Dashboard client reconnect did not restore both encoders; '
                    'checking the independent Bridge heartbeat before escalation.')
                bridge = self._poll_bridge_management(force=True)
                if (bridge.get('management_reachable') and
                        bridge.get('verified_proxy') and bridge.get('ready') and
                        bridge.get('telescope_upstream_state') == 'confirmed'):
                    self.bridge_service_restart_result = (
                        'Bridge and telescope encoder replies remain healthy; '
                        'the dashboard client reconnect will retry without '
                        'restarting the Bridge.')
                elif (bridge.get('management_reachable') and
                      bridge.get('verified_proxy') and
                      bridge.get('telescope_upstream_state') in
                      ('connecting', 'unreachable')):
                    self.bridge_service_restart_result = (
                        'Persistent Bridge management remains live and is '
                        'retrying the telescope upstream. The dashboard did '
                        'not restart the Bridge; it will reconnect its motor '
                        'client after the upstream is verified.')
                elif self._bridge_owns_persistent_link(bridge):
                    self.bridge_service_restart_result = 'Bridge connection retained; waiting for telescope replies.'
                else:
                    self.bridge_service_restart_result = (
                        'Dashboard client reconnect did not restore both encoders; '
                        'escalating to a Control Bridge restart.')
                    self.restart_bridge_service(
                        automatic=True, resume_tracking=resume_tracking,
                        selection_generation=selection_generation)
            except (ConnectionError, RuntimeError, ValueError) as error:
                if self._bridge_owns_persistent_link(self._poll_bridge_management(force=True)):
                    self.bridge_service_restart_result = f'Dashboard client will retry. Bridge heartbeat remains active. {error}'
                    return
                self.bridge_service_restart_result = (
                    f'Dashboard client recovery failed: {error}; escalating '
                    'to a Control Bridge restart.')
                self.restart_bridge_service(
                    automatic=True, resume_tracking=resume_tracking,
                    selection_generation=selection_generation)
            finally:
                self.bridge_client_recovery_in_progress = False

        self.bridge_client_recovery_thread = threading.Thread(
            target=worker, name='bridge-client-recovery', daemon=True)
        self.bridge_client_recovery_thread.start()

    def recover_telescope_link(self):
        """Run the least-disruptive complete recovery chain immediately."""
        if (self.bridge_client_recovery_in_progress or
                self.bridge_service_restart_in_progress):
            return
        self.bridge_last_automatic_recovery = time.monotonic()
        self.bridge_automatic_recovery_count += 1
        self.bridge_service_restart_result = (
            'Operator requested telescope-link recovery; reconnecting only the '
            'dashboard motor client first.')
        self._start_bridge_client_recovery()

    def _automatic_recovery_wait_seconds(self):
        """Seconds until another automatic recovery may start."""
        if (self.bridge_feedback_stale_since is None or
                self.bridge_client_recovery_in_progress or
                self.bridge_service_restart_in_progress):
            return 0.0
        return max(
            0.0,
            self.bridge_automatic_recovery_cooldown_seconds -
            (time.monotonic() - self.bridge_last_automatic_recovery))

    @staticmethod
    def _motor_feedback_confirmed(status):
        """Require a live socket and fresh replies from both motor axes."""
        positions = (status or {}).get('positions') or {}
        return bool(
            (status or {}).get('connection') == 'live' and
            (status or {}).get('feedback_live') is True and
            all((positions.get(name) or {}).get('live') is True and
                (positions.get(name) or {}).get('encoder') is not None
                for name in ('Azimuth', 'Elevation')))

    def restart_bridge_service(self, automatic=False, resume_tracking=False,
                               selection_generation=None):
        """Restart the Pi user service, then rebuild and verify the motor link.

        The command and unit name are fixed; the browser cannot provide shell
        input.  This works without sudo because both services run under the
        same systemd user manager as the dashboard.
        """
        if selection_generation is None:
            selection_generation = self.target_selection_generation
        if self.bridge_service_restart_thread and self.bridge_service_restart_thread.is_alive():
            return
        if not self.hil_host and not self.hil_route_target:
            raise ValueError('No bridge endpoint was configured at launch')
        # This is also the recovery path for a stale socket that may have left
        # a motor-rate command latched. Cancel every producer and queue Stop
        # before tearing down the old connection.
        self.manual_stop()
        self.bridge_service_restart_in_progress = True
        self.bridge_management_seen_since_restart = False
        self.bridge_service_restart_started = time.monotonic()
        self.bridge_service_restart_result = (
            ('Automatic recovery requested' if automatic else 'Restart requested') +
            '; stopping the old motor link.')
        self.hil_error = self.bridge_service_restart_result

        def worker():
            try:
                self.bridge_service_restart_result = (
                    'Stage 1/4: releasing the dashboard motor connection.')
                self._stop_position_controller()
                result = subprocess.run(
                    ['/usr/bin/systemctl', '--user', 'stop', 'celestron-bridge.service'],
                    capture_output=True, text=True, timeout=20, check=False)
                if result.returncode:
                    detail = (result.stderr or result.stdout).strip()
                    raise RuntimeError(
                        'Control Bridge service stop failed' +
                        (f': {detail}' if detail else '.'))
                self.bridge_service_restart_result = (
                    'Stage 2/4: Bridge stopped; allowing the legacy Wi-Fi socket to close.')
                if self.stop_event.wait(self.bridge_recovery_quiet_seconds):
                    raise RuntimeError('Bridge recovery was cancelled during shutdown.')
                changed = self._refresh_bridge_host()
                self.bridge_service_restart_result = (
                    'Stage 3/4: starting the Bridge on ' + self.hil_host +
                    (' after refreshing the Pi LAN address.' if changed else '.'))
                result = subprocess.run(
                    ['/usr/bin/systemctl', '--user', 'start', 'celestron-bridge.service'],
                    capture_output=True, text=True, timeout=20, check=False)
                if result.returncode:
                    detail = (result.stderr or result.stdout).strip()
                    raise RuntimeError(
                        'Control Bridge service start failed' +
                        (f': {detail}' if detail else '.'))
                self.bridge_service_restart_count += 1
                self.bridge_service_restart_result = (
                    'Stage 3/4: waiting for the Bridge management endpoint.')
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    status = self._poll_bridge_management(force=True)
                    if status.get('verified_proxy'):
                        break
                    time.sleep(.25)
                else:
                    raise ConnectionError(
                        'Control Bridge restarted, but its management endpoint did not return.')

                self.hil_controller = self._new_position_controller()
                self.hil_controller.manual_stop()
                self.bridge_manual_reconnects += 1
                self.bridge_service_restart_result = (
                    'Stage 4/4: Bridge is running; waiting for both motor encoders.')
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    recovered_status = self.hil_controller.status()
                    if self._motor_feedback_confirmed(recovered_status):
                        with self.lock:
                            resume = (resume_tracking and self.last_selected and
                                      selection_generation == self.target_selection_generation)
                            if resume:
                                self.set_hil_enabled(True)
                        self.bridge_service_restart_result = (
                            'Control Bridge and motor link recovered successfully.' +
                            (' Tracking resumed automatically.'
                             if resume else ''))
                        self.hil_error = None
                        return
                    time.sleep(.1)
                raise ConnectionError(
                    'Control Bridge restarted, but fresh replies from both motors '
                    'did not arrive; recovery was not accepted.')
            except (OSError, subprocess.SubprocessError, ConnectionError,
                    RuntimeError, ValueError) as error:
                self.bridge_service_restart_result = str(error)
                self.hil_error = str(error)
            finally:
                if self.bridge_service_restart_started is not None:
                    self.bridge_service_last_restart_duration = (
                        time.monotonic() - self.bridge_service_restart_started)
                self.bridge_service_restart_in_progress = False

        self.bridge_service_restart_thread = threading.Thread(
            target=worker, name='bridge-service-restart', daemon=True)
        self.bridge_service_restart_thread.start()

    def _open_capture(self):
        session = CameraSession(self.device, self.width, self.height, self.requested_fps, self.source)
        session.shading_modes = self.shading_modes
        session.profiles_root = self.shading_path.parent / 'flat-fields'
        session.color_controls = self.reopen_color_controls.get(self.device, {})
        for key in ('camera_auto_exposure', 'camera_manual_exposure_us', 'camera_manual_gain',
                    'camera_exposure_strategy', 'camera_exposure_value'):
            setattr(session, key, getattr(self, key))
        capture = session.open()
        self.capture_imaging = session.imaging
        if capture is not None:
            self.camera_control_ranges = session.camera_control_ranges
            self.camera_capabilities = session.camera_capabilities
            self.camera_exposure_limit_us = session.camera_exposure_limit_us
            if session.detected_settings:
                with self.lock:
                    for camera in self.cameras:
                        if camera['device'] == session.device:
                            camera['settings'] = session.detected_settings
                            camera['settings_source'] = 'Picamera2 sensor modes and current output'
                            break
        return capture

    def _active_still_busy(self):
        imaging = getattr(self.capture, 'imaging', None)
        return imaging is not None and imaging.shot.locked()

    def set_lens_shading(self, role, device, mode):
        ring = self.imaging_ring(role, device)
        imaging = ring.imaging
        if type(mode) is bool:
            mode = 'base' if mode else 'off'
        if imaging.lens_shading_mode is None or mode not in ['base', 'off', *imaging.shading_profiles]:
            raise ValueError('This camera does not advertise switchable lens shading.')
        if imaging.shot.locked() or (ring is self.capture and (
                self.hil_enabled or self.orientation_calibration.get('status') == 'running')):
            raise ValueError('Finish the exposure, tracking or calibration before reopening this camera.')
        if imaging.lens_shading_mode == mode:
            return
        updated = dict(self.shading_modes)
        updated[imaging.shading_key] = mode
        self.shading_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.shading_path.with_suffix('.tmp')
        temporary.write_text(json.dumps(updated, sort_keys=True), encoding='utf-8')
        temporary.replace(self.shading_path)
        self.shading_modes = updated
        color = {k: v for k, v in imaging.settings.items() if k in ('AwbEnable', 'ColourGains', 'Saturation')}
        if ring is self.capture:
            self.reopen_color_controls[device] = color
            self.camera_reopen_requested = True
        else:
            worker = self.secondary_cameras[role]
            worker.session.shading_modes = updated
            worker.session.color_controls = color
            worker.reopen.set()

    def imaging_ring(self, role, device):
        ring = self.recording_ring(role)
        imaging = getattr(ring, 'imaging', None)
        if imaging is None or imaging.device_id != device or ring.stopping.is_set():
            raise ValueError('The selected camera role changed or is offline.')
        return ring

    def imaging_still(self, role, device, exposure_us):
        with self.lock:
            ring = self.imaging_ring(role, device)
            if exposure_us is None:
                samples = ring.recent(1)
                if not samples or not ring.status().get('imaging'):
                    raise ValueError('Waiting for a fresh camera frame.')
                sample = samples[0]
                return sample[2], sample[3].get('ExposureTime')
            if ring is self.capture and (self.hil_enabled or
                    self.orientation_calibration.get('status') == 'running'):
                raise ValueError('Stop tracking or learning before a timed still on the active camera.')
            if not ring.imaging.shot.acquire(blocking=False):
                raise ValueError('This camera is already taking a still.')
            ring.imaging.cancel.clear()
        try:
            return ring.imaging.timed_frame(ring, exposure_us)
        finally:
            ring.imaging.shot.release()

    def recording_ring(self, role):
        if role in ('active', self.camera_role):
            return self.capture
        worker = self.secondary_cameras.get(role)
        return worker.ring if worker and not worker.stopping.is_set() else None

    def _start_capture(self):
        device = self._open_capture()
        if not self.stop_event.is_set() and self.source in ('v4l2', 'picamera2', 'picamera', 'zwoasi'):
            ring = CameraFrameBuffer(device, self.source, self.buffer_depth, self.capture_imaging)
            ring.device_id = self.device
            return ring
        return device

    def _camera_control(self, method, *args):
        capture = self.capture
        if isinstance(capture, CameraFrameBuffer):
            return capture.control(method, *args)
        return getattr(capture, method)(*args)

    def _close_capture(self):
        capture, self.capture = self.capture, None
        if not capture:
            return
        if isinstance(capture, CameraFrameBuffer):
            imaging = capture.imaging
            if imaging is not None and imaging.source == 'picamera2':
                self.reopen_color_controls[imaging.device_id] = {
                    k: v for k, v in imaging.settings.items()
                    if k in ('AwbEnable', 'ColourGains', 'Saturation')}
            capture.close()
        elif self.source == 'picamera2':
            try:
                capture.stop()
            finally:
                capture.close()
        else:
            capture.release()
        self.camera_last_credible_gray = None
        self.camera_last_credible_mean = None
        self.camera_last_credible_statistics = None
        self.camera_transient_candidate_count = 0

    def _synthetic(self, index):
        if self.synthetic_scene == 'moon':
            return self._synthetic_moon(index)
        if self.tracker.polarity == 'dark':
            frame = np.full((self.height, self.width), 247, dtype=np.uint8)
            values = (10, 35, 65)
        else:
            frame = np.full((self.height, self.width), 8, dtype=np.uint8)
            values = (245, 215, 190)
        t = index / max(1, self.requested_fps)
        objects = (
            (self.width * (.30 + .18 * math.sin(t * 1.1)),
             self.height * (.45 + .22 * math.sin(t * .8)), 6, values[0]),
            (self.width * (.70 + .12 * math.sin(t * .7 + 1.2)),
             self.height * (.55 + .18 * math.sin(t * 1.3 + .4)), 9, values[1]),
            (self.width * (.50 + .30 * math.sin(t * .35 + 2.1)),
             self.height * (.25 + .08 * math.sin(t * 1.7)), 4, values[2]),
        )
        blink_value = values[1]
        blink_phase = 'steady'
        if self.synthetic_blink['enabled']:
            phase = t % self.synthetic_blink['period_seconds']
            fade_out = self.synthetic_blink['fade_out_seconds']
            hidden = self.synthetic_blink['hidden_seconds']
            fade_in = self.synthetic_blink['fade_in_seconds']
            background = 247 if self.tracker.polarity == 'dark' else 8
            if phase < fade_out:
                fraction = phase / fade_out
                blink_value = round(values[1] + (background - values[1]) * fraction)
                blink_phase = 'fading_out'
            elif phase < fade_out + hidden:
                blink_value = background
                blink_phase = 'hidden'
            elif phase < fade_out + hidden + fade_in:
                fraction = (phase - fade_out - hidden) / fade_in
                blink_value = round(background + (values[1] - background) * fraction)
                blink_phase = 'fading_in'
            else:
                blink_phase = 'visible'
        self.synthetic_blink['phase'] = blink_phase
        self.synthetic_blink['intensity'] = blink_value
        for object_index, (x, y, radius, value) in enumerate(objects):
            if object_index == 1:
                value = blink_value
            cv2.circle(frame, (int(x), int(y)), radius, value, -1)
        return frame

    def _synthetic_moon(self, index):
        """Render a moving textured lunar-style disc with known coordinates."""
        frame = np.full((self.height, self.width), 7, dtype=np.uint8)
        t = index / max(1, self.requested_fps)
        center_x = self.width * (.50 + .16 * math.sin(t * .22))
        center_y = self.height * (.50 + .10 * math.sin(t * .17 + .5))
        radius = max(36, round(min(self.width, self.height) * .28))
        center = (round(center_x), round(center_y))
        cv2.circle(frame, center, radius, 148, -1)
        cv2.circle(frame, (center[0] - round(radius * .08), center[1] -
                           round(radius * .06)), round(radius * .88), 177, -1)
        cv2.circle(frame, center, radius, 205, 2)
        craters = (
            (-.35, -.25, .10), (.20, -.30, .13), (-.10, .15, .09),
            (.34, .20, .11), (-.28, .32, .07), (.05, .38, .06),
            (.02, -.05, .045), (.42, -.08, .05))
        for offset_x, offset_y, size in craters:
            crater = (round(center_x + offset_x * radius),
                      round(center_y + offset_y * radius))
            crater_radius = max(3, round(size * radius))
            cv2.circle(frame, crater, crater_radius, 82, -1)
            cv2.circle(frame, (crater[0] - max(1, crater_radius // 4),
                               crater[1] - max(1, crater_radius // 4)),
                       max(2, round(crater_radius * .62)), 128, -1)
            cv2.circle(frame, crater, crater_radius, 212, 1)
        # The central-lower crater is a convenient deterministic click target.
        suggested = (center_x - .10 * radius, center_y + .15 * radius)
        ground_truth = None
        if self.synthetic_lock_offset is not None:
            ground_truth = [center_x + self.synthetic_lock_offset[0],
                            center_y + self.synthetic_lock_offset[1]]
        self.synthetic_scene_state = {
            'scene': 'moon', 'center': [center_x, center_y],
            'suggested_feature': list(suggested),
            'ground_truth': ground_truth,
            'frame_index': index}
        return frame

    def set_synthetic_scene(self, scene):
        if scene not in ('objects', 'moon'):
            raise ValueError('Synthetic scene must be Moving objects or Textured Moon')
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing the synthetic scene')
        self.synthetic_scene = scene
        self.synthetic_scene_state = {'scene': scene}
        self.synthetic_lock_offset = None
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self.tracker.clear_selection()
        self._reset_feature_guard(clear_reference=True)

    def _hybrid_target(self, frame, index):
        """Overlay one deterministic target while retaining the real camera frame."""
        height, width = frame.shape[:2]
        t = index / max(1, self.requested_fps)
        x = width * (.5 + .22 * math.sin(t * .45))
        y = height * (.5 + .18 * math.sin(t * .31 + .7))
        radius = max(6, round(min(width, height) * .015))
        # A dark rim plus bright core remains visible on bright or dark camera
        # scenes. Control uses the known synthetic coordinates directly; scene
        # thresholding cannot steal the target identity.
        cv2.circle(frame, (round(x), round(y)), radius + 3, 0, -1)
        cv2.circle(frame, (round(x), round(y)), radius, 255, -1)
        return {'track_id': 1, 'x': float(x), 'y': float(y),
                'bbox': [round(x - radius), round(y - radius),
                         radius * 2, radius * 2],
                'area': float(math.pi * radius * radius),
                'brightness': 255.0, 'confidence': 1.0,
                'missed': 0, 'selected': True, 'synthetic': True}

    @staticmethod
    def _wrapped_degrees_delta(current, origin):
        return (float(current) - float(origin) + 180.0) % 360.0 - 180.0

    def _transfer_path(self):
        """Return a one-way, 30-minute artificial-sky pan in camera pixels."""
        elapsed = time.monotonic() - self.transfer_path_started
        progress = max(0.0, min(1.0, elapsed / self.transfer_pan_duration_seconds))
        # Traverse 32% of the frame horizontally while a shallow half-sine
        # adds cross-axis motion.  At 640x480 this is only ~0.114 px/s in X,
        # slow enough for a 30-minute camera/motor/link stability soak.
        return (self.width * .32 * (progress - .5),
                self.height * .08 * math.sin(math.pi * progress))

    def _transfer_target(self, frame):
        """Render the real-encoder-driven artificial optical plant.

        Pixel position = moving object path - M * encoder displacement. The
        scene therefore moves opposite telescope motion. During Learn/Validate
        the path freezes so the learner measures only the encoder response.
        """
        height, width = frame.shape[:2]
        learning = self.orientation_calibration.get('status') == 'running'
        if learning:
            if self.transfer_frozen_path is None:
                self.transfer_frozen_path = self._transfer_path()
            path_x, path_y = self.transfer_frozen_path
        else:
            self.transfer_frozen_path = None
            path_x, path_y = self._transfer_path()

        positions = {}
        connection = 'disconnected'
        if self.hil_controller:
            status = self.hil_controller.status()
            connection = status.get('connection', 'unknown')
            positions = status.get('positions', {})
        azimuth = positions.get('Azimuth', {}).get('raw_degrees')
        elevation = positions.get('Elevation', {}).get('raw_degrees')
        encoder_live = connection == 'live' and azimuth is not None and elevation is not None
        if encoder_live and self.transfer_encoder_origin is None:
            self.transfer_encoder_origin = (float(azimuth), float(elevation))

        delta_azimuth = delta_elevation = 0.0
        if encoder_live and self.transfer_encoder_origin:
            delta_azimuth = self._wrapped_degrees_delta(
                azimuth, self.transfer_encoder_origin[0])
            delta_elevation = self._wrapped_degrees_delta(
                elevation, self.transfer_encoder_origin[1])
        coefficients = self.transfer_function
        plant_x = (coefficients['azimuth_x_px_per_degree'] * delta_azimuth
                   + coefficients['elevation_x_px_per_degree'] * delta_elevation)
        plant_y = (coefficients['azimuth_y_px_per_degree'] * delta_azimuth
                   + coefficients['elevation_y_px_per_degree'] * delta_elevation)
        x = width / 2 + path_x - plant_x
        y = height / 2 + path_y - plant_y
        radius = max(6, round(min(width, height) * .015))
        cv2.circle(frame, (round(x), round(y)), radius + 3, 0, -1)
        cv2.circle(frame, (round(x), round(y)), radius, 255, -1)
        self.transfer_state = {
            'encoder_live': encoder_live,
            'encoder_origin_degrees': self.transfer_encoder_origin,
            'encoder_delta_degrees': [delta_azimuth, delta_elevation],
            'path_offset_pixels': [path_x, path_y],
            'plant_offset_pixels': [plant_x, plant_y],
            'path_frozen_for_learning': learning,
            'path_mode': '30-minute-slow-pan',
            'path_elapsed_seconds': min(
                self.transfer_pan_duration_seconds,
                time.monotonic() - self.transfer_path_started),
            'path_duration_seconds': self.transfer_pan_duration_seconds,
            'coefficients': dict(coefficients),
        }
        return {'track_id': 1, 'x': float(x), 'y': float(y),
                'bbox': [round(x - radius), round(y - radius), radius * 2, radius * 2],
                'area': float(math.pi * radius * radius),
                'brightness': 255.0, 'confidence': 1.0,
                'missed': 0, 'selected': True, 'synthetic': True,
                'transfer_function_test': True}

    def set_transfer_function(self, azimuth_x, azimuth_y, elevation_x, elevation_y):
        if self.ui_mode != 'transfer':
            raise ValueError('Transfer terms can be changed only in Transfer-Function Test')
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before changing the transfer function')
        values = [float(value) for value in
                  (azimuth_x, azimuth_y, elevation_x, elevation_y)]
        if not all(math.isfinite(value) and abs(value) <= 1000 for value in values):
            raise ValueError('Each transfer term must be finite and within -1000 to 1000 px/degree')
        determinant = values[0] * values[3] - values[2] * values[1]
        scale = max(1.0, math.hypot(values[0], values[1]) *
                    math.hypot(values[2], values[3]))
        if abs(determinant) / scale < .05:
            raise ValueError('Transfer matrix is singular or nearly singular; use two distinct axis vectors')
        self.transfer_function = {
            'azimuth_x_px_per_degree': values[0],
            'azimuth_y_px_per_degree': values[1],
            'elevation_x_px_per_degree': values[2],
            'elevation_y_px_per_degree': values[3],
        }
        self.transfer_encoder_origin = None
        self.transfer_path_started = time.monotonic()
        self.transfer_frozen_path = None
        self._invalidate_orientation('Transfer function changed; run Learn / validate to identify it.')

    def simulate_orientation_learning(self):
        """Recover the Transfer Function mapping without moving hardware."""
        if self.ui_mode != 'transfer':
            raise ValueError('Run simulated training only in Transfer Function test mode')
        step = .05
        coefficients = self.transfer_function
        azimuth_vector = [
            coefficients['azimuth_x_px_per_degree'] * step,
            coefficients['azimuth_y_px_per_degree'] * step]
        elevation_vector = [
            coefficients['elevation_x_px_per_degree'] * step,
            coefficients['elevation_y_px_per_degree'] * step]
        learned = learn_pixel_mount_transform(
            azimuth_vector, elevation_vector, (step, step))
        counts = max(1, round(step * (1 << 24) / 360))
        seed = dict(self.orientation_calibration.get('backlash_seed') or {})
        axis_measurements = {}
        for name, vector in (('azimuth', azimuth_vector),
                             ('elevation', elevation_vector)):
            axis_seed = dict(seed.get(name) or {})
            axis_measurements[name] = {
                'valid': True, 'simulated': True,
                'vector_px': vector, 'step_degrees': step,
                'encoder_delta_counts': counts,
                'pixels_per_encoder_count': math.hypot(*vector) / counts,
                'backlash_characterization': {
                    **axis_seed, 'simulated_prior': True}}
        learned.update(
            status='learned', valid=True, simulated=True,
            profile_source='transfer-function-test',
            axis_measurements=axis_measurements,
            backlash_seed=seed,
            message=('Simulated visual lock and training passed. The transfer '
                     'matrix was recovered without motor movement; live encoder '
                     'and physical backlash validation remain separate.'))
        self.orientation_calibration = learned
        self._save_orientation_profile(learned)

    def _open_recording(self):
        self.log_directory.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())
        self.record_path = self.log_directory / f'vision-track-{stamp}.csv'
        self.record_stream = self.record_path.open('w', newline='', encoding='utf-8')
        self.record_writer = csv.writer(self.record_stream)
        self.record_writer.writerow((
            'utc_epoch_s', 'monotonic_ns', 'frame', 'state', 'selected_track_id',
            'x_px', 'y_px', 'error_x_px', 'error_y_px', 'bbox_x', 'bbox_y',
            'bbox_width', 'bbox_height', 'confidence', 'brightness',
            'object_count', 'capture_fps', 'processing_ms'))

    def _close_recording(self):
        if self.record_stream:
            self.record_stream.flush()
            self.record_stream.close()
        self.record_stream = self.record_writer = None

    def set_recording(self, enabled):
        with self.lock:
            self.record_requested = bool(enabled)

    @staticmethod
    def _mapping_determinant(calibration):
        matrix = (calibration or {}).get('inverse_degrees_per_pixel')
        if (not isinstance(matrix, (list, tuple)) or len(matrix) != 2 or
                any(not isinstance(row, (list, tuple)) or len(row) != 2
                    for row in matrix)):
            return None
        try:
            a, b = map(float, matrix[0])
            c, d = map(float, matrix[1])
            determinant = a * d - b * c
        except (TypeError, ValueError):
            return None
        return determinant if math.isfinite(determinant) else None

    def set_hil_enabled(self, enabled):
        if enabled and self._active_still_busy():
            raise ValueError('Wait for the active camera still to finish before tracking.')
        if enabled and self.optical_selection_expired:
            raise ValueError('Target lost. Select the target again before starting tracking.')
        if not self.hil_controller:
            raise ValueError('Hardware-loop mode was not enabled at launch')
        if enabled:
            if self.camera_role != 'tracking':
                raise ValueError(
                    'Assign the selected camera the Primary tracking camera role '
                    'before enabling motor output')
            status = self.hil_controller.status()
            if status.get('connection') != 'live':
                raise ValueError('Motor link is not live; wait for fresh encoder feedback')
            existing_mapping = self.orientation_calibration
            existing_determinant = self._mapping_determinant(existing_mapping)
            if (self.ui_mode in ('live', 'transfer') and
                    existing_mapping.get('valid') and
                    (existing_determinant is None or
                     abs(existing_determinant) < 1e-12)):
                raise ValueError(
                    'Center tracking is unavailable: the saved camera-to-mount '
                    'mapping is missing or singular. Clear/relearn the mapping '
                    'or deliberately use a provisional mapping.')
            if self.ui_mode == 'live' and not existing_mapping.get('valid'):
                # Never guess camera signs or scale in Live Mode. First retry
                # the persistent measured-profile loader (including compatible
                # resolution scaling); if that fails, require Learn or an
                # explicit historical-profile selection.
                self._load_orientation_profile()
                existing_mapping = self.orientation_calibration
                if not existing_mapping.get('valid'):
                    raise ValueError(
                        'Live tracking requires a measured camera-to-mount '
                        'mapping. Load the latest measured profile or run Learn; '
                        'provisional guessed-axis correction is disabled.')
                loaded_determinant = self._mapping_determinant(existing_mapping)
                if (loaded_determinant is None or
                        abs(loaded_determinant) < 1e-12):
                    raise ValueError(
                        'The measured camera-to-mount mapping is singular; '
                        'run Learn before tracking')
            if not status.get('local_reference_set'):
                self.hil_controller.reference(180, 0)
            self.hil_controller.arm()
            self.hil_enabled = True
            self._reset_vector_observations()
            self._reset_tracking_motion_profile()
            self.hil_dominant_axis = None
            self.hil_closeout_axis_latched = [False, False]
            self.hil_error = (
                'PROVISIONAL CENTER MAPPING — Center tracking is available, but '
                'camera rotation/cross-axis coupling has not been measured. Run '
                'Learn / validate motor mapping for calibrated centering.'
                if self.orientation_calibration.get('provisional') else None)
            self.soft_start_ramp_started = None
            self.orientation_history.clear()
            self.orientation_divergence_warning_active = False
            self.orientation_overshoot_grace_until = 0.0
            self.orientation_sanity = {'status': 'monitoring', 'message': None}
        else:
            self.hil_link_action_cancel.set()
            self.hil_link_action = None
            self.orientation_cancel.set()
            self.hil_enabled = False
            self.hil_controller.pause()
            self.heading_hint = None
            self._reset_tracking_motion_profile()
            self.hil_dominant_axis = None
            self.hil_axis_priority_state['active_axis'] = None
            self.hil_closeout_axis_latched = [False, False]
            self.soft_start_ramp_started = None
            self.orientation_history.clear()
            self.orientation_overshoot_grace_until = 0.0
            if not self.orientation_divergence_warning_active:
                self.orientation_sanity = {'status': 'idle', 'message': None}

    def manual_jog(self, axis, direction, rate, gesture_id=None):
        """Start/renew immediate operator jogging without optical calibration."""
        if not self.hil_controller:
            raise ValueError('Motor link is not connected; use Recover Bridge and Motor Link')
        axis_id = {'azimuth': 0x10, 'elevation': 0x11}.get(str(axis).lower())
        if axis_id is None:
            raise ValueError('Manual jog axis must be azimuth or elevation')
        if ((axis_id == 0x10 and self.manual_jog_horizontal_reversed) or
                (axis_id == 0x11 and self.manual_jog_vertical_reversed)):
            direction = -int(direction)
        if self.hil_enabled:
            self.set_hil_enabled(False)
        self.hil_controller.manual_jog(
            axis_id, int(direction), int(rate), .75,
            gesture_id=gesture_id, maximum_session_seconds=5.0)
        self.hil_error = None

    def set_manual_jog_orientation(self, horizontal_reversed=False,
                                   vertical_reversed=False):
        """Reverse only human jog-button commands, never tracking math."""
        self.manual_jog_horizontal_reversed = bool(horizontal_reversed)
        self.manual_jog_vertical_reversed = bool(vertical_reversed)

    def manual_stop(self):
        """Priority manual Stop; safe to call when the link is unavailable."""
        self.hil_enabled = False
        self.orientation_cancel.set()
        self.hil_current_target = None
        self.hil_commanded_target = None
        self.hil_target_rate = None
        self.hil_previous_target = None
        self._reset_tracking_motion_profile()
        if self.hil_controller:
            # Clear every automatic target/rate/manual request before asking
            # for the redundant Stop burst.  A red Stop must not stop a manual
            # jog only to have the optical loop renew motion on the next frame.
            self.hil_controller.pause()
            self.hil_controller.manual_stop()

    def zero_encoder_marker(self):
        """Put the current encoder position at the display center reference.

        This changes only the controller's relative session reference. It does
        not write raw motor encoders or establish celestial alignment. Active
        optical correction is briefly frozen, while the Bridge link and the
        operator's armed tracking request are retained.
        """
        if not self.hil_controller:
            raise ValueError('Motor link is not connected; use Recover Bridge and Motor Link')
        status = self.hil_controller.status()
        if status.get('connection') != 'live':
            raise ValueError('Fresh motor feedback is required to zero the encoder marker')
        self.hil_reference_rebasing = True
        try:
            self.hil_controller.freeze()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                status = self.hil_controller.status()
                if status.get('motion') in ('idle', 'paused', 'stale_target_stopped'):
                    break
                time.sleep(.02)
            else:
                raise RuntimeError('Motor motion did not pause; encoder marker was not changed')
            self.hil_controller.reference(180, 0)
            self.hil_previous_target = None
            self.hil_current_target = None
            self.hil_last_visible_target = None
            self.hil_target_rate = None
            self.hil_last_locked_marker = {
                'azimuth_degrees': 180.0, 'elevation_degrees': 0.0,
                'utc_epoch_s': time.time()}
            self.hil_error = ('Encoder marker zeroed at the center cross. This is a '
                              'relative session reference, not telescope alignment.')
        finally:
            self.hil_reference_rebasing = False

    def align_encoder_marker_to_selected_target(self):
        """Rebase the relative marker onto the selected optical centroid.

        This is display/session bookkeeping only. It neither writes the
        telescope's raw encoders nor sends a movement command. Active optical
        correction is briefly frozen while the operator's tracking request and
        warm Bridge link are retained.
        """
        if not self.last_selected:
            raise ValueError('Select and lock a live target first')
        if not self.hil_controller:
            raise ValueError('Motor link is not connected; use Recover Bridge and Motor Link')
        status = self.hil_controller.status()
        if status.get('connection') != 'live':
            raise ValueError('Fresh motor feedback is required to align the encoder marker')
        reference_azimuth, reference_elevation = hil_target_from_pixel(
            float(self.last_selected['x']), float(self.last_selected['y']),
            self.width, self.height, self.hil_display_span_degrees / 2)
        self.hil_reference_rebasing = True
        try:
            self.hil_controller.freeze()
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                status = self.hil_controller.status()
                if status.get('motion') in ('idle', 'paused', 'stale_target_stopped'):
                    break
                time.sleep(.02)
            else:
                raise RuntimeError(
                    'Motor motion did not pause; encoder marker was not changed')
            self.hil_controller.reference(
                reference_azimuth, reference_elevation)
            self.hil_previous_target = None
            self.hil_current_target = None
            self.hil_last_visible_target = None
            self.hil_target_rate = None
            self.hil_last_locked_marker = {
                'azimuth_degrees': reference_azimuth,
                'elevation_degrees': reference_elevation,
                'utc_epoch_s': time.time()}
            self.hil_error = (
                'Encoder marker aligned to the selected target for this '
                'display session. No telescope motion or encoder write occurred.')
        finally:
            self.hil_reference_rebasing = False

    def _run_when_motor_link_live(self, action, step=None, rate=None,
                                  freeze_exposure=True, force_full=False,
                                  axes=None, verify=False, fine_tune=False,
                                  advanced_fine_tune=False, measure_backlash=False):
        """Reconnect stale motor feedback, then perform the requested action."""
        if not self.hil_controller and not self.hil_host:
            raise ValueError('Motor control was not configured at launch')
        if self.hil_link_action_thread and self.hil_link_action_thread.is_alive():
            return
        if action == 'learn' and not self.last_selected:
            raise ValueError('Lock a stable visible feature before learning the mapping')
        if self.hil_controller and self._motor_feedback_confirmed(self.hil_controller.status()):
            if action == 'enable':
                self.set_hil_enabled(True)
            else:
                self.start_orientation_learning(
                    step, rate, freeze_exposure, force_full=force_full,
                    axes=axes, verify=verify, fine_tune=fine_tune,
                    advanced_fine_tune=advanced_fine_tune, measure_backlash=measure_backlash)
            return
        self.hil_link_action_cancel.clear()
        selection_generation = self.target_selection_generation
        self.hil_link_action = action
        self.hil_error = ('Reconnecting motor control; waiting for fresh azimuth and '
                          'elevation encoder replies.')

        def worker():
            try:
                if not (self.bridge_client_recovery_in_progress or self.bridge_service_restart_in_progress):
                    self.reconnect_bridge_client()
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and not self.hil_link_action_cancel.is_set():
                    controller = self.hil_controller
                    if controller and self._motor_feedback_confirmed(controller.status()):
                        if action == 'enable':
                            with self.lock:
                                if (selection_generation == self.target_selection_generation
                                        and not self.hil_link_action_cancel.is_set()):
                                    self.set_hil_enabled(True)
                        else:
                            self.start_orientation_learning(
                                step, rate, freeze_exposure,
                                force_full=force_full, axes=axes,
                                verify=verify, fine_tune=fine_tune,
                                advanced_fine_tune=advanced_fine_tune, measure_backlash=measure_backlash)
                        return
                    time.sleep(.1)
                if not self.hil_link_action_cancel.is_set():
                    raise ConnectionError(
                        'Motor reconnect timed out; no fresh reply from both axes. '
                        'Press START TRACKING to retry.')
            except (ConnectionError, RuntimeError, ValueError) as error:
                self.hil_enabled = False
                self.hil_error = str(error)
            finally:
                self.hil_link_action = None

        self.hil_link_action_thread = threading.Thread(
            target=worker, name=f'motor-link-{action}', daemon=True)
        self.hil_link_action_thread.start()

    def request_hil_enable(self):
        self._run_when_motor_link_live('enable')

    def request_orientation_learning(self, step=None, rate=None,
                                     freeze_exposure=True, force_full=False,
                                     axes=None, verify=False, fine_tune=False,
                                     advanced_fine_tune=False, measure_backlash=False):
        self._run_when_motor_link_live(
            'learn', step, rate, bool(freeze_exposure), bool(force_full),
            axes=axes, verify=bool(verify), fine_tune=bool(fine_tune),
            advanced_fine_tune=bool(advanced_fine_tune), measure_backlash=measure_backlash)

    def abort_orientation_learning(self):
        thread = self.orientation_calibration_thread
        if not (thread and thread.is_alive()):
            raise ValueError('No learning sequence is running')
        self.orientation_cancel.set()
        self.hil_enabled = False
        if self.hil_controller:
            self.hil_controller.pause()
        self.hil_error = (
            'Learning abort requested; Stop sent immediately. Completed axis '
            'measurements will be retained and the Bridge link remains available.')

    def set_hil_dispatch_rate(self, value):
        if not self.hil_controller:
            raise ValueError('Hardware-loop mode was not enabled at launch')
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing dispatch rate')
        self.hil_controller.set_dispatch_rate(value)
        self.hil_dispatch_rate_hz = self.hil_controller.dispatch_rate_hz

    def set_hil_feedback_timeout(self, value):
        if not self.hil_controller:
            raise ValueError('Hardware-loop mode was not enabled at launch')
        self.hil_controller.set_feedback_timeout(value)
        self.hil_feedback_timeout_seconds = self.hil_controller.feedback_timeout

    def set_hil_display_span(self, value):
        value = float(value)
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing display span')
        if value not in (.1, .5, 1, 5, 10):
            raise ValueError('Select a supported display span')
        self.hil_display_span_degrees = value

    def set_hil_travel_envelope(self, enabled, degrees=5):
        if not self.hil_controller:
            raise ValueError('Hardware-loop mode was not enabled at launch')
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing the travel envelope')
        self.hil_controller.set_travel_envelope(bool(enabled), degrees)
        self.hil_envelope_degrees = self.hil_controller.envelope
        # A travel envelope changes only the allowed displacement from the
        # controller's freshly rebased encoder origin. It does not change the
        # camera, image orientation, resolution, telescope axes, or the learned
        # pixel-to-mount transform. Invalidating the 2x2 mapping here caused a
        # Dynamic Tracking profile load to fall back to a provisional diagonal
        # matrix and could reverse a previously measured elevation correction.
        # Preserve the measured mapping across envelope/profile changes.

    def set_hil_loss_behavior(self, mode, coast_seconds=.5):
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing target-loss behavior')
        if mode not in ('stop', 'predictive-coast', 'return-last-lock'):
            raise ValueError('Select Stop, Predictive coast, or Return to last lock')
        coast_seconds = float(coast_seconds)
        if coast_seconds not in (.25, .5, .75, 1, 2, 3, 5):
            raise ValueError('Predictive coast must be 0.25, 0.5, 0.75, 1, 2, 3, or 5 seconds')
        self.hil_loss_mode = mode
        self.hil_coast_seconds = coast_seconds

    def set_vibration_filter(self, enabled, threshold_px=3):
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before changing vibration filtering')
        threshold_px = float(threshold_px)
        if not 0.5 <= threshold_px <= 25:
            raise ValueError('Vibration threshold must be 0.5–25 pixels')
        self.vibration_filter_enabled = bool(enabled)
        self.vibration_threshold_px = threshold_px
        self.vibration_filtered_point = None
        self.vibration_candidate = None
        self.vibration_candidate_frames = 0

    def set_precision_track(self, enabled, jitter_px, shake_filter):
        jitter_px = float(jitter_px)
        if not math.isfinite(jitter_px) or not .5 <= jitter_px <= 25:
            raise ValueError('Precision jitter tolerance must be 0.5 to 25 pixels')
        self.precision_progress.clear()
        self.precision_holding = True
        self.precision_track = bool(enabled)
        self.precision_jitter_px = jitter_px
        self.precision_shake_filter = bool(shake_filter)
        self.precision_samples.clear()
        self.precision_state = 'ready'
        self.hil_closeout_axis_latched = [False, False]
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0., 0.)

    def _precision_error(self, x, y, now):
        samples = self.precision_samples
        if samples and now - samples[-1][0] > .75:
            samples.clear()
        if not samples:
            self.precision_holding = True
        samples.append((now, x, y))
        # Close in normally across the field. Filter the final approach in
        # camera pixels so rotation of the guide camera cannot swap the axes.
        if math.hypot(x, y) > max(2 * self.hil_closeout_release_px, 6 * self.precision_jitter_px):
            self.precision_holding = False
            self.precision_state = 'centering requested'
            return x, y
        if len(samples) < 3:
            self.precision_state = 'sampling centroid'
            return 0., 0.
        a, b, c = samples
        tolerance = self.precision_jitter_px
        if self.precision_shake_filter and 0 <= now - self.hil_last_submit <= 2.:
            u = (b[1]-a[1], b[2]-a[2])
            v = (c[1]-b[1], c[2]-b[2])
            if (min(math.hypot(*u), math.hypot(*v)) > tolerance and
                    u[0]*v[0] + u[1]*v[1] < -.5 * math.hypot(*u)*math.hypot(*v)):
                self.precision_state = 'holding through post-move shake'
                return 0., 0.
        mx = sorted(item[1] for item in samples)[1]
        my = sorted(item[2] for item in samples)[1]
        radius = math.hypot(mx, my)
        if radius > tolerance:
            self.precision_holding = False
        elif radius <= tolerance * .5:
            self.precision_holding = True
        if self.precision_holding or x*mx + y*my <= 0:
            self.precision_state = 'within jitter or crossing aim'
            return 0., 0.
        self.precision_state = 'correcting persistent offset'
        return mx, my

    def _precision_stationary_axes(self, marker, errors, corrections, now):
        """Approach the calibrated residual on fresh evidence of a stalled axis."""
        result = list(corrections)
        replies = marker.get('reply_times') or ()
        if not self.hil_current_target or len(replies) != 2:
            self.precision_progress.clear()
            return result
        for i, axis in enumerate(('azimuth', 'elevation')):
            err, correction = errors[i], corrections[i]
            reply = replies[i]
            if now - reply > 1. or err * correction <= 0:
                self.precision_progress.pop(axis, None)
                continue
            position = marker[axis + '_degrees']
            state = self.precision_progress.get(axis)
            moved = state and abs((position - state['position'] + 180.) % 360. - 180.) >= .001
            direction = 1 if err > 0 else -1
            engaged = self.hil_backlash_state[axis].get('confirmed_direction') == direction
            improvement = state['initial_error'] - abs(err) if state else 0.
            closing = (improvement > 0 and state and abs(err) < state['initial_error'] * .85
                       and (self._pixel_magnitude_from_mount_step(
                           improvement if i == 0 else 0., improvement if i == 1 else 0.) or 0.) >= self.precision_jitter_px)
            if (not state or direction != state['direction']
                    or reply < state['reply'] or reply - state['reply'] > 1.
                    or (moved and not engaged) or closing):
                state = self.precision_progress[axis] = dict(
                    start=reply, position=position, direction=direction,
                    initial_error=abs(err), last_motion=reply, reply=reply)
            if moved:
                state.update(last_motion=reply, position=position)
            state['reply'] = reply
            elapsed = reply - state['start']
            # Measure time across encoder replies, so republishing a target cannot
            # restart the observation and repeating a cached reply cannot advance it.
            weight = min(1., max(0., (elapsed - 3.) / 3.))
            state['stationary_seconds'] = reply - state['last_motion']
            state['no_optical_progress_seconds'] = elapsed
            if weight and abs(correction) < abs(err):
                result[i] += weight * (err - correction)
            # A slow GoTo on the live mount settled about 0.02 degrees short.
            # Only try that final offset once the full optical correction has
            # already been requested or engaged motion fails to close the image error.
            reported_gap = self.hil_current_target.get(axis + '_degrees', position) - position
            if axis == 'azimuth':
                reported_gap = (reported_gap + 180.) % 360. - 180.
            if (elapsed > 6. and abs(err) <= .05 and err * reported_gap > 0
                    and (abs(reported_gap) >= .9 * abs(err) or engaged and moved or state.get('offset_active'))
                    and (self._pixel_magnitude_from_mount_step(
                        err if i == 0 else 0., err if i == 1 else 0.) or 0.) > self.precision_jitter_px / math.sqrt(2.)):
                extra = min(.020, (elapsed - 6.) * .0025)
                result[i] += math.copysign(extra, err)
                state['offset_active'] = True
        return result

    def _reset_vector_observations(self):
        self.precision_progress.clear()
        self.precision_samples.clear()
        self.vector_image_sample = None
        self.vector_scene_reference = None
        self.vector_image_rate = (0., 0.)
        self.vector_pending_point = None
        self.vector_identity = {}
        self.vector_mount_samples = deque(maxlen=32)
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0., 0.)
        self.vector_observation = {'state': 'collecting', 'speed_deg_s': 0.,
                                   'rate_deg_s': (0., 0.)}
        self.hil_last_visible_target = None
        self.hil_target_rate = None
        self.hil_previous_target = None

    def _expected_vector_point(self, now):
        """Predict only within the configured coast interval and field."""
        if not (self.hil_enabled and self.motion_coordination == 'vector'
                and self.vector_image_sample):
            return None
        seen, x, y = self.vector_image_sample
        dt = max(0., min(now - seen, self.hil_coast_seconds))
        vx, vy = self.vector_image_rate
        scene = self.frame_motion_state
        if (scene.get('available') and scene.get('response', 0.) >= .35 and
                0 < now - seen < .25 and abs(now - scene['monotonic']) < .25):
            # The scene shift is an alternative one-frame estimate when a
            # pointing step moves the field underneath a nearly fixed target.
            dx, dy = scene['shift_px']
            if math.hypot(dx, dy) > max(self.vibration_threshold_px, math.hypot(vx, vy) * dt):
                return x + dx, y + dy
        field = min(self.telemetry.get('width', self.width),
                    self.telemetry.get('height', self.height))
        scale = min(dt, .15 * field / max(1e-9, math.hypot(vx, vy)))
        return x + vx * scale, y + vy * scale

    def _background_supports_step(self, gray, dx, dy):
        """Check textured neighborhoods outside the ROI at the proposed displacement."""
        reference = getattr(self, 'vector_scene_reference', None)
        if gray is None or reference is None:
            return False
        previous, bbox = reference
        if gray.shape != previous.shape or math.hypot(dx, dy) > min(gray.shape[:2]) * .25:
            return False
        x, y, w, h = (int(round(v)) for v in bbox)
        dx, dy = int(round(dx)), int(round(dy))
        size = max(12, min(32, min(w, h) // 2))
        matches = 0
        for left, top in ((x-size, y), (x+w, y), (x-size, y+h-size),
                          (x+w, y+h-size), (x, y-size), (x+w-size, y-size),
                          (x, y+h), (x+w-size, y+h), (x-size, y-size),
                          (x+w, y-size), (x-size, y+h), (x+w, y+h)):
            if (min(left, left+dx) < 0 or min(top, top+dy) < 0 or
                    max(left, left+dx)+size > gray.shape[1] or
                    max(top, top+dy)+size > gray.shape[0]):
                continue
            patch = previous[top:top+size, left:left+size]
            if patch.std() < 6:
                continue
            shifted = gray[top+dy:top+dy+size, left+dx:left+dx+size]
            unchanged = gray[top:top+size, left:left+size]
            if shifted.std() < 6:
                continue
            score = cv2.matchTemplate(shifted, patch, cv2.TM_CCOEFF_NORMED)[0, 0]
            stationary = cv2.matchTemplate(unchanged, patch, cv2.TM_CCOEFF_NORMED)[0, 0]
            if score >= .80 and score >= stationary + .10:
                matches += 1
                if matches >= 2:
                    return True
        return False

    def _vector_centroid(self, selected, now, gray=None):
        """Validate image continuity before a new centroid can steer the mount."""
        point = (float(selected['x']), float(selected['y']))
        previous = self.vector_image_sample
        if previous:
            dt = max(.001, now - previous[0])
            dx, dy = point[0] - previous[1], point[1] - previous[2]
            vx, vy = self.vector_image_rate
            horizon = min(dt, .35)
            innovation = math.hypot(dx - vx * horizon, dy - vy * horizon)
            noise = max(2., self.vibration_threshold_px)
            width = self.telemetry.get('width', self.width)
            height = self.telemetry.get('height', self.height)
            gate = max(12., min(.08 * min(width, height),
                                math.hypot(*selected['bbox'][2:4])))
            # Allow credible turns at an established speed. A far-away box
            # cannot build a new velocity by repeatedly reporting itself.
            travel = min(.15 * min(width, height), math.hypot(vx, vy) * horizon)
            frame_motion = self.frame_motion_state
            # A finite motor step can shift the entire image between camera
            # frames. Corroborating background motion explains that shift.
            scene_dx, scene_dy = frame_motion.get('shift_px', (0., 0.))
            scene_agrees = (frame_motion.get('available') and
                            frame_motion.get('response', 0.) >= .35 and
                            frame_motion.get('previous_monotonic') == previous[0] and
                            frame_motion.get('monotonic') == now and
                            math.hypot(dx - scene_dx, dy - scene_dy) <= noise)
            context_agrees = (not scene_agrees and innovation > 2 * noise
                              and self.tracking_mode == 'feature-roi'
                              and self.hil_enabled and self.hil_current_target is not None
                              and self._background_supports_step(gray, dx, dy))
            scene_agrees = scene_agrees or context_agrees
            self.vector_identity = dict(innovation_px=innovation, jitter_threshold_px=noise,
                                        surrounding_features_agree=bool(context_agrees),
                                        expected_travel_px=travel, gross_jump_limit_px=gate + 2 * travel,
                                        scene_motion_agrees=bool(scene_agrees))
            if math.hypot(dx, dy) > gate + 2 * travel and innovation > gate and not scene_agrees:
                self.vector_pending_point = None
                self.vector_observation['state'] = 'jump rejected'
                if self.tracking_mode == 'feature-roi' and self.feature_reference_patch is not None:
                    self.feature_tracker = None
                    self.feature_reacquiring = True
                return None
            # A small displacement of the same template is common as finite
            # slews brake. Velocity extrapolation alone can make it look large.
            local_step = min(gate * .2, 4 * noise)
            continuous = (self.tracking_mode == 'feature-roi' and self.hil_enabled
                          and self.feature_invalid_frames == 0 and not self.feature_reacquiring
                          and math.hypot(dx, dy) <= local_step and innovation <= 2 * local_step)
            if innovation > max(2 * noise, travel) and not (scene_agrees or continuous):
                pending = self.vector_pending_point
                fps = self.telemetry.get('capture_fps') or 10.
                check_window = max(.5, min(2.5, 2. / max(.1, fps)))
                if (pending is None or now - pending[0] > check_window or
                        math.hypot(point[0] - pending[1], point[1] - pending[2]) >
                        max(gate, travel)):
                    self.vector_pending_point = (now, *point)
                    self.vector_observation['state'] = 'checking centroid'
                    return None
                # Seeing a distractor sitting at its new location repeatedly
                # supplies no evidence that the selected feature moved there.
                step_x, step_y = point[0] - pending[1], point[1] - pending[2]
                local_radius = max(2 * noise, gate * .4)
                if (min(innovation, math.hypot(dx, dy)) > local_radius and
                        math.hypot(step_x, step_y) <= noise):
                    self.vector_observation['state'] = 'waiting for original feature'
                    if self.tracking_mode == 'feature-roi' and self.feature_reference_patch is not None:
                        self.feature_tracker = None
                        self.feature_reacquiring = True
                    return None
            self.vector_image_rate = (0., 0.) if scene_agrees else (dx / dt, dy / dt)
            if self.vibration_filter_enabled and math.hypot(dx, dy) <= noise:
                anchor = self.vibration_filtered_point or point
                if math.hypot(anchor[0] - point[0], anchor[1] - point[1]) <= noise:
                    self.vibration_filtered_point = tuple(
                        .8 * old + .2 * new for old, new in zip(anchor, point))
                else:
                    self.vibration_filtered_point = point
            else:
                self.vibration_filtered_point = point
        else:
            self.vibration_filtered_point = point
        self.vector_pending_point = None
        self.vector_image_sample = (now, *point)
        self.vector_scene_reference = (gray, tuple(selected['bbox'])) if gray is not None else None
        x, y = self.vibration_filtered_point
        return dict(selected, raw_x=point[0], raw_y=point[1], x=x, y=y,
                    vibration_filtered=self.vibration_filter_enabled)

    def _filter_selected(self, selected, now=None, gray=None):
        if selected and self.tracking_mode == 'feature-roi':
            # CSRT can continue returning a mathematically valid rectangle
            # after most of the selected feature has left the image.  That is
            # not a credible optical lock.  Reject severely clipped boxes so
            # the mount freezes in-place instead of following background or
            # an effectively empty ROI.  A mildly clipped edge target remains
            # usable by the adaptive calibration routine below.
            frame_width = max(1, self.telemetry.get('width', self.width))
            frame_height = max(1, self.telemetry.get('height', self.height))
            box_x, box_y, box_width, box_height = selected['bbox']
            inside_width = max(0, min(frame_width, box_x + box_width) - max(0, box_x))
            inside_height = max(0, min(frame_height, box_y + box_height) - max(0, box_y))
            visible_fraction = ((inside_width * inside_height) /
                                max(1, box_width * box_height))
            center_inside = (0 <= selected['x'] < frame_width and
                             0 <= selected['y'] < frame_height)
            if not center_inside or visible_fraction < .72:
                return None
            if gray is not None and now is not None:
                selected = self._check_learning_identity(selected, gray, now)
        if selected and self.hil_enabled and self.motion_coordination == 'vector':
            return self._vector_centroid(selected, time.monotonic() if now is None else now, gray)
        if not selected or not self.vibration_filter_enabled:
            if selected:
                self.vibration_filtered_point = (float(selected['x']), float(selected['y']))
            return selected
        raw = (float(selected['x']), float(selected['y']))
        if self.vibration_filtered_point is None:
            self.vibration_filtered_point = raw
        distance = math.hypot(raw[0] - self.vibration_filtered_point[0],
                              raw[1] - self.vibration_filtered_point[1])
        if distance <= self.vibration_threshold_px:
            alpha = .2
            self.vibration_filtered_point = (
                self.vibration_filtered_point[0] * (1 - alpha) + raw[0] * alpha,
                self.vibration_filtered_point[1] * (1 - alpha) + raw[1] * alpha)
            self.vibration_candidate = None
            self.vibration_candidate_frames = 0
        else:
            if (self.vibration_candidate is not None and
                    math.hypot(raw[0] - self.vibration_candidate[0],
                               raw[1] - self.vibration_candidate[1]) <=
                    self.vibration_threshold_px):
                self.vibration_candidate_frames += 1
            else:
                self.vibration_candidate = raw
                self.vibration_candidate_frames = 1
            if self.vibration_candidate_frames >= 3:
                self.vibration_filtered_point = raw
                self.vibration_candidate = None
                self.vibration_candidate_frames = 0
        filtered = dict(selected)
        filtered['raw_x'], filtered['raw_y'] = raw
        filtered['x'], filtered['y'] = self.vibration_filtered_point
        filtered['vibration_filtered'] = True
        return filtered

    def set_synthetic_blink(self, enabled, fade_out, hidden, fade_in, period):
        if self.source != 'synthetic':
            raise ValueError('Blink testing is available only for the synthetic source')
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing blink timing')
        fade_out, hidden, fade_in, period = map(float,
                                                (fade_out, hidden, fade_in, period))
        if (not .1 <= fade_out <= 10 or not 0 <= hidden <= 10
                or not .1 <= fade_in <= 10 or not .5 <= period <= 30
                or fade_out + hidden + fade_in >= period):
            raise ValueError('Fade 0.1–10s, hidden 0–10s, period 0.5–30s; cycle must leave visible time')
        self.synthetic_blink.update(enabled=bool(enabled),
                                    fade_out_seconds=fade_out,
                                    hidden_seconds=hidden,
                                    fade_in_seconds=fade_in,
                                    period_seconds=period)

    def _reset_feature_guard(self, clear_reference=False):
        self.feature_similarity_baseline = 1.0
        self.feature_invalid_frames = 0
        self.feature_reacquiring = False
        self.feature_reacquire_candidate = None
        self.feature_reacquire_confirmations = 0
        self.feature_last_confirmed = None
        if clear_reference:
            self.heading_hint = None
            self.precision_samples.clear()
            self.feature_reference_patch = None
            self.optical_frame_periods.clear()
            self._cancel_optical_loss_timer()
            self.optical_last_seen = None
            self.optical_last_box = None

    def set_tracking_mode(self, mode, algorithm='CSRT', lock_size=True):
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing tracking mode')
        if mode not in ('threshold', 'feature-roi'):
            raise ValueError('Tracking mode must be Thresholded objects or Feature ROI')
        if mode == 'feature-roi':
            create_feature_tracker(algorithm, lock_size)
        self.tracking_mode = mode
        self.feature_algorithm = str(algorithm).upper()
        self.feature_lock_size = bool(lock_size)
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self.feature_initial_size = None
        self._reset_feature_guard(clear_reference=True)
        self.tracker.clear_selection()

    def set_operating_mode(self, mode):
        if self.hil_enabled:
            # A mode button must remain actionable. Stop active tracking before
            # changing its source instead of trapping the operator in a mode.
            self.set_hil_enabled(False)
        if mode not in ('live', 'hybrid', 'transfer', 'demo'):
            raise ValueError('Select Live, Hybrid Camera, Transfer-Function, or Demo Mode')
        self.ui_mode = mode
        self.optical_selection_expired = False
        # Hybrid and Transfer-Function Test deliberately keep the physical
        # camera capture draining. Their synthetic targets replace detector
        # output for control, but the live background exposes CSI/USB capture
        # failures that occur only while the mount is moving.
        self.desired_source = (camera_source_for_device(self.device)
                               if mode in ('live', 'hybrid', 'transfer') else 'synthetic')
        self.aim_mode = 'center'
        self.aim_point = (.5, .5)
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self.feature_initial_size = None
        self._reset_feature_guard(clear_reference=True)
        self.tracker.clear_selection()
        self.tracking_mode = 'feature-roi' if mode == 'live' else 'threshold'
        self.hil_previous_target = None
        self.hil_last_visible_target = None
        self.hil_current_target = None
        self.hil_commanded_target = None
        self.hil_error = None
        self.transfer_encoder_origin = None
        self.transfer_path_started = time.monotonic()
        self.transfer_frozen_path = None
        self._invalidate_orientation('Operating mode changed; soft start must be relearned.')
        self._load_orientation_profile()
        if not (self.thread and self.thread.is_alive()):
            self.start()

    def set_aim_mode(self, mode):
        if mode not in ('center', 'hold'):
            raise ValueError('Select Center target or Hold current frame position')
        self._reset_vector_observations()
        self.aim_mode = mode
        if mode == 'center':
            self.aim_point = (.5, .5)
        elif self.last_selected:
            width = max(1, self.telemetry.get('width', self.width))
            height = max(1, self.telemetry.get('height', self.height))
            self.aim_point = (self.last_selected['x'] / width,
                              self.last_selected['y'] / height)

    def set_image_orientation(self, horizontal, vertical):
        if horizontal not in ('normal', 'reversed') or vertical not in ('normal', 'reversed'):
            raise ValueError('Image orientation must be Normal or Reversed for each axis')
        requested = (horizontal == 'reversed', vertical == 'reversed')
        if requested == (self.image_horizontal_reversed,
                         self.image_vertical_reversed):
            return
        if self.hil_enabled:
            self.set_hil_enabled(False)
        self.image_horizontal_reversed = horizontal == 'reversed'
        self.image_vertical_reversed = vertical == 'reversed'
        self.clear_target()
        self._invalidate_orientation(
            'Preview orientation changed; select the feature again and relearn motor mapping.')
        self._load_orientation_profile()
        self.orientation_history.clear()
        self.orientation_sanity = {'status': 'idle', 'message': None}

    def _invalidate_orientation(self, message):
        backlash_seed = dict(
            self.orientation_calibration.get('backlash_seed') or {})
        self.orientation_calibration = {'status': 'not learned', 'valid': False,
                                        'message': message,
                                        'backlash_seed': backlash_seed}
        self.soft_start_ramp_started = None

    def _stable_feature_sample(self, after, timeout=6, minimum_samples=6):
        deadline = time.monotonic() + timeout
        minimum_samples = max(3, int(minimum_samples))
        reason = 'no new feature samples'
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.orientation_cancel.is_set():
                raise RuntimeError('Soft start canceled; motor output remains OFF')
            with self.lock:
                samples = [item for item in self.feature_samples if item[0] >= after]
                selected = self.last_selected
            if (self.orientation_exposure_expected is not None and
                    not self._orientation_exposure_matches()):
                # Never interpret a brightness-driven centroid displacement as
                # backlash or motor motion. Discard the pre-change window and
                # wait for fresh frames at the locked camera settings.
                reason = 'camera exposure or gain did not match the training lock'
                after = time.monotonic()
                time.sleep(.04)
                continue
            reason = (f'{len(samples)}/{minimum_samples} fresh centroid samples'
                      if selected else 'selected feature unavailable')
            if selected and len(samples) >= minimum_samples:
                box = selected.get('bbox') or [0, 0, 20, 20]
                frame_width = max(1, self.telemetry.get('width', self.width))
                frame_height = max(1, self.telemetry.get('height', self.height))
                edge_margin = max(2, round(min(frame_width, frame_height) * .01))
                box_x, box_y, box_width, box_height = map(float, box)
                expected_width, expected_height = (
                    self.orientation_feature_box_size or
                    self.feature_initial_size or (box_width, box_height))
                left_clipped = box_x <= edge_margin
                right_clipped = box_x + box_width >= frame_width - edge_margin
                top_clipped = box_y <= edge_margin
                bottom_clipped = box_y + box_height >= frame_height - edge_margin
                both_horizontal_edges = (
                    left_clipped and right_clipped and
                    expected_width >= frame_width - 2 * edge_margin)
                both_vertical_edges = (
                    top_clipped and bottom_clipped and
                    expected_height >= frame_height - 2 * edge_margin)
                observed_center_x = float(selected.get(
                    'x', box_x + box_width / 2))
                observed_center_y = float(selected.get(
                    'y', box_y + box_height / 2))
                virtual_center_x = observed_center_x
                virtual_center_y = observed_center_y
                if left_clipped and not right_clipped and expected_width > box_width:
                    virtual_center_x = box_x + box_width - expected_width / 2
                elif right_clipped and not left_clipped and expected_width > box_width:
                    virtual_center_x = box_x + expected_width / 2
                if top_clipped and not bottom_clipped and expected_height > box_height:
                    virtual_center_y = box_y + box_height - expected_height / 2
                elif bottom_clipped and not top_clipped and expected_height > box_height:
                    virtual_center_y = box_y + expected_height / 2
                # When an extended object spans both opposing edges, neither
                # silhouette edge identifies its hidden center. Do not abort:
                # retain the original virtual dimensions and use the selected
                # feature centroid's frame-to-frame displacement on that axis.
                # This supports a crater/texture lock inside a Moon-sized box.
                if both_horizontal_edges:
                    virtual_center_x = observed_center_x
                if both_vertical_edges:
                    virtual_center_y = observed_center_y
                if both_horizontal_edges or both_vertical_edges:
                    self.orientation_calibration[
                        'both_edge_centroid_continuity'] = True
                correction_x = virtual_center_x - observed_center_x
                correction_y = virtual_center_y - observed_center_y
                # Use a short rolling sample rather than a single centroid.
                # The median locates the cluster despite an isolated tracker
                # jump; the final inlier mean averages normal high-magnification
                # vibration without teaching that wobble as motor motion.
                recent = [(item[0], item[1] + correction_x,
                           item[2] + correction_y) for item in samples[-12:]]
                median_x = float(np.median([item[1] for item in recent]))
                median_y = float(np.median([item[2] for item in recent]))
                allowed_spread = max(1.5, min(5.0,
                    math.hypot(float(box[2]), float(box[3])) * .08))
                inliers = [item for item in recent
                           if math.hypot(item[1] - median_x,
                                         item[2] - median_y) <= allowed_spread]
                minimum_inliers = max(
                    minimum_samples, math.ceil(len(recent) * .70))
                reason = (f'{len(inliers)}/{minimum_inliers} required centroid samples '
                          f'within {allowed_spread:.1f} px of the median')
                if len(inliers) >= minimum_inliers:
                    center_x = float(np.mean([item[1] for item in inliers]))
                    center_y = float(np.mean([item[2] for item in inliers]))
                    jitter = max(math.hypot(item[1] - center_x,
                                            item[2] - center_y)
                                 for item in inliers)
                    self.orientation_calibration['last_sample_jitter_px'] = jitter
                    self.orientation_calibration['last_sample_count'] = len(inliers)
                    return center_x, center_y
            time.sleep(.04)
        phase = self.orientation_calibration.get('phase') or 'sampling'
        self._audit('learning_sample_timeout', origin='learning-worker',
                    phase=phase, reason=reason, timeout_seconds=timeout)
        raise RuntimeError(f'Optical sample timed out during {phase}: {reason}')

    def _return_to_probe_start(self, baseline, baseline_px):
        """Return to the starting encoders and sample the original feature."""
        self._probe_target(*baseline)
        return self._stable_feature_sample(time.monotonic(), timeout=4)

    def _selected_feature_frame_clearance(self):
        """Return pixels between the fixed feature box and its nearest edge."""
        with self.lock:
            selected = dict(self.last_selected or {})
        if not selected:
            return None
        width = float(self.telemetry.get('width', self.width))
        height = float(self.telemetry.get('height', self.height))
        box = selected.get('bbox') or []
        if len(box) < 4:
            return None
        box_width, box_height = (
            self.feature_initial_size or (float(box[2]), float(box[3])))
        center_x = float(selected.get('x', float(box[0]) + float(box[2]) / 2))
        center_y = float(selected.get('y', float(box[1]) + float(box[3]) / 2))
        return min(center_x - float(box_width) / 2,
                   width - (center_x + float(box_width) / 2),
                   center_y - float(box_height) / 2,
                   height - (center_y + float(box_height) / 2))

    def _rate_axis_displacement(self, axis, direction, distance, rate,
                                require_feature=True, optical_origin=None, optical_threshold=None):
        """Move one motor with native slew level 1-9 until encoders reach distance."""
        controller = self.hil_controller
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        address = 0x10 if axis == 0 else 0x11
        status = controller.status()
        self._require_learning_feedback(status, motor)
        start_count = status.get('positions', {}).get(motor, {}).get('encoder')
        if start_count is None:
            raise RuntimeError(f'Fresh {motor.lower()} encoder feedback is required')
        started = time.monotonic()
        controller.arm()
        controller.slew_rate(address, direction, int(rate))
        timeout = max(8, min(75, 8 + float(distance) * 80 / max(1, rate)))
        deadline = time.monotonic() + timeout
        lost_since = None
        previous_clearance = self._selected_feature_frame_clearance()
        try:
            while time.monotonic() < deadline:
                if self.orientation_cancel.is_set() or self.stop_event.is_set():
                    raise RuntimeError('Calibration canceled during probe')
                status = controller.status()
                self._require_learning_feedback(status, motor)
                count = status.get('positions', {}).get(motor, {}).get('encoder')
                if count is not None:
                    moved = abs(wrapped_encoder_delta(count, start_count) * 360 / (1 << 24))

                with self.lock:
                    visible = self.last_selected is not None
                clearance = self._selected_feature_frame_clearance()
                if (require_feature and self.tracking_mode == 'feature-roi' and
                        clearance is not None and previous_clearance is not None and
                        clearance <= 10 and clearance < previous_clearance - .25):
                    raise RuntimeError(
                        'Feature ROI reached the camera-frame boundary while moving '
                        'outward; Stop sent before the fixed box or centroid could '
                        'be clipped. Recenter the feature or reduce probe movement.')
                if clearance is not None:
                    previous_clearance = clearance
                if require_feature and not visible:
                    lost_since = lost_since or time.monotonic()
                    if time.monotonic() - lost_since >= .35:
                        raise RuntimeError('Selected feature was lost during rate-limited probe')
                else:
                    lost_since = None
                if count is not None and moved >= distance:
                    return status
                if optical_origin is not None and visible and count is not None and moved >= .003:
                    response = self._learning_motion_response(optical_origin, started)
                    if response and response[2] and response[1] >= optical_threshold:
                        return status
                time.sleep(.04)
            raise RuntimeError(
                f'Rate-{rate} probe did not reach {distance:.3f}\u00b0 before timeout')
        finally:
            controller.freeze()
            time.sleep(.20)

    @staticmethod
    def _require_learning_feedback(status, motor=None):
        """Require fresh encoders for calibration without changing tracking policy."""
        if status.get('connection') != 'live':
            raise ConnectionError('Motor link stopped responding during learning')
        if status.get('feedback_live') is False:
            raise ConnectionError(
                'Encoder feedback became stale during learning; Stop sent and '
                'no additional learning trials were started')
        if motor:
            position = status.get('positions', {}).get(motor, {})
            if position.get('live') is False:
                raise ConnectionError(
                    f'{motor} encoder feedback became stale during learning; '
                    'Stop sent and no additional learning trials were started')

    def _slew_axis_to_encoder_reference(self, axis, target, maximum_rate,
                                        tolerance=None):
        """Approach an encoder reference with the selected rate as a ceiling.

        Return cleanup is not another fixed-distance probe.  It continuously
        observes the encoder while the motor runs and automatically reduces
        the native slew level near the target.  A target crossing returns to
        the caller so backlash-aware cleanup can preload and approach again
        from its chosen direction instead of oscillating at a fixed rate.
        """
        tolerance = float(tolerance or self.ORIENTATION_RETURN_TOLERANCE_DEGREES)
        maximum_rate = max(1, min(9, int(maximum_rate)))
        controller = self.hil_controller
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        address = 0x10 if axis == 0 else 0x11

        def difference(current):
            return ((target - current + 180) % 360 - 180
                    if axis == 0 else target - current)

        def read_residual():
            status = controller.status()
            self._require_learning_feedback(status, motor)
            current = status.get('positions', {}).get(
                motor, {}).get('reference_degrees')
            if current is None:
                raise RuntimeError(
                    f'Cannot return: {motor.lower()} encoder is unavailable')
            return difference(float(current))

        initial = read_residual()
        if abs(initial) <= tolerance:
            return initial
        distance = abs(initial)
        rate = self._encoder_return_rate(maximum_rate, distance)
        effective_floor = 1
        initial_sign = 1 if initial > 0 else -1
        best = distance
        last_progress = time.monotonic()
        deadline = time.monotonic() + max(
            30, min(120, 15 + distance * 90 + maximum_rate * 5))
        controller.arm()
        controller.slew_rate(address, initial_sign, rate)
        try:
            while time.monotonic() < deadline:
                residual = read_residual()
                remaining = abs(residual)
                if remaining <= tolerance:
                    return residual
                if (1 if residual > 0 else -1) != initial_sign:
                    return residual
                desired_rate = max(
                    effective_floor,
                    self._encoder_return_rate(maximum_rate, remaining))
                if desired_rate != rate:
                    rate = desired_rate
                    controller.slew_rate(address, initial_sign, rate)
                    last_progress = time.monotonic()
                if remaining < best - .001:
                    best = remaining
                    last_progress = time.monotonic()
                elif time.monotonic() - last_progress > 4:
                    if rate < maximum_rate:
                        # Some native low levels do not overcome static load in
                        # every mount orientation. Escalate one level and keep
                        # the promoted level as the floor for this approach.
                        effective_floor = rate + 1
                        rate = effective_floor
                        controller.slew_rate(address, initial_sign, rate)
                        last_progress = time.monotonic()
                    else:
                        raise RuntimeError(
                            f'{motor} return made no progress toward its encoder '
                            f'reference; {remaining:.3f}° remains at maximum '
                            f'slew level {maximum_rate}')
                time.sleep(.04)
            residual = read_residual()
            raise RuntimeError(
                f'{motor} return did not reach its encoder reference; '
                f'{abs(residual):.3f}° remains at slew level {rate}')
        finally:
            controller.freeze()
            time.sleep(.20)

    @staticmethod
    def _encoder_return_rate(maximum_rate, remaining_degrees):
        """Choose a coarse-to-fine native level without exceeding the ceiling."""
        maximum_rate = max(1, min(9, int(maximum_rate)))
        distance = abs(float(remaining_degrees))
        if distance <= .05:
            return 1
        if distance <= .10:
            return min(maximum_rate, 2)
        if distance <= .25:
            return min(maximum_rate, 3)
        if distance <= .75:
            return min(maximum_rate, 4)
        return maximum_rate

    @staticmethod
    def _axis_return_strategy(backlash, attempts):
        accepted = next((item for item in reversed(attempts or [])
                         if item.get('result') == 'accepted'), None)
        if not accepted:
            return None
        return {'approach_direction': 1 if accepted.get('direction', 1) > 0 else -1,
                'backlash': dict(backlash or {})}

    def _return_to_probe_start_rate(self, baseline, baseline_px, rate,
                                    strategies=None, *, sample_after_return=True):
        """Return both encoder references at the selected bounded calibration rate.

        Earlier builds forced every return to rate 2.  A sequence of rejected
        probes can accumulate more than a degree of travel, and the COSMOS 90GT
        may not cover that distance at rate 2 before the bounded probe timeout.
        That left learning failed during cleanup even though the outward probe
        worked.  Use the operator-selected calibration rate for the return too;
        the encoder target still bounds travel and ``finally`` always freezes
        both motors.
        """
        strategies = strategies or {}
        return_tolerance = self.ORIENTATION_RETURN_TOLERANCE_DEGREES

        def difference_for(axis, target, current):
            return ((target - current + 180) % 360 - 180
                    if axis == 0 else target - current)

        def read_difference(axis, motor, target):
            status = self.hil_controller.status()
            self._require_learning_feedback(status, motor)
            current = status.get('positions', {}).get(
                motor, {}).get('reference_degrees')
            if current is None:
                raise RuntimeError(
                    f'Cannot return: {motor.lower()} encoder is unavailable')
            return difference_for(axis, target, current)

        def move_with_progress(axis, motor, target):
            return self._slew_axis_to_encoder_reference(
                axis, target, int(rate), return_tolerance)

        def close_reference(axis, motor, target, attempts):
            residual = read_difference(axis, motor, target)
            for _attempt in range(attempts):
                if abs(residual) <= return_tolerance:
                    return residual
                residual = move_with_progress(axis, motor, target)
            if abs(residual) > return_tolerance:
                raise RuntimeError(
                    f'{motor} did not return to its encoder reference; '
                    f'{abs(residual):.3f}° remains after {attempts} corrections')
            return residual

        for axis, motor in enumerate(('Azimuth', 'Elevation')):
            target = float(baseline[axis])
            # Cleanup can run after an axis was already returned successfully.
            # Do not introduce a backlash preload—and therefore new error—when
            # that axis is already home.
            if abs(read_difference(axis, motor, target)) <= return_tolerance:
                continue
            strategy = strategies.get(axis) or strategies.get(motor.lower())
            if not strategy:
                close_reference(axis, motor, target, 3)
                continue
            approach = (1 if int(strategy.get('approach_direction', 1)) > 0
                        else -1)
            backlash = strategy.get('backlash') or {}
            key = 'positive_degrees' if approach > 0 else 'negative_degrees'
            takeup = max(.02, min(.50, float(
                backlash.get(key, backlash.get('degrees', 0))) + .01))
            preload_target = target - approach * takeup
            returned = False
            for _pass in range(3):
                # Move beyond the reference, then make the final approach from
                # the known loaded direction. If it overshoots, repeat the
                # preload rather than reversing through the hysteresis gap.
                close_reference(axis, motor, preload_target, 3)
                for _approach_attempt in range(3):
                    residual = read_difference(axis, motor, target)
                    if abs(residual) <= return_tolerance:
                        returned = True
                        break
                    if (1 if residual > 0 else -1) != approach:
                        break
                    move_with_progress(axis, motor, target)
                if returned:
                    break
            if not returned:
                residual = read_difference(axis, motor, target)
                raise RuntimeError(
                    f'{motor} backlash-compensated return did not settle; '
                    f'{abs(residual):.3f}° remains')
        # An intermediate probe may need the original patch as its next baseline.
        # Final cleanup is verified by encoder feedback even if that patch is lost.
        if sample_after_return:
            return self._stable_feature_sample(time.monotonic(), timeout=4)
        final_status = self.hil_controller.status()
        for axis, motor in enumerate(('Azimuth', 'Elevation')):
            self._require_learning_feedback(final_status, motor)
            position = final_status.get('positions', {}).get(motor, {}).get('reference_degrees')
            if position is None:
                raise RuntimeError(f'{motor} encoder unavailable at final return check')
            residual = abs(difference_for(axis, baseline[axis], position))
            if residual > return_tolerance:
                raise RuntimeError(f'{motor} final encoder residual {residual:.3f} degrees '
                                   f'exceeds {return_tolerance:.3f} degrees')
        return None

    @staticmethod
    def _backlash_refinement_rate(maximum_rate, swept_degrees,
                                  estimated_breakpoint=None,
                                  optical_displacement_px=0):
        """Cross dead travel quickly, then refine without stalling the axis.

        A one-pixel change is normal centroid jitter at high magnification and
        previously dropped the native command to rate 1 prematurely. Physical
        testing showed rate 1 may not traverse a 0.02-degree sample inside the
        bounded timeout. Treat three pixels as optical onset and keep rate 3 as
        the refinement floor; the selected maximum remains in use beforehand.
        """
        maximum_rate = max(1, min(9, int(maximum_rate)))
        refinement_rate = min(maximum_rate, 3)
        if float(optical_displacement_px) >= 3:
            return refinement_rate
        if estimated_breakpoint is None:
            return maximum_rate
        estimate = max(.02, float(estimated_breakpoint))
        transition = max(.04, estimate - .04)
        return (refinement_rate if
                float(swept_degrees) + 1e-9 >= transition else maximum_rate)

    @staticmethod
    def _backlash_sweep_has_motion(samples, minimum_sweep=.20):
        """Stop extending only after coherent optical travel follows take-up."""
        if len(samples) < 5 or samples[-1][0] < float(minimum_sweep):
            return False
        recent = [float(item[1]) for item in samples[-4:]]
        return (recent[-1] >= 8 and recent[-1] - recent[0] >= 3 and
                all(later + .5 >= earlier
                    for earlier, later in zip(recent, recent[1:])))

    def _learning_motion_response(self, start_px, after):
        """Return robust in-motion centroid response without stopping the axis."""
        with self.lock:
            samples = [item for item in self.feature_samples if item[0] >= after]
            selected = self.last_selected
        if not selected or len(samples) < 3:
            return None
        recent = samples[-5:]
        point = (float(np.median([item[1] for item in recent])),
                 float(np.median([item[2] for item in recent])))
        vector = (point[0] - start_px[0], point[1] - start_px[1])
        response = math.hypot(*vector)
        if response < 1e-9:
            return point, response, False
        unit = (vector[0] / response, vector[1] / response)
        projections = [((item[1] - start_px[0]) * unit[0] +
                        (item[2] - start_px[1]) * unit[1])
                       for item in recent[-3:]]
        coherent = (all(value >= -.5 for value in projections) and
                    all(later + 1.0 >= earlier
                        for earlier, later in zip(projections, projections[1:])))
        return point, response, coherent

    def _learning_target_has_visible_pixels(self):
        """True only while the selected target still intersects the frame."""
        with self.lock:
            selected = dict(self.last_selected or {})
            frame_width = max(1, self.telemetry.get('width', self.width))
            frame_height = max(1, self.telemetry.get('height', self.height))
        if not selected:
            return False
        box = selected.get('visible_bbox') or selected.get('bbox')
        if not box or len(box) != 4:
            return False
        box_x, box_y, box_width, box_height = map(float, box)
        inside_width = max(0.0, min(frame_width, box_x + box_width) -
                           max(0.0, box_x))
        inside_height = max(0.0, min(frame_height, box_y + box_height) -
                            max(0.0, box_y))
        return inside_width * inside_height >= 4.0

    def _load_axis_until_optically_engaged(self, axis, direction, slew_rate,
                                           maximum_distance=.50,
                                           estimated_breakpoint=None,
                                           progressive_refinement=True):
        """Continuously load one direction until the gear train moves the image."""
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        address = 0x10 if axis == 0 else 0x11
        status = self.hil_controller.status()
        self._require_learning_feedback(status, motor)
        start_px = self._stable_feature_sample(
            time.monotonic(), timeout=3, minimum_samples=4)
        start_encoder = status['positions'][motor]['encoder']
        response_threshold = max(
            3.0, float(self.orientation_calibration.get(
                'last_sample_jitter_px', 0.0)) * 3.0)
        started = time.monotonic()
        deadline = started + 30.0
        controller = self.hil_controller
        controller.arm()
        active_rate = int(slew_rate)
        controller.slew_rate(address, direction, active_rate)
        lost_since = None
        nonlinear_since = None
        last_response = 0.0
        onset_distance = None
        try:
            while time.monotonic() < deadline:
                if self.orientation_cancel.is_set():
                    raise RuntimeError('Soft start canceled; motor output remains OFF')
                status = controller.status()
                self._require_learning_feedback(status, motor)
                encoder = status['positions'][motor]['encoder']
                traveled = abs(wrapped_encoder_delta(
                    encoder, start_encoder) * 360 / (1 << 24))
                response_result = self._learning_motion_response(start_px, started)
                response = response_result[1] if response_result else 0.0
                coherent = response_result[2] if response_result else False
                now = time.monotonic()
                if not self._learning_target_has_visible_pixels():
                    lost_since = lost_since or now
                    if now - lost_since >= .15:
                        raise RuntimeError(
                            f'{motor} learning stopped: the selected object fully '
                            'left the camera frame')
                else:
                    lost_since = None
                # This preserved experimental fast learner only needs the first displacement
                # beyond measured standing jitter. Stop immediately; do not
                # wait for a longer coherent trajectory that can throw a
                # narrow-field target out of frame.
                if response >= response_threshold:
                    controller.freeze()
                    onset_distance = float(traveled)
                    time.sleep(.20)
                    settled = self._stable_feature_sample(
                        time.monotonic(), timeout=3, minimum_samples=4)
                    final_status = controller.status()
                    self._require_learning_feedback(final_status, motor)
                    return settled, onset_distance
                if response >= response_threshold and not coherent:
                    nonlinear_since = nonlinear_since or now
                    if (now - nonlinear_since >= .15 or
                            response >= max(12.0, response_threshold * 2.5)):
                        raise RuntimeError(
                            f'{motor} learning stopped: optical motion became '
                            'nonlinear or the target lock jumped')
                else:
                    nonlinear_since = None
                if (last_response >= response_threshold and
                        response + max(3.0, response_threshold) < last_response):
                    raise RuntimeError(
                        f'{motor} learning stopped: optical response reversed or '
                        'collapsed during one-direction motion')
                last_response = max(last_response, response)
                requested_rate = (
                    self._backlash_refinement_rate(
                        slew_rate, traveled, estimated_breakpoint, response)
                    if progressive_refinement else int(slew_rate))
                if requested_rate != active_rate:
                    controller.slew_rate(address, direction, requested_rate)
                    active_rate = requested_rate
                self.orientation_calibration.update(
                    message=(f'{motor} continuously loading gears: '
                             f'{traveled:.3f}\u00b0 encoder, {response:.1f} px '
                             'optical response…'),
                    phase=f'{motor.lower()} gear engagement')
                if traveled >= float(maximum_distance):
                    raise RuntimeError(
                        f'{motor} did not produce optical movement above jitter after '
                        f'{traveled:.3f}\u00b0 of continuous same-direction travel')
                time.sleep(.04)
            raise RuntimeError(
                f'{motor} gear engagement timed out during continuous loading')
        finally:
            controller.freeze()
            time.sleep(.20)

    def _simple_directional_backlash(self, axis, baseline, baseline_px,
                                     slew_rate, prior_backlash=None):
        """Experimental fast coarse/refine take-up measurement, currently disabled.

        Each direction gets at most two passes: selected maximum slew until the
        first displacement above measured jitter, then one slower onset check.
        Each pass Stops immediately when motion appears. A valid coarse result
        is kept when refinement fails. The disabled experimental multi-trial
        fitter remains available for later stability work.
        """
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        values = {}
        passes = {}
        positive_unit = None
        for direction, key in ((-1, 'negative_degrees'),
                               (1, 'positive_degrees')):
            reference_px = self._stable_feature_sample(
                time.monotonic(), timeout=3, minimum_samples=4)
            estimated = float((prior_backlash or {}).get(
                key, (prior_backlash or {}).get('degrees', .20)) or .20)
            self._update_training_diagnostics(
                motor, phase='simple directional backlash', state='moving',
                command_direction=direction, direction_name=key,
                reference_centroid=[float(reference_px[0]), float(reference_px[1])])
            coarse_limit = min(.35, max(.10, estimated + .08))
            coarse_px, coarse_distance = self._load_axis_until_optically_engaged(
                axis, direction, slew_rate, maximum_distance=coarse_limit,
                estimated_breakpoint=estimated,
                progressive_refinement=False)
            self._return_to_probe_start_rate(
                baseline, baseline_px, slew_rate)

            refinement_rate = max(1, int(slew_rate) - 2)
            moved_px = coarse_px
            distance = float(coarse_distance)
            refinement_error = None
            try:
                reference_px = self._stable_feature_sample(
                    time.monotonic(), timeout=3, minimum_samples=4)
                moved_px, distance = self._load_axis_until_optically_engaged(
                    axis, direction, refinement_rate,
                    maximum_distance=min(
                        .50, max(.10, float(coarse_distance) + .08)),
                    estimated_breakpoint=coarse_distance,
                    progressive_refinement=False)
            except ConnectionError:
                raise
            except (RuntimeError, ValueError) as exc:
                refinement_error = str(exc)
                moved_px = coarse_px
                distance = float(coarse_distance)
                self._audit(
                    'learning_refinement_fallback', axis=motor,
                    direction=direction, coarse_degrees=coarse_distance,
                    refinement_rate=refinement_rate, error=str(exc))

            values[key] = float(distance)
            passes[key] = {
                'coarse_degrees': float(coarse_distance),
                'coarse_rate': int(slew_rate),
                'refinement_degrees': (
                    None if refinement_error else float(distance)),
                'refinement_rate': int(refinement_rate),
                'used': 'coarse' if refinement_error else 'refined',
                'refinement_error': refinement_error,
            }
            vector = (moved_px[0] - reference_px[0],
                      moved_px[1] - reference_px[1])
            magnitude = math.hypot(*vector)
            if direction > 0 and magnitude > 1e-9:
                positive_unit = [vector[0] / magnitude, vector[1] / magnitude]
            self._return_to_probe_start_rate(
                baseline, baseline_px, slew_rate)
        estimate = {
            **values,
            'degrees': float(np.median(list(values.values()))),
            'spread_degrees': abs(values['positive_degrees'] -
                                  values['negative_degrees']),
            'axis': motor,
            'method': 'simple-two-direction-optical-onset',
            'passes': passes,
            'positive_image_direction_unit': positive_unit,
        }
        self._update_training_diagnostics(
            motor, phase='simple directional backlash', state='complete',
            estimate_degrees=estimate['degrees'],
            positive_degrees=estimate['positive_degrees'],
            negative_degrees=estimate['negative_degrees'])
        return estimate

    def _directional_backlash_prior(self, axis):
        """Return the two directional priors used by the restored mapper.

        This deliberately does not claim that a prior is a newly measured
        breakpoint. The previously reliable adaptive mapping probe consumes the
        positive/negative values for directional take-up; Learn can establish
        the camera vector without first running the unstable onset learner.
        """
        name = 'azimuth' if axis == 0 else 'elevation'
        seed = dict((self.orientation_calibration.get(
            'backlash_seed') or {}).get(name) or {})
        positive = float(seed.get('positive_degrees', .20))
        negative = float(seed.get('negative_degrees', .20))
        previous = ((self.orientation_calibration.get(
            'axis_measurements') or {}).get(name) or {}).get(
                'backlash_characterization') or {}
        result = {
            'axis': name.title(),
            'positive_degrees': positive,
            'negative_degrees': negative,
            'degrees': float(np.median([positive, negative])),
            'spread_degrees': abs(positive - negative),
            'method': 'directional-prior-assisted-adaptive-probe',
            'source': seed.get('source', 'operator-provided prior'),
            'measured': False,
        }
        if previous.get('positive_image_direction_unit'):
            result['positive_image_direction_unit'] = list(
                previous['positive_image_direction_unit'])
        return result

    def _characterize_axis_backlash(self, axis, baseline, baseline_px,
                                    slew_rate, trial_count=3,
                                    prior_backlash=None):
        """Experimental multi-trial breakpoint fitter; disabled by default.

        The axis is first loaded opposite the trial direction.  It is then
        reversed through 0.02-degree encoder increments while settled feature
        displacement is sampled.  A flat-plus-linear breakpoint is fitted per
        trial and the median of three alternating-direction trials becomes the
        take-up distance used by the mapping probe.
        """
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        increment = .02
        minimum_sweep = .20
        maximum_sweep = .50
        trial_samples = []
        trial_records = []
        accepted_directions = []
        accepted_motor_directions = []
        maximum_attempts = max(int(trial_count) + 3, 6)
        self._update_training_diagnostics(
            motor, phase='backlash characterization', state='starting',
            attempt=0, maximum_attempts=maximum_attempts,
            accepted_trials=0, required_trials=int(trial_count), trials=[])
        for attempt_number in range(maximum_attempts):
            if (len(trial_samples) >= int(trial_count) and
                    set(accepted_motor_directions) == {-1, 1}):
                break
            direction = 1 if attempt_number % 2 == 0 else -1
            samples = []
            pixel_points = []
            sample_rates = []
            feedback_failed = False
            trial_return_strategy = None
            try:
                self._update_training_diagnostics(
                    motor, phase='loading opposite direction', state='moving',
                    attempt=attempt_number + 1,
                    maximum_attempts=maximum_attempts,
                    command_direction=-direction,
                    accepted_trials=len(trial_samples),
                    required_trials=int(trial_count), latest_rejection=None,
                    trials=list(trial_records))
                self.orientation_calibration.update(
                    message=(f'{motor} backlash attempt {attempt_number + 1}/'
                             f'{maximum_attempts} ({len(trial_samples)}/'
                             f'{trial_count} accepted): loading gears…'),
                    phase=f'{motor.lower()} backlash characterization')
                reversal_px, engagement_distance = (
                    self._load_axis_until_optically_engaged(
                        axis, -direction, slew_rate,
                        min(maximum_sweep,
                            max(.12, (float((prior_backlash or {}).get(
                                'negative_degrees' if direction > 0 else
                                'positive_degrees',
                                (prior_backlash or {}).get('degrees', .42)))
                                or .42) + .08)),
                        float((prior_backlash or {}).get(
                            'negative_degrees' if direction > 0 else
                            'positive_degrees',
                            (prior_backlash or {}).get('degrees', 0)) or 0)
                        or None))
                reversal_status = self.hil_controller.status()
                reversal_encoder = reversal_status['positions'][motor]['encoder']
                self._update_training_diagnostics(
                    motor, phase='reversal sweep', state='sampling',
                    reference_pixel=[float(reversal_px[0]), float(reversal_px[1])],
                    current_pixel=[float(reversal_px[0]), float(reversal_px[1])],
                    delta_pixels=[0.0, 0.0], pixel_distance=0.0,
                    encoder_travel_degrees=0.0,
                    opposite_load_engagement_degrees=float(engagement_distance),
                    command_direction=direction)
                samples.append((0.0, 0.0))
                pixel_points.append((0.0, 0.0))
                sample_rates.append(0)
                box_width, box_height = self.feature_initial_size or (40, 40)
                jump_limit = max(12.0, math.hypot(
                    float(box_width), float(box_height)) * .55)
                for sample_number in range(round(maximum_sweep / increment)):
                    if self.orientation_cancel.is_set():
                        raise RuntimeError('Soft start canceled; motor output remains OFF')
                    directional_key = ('positive_degrees' if direction > 0 else
                                       'negative_degrees')
                    prior_estimate = float(
                        (prior_backlash or {}).get(
                            directional_key,
                            (prior_backlash or {}).get('degrees', 0)) or 0)
                    if trial_samples:
                        try:
                            prior_estimate = estimate_backlash_breakpoint(
                                trial_samples, minimum_trials=1).get('degrees')
                        except ValueError:
                            prior_estimate = None
                    refinement_rate = self._backlash_refinement_rate(
                        slew_rate, samples[-1][0], prior_estimate,
                        samples[-1][1])
                    self._rate_axis_displacement(
                        axis, direction, increment, refinement_rate,
                        require_feature=True)
                    point = self._stable_feature_sample(
                        time.monotonic(), timeout=6)
                    status = self.hil_controller.status()
                    encoder = status['positions'][motor]['encoder']
                    encoder_degrees = abs(wrapped_encoder_delta(
                        encoder, reversal_encoder) * 360 / (1 << 24))
                    pixel_distance = math.hypot(
                        point[0] - reversal_px[0], point[1] - reversal_px[1])
                    pixel_vector = (point[0] - reversal_px[0],
                                    point[1] - reversal_px[1])
                    self._update_training_diagnostics(
                        motor, phase='reversal sweep', state='sampling',
                        attempt=attempt_number + 1,
                        command_direction=direction,
                        slew_level=int(refinement_rate),
                        reference_pixel=[float(reversal_px[0]),
                                         float(reversal_px[1])],
                        current_pixel=[float(point[0]), float(point[1])],
                        delta_pixels=[float(pixel_vector[0]),
                                      float(pixel_vector[1])],
                        pixel_distance=float(pixel_distance),
                        encoder_travel_degrees=float(encoder_degrees),
                        sample_number=sample_number + 1,
                        accepted_trials=len(trial_samples),
                        trials=list(trial_records))
                    previous_point = pixel_points[-1]
                    incremental_jump = math.hypot(
                        pixel_vector[0] - previous_point[0],
                        pixel_vector[1] - previous_point[1])
                    if incremental_jump > jump_limit:
                        raise RuntimeError(
                            f'Feature lock jumped {incremental_jump:.1f} px '
                            f'(limit {jump_limit:.1f} px)')
                    if (samples and pixel_distance + 3 < samples[-1][1] and
                            samples[-1][1] >= 4):
                        raise RuntimeError(
                            'Feature path reversed during a one-direction '
                            'backlash sweep; probable lock hunt')
                    samples.append((encoder_degrees, pixel_distance))
                    pixel_points.append(pixel_vector)
                    sample_rates.append(refinement_rate)
                    self.orientation_calibration.update(
                        message=(f'{motor} backlash attempt {attempt_number + 1}/'
                                 f'{maximum_attempts}: {encoder_degrees:.3f}\u00b0 encoder, '
                                 f'{pixel_distance:.1f} px response at slew '
                                 f'level {refinement_rate}…'))
                    if self._backlash_sweep_has_motion(samples, minimum_sweep):
                        break
                final_vector = pixel_points[-1]
                final_magnitude = math.hypot(*final_vector)
                if final_magnitude < 3:
                    raise RuntimeError('No coherent optical movement followed encoder sweep')
                normalized_direction = (
                    direction * final_vector[0] / final_magnitude,
                    direction * final_vector[1] / final_magnitude)
                if accepted_directions:
                    agreement = min(
                        normalized_direction[0] * item[0] +
                        normalized_direction[1] * item[1]
                        for item in accepted_directions)
                    if agreement < .70:
                        raise RuntimeError(
                            f'Feature direction disagreed with earlier trials '
                            f'(cosine {agreement:.2f}); probable lock jump')
                # Reject a noisy/nonlinear response now so the bounded attempt
                # budget can automatically collect a replacement trial.
                single_fit = estimate_backlash_breakpoint(
                    [samples], minimum_trials=1)
                breakpoint = float(
                    single_fit['trial_fits'][0]['breakpoint_degrees'])
                trial_return_strategy = {axis: {
                    'approach_direction': direction,
                    'backlash': {
                        'degrees': breakpoint,
                        ('positive_degrees' if direction > 0 else
                         'negative_degrees'): breakpoint}}}
                trial_samples.append(samples)
                accepted_directions.append(normalized_direction)
                accepted_motor_directions.append(direction)
                trial_records.append({
                    'accepted': True,
                    'attempt': attempt_number + 1,
                    'direction': direction,
                    'starting_estimate_degrees': float(
                        (prior_backlash or {}).get(
                            'positive_degrees' if direction > 0 else
                            'negative_degrees', 0) or 0),
                    'opposite_load_engagement_degrees': engagement_distance,
                    'fit': single_fit['trial_fits'][0],
                    'samples': [{'encoder_degrees': item[0],
                                 'pixel_distance': item[1],
                                 'slew_level': sample_rates[index]}
                                for index, item in enumerate(samples)]})
                self._update_training_diagnostics(
                    motor, phase='backlash characterization', state='accepted',
                    attempt=attempt_number + 1,
                    command_direction=direction,
                    accepted_trials=len(trial_samples),
                    latest_rejection=None, trials=list(trial_records))
            except ConnectionError as error:
                feedback_failed = True
                trial_records.append({'accepted': False,
                    'attempt': attempt_number + 1, 'direction': direction,
                    'samples': [{'encoder_degrees': item[0],
                                 'pixel_distance': item[1]}
                                for item in samples], 'error': str(error)})
                self._update_training_diagnostics(
                    motor, phase='backlash characterization', state='failed',
                    attempt=attempt_number + 1,
                    accepted_trials=len(trial_samples),
                    latest_rejection=str(error), trials=list(trial_records))
                raise
            except (KeyError, RuntimeError, ValueError) as error:
                if self.orientation_cancel.is_set():
                    raise
                trial_records.append({'accepted': False,
                    'attempt': attempt_number + 1, 'direction': direction, 'samples': [
                    {'encoder_degrees': item[0], 'pixel_distance': item[1]}
                    for item in samples], 'error': str(error)})
                self._update_training_diagnostics(
                    motor, phase='backlash characterization', state='rejected',
                    attempt=attempt_number + 1,
                    accepted_trials=len(trial_samples),
                    latest_rejection=str(error), trials=list(trial_records))
            finally:
                if feedback_failed:
                    self.hil_controller.freeze()
                else:
                    if trial_return_strategy is None and samples:
                        # Even a rejected trial may have traversed a substantial
                        # encoder-only gap. Use that bounded observed travel as
                        # provisional take-up so cleanup does not stop inside
                        # the same backlash region.
                        provisional = min(
                            maximum_sweep, max(float(item[0]) for item in samples))
                        if provisional >= increment:
                            trial_return_strategy = {axis: {
                                'approach_direction': direction,
                                'backlash': {
                                    'degrees': provisional,
                                    ('positive_degrees' if direction > 0 else
                                     'negative_degrees'): provisional}}}
                    self._return_to_probe_start_rate(
                        baseline, baseline_px, slew_rate,
                        trial_return_strategy)
        if (len(trial_samples) < int(trial_count) or
                set(accepted_motor_directions) != {-1, 1}):
            self._update_training_diagnostics(
                motor, phase='backlash characterization', state='failed',
                accepted_trials=len(trial_samples),
                latest_rejection=(trial_records[-1].get('error')
                                  if trial_records else
                                  'No backlash trial completed'),
                trials=list(trial_records))
            raise RuntimeError(
                f'{motor} learning accepted only {len(trial_samples)} of '
                f'{maximum_attempts} backlash attempts. The feature lock '
                'jumped, was too noisy, or did not produce both positive- and '
                'negative-going measurements; reacquire a distinctive feature '
                'and retry.')
        estimate = estimate_backlash_breakpoint(
            trial_samples, directions=accepted_motor_directions)
        estimate['trials'] = trial_records
        estimate['axis'] = motor
        self._update_training_diagnostics(
            motor, phase='backlash characterization', state='complete',
            accepted_trials=len(trial_samples), latest_rejection=None,
            estimate_degrees=float(estimate.get('degrees', 0)),
            trials=list(trial_records))
        # All accepted vectors were normalized above into the image direction
        # for positive motor motion. Preserve their robust mean so the full
        # probe starts inward instead of blindly guessing positive first.
        direction_x = float(np.median([item[0] for item in accepted_directions]))
        direction_y = float(np.median([item[1] for item in accepted_directions]))
        direction_norm = math.hypot(direction_x, direction_y)
        if direction_norm > 1e-9:
            estimate['positive_image_direction_unit'] = [
                direction_x / direction_norm, direction_y / direction_norm]
        return estimate

    def _adaptive_axis_probe(self, axis, baseline, baseline_counts, baseline_px,
                             requested_step, slew_rate, backlash):
        """Measure one axis while preferring movement toward frame center.

        An edge feature can disappear if the first guessed motor direction is
        wrong.  Every rejected attempt returns to the recorded encoder start,
        recreates the original ROI, and tries a smaller/reversed movement.  A
        box is never accepted merely because CSRT returned coordinates.
        """
        frame_width = max(1, self.telemetry.get('width', self.width))
        frame_height = max(1, self.telemetry.get('height', self.height))
        center = (frame_width / 2, frame_height / 2)
        baseline_error = (baseline_px[0] - center[0], baseline_px[1] - center[1])
        baseline_distance = math.hypot(*baseline_error)
        near_edge = (baseline_px[0] < frame_width * .22 or
                     baseline_px[0] > frame_width * .78 or
                     baseline_px[1] < frame_height * .22 or
                     baseline_px[1] > frame_height * .78)
        minimum_step = .005
        attempts = []
        maximum_step = float(requested_step)
        # Treat the selected value as a maximum.  Begin with a much smaller
        # motion so a narrow-field feature is not thrown out of frame before
        # the pixel direction is known, then escalate only when the measured
        # pixel response is too small.
        step = min(.05, maximum_step)
        direction = preferred_inward_direction(
            baseline_px, (frame_width, frame_height),
            (backlash or {}).get('positive_image_direction_unit'))
        if near_edge:
            self.orientation_calibration.update(
                message=(f'{"Azimuth" if axis == 0 else "Elevation"} '
                         f'edge-aware probe will begin motor '
                         f'{"positive" if direction > 0 else "negative"} to move '
                         'the feature toward frame center.'),
                preferred_inward_direction=direction)
        motor = 'Azimuth' if axis == 0 else 'Elevation'
        staged = axis == 1
        attempt_limit = 3 if staged else 8
        for attempt_number in range(attempt_limit):
            try:
                # The repeated reversal routine estimates the encoder-only
                # region. Preload just beyond that breakpoint, settle, then
                # establish the actual pixel/encoder measurement baseline.
                directional_key = ('positive_degrees' if direction > 0 else
                                   'negative_degrees')
                backlash_degrees = float(
                    (backlash or {}).get(directional_key,
                                         (backlash or {}).get('degrees', 0)))
                takeup_distance = max(.02, min(.25, backlash_degrees + .01))
                noise_floor = max(3., 3 * float(self.orientation_calibration.get(
                    'last_sample_jitter_px') or 0))
                self.orientation_calibration.update(
                    message=(f'{motor} take-up, attempt {attempt_number + 1}/{attempt_limit}: '
                             f'up to {takeup_distance:.3f}° at level {slew_rate}.'),
                    phase=f'{motor.lower()} backlash take-up')
                self._rate_axis_displacement(
                    axis, direction, takeup_distance, slew_rate, require_feature=True,
                    optical_origin=baseline_px if staged else None,
                    optical_threshold=noise_floor)
                takeup_px = self._stable_feature_sample(
                    time.monotonic(), timeout=3, minimum_samples=4)
                takeup_status = self.hil_controller.status()
                motor = 'Azimuth' if axis == 0 else 'Elevation'
                self._require_learning_feedback(takeup_status, motor)
                takeup_encoder = takeup_status['positions'][motor]['encoder']
                takeup_counts = wrapped_encoder_delta(
                    takeup_encoder, baseline_counts[axis])
                takeup_pixel_motion = math.hypot(
                    takeup_px[0] - baseline_px[0],
                    takeup_px[1] - baseline_px[1])
                probe_rate = max(1, slew_rate - 1) if staged and slew_rate >= 5 else slew_rate
                self.orientation_calibration.update(
                    phase=f'{motor.lower()} measured probe',
                    message=f'{motor} measuring image direction, up to {step:.3f}° at level {probe_rate}.')
                self._rate_axis_displacement(
                    axis, direction, step, probe_rate, require_feature=True,
                    optical_origin=takeup_px if staged else None,
                    optical_threshold=max(8., noise_floor * 2))

                moved_px = self._stable_feature_sample(
                    time.monotonic(), timeout=3, minimum_samples=4)
                # Pair the settled image measurement with an encoder reading
                # taken after the same stop/settling interval.  The status
                # returned by _rate_axis_displacement is the threshold-crossing
                # sample from just before its finally block freezes the motors;
                # using it inflated learned px/degree values when the gear
                # train coasted slightly during the bounded settle delay.
                status = self.hil_controller.status()
                self._require_learning_feedback(status, motor)
                vector = (moved_px[0] - takeup_px[0],
                          moved_px[1] - takeup_px[1])
                pixel_motion = math.hypot(*vector)
                measurement_error = (takeup_px[0] - center[0],
                                     takeup_px[1] - center[1])
                measurement_distance = math.hypot(*measurement_error)
                moved_error = (moved_px[0] - center[0], moved_px[1] - center[1])
                moved_distance = math.hypot(*moved_error)
                crossed_center = (measurement_error[0] * moved_error[0] < 0 or
                                  measurement_error[1] * moved_error[1] < 0)
                overshot = (crossed_center and moved_distance >
                             max(8, measurement_distance * .35))
                outward = (near_edge and moved_distance >
                           measurement_distance + max(3, pixel_motion * .10))
                attempts.append({'direction': direction, 'step_degrees': step,
                                 'takeup_slew_level': slew_rate, 'probe_slew_level': probe_rate,
                                 'backlash_takeup_degrees': takeup_distance,
                                 'backlash_takeup_encoder_counts': takeup_counts,
                                 'backlash_takeup_pixel_motion': takeup_pixel_motion,
                                 'pixel_motion': pixel_motion,
                                 'distance_before_px': measurement_distance,
                                 'distance_after_px': moved_distance,
                                 'result': ('overshoot' if overshot else
                                            'outward' if outward else 'accepted')})
                if pixel_motion >= (noise_floor if staged else 3) and not outward and not overshot:
                    encoder = status['positions'][motor]['encoder']
                    counts = wrapped_encoder_delta(encoder, takeup_encoder)
                    measured_step = counts * 360 / (1 << 24)
                    if abs(measured_step) < .003:
                        raise RuntimeError('Probe motor displacement was too small to measure')
                    return status, vector, counts, measured_step, attempts
                strategy = {axis: {
                    'approach_direction': direction, 'backlash': backlash}}
                self._return_to_probe_start_rate(
                    baseline, baseline_px, slew_rate, strategy)
                if overshot:
                    step = max(minimum_step, step / 2)
                elif outward:
                    direction *= -1
                elif pixel_motion < 3 and step < maximum_step:
                    step = min(maximum_step, step * 2)
                else:
                    step = max(minimum_step, step / 2)
                    direction *= -1
            except ConnectionError as error:
                attempts.append({'direction': direction, 'step_degrees': step,
                                 'result': 'feedback-lost',
                                 'message': str(error)})
                raise
            except (RuntimeError, ValueError) as error:
                attempts.append({'direction': direction, 'step_degrees': step,
                                 'result': 'lost-or-failed', 'message': str(error)})
                if staged and (self.orientation_cancel.is_set() or
                               self.stop_event.is_set() or self.last_selected is None):
                    raise
                strategy = {axis: {
                    'approach_direction': direction, 'backlash': backlash}}
                self._return_to_probe_start_rate(
                    baseline, baseline_px, slew_rate, strategy)
                step = max(minimum_step, step / 2) if not near_edge else step
                direction *= -1
            self.orientation_calibration.update(
                message=(f'{"Azimuth" if axis == 0 else "Elevation"} probe '
                         f'retrying toward frame center at {step:.3f}\u00b0…'),
                retry_count=attempt_number + 1, probe_attempts=list(attempts))
        raise RuntimeError(
            f'{"Azimuth" if axis == 0 else "Elevation"} calibration could not '
            'produce a credible inward feature movement; telescope returned to start')

    def _measure_axis_reversals(self, axis, measurement, slew_rate):
        """Use the loaded mapping probe as the starting face for two reversals."""
        motor = ('Azimuth', 'Elevation')[axis]
        direction = measurement['return_approach_direction']
        if direction not in (-1, 1):
            raise RuntimeError(f'{motor} probe did not establish a loaded direction')
        step = measurement['step_degrees']
        slope = np.asarray(measurement['vector_px'], dtype=float) / step
        scale = float(np.linalg.norm(slope))
        if not np.isfinite(scale) or scale <= 0:
            raise RuntimeError(f'{motor} image scale unavailable')
        prior = measurement['backlash_characterization']
        passes = {}
        for sign in (-direction, direction):
            key = 'positive_degrees' if sign > 0 else 'negative_degrees'
            self.orientation_calibration.update(
                phase=f'{motor.lower()} backlash reversal',
                message=f'{motor} measuring backlash after reversing to {"+" if sign > 0 else "−"}.')
            start = self._stable_feature_sample(time.monotonic(), timeout=3, minimum_samples=4)
            threshold = max(3., 3 * float(self.orientation_calibration.get('last_sample_jitter_px') or 0))
            status = self.hil_controller.status()
            self._require_learning_feedback(status, motor)
            encoder = status['positions'][motor]['encoder']
            limit = min(.50, max(.10, prior[key] + .08))
            self._rate_axis_displacement(axis, sign, limit, slew_rate, optical_origin=start,
                                         optical_threshold=threshold * 2)
            end = self._stable_feature_sample(time.monotonic(), timeout=3, minimum_samples=4)
            status = self.hil_controller.status()
            self._require_learning_feedback(status, motor)
            travel = sign * wrapped_encoder_delta(status['positions'][motor]['encoder'], encoder) * 360 / (1 << 24)
            delta = np.subtract(end, start)
            unit = sign * slope / scale
            along = float(np.dot(delta, unit))
            cross = float(np.linalg.norm(delta - along * unit))
            cross_limit = max(threshold, along * .4)
            if travel <= 0 or along < threshold or cross > cross_limit:
                reason = ('encoder moved too little or in the wrong direction' if travel <= 0
                          else 'too little image motion in the expected direction' if along < threshold
                          else 'excess cross-axis image motion')
                self._update_training_diagnostics(
                    motor, phase='backlash reversal', state='rejected', reason=reason,
                    direction=sign, encoder_travel_degrees=travel, optical_pixels=along,
                    minimum_optical_pixels=threshold, cross_axis_pixels=cross,
                    maximum_cross_axis_pixels=cross_limit, start_px=list(start), end_px=list(end))
                raise RuntimeError(
                    f'{motor} {sign:+d} reversal: {reason}. Encoder travel {travel:+.4f}°, '
                    f'along-axis {along:+.1f} px (minimum {threshold:.1f}), '
                    f'cross-axis {cross:.1f} px (maximum {cross_limit:.1f}).')
            slack = travel - along / scale
            if slack < -threshold / scale:
                raise RuntimeError(f'{motor} image displacement exceeded measured encoder travel')
            passes[key] = dict(encoder_travel_degrees=travel, optical_pixels=along,
                               cross_axis_pixels=cross, degrees=max(0., slack))
            self._audit('axis_backlash_reversal', axis=motor, direction=sign, **passes[key])
        positive = passes['positive_degrees']['degrees']
        negative = passes['negative_degrees']['degrees']
        return dict(positive_degrees=positive, negative_degrees=negative,
                    degrees=(positive + negative) / 2, spread_degrees=abs(positive - negative),
                    method='paired-optical-reversals', source='encoder and settled optical displacement',
                    measured=True, passes=passes)

    def _probe_target(self, azimuth, elevation, timeout=None):
        controller = self.hil_controller
        starting = controller.status().get('positions', {})
        starting_az = starting.get('Azimuth', {}).get('reference_degrees')
        starting_el = starting.get('Elevation', {}).get('reference_degrees')
        requested_distance = max(
            abs((starting_az - azimuth + 180) % 360 - 180)
            if starting_az is not None else 0,
            abs(starting_el - elevation) if starting_el is not None else 0)
        # This geared Alt-Az mount is not a sub-arcsecond positioning stage.
        # A fixed 0.004-degree acceptance rejected motion that is adequate for
        # learning how camera pixels map to the two motor axes.
        # Repeated live tests on the COSMOS 90GT showed finite GoTo settling
        # roughly 0.05-0.08 degrees from the requested encoder position.  A
        # 0.1-degree floor accepts that real gear-train behavior while still
        # providing ample pixel displacement for direction learning.
        tolerance = max(.10, min(.20, requested_distance * .20))
        timeout = (max(5, min(15, 5 + requested_distance * 5))
                   if timeout is None else float(timeout))
        controller.arm()
        with self.lock:
            self.hil_sequence += 1
            sequence = self.hil_sequence
        controller.submit(azimuth % 360, elevation, sequence, time.time(), ttl=2)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.orientation_cancel.is_set():
                raise RuntimeError('Soft start canceled; motor output remains OFF')
            status = controller.status()
            if status.get('connection') != 'live':
                raise RuntimeError('Motor link stopped responding during soft start')
            positions = status.get('positions', {})
            az = positions.get('Azimuth', {}).get('reference_degrees')
            el = positions.get('Elevation', {}).get('reference_degrees')
            if az is not None and el is not None:
                az_error = abs((az - azimuth + 180) % 360 - 180)
                if az_error <= tolerance and abs(el - elevation) <= tolerance:
                    controller.pause()
                    time.sleep(.25)
                    return status
            time.sleep(.04)
        controller.pause()
        raise RuntimeError(
            f'Soft-start probe did not reach its target within {tolerance:.3f}\u00b0')

    def _lock_orientation_exposure(self):
        """Freeze the current camera exposure/gain for optical learning."""
        previous = {
            'automatic': self.camera_auto_exposure,
            'gain_locked': self.camera_gain_locked,
            'exposure_value': self.camera_exposure_value,
            'manual_exposure_us': self.camera_manual_exposure_us,
            'manual_gain': self.camera_manual_gain,
            'strategy': self.camera_exposure_strategy,
        }
        if (self.source not in ('picamera2', 'picamera', 'zwoasi')
                or not self.capture):
            return previous
        exposure = int(self.camera_metadata.get(
            'ExposureTime', self.camera_manual_exposure_us))
        gain = float(self.camera_metadata.get(
            'AnalogueGain', self.camera_manual_gain))
        self.camera_gain_locked = False
        self.set_camera_exposure(
            False, self.camera_exposure_value, exposure, gain,
            self.camera_exposure_strategy, force=True)
        previous['locked_exposure_us'] = exposure
        previous['locked_gain'] = gain
        return previous

    def _orientation_exposure_matches(self):
        """Return whether live metadata still matches the learning freeze."""
        expected = self.orientation_exposure_expected
        if expected is None or self.source not in ('picamera2', 'picamera', 'zwoasi'):
            return True
        exposure = self.camera_metadata.get('ExposureTime')
        gain = self.camera_metadata.get('AnalogueGain')
        if exposure is None or gain is None:
            return False
        exposure_tolerance = max(100.0, abs(expected[0]) * .02)
        gain_tolerance = max(.05, abs(expected[1]) * .02)
        return (abs(float(exposure) - expected[0]) <= exposure_tolerance and
                abs(float(gain) - expected[1]) <= gain_tolerance)

    def _wait_for_orientation_exposure_settle(self, exposure_state, timeout=4):
        """Require six new frames at the frozen settings before learning."""
        if (not exposure_state or
                exposure_state.get('locked_exposure_us') is None or
                self.source not in ('picamera2', 'picamera', 'zwoasi')):
            return time.monotonic()
        self.orientation_exposure_expected = (
            float(exposure_state['locked_exposure_us']),
            float(exposure_state['locked_gain']))
        deadline = time.monotonic() + float(timeout)
        previous_frame = None
        consecutive = 0
        while time.monotonic() < deadline and not self.stop_event.is_set():
            if self.orientation_cancel.is_set():
                raise RuntimeError('Soft start canceled; motor output remains OFF')
            frame = self.telemetry.get('frame')
            if frame != previous_frame:
                consecutive = (consecutive + 1
                               if self._orientation_exposure_matches() else 0)
                previous_frame = frame
                if consecutive >= 6:
                    with self.lock:
                        self.feature_samples.clear()
                    return time.monotonic()
            time.sleep(.04)
        raise RuntimeError(
            'Camera exposure/gain did not settle at the frozen learning values; '
            'no motor measurement was accepted')

    def _restore_orientation_exposure(self, previous):
        """Restore the exact automatic/manual exposure mode used before learning."""
        if not previous:
            return
        self.camera_gain_locked = False
        self.set_camera_exposure(
            previous['automatic'], previous['exposure_value'],
            previous['manual_exposure_us'], previous['manual_gain'],
            previous['strategy'], force=True)
        self.camera_gain_locked = bool(previous['gain_locked'])

    def configure_target_lock_exposure(self, enabled, timeout_seconds=30,
                                       persistent=False, grace_seconds=.75):
        """Keep the original camera restore state when editing an active hold."""
        timeout_seconds = float(timeout_seconds)
        if not 1 <= timeout_seconds <= 3600:
            raise ValueError('Target-lock exposure expiration must be 1–3600 seconds')
        enabled = bool(enabled)
        grace_seconds = float(grace_seconds)
        if not 0 <= grace_seconds <= 3600:
            raise ValueError('Reacquisition grace must be 0–3600 seconds')
        if not enabled and self.target_lock_exposure_state is not None:
            self._release_target_lock_exposure('disabled')
        self.target_lock_exposure_enabled = enabled
        self.target_lock_exposure_timeout_seconds = timeout_seconds
        if self.target_lock_exposure_persistent != bool(persistent):
            self.target_lock_exposure_lost_at = None
        self.target_lock_exposure_persistent = bool(persistent)
        self.target_lock_exposure_grace_seconds = grace_seconds
        if self.target_lock_exposure_state is not None:
            return
        self.target_lock_exposure_lost_at = None
        self.target_lock_exposure_was_active = False
        self.target_lock_exposure_expired = False
        self.target_lock_exposure_status = (
            'Ready — exposure will freeze when a credible target lock begins.'
            if enabled else 'Disabled — camera exposure remains under its normal controls.')

    def _release_target_lock_exposure(self, reason):
        self._restore_orientation_exposure(self.target_lock_exposure_state)
        self.target_lock_exposure_state = None
        self.target_lock_exposure_started = None
        self.target_lock_exposure_lost_at = None
        self._audit('target_lock_exposure_restored', reason=reason)

    def _update_target_lock_exposure(self, lock_active, now=None, clear=False):
        """Only persistent holds bridge an observed loss using the exposure grace timer."""
        now = time.monotonic() if now is None else float(now)
        lock_active = bool(lock_active)
        if self.orientation_calibration.get('status') == 'running':
            return
        if not self.target_lock_exposure_enabled:
            self.target_lock_exposure_was_active = lock_active
            return
        try:
            active = self.target_lock_exposure_state is not None
            if active and self.target_lock_exposure_persistent and not clear:
                lost_at = self.target_lock_exposure_lost_at
                if not lock_active and lost_at is None:
                    lost_at = self.target_lock_exposure_lost_at = now
                if lost_at is not None:
                    if now - lost_at >= self.target_lock_exposure_grace_seconds:
                        self._release_target_lock_exposure('grace_expired')
                        self.target_lock_exposure_was_active = False
                        self.target_lock_exposure_status = 'Reacquisition grace expired; previous exposure restored.'
                    elif lock_active:
                        self.target_lock_exposure_lost_at = None
                        self.target_lock_exposure_status = 'Target reacquired; exposure remains frozen.'
                        return
                    else:
                        self.target_lock_exposure_status = 'Waiting for reacquisition; exposure remains frozen.'
                        return
            if lock_active and not self.target_lock_exposure_was_active:
                self.target_lock_exposure_state = self._lock_orientation_exposure()
                self.target_lock_exposure_started = now
                self.target_lock_exposure_expired = False
                self.target_lock_exposure_status = (
                    'Exposure frozen at the camera-reported exposure time and gain.')
            if (lock_active and not self.target_lock_exposure_persistent
                    and self.target_lock_exposure_state is not None
                    and now - self.target_lock_exposure_started >=
                    self.target_lock_exposure_timeout_seconds):
                self._release_target_lock_exposure('timed_expiry')
                self.target_lock_exposure_expired = True
                self.target_lock_exposure_status = (
                    'Exposure freeze expired; the previous exposure mode was restored.')
            elif not lock_active and self.target_lock_exposure_state is not None:
                self._release_target_lock_exposure('target_cleared' if clear else 'lock_ended')
                self.target_lock_exposure_started = None
                self.target_lock_exposure_expired = False
                self.target_lock_exposure_status = (
                    'Target lock ended; the previous exposure mode was restored.')
            elif not lock_active:
                self.target_lock_exposure_started = None
                self.target_lock_exposure_expired = False
        except (RuntimeError, ValueError) as error:
            self.target_lock_exposure_status = f'Exposure freeze error: {error}'
            return
        self.target_lock_exposure_was_active = lock_active

    def _target_lock_exposure_snapshot(self, now=None):
        now = time.monotonic() if now is None else float(now)
        active = self.target_lock_exposure_state is not None
        remaining = None
        if active and not self.target_lock_exposure_persistent and self.target_lock_exposure_started is not None:
            remaining = max(0.0, self.target_lock_exposure_timeout_seconds -
                            (now - self.target_lock_exposure_started))
        return {
            'enabled': self.target_lock_exposure_enabled,
            'timeout_seconds': self.target_lock_exposure_timeout_seconds,
            'persistent': self.target_lock_exposure_persistent,
            'grace_seconds': self.target_lock_exposure_grace_seconds,
            'grace_remaining_seconds': (
                max(0.0, self.target_lock_exposure_grace_seconds - (now - self.target_lock_exposure_lost_at))
                if self.target_lock_exposure_persistent and self.target_lock_exposure_lost_at is not None else None),
            'active': active,
            'expired': self.target_lock_exposure_expired,
            'remaining_seconds': remaining,
            'status': self.target_lock_exposure_status,
        }

    def _save_axis_measurement(self, axis, vector, counts, step, attempts,
                               backlash, persist=True, slew_rate=None):
        """Persist one proven camera/motor axis without requiring the other.

        A camera-to-mount matrix still requires both axes, so ``valid`` remains
        false until both measurements can be combined.  The successful axis is
        nevertheless durable and a later Learn run measures only the missing
        axis.  This prevents an elevation failure from discarding a completed
        azimuth measurement (and vice versa).
        """
        name = 'azimuth' if axis == 0 else 'elevation'
        calibration = dict(self.orientation_calibration)
        axes = {key: dict(value) for key, value in
                (calibration.get('axis_measurements') or {}).items()}
        measurement = {
            'valid': True,
            'vector_px': [float(vector[0]), float(vector[1])],
            'measured_resolution': [self.telemetry.get('width') or self.width,
                                    self.telemetry.get('height') or self.height],
            'calibration_slew_ceiling': slew_rate,
            'encoder_delta_counts': int(counts),
            'step_degrees': float(step),
            'adaptive_probe_attempts': list(attempts),
            'backlash_characterization': dict(backlash),
            'return_approach_direction': (
                (self._axis_return_strategy(backlash, attempts) or {}).get(
                    'approach_direction')),
            'pixels_per_encoder_count': (
                math.hypot(*vector) / abs(counts) if counts else None),
            'saved_utc_epoch_s': time.time(),
        }
        if not persist:
            return measurement
        axes[name] = measurement
        if backlash.get('measured') and all(
                backlash.get(key) is not None
                for key in ('positive_degrees', 'negative_degrees')):
            seeds = dict(calibration.get('backlash_seed') or {})
            seeds[name] = {'positive_degrees': backlash['positive_degrees'],
                           'negative_degrees': backlash['negative_degrees'],
                           'source': 'measured ' + name + ' reversals'}
            calibration['backlash_seed'] = seeds
        measured_names = [key for key in ('azimuth', 'elevation')
                          if (axes.get(key) or {}).get('valid')]
        if len(measured_names) == 2:
            progress_message = (
                'Azimuth and Elevation mappings measured and saved. Final '
                'return-to-start and matrix validation are still in progress.')
        else:
            missing_name = 'Elevation' if name == 'azimuth' else 'Azimuth'
            progress_message = (
                f'{name.title()} mapping measured and saved. '
                f'{missing_name} remains to be measured.')
        calibration.update(
            status='partial', valid=False, axis_measurements=axes,
            message=progress_message)
        calibration[f'{name}_vector_px'] = measurement['vector_px']
        with self.lock:
            self.orientation_calibration = calibration
            self._save_orientation_profile(calibration)
        return measurement

    @staticmethod
    def _verification_comparison(saved, candidate):
        """Classify a non-destructive remeasurement against one saved axis."""
        old_vector = np.array(saved.get('vector_px') or [], dtype=float)
        new_vector = np.array(candidate.get('vector_px') or [], dtype=float)
        if (old_vector.shape != (2,) or new_vector.shape != (2,) or
                not np.all(np.isfinite(old_vector)) or
                not np.all(np.isfinite(new_vector))):
            return {'classification': 'nonsensical',
                    'recommendation': 'Run a full Learn for this axis.',
                    'reason': 'A finite two-component image vector is missing.'}
        # Signed encoder travel makes opposite probe directions comparable.
        for vector, measurement in ((old_vector, saved), (new_vector, candidate)):
            step = measurement.get('step_degrees')
            if step is not None:
                if not math.isfinite(step) or abs(step) < 1e-8:
                    return {'classification': 'nonsensical', 'reason': 'Encoder travel is zero or invalid.',
                            'recommendation': 'Repeat Learn for this axis.'}
                vector /= step
        old_magnitude = float(np.linalg.norm(old_vector))
        new_magnitude = float(np.linalg.norm(new_vector))
        if old_magnitude < 1e-6 or new_magnitude < 1e-6:
            return {'classification': 'nonsensical',
                    'recommendation': 'Run a full Learn for this axis.',
                    'reason': 'The measured image vector is effectively zero.'}
        cosine = float(np.clip(np.dot(old_vector, new_vector) /
                               (old_magnitude * new_magnitude), -1.0, 1.0))
        angle = math.degrees(math.acos(cosine))
        scale_ratio = new_magnitude / old_magnitude
        scale_difference = abs(scale_ratio - 1.0)
        old_backlash = saved.get('backlash_characterization') or {}
        new_backlash = candidate.get('backlash_characterization') or {}
        backlash_differences = {}
        for name in ('positive_degrees', 'negative_degrees'):
            try:
                if not (new_backlash.get('measured') and old_backlash.get('measured')):
                    backlash_differences[name] = None
                    continue
                backlash_differences[name] = abs(
                    float(new_backlash[name]) - float(old_backlash[name]))
            except (KeyError, TypeError, ValueError):
                backlash_differences[name] = None
        finite_backlash = [value for value in backlash_differences.values()
                           if value is not None and math.isfinite(value)]
        maximum_backlash_difference = max(finite_backlash, default=0.0)
        if (angle > 45 or not .5 <= scale_ratio <= 2.0 or
                maximum_backlash_difference > .25):
            classification = 'major'
            recommendation = 'Run a full Learn for this axis; do not replace the saved values.'
        elif (angle > 20 or scale_difference > .35 or
              maximum_backlash_difference > .10):
            classification = 'major'
            recommendation = 'Run a full Learn for this axis; current and measured values disagree.'
        elif (angle > 5 or scale_difference > .10 or
              maximum_backlash_difference > .03):
            classification = 'close'
            recommendation = ('Current values are usable. Keep them or run a bounded Fine Tune '
                              'and retain it only if a close-out check improves the error.')
        else:
            classification = 'good'
            recommendation = 'Saved values verified; continue using them.'
        return {
            'classification': classification,
            'recommendation': recommendation,
            'vector_angle_difference_degrees': angle,
            'vector_scale_ratio': scale_ratio,
            'vector_scale_difference_fraction': scale_difference,
            'backlash_difference_degrees': backlash_differences,
            'maximum_backlash_difference_degrees': maximum_backlash_difference,
        }

    @staticmethod
    def _verification_score(comparison):
        if comparison.get('classification') == 'nonsensical':
            return float('inf')
        return (
            float(comparison.get('vector_angle_difference_degrees', 180.0)) +
            100.0 * float(comparison.get(
                'vector_scale_difference_fraction', 10.0)) +
            100.0 * float(comparison.get(
                'maximum_backlash_difference_degrees', 10.0)))

    def _resolve_axis_check(self, name, saved, measured, fine_tune=False):
        """Keep Verify non-destructive and make Fine Tune self-rolling-back."""
        saved = dict(saved or {})
        if fine_tune:
            prior_check = saved.get('last_verification') or {}
            proposed = prior_check.get('candidate_measurement')
            if not proposed:
                raise ValueError('Fine Tune has no verified candidate measurement')
            old_comparison = self._verification_comparison(saved, measured)
            proposed_comparison = self._verification_comparison(proposed, measured)
            old_score = self._verification_score(old_comparison)
            proposed_score = self._verification_score(proposed_comparison)
            improved = (math.isfinite(proposed_score) and
                        proposed_score + 1e-6 < old_score)
            resolved = dict(proposed if improved else saved)
            resolved['last_fine_tune'] = {
                'accepted': improved,
                'rolled_back': not improved,
                'checked_utc_epoch_s': time.time(),
                'old_closeout_score': old_score,
                'candidate_closeout_score': proposed_score,
                'closeout_measurement': measured,
                'message': (
                    'Candidate improved the close-out check and replaced the old values.'
                    if improved else
                    'Candidate did not improve the close-out check; old values restored.')}
            return resolved, None
        comparison = self._verification_comparison(saved, measured)
        saved['last_verification'] = {
            **comparison,
            'passed': comparison['classification'] in ('good', 'close'),
            'verified_resolution': [self.width, self.height],
            'verified_utc_epoch_s': time.time(),
            'measured_vector_px': measured['vector_px'],
            'measured_backlash': measured.get('backlash_characterization'),
            'candidate_measurement': measured}
        detail = comparison.get('reason')
        if not detail:
            detail = (f"direction difference {comparison['vector_angle_difference_degrees']:.1f}°, "
                      f"image scale change {(comparison['vector_scale_ratio'] - 1) * 100:+.1f}%")
            for key, value in comparison['backlash_difference_degrees'].items():
                if value is not None:
                    detail += f", {key.split('_')[0]} backlash difference {value:.3f}°"
        saved['last_verification']['detail'] = detail
        rejection = None
        if comparison['classification'] in ('major', 'nonsensical'):
            rejection = f"{name.title()} validation failed: {detail}. {comparison['recommendation']}"
        return saved, rejection

    def _learn_orientation_worker(self, step, slew_rate, freeze_exposure=True,
                                  requested_axes=None,
                                  verify=False, previous_calibration=None,
                                  fine_tune=False, advanced_fine_tune=False, measure_backlash=False):
        baseline = None
        exposure_state = None
        axis_measurements = {
            key: dict(value) for key, value in
            (self.orientation_calibration.get('axis_measurements') or {}).items()
            if (value or {}).get('valid')}
        if requested_axes is None:
            missing = [name for name in ('azimuth', 'elevation')
                       if name not in axis_measurements]
            requested_axes = set(missing or ('azimuth', 'elevation'))
        else:
            requested_axes = set(requested_axes)
        previous_calibration = dict(previous_calibration or {})
        # Starting Learn from an already complete mapping means validate both
        # axes again.  A partial profile instead resumes its missing axis.
        if self.orientation_calibration.get('valid'):
            axis_measurements = {}
        return_strategies = {}
        for axis, name in enumerate(('azimuth', 'elevation')):
            measurement = axis_measurements.get(name) or {}
            approach = measurement.get('return_approach_direction')
            if approach in (-1, 1):
                return_strategies[axis] = {
                    'approach_direction': approach,
                    'backlash': measurement.get(
                        'backlash_characterization') or {}}
        try:
            exposure_state = (self._lock_orientation_exposure()
                              if freeze_exposure else None)
            self.orientation_calibration.update(
                freeze_exposure=bool(freeze_exposure),
                exposure_locked=bool(freeze_exposure),
                exposure_lock=(
                    {'exposure_time_us': exposure_state.get('locked_exposure_us'),
                     'analogue_gain': exposure_state.get('locked_gain')}
                    if exposure_state and
                    exposure_state.get('locked_exposure_us') is not None else None))
            exposure_settled_at = self._wait_for_orientation_exposure_settle(
                exposure_state)
            controller = self.hil_controller
            status = controller.status()
            self._require_learning_feedback(status)
            if not status.get('local_reference_set'):
                controller.reference(180, 0)
                status = controller.status()
            positions = status.get('positions', {})
            baseline = (positions['Azimuth']['reference_degrees'],
                        positions['Elevation']['reference_degrees'])
            baseline_counts = (positions['Azimuth']['encoder'],
                               positions['Elevation']['encoder'])
            if None in baseline:
                raise RuntimeError('Both encoder positions must be fresh for soft start')

            before_time = max(time.monotonic(), exposure_settled_at)
            baseline_px = self._stable_feature_sample(
                before_time, timeout=3, minimum_samples=4)
            if ('azimuth' not in requested_axes and
                    'azimuth' not in axis_measurements):
                az_measurement = None
                az_vector = az_counts = az_step = None
                az_attempts, az_backlash = [], {}
                self.orientation_calibration.update(
                    status='running', message='Azimuth not selected; skipping it.',
                    phase='azimuth skipped')
            elif 'azimuth' not in requested_axes and 'azimuth' in axis_measurements:
                az_measurement = axis_measurements['azimuth']
                az_vector = az_measurement['vector_px']
                az_counts = az_measurement['encoder_delta_counts']
                az_step = az_measurement['step_degrees']
                az_attempts = az_measurement.get('adaptive_probe_attempts', [])
                az_backlash = az_measurement.get('backlash_characterization', {})
                self.orientation_calibration.update(
                    status='running',
                    message='Using saved azimuth mapping; measuring elevation…',
                    phase='saved azimuth mapping')
            else:
                self.orientation_calibration.update(
                    status='running', message='Measuring azimuth pixel direction…',
                    phase='azimuth probe')
                self.orientation_calibration.update(
                    message=('Using separate positive/negative azimuth backlash '
                             'priors with the restored adaptive mapping probe…'),
                    phase='azimuth directional take-up')
                az_backlash = self._directional_backlash_prior(0)
                if advanced_fine_tune:
                    self.orientation_calibration.update(
                        message=('Advanced Azimuth Fine Tune: running the known '
                                 'experimental multi-trial backlash fitter…'),
                        phase='azimuth advanced fine tune')
                    az_backlash = self._characterize_axis_backlash(
                        0, baseline, baseline_px, slew_rate,
                        trial_count=3, prior_backlash=az_backlash)
                _az_status, az_vector, az_counts, az_step, az_attempts = (
                    self._adaptive_axis_probe(0, baseline, baseline_counts,
                                              baseline_px, step, slew_rate,
                                              az_backlash))
                az_measurement = self._save_axis_measurement(
                    0, az_vector, az_counts, az_step, az_attempts, az_backlash,
                    persist=not (verify or fine_tune), slew_rate=slew_rate)
                if measure_backlash and not advanced_fine_tune:
                    if not (verify or fine_tune):
                        axis_measurements['azimuth'] = az_measurement
                    az_backlash = self._measure_axis_reversals(0, az_measurement, slew_rate)
                    az_measurement = self._save_axis_measurement(
                        0, az_vector, az_counts, az_step, az_attempts, az_backlash,
                        persist=not (verify or fine_tune), slew_rate=slew_rate)
                if verify or fine_tune:
                    saved = dict((previous_calibration.get(
                        'axis_measurements') or {}).get('azimuth') or {})
                    resolved, rejection = self._resolve_axis_check(
                        'azimuth', saved, az_measurement,
                        fine_tune=fine_tune)
                    axis_measurements['azimuth'] = resolved
                    self.orientation_calibration.setdefault(
                        'axis_measurements', {})['azimuth'] = resolved
                    self._save_orientation_profile(self.orientation_calibration)
                    if rejection:
                        raise RuntimeError(rejection)
                else:
                    axis_measurements['azimuth'] = az_measurement
                strategy = self._axis_return_strategy(az_backlash, az_attempts)
                if strategy:
                    return_strategies[0] = strategy
                next_baseline = self._return_to_probe_start_rate(
                    baseline, baseline_px, slew_rate, return_strategies,
                    sample_after_return='elevation' in requested_axes)
                if next_baseline is not None:
                    baseline_px = next_baseline
            if ('elevation' not in requested_axes and
                    'elevation' not in axis_measurements):
                el_measurement = None
                el_vector = el_counts = el_step = None
                el_attempts, el_backlash = [], {}
                self.orientation_calibration.update(
                    status='running', message='Elevation not selected; skipping it.',
                    phase='elevation skipped')
            elif 'elevation' not in requested_axes and 'elevation' in axis_measurements:
                el_measurement = axis_measurements['elevation']
                el_vector = el_measurement['vector_px']
                el_counts = el_measurement['encoder_delta_counts']
                el_step = el_measurement['step_degrees']
                el_attempts = el_measurement.get('adaptive_probe_attempts', [])
                el_backlash = el_measurement.get('backlash_characterization', {})
            else:
                self.orientation_calibration.update(
                    message=('Using separate positive/negative elevation backlash '
                             'priors with the restored adaptive mapping probe…'),
                    phase='elevation directional take-up')
                el_backlash = self._directional_backlash_prior(1)
                if advanced_fine_tune:
                    self.orientation_calibration.update(
                        message=('Advanced Elevation Fine Tune: running the known '
                                 'experimental multi-trial backlash fitter…'),
                        phase='elevation advanced fine tune')
                    el_backlash = self._characterize_axis_backlash(
                        1, baseline, baseline_px, slew_rate,
                        trial_count=3, prior_backlash=el_backlash)
                self.orientation_calibration.update(
                    message='Measuring elevation pixel direction…', phase='elevation probe')
                _el_status, el_vector, el_counts, el_step, el_attempts = (
                    self._adaptive_axis_probe(1, baseline, baseline_counts,
                                              baseline_px, step, slew_rate,
                                              el_backlash))
                el_measurement = self._save_axis_measurement(
                    1, el_vector, el_counts, el_step, el_attempts, el_backlash,
                    persist=not (verify or fine_tune), slew_rate=slew_rate)
                if measure_backlash and not advanced_fine_tune:
                    if not (verify or fine_tune):
                        axis_measurements['elevation'] = el_measurement
                    el_backlash = self._measure_axis_reversals(1, el_measurement, slew_rate)
                    el_measurement = self._save_axis_measurement(
                        1, el_vector, el_counts, el_step, el_attempts, el_backlash,
                        persist=not (verify or fine_tune), slew_rate=slew_rate)
                if verify or fine_tune:
                    saved = dict((previous_calibration.get(
                        'axis_measurements') or {}).get('elevation') or {})
                    resolved, rejection = self._resolve_axis_check(
                        'elevation', saved, el_measurement,
                        fine_tune=fine_tune)
                    axis_measurements['elevation'] = resolved
                    self.orientation_calibration.setdefault(
                        'axis_measurements', {})['elevation'] = resolved
                    self._save_orientation_profile(self.orientation_calibration)
                    if rejection:
                        raise RuntimeError(rejection)
                else:
                    axis_measurements['elevation'] = el_measurement
                strategy = self._axis_return_strategy(el_backlash, el_attempts)
                if strategy:
                    return_strategies[1] = strategy
                self._return_to_probe_start_rate(
                    baseline, baseline_px, slew_rate, return_strategies,
                    sample_after_return=False)

            if not all(name in axis_measurements for name in
                       ('azimuth', 'elevation')):
                completed = ', '.join(name.title() for name in axis_measurements)
                partial_message = (f'{completed} saved. Run the other axis later to '
                                   'complete the 2×2 camera-to-mount transform.')
                if fine_tune:
                    tuned_name = next(iter(requested_axes))
                    fine_result = (axis_measurements.get(tuned_name) or {}).get(
                        'last_fine_tune') or {}
                    partial_message = (
                        f'{tuned_name.title()} Fine Tune: '
                        f'{fine_result.get("message", "close-out check completed")} '
                        'The other axis is still not learned.')
                elif verify:
                    verified_name = next(iter(requested_axes))
                    verification = (axis_measurements.get(verified_name) or {}).get(
                        'last_verification') or {}
                    partial_message = (
                        f'{verified_name.title()} verification '
                        f'{verification.get("classification", "completed")}: '
                        f'{verification.get("recommendation", "review the differences")}. '
                        'The other axis is still not learned.')
                self.orientation_calibration.update(
                    status='partial', valid=False,
                    axis_measurements=axis_measurements,
                    message=partial_message)
                self._save_orientation_profile(self.orientation_calibration)
                self.hil_enabled = False
                controller.pause()
                return

            az_measurement = axis_measurements['azimuth']
            el_measurement = axis_measurements['elevation']
            az_vector = az_measurement['vector_px']
            el_vector = el_measurement['vector_px']
            az_counts = az_measurement['encoder_delta_counts']
            el_counts = el_measurement['encoder_delta_counts']
            az_step = az_measurement['step_degrees']
            el_step = el_measurement['step_degrees']
            az_attempts = az_measurement.get('adaptive_probe_attempts', [])
            el_attempts = el_measurement.get('adaptive_probe_attempts', [])
            az_backlash = az_measurement.get('backlash_characterization', {})
            el_backlash = el_measurement.get('backlash_characterization', {})
            learned = learn_pixel_mount_transform(az_vector, el_vector,
                                                  (az_step, el_step))
            learned.update(backlash_seed=dict(self.orientation_calibration.get('backlash_seed') or {}),
                           encoder_delta_counts=[az_counts, el_counts],
                           axis_measurements=axis_measurements,
                           training_diagnostics=dict(
                               self.orientation_calibration.get(
                                   'training_diagnostics') or {}),
                           adaptive_probe_attempts={
                               'azimuth': az_attempts, 'elevation': el_attempts},
                           backlash_characterization={
                               'azimuth': az_backlash,
                               'elevation': el_backlash},
                           pixels_per_encoder_count=[
                               math.hypot(*az_vector) / abs(az_counts),
                               math.hypot(*el_vector) / abs(el_counts)])
            if fine_tune:
                tuned_name = next(iter(requested_axes))
                fine_result = (axis_measurements.get(tuned_name) or {}).get(
                    'last_fine_tune') or {}
                result_message = (
                    f'{tuned_name.title()} Fine Tune complete. '
                    f'{fine_result.get("message", "Close-out check completed.")}')
            elif verify:
                summaries = []
                for name in requested_axes:
                    result = (axis_measurements.get(name) or {}).get(
                        'last_verification') or {}
                    summaries.append(
                        f'{name.title()} {result.get("classification", "unknown")}: '
                        f'{result.get("detail", "")}. {result.get("recommendation", "review the measured differences")}' )
                result_message = 'Verification complete. ' + ' '.join(summaries)
            else:
                result_message = (
                    ('Artificial transfer function learned and saved; '
                     if self.ui_mode == 'transfer' else
                     'Camera orientation learned and saved; ') +
                    'telescope returned to its starting position. '
                    'Press Motor Output ON to track.')
            learned.update(status='learned', valid=True, message=result_message)
            with self.lock:
                self.orientation_calibration = learned
                self._save_orientation_profile(learned)
                self.soft_start_ramp_started = None
                self.hil_error = None
                self.hil_enabled = False
                controller.pause()
        except (ConnectionError, KeyError, RuntimeError, ValueError) as error:
            canceled = self.orientation_cancel.is_set()
            failed_phase = self.orientation_calibration.get('phase') or 'initialization'
            training_diagnostics = dict(
                self.orientation_calibration.get('training_diagnostics') or {})
            if self.hil_controller:
                self.hil_controller.pause()
            with self.lock:
                self.hil_enabled = False
                self.hil_error = str(error)
                if canceled:
                    self._load_orientation_profile()
                    self.orientation_calibration[
                        'training_diagnostics'] = training_diagnostics
                    if self.orientation_calibration.get('valid'):
                        self.orientation_calibration.update(
                            status='loaded',
                            message=('Learning aborted; previous saved mapping restored. '
                                     'Bridge link remains available.'))
                    elif self.orientation_calibration.get('axis_measurements'):
                        retained = {
                            key: dict(value) for key, value in
                            self.orientation_calibration[
                                'axis_measurements'].items()
                            if (value or {}).get('valid')}
                        self.orientation_calibration.update(
                            status='partial', valid=False,
                            axis_measurements=retained,
                            message=(
                                'Learning aborted; completed axis measurement retained: ' +
                                ', '.join(name.title() for name in retained) +
                                '. Resume will measure only the missing axis. Bridge link '
                                'remains available.'),
                            freeze_exposure=bool(freeze_exposure))
                        for name, measurement in retained.items():
                            self.orientation_calibration[
                                f'{name}_vector_px'] = measurement.get('vector_px')
                    else:
                        backlash_seed = dict(
                            self.orientation_calibration.get('backlash_seed') or {})
                        self.orientation_calibration = {
                            'status': 'aborted', 'valid': False,
                            'message': 'Learning aborted; no saved mapping is available.',
                            'freeze_exposure': bool(freeze_exposure),
                            'backlash_seed': backlash_seed,
                            'training_diagnostics': training_diagnostics}
                else:
                    backlash_seed = dict(
                        self.orientation_calibration.get('backlash_seed') or {})
                    retained = {
                        key: dict(value) for key, value in
                        (self.orientation_calibration.get(
                            'axis_measurements') or {}).items()
                        if (value or {}).get('valid')}
                    self.orientation_calibration = {
                        'status': 'failed', 'valid': False, 'message': str(error),
                        'freeze_exposure': bool(freeze_exposure),
                        'axis_measurements': retained,
                        'backlash_seed': backlash_seed,
                        'training_diagnostics': training_diagnostics}
                    for name, measurement in retained.items():
                        self.orientation_calibration[
                            f'{name}_vector_px'] = measurement.get('vector_px')
                    if retained:
                        self.orientation_calibration['message'] += (
                            ' Successful axis measurement retained: ' +
                            ', '.join(name.title() for name in retained) + '.')
                if verify or fine_tune:
                    operation = 'Fine Tune' if fine_tune else 'Validation'
                    axes_text = ' and '.join(sorted(requested_axes))
                    if canceled:
                        msg = f'{operation} canceled ({axes_text}) during {failed_phase}.'
                    else:
                        msg = f'{operation} failed ({axes_text}) during {failed_phase}: {error}'
                    retained_checks = self.orientation_calibration.get('axis_measurements') or {}
                    if previous_calibration:
                        self.orientation_calibration = dict(previous_calibration)
                        kept = dict(previous_calibration.get('axis_measurements') or {})
                        kept.update(retained_checks)
                        self.orientation_calibration['axis_measurements'] = kept
                    self.orientation_calibration.update(message=msg, last_check_outcome={
                        'operation': operation, 'axes': sorted(requested_axes), 'phase': failed_phase,
                        'outcome': 'canceled' if canceled else 'failed', 'reason': str(error)})
                    self._save_orientation_profile(self.orientation_calibration)
        finally:
            # A learning failure must never leave the last rate command active.
            # Freeze before attempting the optional return and freeze again
            # afterward.  This retains the warm Bridge client; it does not tear
            # down or restart the shared telescope connection.
            if self.hil_controller:
                self.hil_controller.freeze()
            return_succeeded = False
            return_error = None
            cleanup_feedback_live = False
            if baseline and self.hil_controller:
                cleanup_status = self.hil_controller.status()
                cleanup_feedback_live = (
                    cleanup_status.get('connection') == 'live' and
                    cleanup_status.get('feedback_live') is not False)
            if baseline and self.hil_controller and cleanup_feedback_live:
                try:
                    # Abort cancels outward probing, not the bounded cleanup
                    # return to the encoder references captured at entry.
                    self.orientation_cancel.clear()
                    return_arguments = (
                        baseline, baseline_px if 'baseline_px' in locals() else
                        (self.width / 2, self.height / 2), slew_rate)
                    self._return_to_probe_start_rate(
                        *return_arguments, strategies=return_strategies,
                        sample_after_return=False)
                    return_succeeded = True
                except (ConnectionError, KeyError, RuntimeError, ValueError) as error:
                    return_error = str(error)
                    self.hil_controller.pause()
            elif baseline and self.hil_controller:
                return_error = (
                    'Encoder feedback was stale, so the learner sent Stop and '
                    'did not attempt an unverified return movement. Recover the '
                    'Bridge motor link before retrying.')
            if self.hil_controller:
                self.hil_controller.freeze()
            exposure_restore_error = None
            exposure_restore_deferred = False
            if exposure_state is not None:
                # Do not hand a still-credible calibration target directly
                # back to automatic exposure: that can white out one or more
                # frames, shift the centroid and destroy the lock just used by
                # learning. Reuse/extend the target-lock freeze and restore the
                # original mode only when that lock ends or its timer expires.
                if (self.target_lock_exposure_enabled and
                        self.last_selected is not None):
                    if self.target_lock_exposure_state is None:
                        self.target_lock_exposure_state = exposure_state
                    self.target_lock_exposure_started = time.monotonic()
                    self.target_lock_exposure_lost_at = None
                    self.target_lock_exposure_was_active = True
                    self.target_lock_exposure_expired = False
                    self.target_lock_exposure_status = (
                        'Training ended with the target still locked; exposure '
                        'remains frozen until the lock ends or its timer expires.')
                    exposure_restore_deferred = True
                else:
                    try:
                        self._restore_orientation_exposure(exposure_state)
                    except (RuntimeError, ValueError) as error:
                        exposure_restore_error = str(error)
            self.orientation_exposure_expected = None
            with self.lock:
                self.orientation_calibration.update(
                    freeze_exposure=bool(freeze_exposure),
                    exposure_locked=False,
                    exposure_restored=(
                        exposure_state is not None and
                        exposure_restore_error is None and
                        not exposure_restore_deferred),
                    exposure_restore_deferred=exposure_restore_deferred,
                    exposure_restore_error=exposure_restore_error,
                    return_to_start_attempted=bool(baseline and cleanup_feedback_live),
                    return_to_start_succeeded=return_succeeded,
                    return_to_start_error=return_error)
                if return_error:
                    existing = self.orientation_calibration.get('message', '')
                    self.orientation_calibration['message'] = (
                        f'{existing} Final encoder return: {return_error}').strip()
                elif baseline is not None:
                    existing = self.orientation_calibration.get('message', '')
                    if 'returned to its starting position' not in existing:
                        self.orientation_calibration['message'] = (
                            f'{existing} Telescope returned to its starting encoder '
                            'position.').strip()
                if exposure_restore_error:
                    existing = self.orientation_calibration.get('message', '')
                    self.orientation_calibration['message'] = (
                        f'{existing} Previous exposure mode could not be restored: '
                        f'{exposure_restore_error}').strip()
            self.orientation_cancel.clear()

    def start_orientation_learning(self, step=None, rate=None,
                                   freeze_exposure=True, force_full=False,
                                   axes=None, verify=False, fine_tune=False,
                                   advanced_fine_tune=False, measure_backlash=False):
        if self._active_still_busy():
            raise ValueError('Wait for the active camera still to finish before learning.')
        if not self.hil_controller or self.ui_mode not in ('live', 'transfer'):
            raise ValueError('Learning requires Live or Transfer-Function Test mode and a motor link')
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before relearning camera orientation')
        if not self.last_selected:
            raise ValueError('Lock a stable visible feature before starting soft start')
        if self.hil_controller.status().get('connection') != 'live':
            raise ValueError('Motor link is not live; use Learn again to reconnect')
        if self.orientation_calibration_thread and self.orientation_calibration_thread.is_alive():
            raise ValueError('Soft start is already running')
        previous_calibration = dict(self.orientation_calibration)
        explicit_axes = axes is not None
        requested_axes = tuple(dict.fromkeys(
            str(name).lower() for name in
            (axes or ('azimuth', 'elevation'))))
        if (not requested_axes or any(name not in ('azimuth', 'elevation')
                                      for name in requested_axes)):
            raise ValueError('Learning axes must be azimuth, elevation, or both')
        if (previous_calibration.get('valid') and
                not previous_calibration.get('provisional') and not force_full and
                not explicit_axes):
            raise ValueError(
                'A complete mapping is already saved. Use Learn Azimuth, Learn '
                'Elevation, or Learn Both Axes to replace the requested measurement.')
        retained_axes = {} if force_full else {
            key: dict(value) for key, value in
            (previous_calibration.get('axis_measurements') or {}).items()
            if (value or {}).get('valid')}
        if verify or fine_tune:
            missing = [name for name in requested_axes if name not in retained_axes]
            if missing:
                raise ValueError(
                    'Learn {} before verifying it.'.format(
                        ', '.join(name.title() for name in missing)))
        if fine_tune:
            if len(requested_axes) != 1:
                raise ValueError('Fine Tune operates on one axis at a time')
            verification = (retained_axes[requested_axes[0]].get(
                'last_verification') or {})
            if (verification.get('classification') != 'close' or
                    not verification.get('candidate_measurement')):
                raise ValueError(
                    'Fine Tune requires a recent close/decent Verify result for this axis')
        if advanced_fine_tune and not fine_tune:
            raise ValueError('Advanced Fine Tune must use the Fine Tune workflow')
        elif explicit_axes and not verify:
            # Explicit Learn Axis means replace only that axis after its new
            # measurement succeeds. The other saved axis is never discarded.
            for name in requested_axes:
                retained_axes.pop(name, None)
        step = self.soft_start_step_degrees if step is None else float(step)
        if step not in (.005, .01, .02, .05, .1, .5, 1.0):
            raise ValueError(
                'Select a mapping probe of 0.005, 0.01, 0.02, 0.05, 0.1, 0.5, or 1 degree')
        self.soft_start_step_degrees = step
        rate = self.soft_start_slew_rate if rate is None else int(rate)
        if rate not in range(1, 10):
            raise ValueError('Select calibration slew level 1-9')
        self.soft_start_slew_rate = rate
        self.hil_error = None
        self.orientation_cancel.clear()
        selected_box = (self.last_selected or {}).get('bbox') or []
        self.orientation_feature_box_size = (
            (float(selected_box[2]), float(selected_box[3]))
            if len(selected_box) >= 4 else self.feature_initial_size)
        backlash_seed = dict(
            self.orientation_calibration.get('backlash_seed') or {})
        self.orientation_calibration = {
            'status': 'running', 'valid': False,
            'message': (
                'Full relearn queued; both axes will be measured.' if force_full else
                 (f'{"Fine Tune" if fine_tune else "Verify" if verify else "Learn"} queued for ' +
                 ', '.join(name.title() for name in requested_axes) + ' only.'
                 if explicit_axes else
                ('Resume queued; saved {} mapping will be kept and only the missing '
                 'axis measured.'.format(', '.join(retained_axes).title())
                 if retained_axes else
                 'Learning queued; no saved axis mapping exists, so both axes will be measured.'))),
            'phase': 'starting', 'step_degrees': step, 'slew_rate': rate,
            'freeze_exposure': bool(freeze_exposure),
            'learning_scope': ('full' if force_full else 'resume'),
            'requested_axes': list(requested_axes),
                'operation': ('advanced-fine-tune' if advanced_fine_tune else
                              'fine-tune' if fine_tune else
                          'verify' if verify else 'learn'),
            'axis_measurements': retained_axes,
            'backlash_seed': backlash_seed}
        for name, measurement in retained_axes.items():
            self.orientation_calibration[
                '{}_vector_px'.format(name)] = measurement.get('vector_px')
        self.learning_identity_anchor = None
        self.orientation_calibration_thread = threading.Thread(
            target=self._learn_orientation_worker,
            args=(step, rate, bool(freeze_exposure), requested_axes,
                  bool(verify), previous_calibration, bool(fine_tune),
                  bool(advanced_fine_tune), bool(measure_backlash)),
            name='camera-orientation-learning', daemon=True)
        self.orientation_calibration_thread.start()

    def set_feature_point(self, x, y, box_fraction=.12):
        x, y, box_fraction = map(float, (x, y, box_fraction))
        if (not 0 <= x <= 1 or not 0 <= y <= 1
                or not .03 <= box_fraction <= .30):
            raise ValueError('Select a point inside the video; lock box must be 3–30%')
        self.tracking_mode = 'feature-roi'
        self.feature_lock_size = True
        half = box_fraction / 2
        left = max(0, min(1 - box_fraction, x - half))
        top = max(0, min(1 - box_fraction, y - half))
        self.set_feature_roi(left, top, box_fraction, box_fraction)
        self.aim_point = ((.5, .5) if self.aim_mode == 'center' else (x, y))

    def set_manual_lock_hold(self, active, x=None, y=None, box_fraction=.12):
        """Pin the visual lock under the pointer without dropping motor authority."""
        if active:
            x, y, box_fraction = map(float, (x, y, box_fraction))
            if (not 0 <= x <= 1 or not 0 <= y <= 1 or
                    not .03 <= box_fraction <= .30):
                raise ValueError('Manual lock hold must remain inside the video')
            if (not self.manual_lock_hold or
                    not self.manual_lock_hold.get('active')):
                self.manual_lock_hold_generation += 1
            self.manual_lock_hold = {
                'active': True, 'x': x, 'y': y,
                'box_fraction': box_fraction,
                'started_monotonic': (self.manual_lock_hold or {}).get(
                    'started_monotonic', time.monotonic())}
            self.hil_previous_target = None
            if self.hil_controller:
                self.hil_controller.freeze()
            self.hil_error = ('PURPLE MANUAL LOCK HOLD — motor correction '
                              'frozen; green automatic lock remains visible.')
            self.center_request = {
                'status': 'manual-hold',
                'message': ('Purple manual placement active. Motor correction is '
                            'frozen until release or Center selected point.')}
            return
        held = self.manual_lock_hold
        if not held:
            return
        x = held['x'] if x is None else float(x)
        y = held['y'] if y is None else float(y)
        box_fraction = held['box_fraction'] if box_fraction is None else float(box_fraction)
        generation = self.manual_lock_hold_generation
        self.manual_lock_hold = dict(
            held, active=False, x=x, y=y, box_fraction=box_fraction,
            release_pending=True, released_monotonic=time.monotonic(),
            apply_delay_seconds=1.0)
        self.hil_error = ('Purple manual point released; one-second confirmation '
                          'window before it replaces the green automatic lock.')
        self.center_request = {
            'status': 'confirming',
            'message': ('Purple point released; confirming placement for one second '
                        'before acquiring the replacement green feature lock.')}

        def apply_after_confirmation():
            with self.lock:
                held_now = self.manual_lock_hold
                if (generation != self.manual_lock_hold_generation or
                        not held_now or held_now.get('active')):
                    return
                final_x, final_y = held_now['x'], held_now['y']
                final_size = held_now['box_fraction']
                self.manual_lock_hold = None
                self.aim_mode = 'center'
                self.set_feature_point(final_x, final_y, final_size)
                self.hil_error = ('Purple point committed; initializing the '
                                  'replacement green feature lock.')
                self.center_request = {
                    'status': 'acquiring',
                    'message': ('Purple point committed. Waiting for a credible green '
                                'feature lock before center correction resumes.')}

        timer = threading.Timer(1.0, apply_after_confirmation)
        timer.daemon = True
        timer.start()

    def center_selected_and_enable(self):
        """Center the selected/held point and make the motion request actionable.

        Mobile browsers can lose the canvas pointer-up event while scrolling.
        A stranded purple manual hold must never make the explicit Center button
        look successful while silently freezing motor correction.  Center
        commits that held point immediately, invalidates its delayed timer, and
        then uses the normal motor-link-aware enable path.
        """
        held = self.manual_lock_hold
        if held:
            self.manual_lock_hold_generation += 1
            self.manual_lock_hold = None
            self.aim_mode = 'center'
            self.set_feature_point(
                held['x'], held['y'], held.get('box_fraction', .12))
            self.hil_error = (
                'Manual center point committed; acquiring its green feature '
                'lock and enabling center tracking.')
            self.center_request = {
                'status': 'acquiring',
                'message': ('Purple point committed. Acquiring the replacement '
                            'green feature lock before motor correction begins.')}
        elif not self.last_selected:
            self.center_request = {
                'status': 'blocked',
                'message': ('Center request blocked: no credible green feature '
                            'lock is currently available.')}
            raise ValueError(
                'The selected feature is not locked yet; retry after the green '
                'box appears')
        else:
            self.set_aim_mode('center')
            self.center_request = {
                'status': 'requested',
                'message': ('Center request received; waiting for fresh motor '
                            'feedback and the next tracking correction.')}
        # Force the next live cycle to derive a fresh finite target from the
        # selected pixel offset. Reusing a damped target from Hold mode can make
        # an explicit Center command appear to do nothing.
        self.hil_previous_target = None
        self.hil_current_target = None
        self.hil_control_terms = None
        self.request_hil_enable()

    def clear_target(self):
        had_target = bool(
            self.last_selected or self.feature_tracker is not None or
            self.feature_selected_id is not None)
        corrections_were_on = bool(self.hil_enabled)
        # CLEAR TARGET is an operator Stop for optical correction, not a motor-
        # link disconnect.  It must work while tracking is active: pause the
        # controller first so the mount cannot continue a latched correction,
        # then remove every optical-selection representation while retaining
        # the Bridge client and its encoder polling.
        if corrections_were_on and self.hil_controller:
            self.set_hil_enabled(False)
        self.hil_enabled = False
        self.hil_link_action_cancel.set()
        self.manual_lock_hold_generation += 1
        self.manual_lock_hold = None
        self._manual_target_changed('Target lock cleared')
        self._update_target_lock_exposure(False, clear=True)
        self.tracker.clear_selection()
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self.feature_initial_size = None
        self._reset_feature_guard(clear_reference=True)
        self.last_selected = None
        self.hil_previous_target = None
        self.hil_last_visible_target = None
        self.hil_current_target = None
        self.hil_commanded_target = None
        self.center_request = {
            'status': 'cleared' if had_target else 'already-clear',
            'message': (
                'TARGET CLEARED — green target box removed and optical mount '
                'corrections stopped. The motor link remains connected.'
                if had_target else
                'NO TARGET WAS SELECTED — optical mount corrections are OFF; '
                'the motor link remains connected.')}

    def _manual_target_changed(self, reason):
        """Invalidate an in-flight measurement after operator reselection."""
        self.target_selection_generation += 1
        self._cancel_optical_loss_timer()
        self.optical_selection_expired = False
        self.optical_last_seen = None
        self.optical_last_box = None
        self._reset_vector_observations()
        thread = self.orientation_calibration_thread
        if thread and thread.is_alive():
            self.orientation_cancel.set()
            self.hil_enabled = False
            if self.hil_controller:
                self.hil_controller.pause()
            self.hil_error = (
                f'{reason} during learning; Stop sent and the current trial was '
                'discarded. Completed axis measurements remain retained.')

    def reset_live_view(self):
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before resetting the live view')
        self.clear_target()
        self.aim_mode = 'center'
        self.aim_point = (.5, .5)
        self.image_horizontal_reversed = False
        self.image_vertical_reversed = False
        self.orientation_history.clear()
        self.orientation_sanity = {'status': 'idle', 'message': None}
        self.errors.clear()
        self.hil_error = None
        self.camera_reopen_requested = self.ui_mode == 'live'

    def refresh_cameras(self):
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before refreshing cameras')
        # Do not probe an actively streaming ZWO device from a second SDK
        # handle.  The existing inventory remains authoritative until capture
        # is stopped or a different backend is selected.
        if self.source == 'zwoasi' and self.capture is not None:
            self.camera_inventory_status = (
                'ZWO camera is active; retained the current camera inventory '
                'to avoid interrupting live video.')
            return self.cameras
        self._start_camera_inventory()
        return self.cameras

    def recover_camera_service(self):
        """Request capture reopen without taking the web dashboard offline."""
        if self.camera_recovery_thread and self.camera_recovery_thread.is_alive():
            return
        self.camera_recovery_requested = True
        self.camera_recovery_count += 1
        self.camera_recovery_in_progress = True
        self.camera_recovery_status = 'Request accepted; stopping and reopening camera capture.'
        self.camera_recovery_result = None
        if self.hil_controller:
            try:
                self.hil_controller.freeze()
            except Exception as error:
                self.errors.append(f'Camera recovery motor pause: {error}')
        with self.frame_ready:
            self.telemetry = dict(
                self.telemetry,
                state='CAMERA RECOVERY',
                error=('Camera recovery requested. Motion is frozen; the motor '
                       'link and bridge remain active.'))
            self.frame_ready.notify_all()
        self.camera_reopen_requested = True
        starting_frame = self.telemetry.get('frame', -1)

        def worker():
            deadline = time.monotonic() + 12
            last_frame = starting_frame
            advancing_frames = 0
            try:
                while time.monotonic() < deadline:
                    if not (self.thread and self.thread.is_alive()):
                        self.camera_recovery_status = (
                            'Capture worker stopped; starting a fresh capture worker.')
                        self.start()
                    current_frame = self.telemetry.get('frame', -1)
                    if current_frame != last_frame and current_frame >= 0:
                        advancing_frames += 1
                        last_frame = current_frame
                    if advancing_frames >= 3:
                        self.camera_recovery_status = (
                            f'Camera recovered; {advancing_frames} advancing frames '
                            f'confirmed through frame {current_frame}.')
                        self.camera_recovery_result = 'recovered'
                        return
                    self.camera_recovery_status = (
                        f'Confirming camera recovery: {advancing_frames} of 3 '
                        'advancing frames received.')
                    time.sleep(.2)
                self.camera_reopen_requested = True
                self.camera_recovery_status = (
                    'No fresh frame yet. The dashboard remains online and the '
                    'background camera worker will keep retrying with bounded backoff.')
                self.camera_recovery_result = 'background retry active'
            except (OSError, subprocess.SubprocessError, RuntimeError) as error:
                self.camera_recovery_status = str(error)
                self.camera_recovery_result = 'failed'
            finally:
                self.camera_recovery_requested = False
                self.camera_recovery_in_progress = False

        self.camera_recovery_thread = threading.Thread(
            target=worker, name='camera-recovery', daemon=True)
        self.camera_recovery_thread.start()

    def _camera_selection(self, device, width, height, fps, role):
        device = str(device)
        width, height, fps = int(width), int(height), float(fps)
        camera = next((item for item in self.cameras if item['device'] == device), None)
        if not camera:
            raise ValueError('Refresh cameras and select an available capture device')
        if not camera.get('available', True):
            raise ValueError(camera.get('error') or
                             'Selected camera needs its driver or USB access configured')
        supported_roles = {item['value'] for item in camera.get('roles', CAMERA_ROLES)}
        if role not in supported_roles:
            raise ValueError('Select a role supported by that camera')
        if not any(item['width'] == width and item['height'] == height
                   and abs(item['fps'] - fps) < .01 for item in camera['settings']):
            raise ValueError('Select a resolution and frame rate advertised by that camera')
        return device, width, height, fps

    def start_secondary_camera(self, device, width, height, fps, role):
        if role not in ('acquisition', 'recording') or role == self.camera_role:
            raise ValueError('Choose an unused acquisition or recording role')
        device, width, height, fps = self._camera_selection(device, width, height, fps, role)
        owner = camera_owner_key(device)
        if owner in (camera_owner_key(self.device), camera_owner_key(getattr(self.capture, 'device_id', ''))):
            raise ValueError('This device already supplies the active camera feed')
        for name, worker in self.secondary_cameras.items():
            if worker.thread.is_alive() and (name == role or camera_owner_key(worker.session.device) == owner):
                raise ValueError(f'Stop the {name} camera first')
        worker = SecondaryCamera(CameraSession(device, width, height, fps), self.buffer_depth)
        worker.session.shading_modes = self.shading_modes
        worker.session.profiles_root = self.shading_path.parent / 'flat-fields'
        self.secondary_cameras[role] = worker
        worker.thread.start()

    def set_camera(self, device, width, height, fps, role='tracking', release_secondary=None):
        if self.hil_enabled:
            raise ValueError('Turn tracking output OFF before changing cameras')
        device, width, height, fps = self._camera_selection(device, width, height, fps, role)
        owner = camera_owner_key(device)
        handoff = None
        for other_role, worker in self.secondary_cameras.items():
            if not worker.thread.is_alive():
                continue
            same_device = camera_owner_key(worker.session.device) == owner
            if same_device and other_role == release_secondary:
                handoff = worker
            elif same_device or other_role == role:
                raise ValueError(f'Stop the {other_role} camera first')
        if handoff:
            handoff.stopping.set()
            handoff.thread.join(timeout=2)
            if handoff.thread.is_alive():
                raise ValueError('Secondary camera is still closing. Apply the camera settings again once it stops.')
        self.device, self.width, self.height, self.requested_fps = device, width, height, fps
        self.camera_role = role
        self.desired_source = camera_source_for_device(device)
        self.camera_reopen_requested = True
        self.feature_tracker = None
        self.feature_roi_pending = None
        self.feature_selected_id = None
        self._reset_feature_guard(clear_reference=True)
        self._invalidate_orientation('Looking for measured axes matching this camera and orientation.')
        self._load_orientation_profile()

    def set_camera_exposure(self, automatic, exposure_value=0,
                            exposure_time_us=10000, analogue_gain=1.0,
                            strategy=None, force=False):
        if self.target_lock_exposure_state is not None and not force:
            raise ValueError(
                'Exposure controls are frozen while the target lock is active')
        automatic = bool(automatic)
        exposure_value = float(exposure_value)
        exposure_time_us = int(exposure_time_us)
        analogue_gain = float(analogue_gain)
        # ASICamera2 exposes ASI_GAIN as an integer control.  Normalize here,
        # before retaining/reporting the requested manual value, so the UI and
        # audit trail cannot imply that a fractional ZWO gain was applied.
        if self.source == 'zwoasi' or str(self.device).startswith('zwoasi:'):
            analogue_gain = int(round(analogue_gain))
        if strategy is not None:
            if strategy not in ('integrate', 'frame-rate'):
                raise ValueError('Exposure strategy must be integrate or frame-rate')
            self.camera_exposure_strategy = strategy
        def limits(name, fallback):
            detected = self.camera_control_ranges.get(name, {})
            return (float(detected.get('minimum', fallback[0])),
                    float(detected.get('maximum', fallback[1])))

        ev_limits = limits('ExposureValue', (-4, 4))
        exposure_limits = limits('ExposureTime', (100, 1000000))
        gain_limits = limits('AnalogueGain', (1, 32))
        if (not ev_limits[0] <= exposure_value <= ev_limits[1]
                or not exposure_limits[0] <= exposure_time_us <= exposure_limits[1]
                or not gain_limits[0] <= analogue_gain <= gain_limits[1]):
            raise ValueError(
                f'Exposure compensation {ev_limits[0]:g} to {ev_limits[1]:g}; '
                f'manual exposure {exposure_limits[0]:g}–{exposure_limits[1]:g} us; '
                f'gain {gain_limits[0]:g}–{gain_limits[1]:g}')
        self.camera_auto_exposure = automatic
        self.camera_exposure_value = exposure_value
        self.camera_manual_exposure_us = exposure_time_us
        self.camera_manual_gain = analogue_gain
        audit_values = {
            'automatic': automatic, 'exposure_value': exposure_value,
            'exposure_time_us': exposure_time_us,
            'analogue_gain': analogue_gain,
            'strategy': self.camera_exposure_strategy,
            'force': bool(force), 'camera_device': self.device}
        if self.source not in ('picamera2', 'picamera', 'zwoasi') or not self.capture:
            if str(self.device).startswith(('picamera2:', 'picamera:', 'zwoasi:')):
                self.camera_reopen_requested = True
            self._audit('camera_exposure_state_changed', **audit_values,
                        hardware_applied=False)
            return
        if self.source == 'zwoasi':
            self.camera_exposure_limit_us = self._camera_control('set_auto_exposure_strategy',
                self.camera_exposure_strategy)
            camera_automatic = automatic and self.camera_exposure_strategy != 'frame-rate'
            if automatic and self.camera_exposure_strategy == 'frame-rate':
                exposure_time_us = min(
                    int(self.camera_metadata.get('ExposureTime', exposure_time_us)),
                    int(self.camera_exposure_limit_us or exposure_time_us))
                analogue_gain = float(self.camera_metadata.get(
                    'AnalogueGain', analogue_gain))
            self._camera_control('set_exposure',
                camera_automatic, exposure_time_us, analogue_gain)
            self.camera_software_ae_last = 0.0
            self._audit('camera_exposure_state_changed', **audit_values,
                        hardware_applied=True)
            return
        if self.source == 'picamera':
            self.camera_exposure_limit_us = self._camera_control('set_auto_exposure_strategy',
                self.camera_exposure_strategy)
            self._camera_control('set_exposure',
                automatic, exposure_time_us, analogue_gain, exposure_value)
            self._audit('camera_exposure_state_changed', **audit_values,
                        hardware_applied=True)
            return
        controls = ({'AeEnable': True, 'ExposureValue': exposure_value}
                    if automatic else
                    {'AeEnable': False, 'ExposureTime': exposure_time_us,
                     'AnalogueGain': analogue_gain})
        if (automatic and self.source == 'picamera2'
                and self.camera_capabilities.get('automatic_exposure_frame_limit')):
            frame_us = max(1, int(round(1000000 / self.requested_fps)))
            exposure_max = int(self.camera_control_ranges.get(
                'ExposureTime', {}).get('maximum', frame_us))
            self.camera_exposure_limit_us = (
                frame_us if self.camera_exposure_strategy == 'frame-rate'
                else max(frame_us, exposure_max))
            controls['FrameDurationLimits'] = (
                frame_us, self.camera_exposure_limit_us)
        self._camera_control('set_controls', controls)
        self._audit('camera_exposure_state_changed', **audit_values,
                    hardware_applied=True)

    def set_camera_agc_lock(self, locked):
        """Freeze the current auto-exposure result or return to automatic control."""
        locked = bool(locked)
        if locked:
            self.camera_gain_locked = False
            exposure = int(self.camera_metadata.get(
                'ExposureTime', self.camera_manual_exposure_us))
            gain = float(self.camera_metadata.get(
                'AnalogueGain', self.camera_manual_gain))
            self.set_camera_exposure(
                False, self.camera_exposure_value, exposure, gain)
        else:
            self.camera_gain_locked = False
            self.set_camera_exposure(
                True, self.camera_exposure_value,
                self.camera_manual_exposure_us, self.camera_manual_gain)

    def set_camera_gain_lock(self, locked):
        """Hold analogue gain while software continues adjusting exposure time."""
        locked = bool(locked)
        if locked:
            exposure = int(self.camera_metadata.get(
                'ExposureTime', self.camera_manual_exposure_us))
            gain = float(self.camera_metadata.get(
                'AnalogueGain', self.camera_manual_gain))
            self.camera_gain_locked = True
            self.set_camera_exposure(
                False, self.camera_exposure_value, exposure, gain)
            self.camera_gain_locked = True
            self.camera_software_ae_last = 0.0
        else:
            self.camera_gain_locked = False
            self.set_camera_exposure(
                True, self.camera_exposure_value,
                self.camera_manual_exposure_us, self.camera_manual_gain)

    def _adjust_locked_gain_exposure(self, gray, now=None):
        if not self.camera_gain_locked or not self.capture:
            return
        now = time.monotonic() if now is None else float(now)
        if now - self.camera_software_ae_last < .5:
            return
        self.camera_software_ae_last = now
        percentile = max(1.0, float(np.percentile(gray, 90)))
        target = float(np.clip(128 * (2 ** (self.camera_exposure_value / 2)),
                               24, 230))
        ratio = target / percentile
        if .92 <= ratio <= 1.08:
            return
        current = int(self.camera_metadata.get(
            'ExposureTime', self.camera_manual_exposure_us))
        limits = self.camera_control_ranges.get('ExposureTime', {})
        minimum = int(limits.get('minimum', 1))
        maximum = int(limits.get('maximum', 1000000))
        step = float(np.clip(ratio ** .35, .75, 1.33))
        exposure = int(np.clip(round(current * step), minimum, maximum))
        if exposure == current:
            return
        self.camera_manual_exposure_us = exposure
        self._camera_control('set_controls', {
            'AeEnable': False, 'ExposureTime': exposure,
            'AnalogueGain': self.camera_manual_gain})

    def _adjust_frame_limited_auto(self, gray, now=None):
        """Software AE/AGC that never exceeds the requested frame interval."""
        if (not self.camera_auto_exposure
                or self.camera_exposure_strategy != 'frame-rate'
                or self.source != 'zwoasi' or not self.capture):
            return
        now = time.monotonic() if now is None else float(now)
        if now - self.camera_software_ae_last < .25:
            return
        self.camera_software_ae_last = now
        percentile = max(1.0, float(np.percentile(gray, 90)))
        target = float(np.clip(128 * (2 ** (self.camera_exposure_value / 2)),
                               24, 230))
        ratio = target / percentile
        if .92 <= ratio <= 1.08:
            return
        exposure_limits = self.camera_control_ranges.get('ExposureTime', {})
        gain_limits = self.camera_control_ranges.get('AnalogueGain', {})
        minimum_exposure = int(exposure_limits.get('minimum', 1))
        maximum_exposure = int(min(
            exposure_limits.get('maximum', 1000000),
            self.camera_exposure_limit_us or 1000000 / max(self.requested_fps, 1)))
        minimum_gain = float(gain_limits.get('minimum', 0))
        maximum_gain = float(gain_limits.get('maximum', 100))
        exposure = int(self.camera_metadata.get(
            'ExposureTime', self.camera_manual_exposure_us))
        gain = float(self.camera_metadata.get(
            'AnalogueGain', self.camera_manual_gain))
        if ratio > 1.08:
            if exposure < maximum_exposure:
                exposure = int(min(maximum_exposure,
                                   max(exposure + 1, round(exposure * min(1.8, ratio ** .5)))))
            else:
                gain = min(maximum_gain, gain + max(1.0, (ratio - 1) * 5))
        elif gain > minimum_gain:
            gain = max(minimum_gain, gain - max(1.0, (1 - ratio) * 5))
        else:
            exposure = int(max(minimum_exposure,
                               round(exposure * max(.4, ratio ** .5))))
        exposure = int(np.clip(exposure, minimum_exposure, maximum_exposure))
        gain = float(np.clip(gain, minimum_gain, maximum_gain))
        self.camera_manual_exposure_us = exposure
        self.camera_manual_gain = gain
        self._camera_control('set_exposure', False, exposure, gain)

    def set_image_curve(self, black, white, gamma):
        black, white, gamma = int(black), int(white), float(gamma)
        if not 0 <= black < white <= 255 or not .2 <= gamma <= 3:
            raise ValueError('Image curve requires black 0–254, white above black through 255, gamma 0.2–3.0')
        self.curve_black, self.curve_white, self.curve_gamma = black, white, gamma

    def _apply_image_curve(self, gray):
        if self.curve_black == 0 and self.curve_white == 255 and self.curve_gamma == 1:
            return gray
        values = np.arange(256, dtype=np.float32)
        values = np.clip((values - self.curve_black) /
                         (self.curve_white - self.curve_black), 0, 1)
        values = np.power(values, 1 / self.curve_gamma) * 255
        return cv2.LUT(gray, values.astype(np.uint8))

    def _apply_image_orientation(self, gray):
        """Transform pixels before preview, click selection and tracking."""
        if self.image_horizontal_reversed and self.image_vertical_reversed:
            return cv2.flip(gray, -1)
        if self.image_horizontal_reversed:
            return cv2.flip(gray, 1)
        if self.image_vertical_reversed:
            return cv2.flip(gray, 0)
        return gray

    def _filter_camera_transient(self, gray):
        """Hold the last credible frame through camera-control whiteouts.

        Bright changes with structure are accepted after three frames. A fully
        saturated frame has no trackable structure and is never passed to
        preview/tracking; the last credible frame remains until detail returns.
        """
        statistics = self._image_statistics(gray)
        mean = statistics['mean']
        saturated_fraction = statistics['saturated_percent'] / 100.0
        previous = self.camera_last_credible_gray
        previous_mean = self.camera_last_credible_mean
        bright_jump = (
            previous is not None and previous_mean is not None and
            mean >= max(previous_mean + 55.0, previous_mean * 1.65) and
            saturated_fraction >= .25)
        full_whiteout = (
            previous is not None and mean >= 250.0 and
            saturated_fraction >= .95)
        if full_whiteout:
            self.camera_transient_candidate_count += 1
            self.camera_transient_rejected_count += 1
            self.camera_transient_last = {
                'reason': ('full-frame saturation held; camera exposure '
                           'transition is not a credible tracking image'),
                'observed_mean': mean,
                'previous_mean': previous_mean,
                'saturated_fraction': saturated_fraction,
                'rejected_count': self.camera_transient_rejected_count,
                'monotonic': time.monotonic(),
                'image_statistics': statistics,
            }
            # A genuinely all-white image contains no usable centroid. Keep
            # the last credible frame until structure returns instead of
            # accepting the third white frame as a scene change.
            if self.camera_transient_candidate_count <= 3 or (
                    self.camera_transient_candidate_count % 20 == 0):
                self._audit(
                    'camera_full_whiteout_rejected', observed=statistics,
                    previous_mean=previous_mean,
                    consecutive_candidate=self.camera_transient_candidate_count,
                    camera_device=self.device,
                    exposure_metadata=dict(self.camera_metadata))
            return previous.copy(), True
        if bright_jump:
            # Full-white frames and structured-but-still-overbright frames are
            # different phases of the same camera-control transition. Do not
            # let the rejected white frames count toward the three-frame
            # acceptance threshold for the first structured flash; begin that
            # confirmation again and keep showing the last credible image.
            if str((self.camera_transient_last or {}).get(
                    'reason', '')).startswith('full-frame saturation'):
                self.camera_transient_candidate_count = 0
            self.camera_transient_candidate_count += 1
            if self.camera_transient_candidate_count <= 2:
                self.camera_transient_rejected_count += 1
                self.camera_transient_last = {
                    'reason': 'isolated bright/white frame held',
                    'observed_mean': mean,
                    'previous_mean': previous_mean,
                    'saturated_fraction': saturated_fraction,
                    'rejected_count': self.camera_transient_rejected_count,
                    'monotonic': time.monotonic(),
                    'image_statistics': statistics,
                }
                self._audit(
                    'camera_brightness_transient_rejected',
                    observed=statistics, previous_mean=previous_mean,
                    consecutive_candidate=self.camera_transient_candidate_count,
                    camera_device=self.device,
                    exposure_metadata=dict(self.camera_metadata))
                return previous.copy(), True
        else:
            self.camera_transient_candidate_count = 0
        self.camera_last_credible_gray = gray.copy()
        self.camera_last_credible_mean = mean
        self.camera_last_credible_statistics = statistics
        if self.camera_transient_candidate_count >= 3:
            self.camera_transient_candidate_count = 0
            self.camera_transient_last = {
                'reason': 'sustained brightness change accepted',
                'observed_mean': mean,
                'saturated_fraction': saturated_fraction,
                'rejected_count': self.camera_transient_rejected_count,
                'monotonic': time.monotonic(),
                'image_statistics': statistics,
            }
            self._audit(
                'camera_sustained_brightness_change_accepted',
                observed=statistics, camera_device=self.device,
                exposure_metadata=dict(self.camera_metadata))
        return gray, False

    def _dynamic_tracking_settings(self):
        """Return the complete persistent dynamic-control configuration.

        The current travel-envelope origin is deliberately excluded. Loading a
        profile rebases an enabled envelope from fresh encoder readings.
        """
        return {
            'max_tracking_slew_deg_s': self.hil_max_tracking_slew_deg_s,
            'travel_envelope_enabled': self.hil_envelope_degrees > 0,
            'travel_envelope_degrees': abs(self.hil_envelope_degrees) or 5.0,
            'control_preset': self.hil_control_preset,
            'prediction_horizon_seconds': self.hil_prediction_horizon,
            'proportional_lead': self.hil_proportional_lead,
            'derivative_damping_seconds': self.hil_derivative_damping,
            'correction_deadband_degrees': self.hil_correction_deadband,
            'approach_taper_enabled': self.hil_approach_taper_enabled,
            'approach_zone_px': self.hil_approach_zone_px,
            'approach_minimum_scale': self.hil_approach_minimum_scale,
            'approach_exponent': self.hil_approach_exponent,
            'approach_ramp_up_seconds': self.hil_approach_ramp_up_seconds,
            'approach_ramp_down_seconds': self.hil_approach_ramp_down_seconds,
            'dominant_axis_priority_enabled': self.hil_dominant_axis_priority_enabled,
            'motion_coordination': self.motion_coordination,
            'vector_path': self.vector_path,
            'backlash_control': self.backlash_control,
            'precision_track': self.precision_track,
            'precision_jitter_px': self.precision_jitter_px,
            'precision_shake_filter': self.precision_shake_filter,
            'dominant_axis_switch_ratio': self.hil_dominant_axis_ratio,
            'secondary_axis_scale': self.hil_secondary_axis_scale,
            'vibration_filter_enabled': self.vibration_filter_enabled,
            'vibration_threshold_px': self.vibration_threshold_px,
            'loss_mode': self.hil_loss_mode,
            'coast_seconds': self.hil_coast_seconds,
        }

    def _load_dynamic_tracking_profiles(self):
        try:
            payload = json.loads(self.dynamic_tracking_profile_path.read_text(
                encoding='utf-8'))
            profiles = payload.get('profiles', {}) if isinstance(payload, dict) else {}
            if isinstance(profiles, dict):
                self.dynamic_tracking_profiles = {
                    str(name): dict(settings) for name, settings in profiles.items()
                    if isinstance(settings, dict)}
            active_name = (payload.get('active_profile')
                           if isinstance(payload, dict) else None)
            if active_name in self.dynamic_tracking_profiles:
                self.active_dynamic_tracking_profile = str(active_name)
        except (FileNotFoundError, OSError, ValueError, TypeError):
            self.dynamic_tracking_profiles = {}
            self.active_dynamic_tracking_profile = None

    def _restore_active_dynamic_tracking_profile(self):
        """Apply the persisted selection after the motor controller exists."""
        name = self.active_dynamic_tracking_profile
        if not name or name not in self.dynamic_tracking_profiles:
            return
        try:
            self.load_dynamic_tracking_profile(name, restoring=True)
        except (KeyError, RuntimeError, TypeError, ValueError) as error:
            self.active_dynamic_tracking_profile = None
            self.hil_error = (
                f'Saved Dynamic Tracking profile {name!r} could not be restored: '
                f'{error}. Tracking remains OFF with default controller values.')
            self._audit(
                'dynamic_tracking_profile_restore_failed',
                profile=name, error=str(error))

    def _write_dynamic_tracking_profiles(self):
        self.dynamic_tracking_profile_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.dynamic_tracking_profile_path.with_suffix('.tmp')
        temporary.write_text(json.dumps({
            'version': 1,
            'active_profile': self.active_dynamic_tracking_profile,
            'profiles': self.dynamic_tracking_profiles,
        }, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        temporary.replace(self.dynamic_tracking_profile_path)

    def save_dynamic_tracking_profile(self, name):
        name = ' '.join(str(name or '').strip().split())
        if not name or len(name) > 64:
            raise ValueError('Enter a profile name from 1 to 64 characters')
        if any(character in name for character in '\\/:*?"<>|'):
            raise ValueError('Profile name contains an unsupported filename character')
        settings = self._dynamic_tracking_settings()
        settings['saved_utc_epoch_s'] = time.time()
        self.dynamic_tracking_profiles[name] = settings
        self.active_dynamic_tracking_profile = name
        self._write_dynamic_tracking_profiles()

    def load_dynamic_tracking_profile(self, name, *, restoring=False):
        if self.hil_enabled:
            raise ValueError('Stop tracking before loading a Dynamic Tracking profile')
        name = str(name or '')
        if name not in self.dynamic_tracking_profiles:
            raise ValueError('Select a saved Dynamic Tracking profile')
        settings = self.dynamic_tracking_profiles[name]
        # Upgrade startup to the new default. Explicitly recalling a historical
        # profile still reproduces its original controller for comparisons.
        self.set_motion_coordination(settings.get(
            'motion_coordination', 'vector' if restoring else 'independent'))
        self.set_vector_path(settings.get('vector_path', 'straight'))
        self.set_backlash_control(settings.get('backlash_control', 'adaptive'))
        self.set_precision_track(settings.get('precision_track', False),
                                 settings.get('precision_jitter_px', 3.),
                                 settings.get('precision_shake_filter', True))
        self.set_hil_max_tracking_slew(settings['max_tracking_slew_deg_s'])
        self.set_hil_control_strategy(
            settings['control_preset'], settings['prediction_horizon_seconds'],
            settings['proportional_lead'], settings['derivative_damping_seconds'],
            settings['correction_deadband_degrees'])
        self.set_hil_approach_taper(
            settings['approach_taper_enabled'], settings['approach_zone_px'],
            settings['approach_minimum_scale'], settings['approach_exponent'],
            settings['approach_ramp_up_seconds'], settings['approach_ramp_down_seconds'])
        self.set_hil_axis_priority(
            settings.get('dominant_axis_priority_enabled', False),
            settings.get('dominant_axis_switch_ratio', 1.15),
            settings.get('secondary_axis_scale', 0.0))
        self.set_vibration_filter(settings['vibration_filter_enabled'],
                                  settings['vibration_threshold_px'])
        self.set_hil_loss_behavior(settings['loss_mode'], settings['coast_seconds'])
        self.set_hil_travel_envelope(settings['travel_envelope_enabled'],
                                     settings['travel_envelope_degrees'])
        self.active_dynamic_tracking_profile = name
        self._write_dynamic_tracking_profiles()

    def set_hil_control_strategy(self, preset, horizon=.05, proportional=.55,
                                 derivative=.10, deadband=.02):
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing control strategy')
        presets = {
            # Off is the legacy full-error controller retained for comparison.
            'off': (0.0, 1.0, 0.0, 0.0),
            'conservative': (0.0, .35, .14, .03),
            'balanced': (.05, .55, .10, .02),
            'aggressive': (.10, .80, .05, .01),
        }
        if preset in presets:
            horizon, proportional, derivative, deadband = presets[preset]
        elif preset == 'auto':
            horizon, proportional, derivative, deadband = (
                self.hil_auto_horizon, .55, .10, .02)
        elif preset != 'custom':
            raise ValueError('Select Off, Conservative, Balanced, Aggressive, Auto, or Custom')
        horizon, proportional, derivative, deadband = map(
            float, (horizon, proportional, derivative, deadband))
        if (not 0 <= horizon <= 1.5 or not 0 <= proportional <= 1
                or not 0 <= derivative <= .5 or not 0 <= deadband <= .5):
            raise ValueError(
                'Prediction horizon 0–1.5s, position gain 0–1, '
                'derivative damping 0–0.5s, deadband 0–0.5°')
        self.hil_control_preset = preset
        self.hil_prediction_horizon = horizon
        self.hil_proportional_lead = proportional
        self.hil_derivative_damping = derivative
        self.hil_correction_deadband = deadband
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0.0, 0.0)

    def _damped_mount_correction(self, azimuth_error, elevation_error, now):
        """Apply proportional approach, derivative braking and center deadband."""
        azimuth_error, elevation_error = map(
            float, (azimuth_error, elevation_error))
        derivative_azimuth = derivative_elevation = 0.0
        if self.hil_control_error_state:
            previous_time, previous_azimuth, previous_elevation = (
                self.hil_control_error_state)
            delta_time = max(.02, min(1.0, float(now) - previous_time))
            raw_azimuth = (azimuth_error - previous_azimuth) / delta_time
            raw_elevation = (elevation_error - previous_elevation) / delta_time
            derivative_azimuth = (.70 * self.hil_filtered_error_rate[0] +
                                  .30 * raw_azimuth)
            derivative_elevation = (.70 * self.hil_filtered_error_rate[1] +
                                    .30 * raw_elevation)
        self.hil_filtered_error_rate = (derivative_azimuth,
                                        derivative_elevation)
        self.hil_control_error_state = (
            float(now), azimuth_error, elevation_error)

        deadband = 0. if self.precision_track else self.hil_correction_deadband
        def axis(error, rate):
            if abs(error) <= deadband:
                return 0.0
            correction = (self.hil_proportional_lead * error +
                          self.hil_derivative_damping * rate)
            # Derivative noise must not reverse an otherwise valid correction;
            # braking may reduce it to zero, never drive away from the target.
            if correction * error < 0:
                correction = 0.0
            return correction

        if self.motion_coordination == 'vector':
            distance = math.hypot(azimuth_error, elevation_error)
            scale = 0.0
            if distance > deadband:
                # Project the derivative onto the line to the aim point.
                # Transverse centroid jitter should not steer the command.
                radial_rate = (azimuth_error * derivative_azimuth +
                               elevation_error * derivative_elevation) / distance
                advance = axis(distance, radial_rate)
                scale = min(1.0, advance / distance)
            correction = (azimuth_error * scale, elevation_error * scale)
        else:
            correction = (axis(azimuth_error, derivative_azimuth),
                          axis(elevation_error, derivative_elevation))
        self.hil_control_terms = {
            'raw_error_degrees': [azimuth_error, elevation_error],
            'error_rate_degrees_per_second': [derivative_azimuth,
                                              derivative_elevation],
            'correction_degrees': list(correction),
            'position_gain': self.hil_proportional_lead,
            'derivative_damping_seconds': self.hil_derivative_damping,
            'deadband_degrees': deadband,
        }
        return correction

    def _mount_delta_from_pixels(self, error_x, error_y, width, height):
        """Convert an image-space error through the active mode's plant.

        Live Mode uses the learned camera-to-mount matrix. Transfer Function
        Test uses its configured artificial plant. Synthetic Demo and Hybrid
        Camera use the documented display-span plant that previously fed the
        mount directly. Keeping this adapter separate lets every mode exercise
        the same dynamic controller after the transform.
        """
        if self.ui_mode == 'live':
            return learned_mount_delta(
                error_x, error_y, self.orientation_calibration)
        if self.ui_mode == 'transfer':
            return transfer_mount_delta(
                error_x, error_y, self.transfer_function)
        scale = self.hil_display_span_degrees * .9
        return (
            float(error_x) / max(1.0, float(width) / 2.0) * scale,
            -float(error_y) / max(1.0, float(height) / 2.0) * scale)

    def _observe_vector_motion(self, marker, az_error, el_error, now):
        """Estimate target motion in the local encoder frame over two intervals."""
        samples = self.vector_mount_samples
        period = 1 / max(1., self.hil_dispatch_rate_hz)
        motion = {'state': 'collecting', 'speed_deg_s': 0., 'rate_deg_s': (0., 0.)}
        if marker.get('age_seconds', 0.) > max(.5, 2 * period):
            samples.clear()
            motion['state'] = 'waiting for recent encoder positions'
            self.vector_observation = motion
            return motion
        max_interval = max(.75, 2.5 * period)
        if samples and now - samples[-1][0] > max_interval:
            samples.clear()
        if samples and now - samples[-1][0] < period * .8:
            return self.vector_observation
        az = (marker['azimuth_degrees'] + az_error) % 360
        el = marker['elevation_degrees'] + el_error
        samples.append((now, az, el))
        # Keep the latest two credible intervals even when camera delivery is
        # slower than dispatch. The gap check above bounds both intervals.
        while len(samples) > 6 and now - samples[0][0] > max(2., 6 * period):
            samples.popleft()
        recent = [s for s in samples if now - s[0] <= max(.65, 2.2 * period)]
        if len(recent) < 3:
            recent = list(samples)[-3:]
        if len(recent) >= 3:
            middle = recent[len(recent) // 2]
            rates = []
            for start, end in ((recent[0], middle), (middle, recent[-1])):
                da = (end[1] - start[1] + 180) % 360 - 180
                de = end[2] - start[2]
                pixels = self._pixel_magnitude_from_mount_step(da, de)
                if pixels is None or pixels <= max(1., self.vibration_threshold_px):
                    break
                dt = end[0] - start[0]
                rates.append((da / dt, de / dt))
            motion['state'] = 'within jitter'
            motion['observed_rate_deg_s'] = (0., 0.)
            if len(rates) == 2:
                first, last = rates
                first_speed, last_speed = math.hypot(*first), math.hypot(*last)
                # Two intervals support speed even on a turn. Only the portion
                # supported by both headings may become a directional lead.
                alignment = max(0., min(1., (first[0] * last[0] + first[1] * last[1])
                                        / (first_speed * last_speed)))
                speed = min(first_speed, last_speed)
                lead = alignment * min(speed, self.hil_max_tracking_slew_deg_s) / last_speed
                motion = {'state': 'moving' if alignment >= .5 else 'turning',
                          'speed_deg_s': speed,
                          'observed_rate_deg_s': tuple(v * speed / last_speed for v in last),
                          'rate_deg_s': (last[0] * lead, last[1] * lead)}
                if self.vector_path == 'observed-arc' and len(samples) >= 6 and alignment >= .8:
                    arc = self._observed_arc_rate(samples, period, last)
                    if arc is None and len(samples) > 6:
                        # A sustained turn can change its acceleration direction
                        # over the longer window. Check the newest local segment.
                        arc = self._observed_arc_rate(list(samples)[-6:], period, last)
                    if arc is not None:
                        motion['rate_deg_s'] = arc
                        motion['state'] = 'following arc'
        self.vector_observation = motion
        return motion

    def _observed_arc_rate(self, samples, horizon, recent_rate):
        """Use a local quadratic only when it predicts a held-out observation."""
        points = np.array(samples, dtype=float)
        t = points[:, 0] - points[-1, 0]
        axes = points[:, 1:] - points[-1, 1:]
        axes[:, 0] = (axes[:, 0] + 180.) % 360. - 180.
        basis = np.column_stack((np.ones_like(t), t, t*t))
        # Fit without the newest point. A new outlier must not steer the fit.
        curve = np.linalg.lstsq(basis[:-1], axes[:-1], rcond=None)[0]
        line = np.linalg.lstsq(basis[:-1, :2], axes[:-1], rcond=None)[0]
        noise = max(1., self.vibration_threshold_px)
        linear_miss = self._pixel_magnitude_from_mount_step(*line[0])
        curve_miss = self._pixel_magnitude_from_mount_step(*curve[0])
        if linear_miss is None or curve_miss is None or linear_miss <= noise or curve_miss > min(noise, linear_miss * .5):
            return None
        for residual in axes[:-1] - basis[:-1] @ curve:
            if self._pixel_magnitude_from_mount_step(*residual) > noise:
                return None
        # Acceleration along a straight line does not establish a turn.
        tangent = np.asarray(recent_rate, dtype=float)
        tangent /= max(1.e-12, math.hypot(*tangent))
        normal = curve[2] - np.dot(curve[2], tangent) * tangent
        if self._pixel_magnitude_from_mount_step(*(normal * t[0]**2 / 4)) <= noise:
            return None
        # Once the newest observation has passed validation, anchor the
        # forecast to it. Otherwise the fitted tangent lags through the turn.
        curve = np.linalg.lstsq(basis, axes, rcond=None)[0]
        velocity = curve[1] + horizon * curve[2]  # Mean velocity to the next waypoint.
        if np.dot(velocity, recent_rate) <= 0:
            return None
        limit = min(self.hil_max_tracking_slew_deg_s, 1.5 * math.hypot(*recent_rate))
        velocity *= min(1., limit / max(1.e-12, math.hypot(*velocity)))
        return tuple(float(v) for v in velocity)

    def _arc_intercept_step(self, correction, target_rate, period):
        """Blend the closing velocity to zero in the target's moving frame."""
        previous = self.hil_motion_profile_state.get('command_velocity_deg_s')
        if previous is None or np.dot(previous, target_rate) <= 0:
            return correction
        # Cubic Hermite in the relative frame: start at zero displacement
        # with the last commanded relative velocity, finish at the desired
        # offset with zero relative velocity. Execute only the first interval.
        travel_time = math.hypot(*correction) / self.hil_max_tracking_slew_deg_s
        duration = max(2 * period, min(4 * period, travel_time))
        u = period / duration
        position_weight = u * u * (3 - 2 * u)
        velocity_weight = period * (1 - u) ** 2
        return tuple(position_weight * offset + velocity_weight * (v - drift)
                     for offset, v, drift in zip(correction, previous, target_rate))

    def _apply_shared_dynamic_tracking(self, marker, center_error,
                                       raw_azimuth_error,
                                       raw_elevation_error, now, observation_error=None):
        """Run the one controller used by Live and every Test Mode.

        The mode-specific optical/plant adapter has already produced mount-space
        errors. From this point onward damping, capture braking, axis priority,
        trajectory assistance, approach taper, backlash state and finite-target
        rate limiting are intentionally identical.
        """
        delta_azimuth, delta_elevation = self._damped_mount_correction(
            raw_azimuth_error, raw_elevation_error, now)
        speed = 0.
        lead_az = lead_el = 0.
        precision_hold = self.precision_track and center_error == 0.
        suppress_observation = precision_hold and (
            observation_error is None or self.precision_state == 'holding through post-move shake')
        if suppress_observation:
            self.vector_mount_samples.clear()
            self.vector_observation = {'state': self.precision_state, 'speed_deg_s': 0., 'rate_deg_s': (0., 0.)}
        if self.motion_coordination == 'vector' and not suppress_observation:
            observed_az, observed_el = observation_error or (raw_azimuth_error, raw_elevation_error)
            motion = self._observe_vector_motion(
                marker, observed_az, observed_el, now)
            speed = motion['speed_deg_s']
            period = 1 / max(1., self.hil_dispatch_rate_hz)
            lead_az, lead_el = (rate * period for rate in motion['rate_deg_s'])
        ((delta_azimuth, delta_elevation),
         (priority_azimuth_error, priority_elevation_error),
         closeout_capture_started) = self._apply_closeout_capture_brake(
             center_error,
             raw_azimuth_error,
             raw_elevation_error,
             delta_azimuth,
             delta_elevation, coordinated=self.motion_coordination == 'vector',
             moving=speed > 0)
        if self.motion_coordination == 'independent':
            delta_azimuth, delta_elevation = self._prioritize_independent_axis(
                delta_azimuth, delta_elevation,
                priority_azimuth_error, priority_elevation_error)
        initial = self.hil_initial_trajectory
        if speed > 0:
            if motion['state'] == 'following arc':
                delta_azimuth, delta_elevation = self._arc_intercept_step(
                    (raw_azimuth_error, raw_elevation_error), motion['rate_deg_s'], period)
            delta_azimuth += lead_az
            delta_elevation += lead_el
        elif not precision_hold and self.hil_initial_trajectory_enabled and initial.get('valid'):
            lead_time = max(
                1 / max(1.0, self.hil_dispatch_rate_hz),
                self.hil_prediction_horizon)
            rate = initial['mount_rate']
            delta_azimuth += rate['azimuth_deg_s'] * lead_time
            delta_elevation += rate['elevation_deg_s'] * lead_time
        hint = self.heading_hint
        if hint and self.motion_coordination == 'vector':
            if hint['started'] is None:
                hint['started'] = now
            weight = max(0., 1. - (now - hint['started']) / .75)
            if not weight or speed > 0:
                self.heading_hint = None
            elif center_error > self.hil_closeout_capture_px and not precision_hold:
                # The gesture supplies only a heading. Limit its position bias
                # to three pixels and 15 percent of remaining error.
                span = min(3., .15 * center_error) * weight
                da, de = self._mount_delta_from_pixels(span * hint['dx'], span * hint['dy'],
                                                       self.width, self.height)
                delta_azimuth += da
                delta_elevation += de
        approach_scale = self._approach_taper_scale(
            center_error, delta_azimuth, delta_elevation, now)
        if speed > 0:
            # Reserve speed to match the observed drift plus authority to
            # close the current gap. The actuator ramp and slew cap still apply.
            approach_scale = min(1., approach_scale + speed / self.hil_max_tracking_slew_deg_s)
            self.hil_approach_taper_state['scale'] = approach_scale
        braking_stop = (
            closeout_capture_started or
            (abs(delta_azimuth) <= 1e-12 and
             abs(delta_elevation) <= 1e-12))
        if braking_stop:
            # Cancel the previously submitted finite target immediately; a
            # zero next correction alone would let that older target finish.
            if self.hil_current_target is not None or not self.hil_approach_taper_state.get('braking'):
                self.hil_controller.freeze()
            self.hil_current_target = None
            self.hil_previous_target = None
            self.hil_target_rate = None
            self.hil_approach_current_scale = self.hil_approach_minimum_scale
            self.hil_approach_taper_state['braking'] = True
            self._reset_tracking_motion_profile()
            return None
        self.hil_approach_taper_state['braking'] = False
        if self.precision_track and not speed and math.hypot(raw_azimuth_error, raw_elevation_error) <= .25:
            delta_azimuth, delta_elevation = self._precision_stationary_axes(
                marker, (raw_azimuth_error, raw_elevation_error), (delta_azimuth, delta_elevation), now)
        else:
            self.precision_progress.clear()
        arc_residual = ((raw_azimuth_error, raw_elevation_error)
                        if speed > 0 and motion['state'] == 'following arc' else None)
        delta_azimuth, delta_elevation = self._apply_live_backlash_takeup(
            marker, delta_azimuth, delta_elevation, arc_residual)
        return self._rate_limited_optical_target(
            marker, delta_azimuth, delta_elevation, approach_scale,
            pixel_error=center_error,
            following_step_px=self._pixel_magnitude_from_mount_step(lead_az, lead_el) if speed else 0.)

    def set_backlash_control(self, mode):
        if mode not in ('firmware', 'adaptive'):
            raise ValueError('Choose mount firmware or adaptive take-up')
        if self.hil_enabled:
            raise ValueError('Stop tracking before changing backlash control')
        self.backlash_control = mode
        for state in self.hil_backlash_state.values():
            state.clear()
            state.update(direction=0, engaged=False)
        self._reset_tracking_motion_profile()

    def set_vector_path(self, path):
        if path not in ('straight', 'observed-arc'):
            raise ValueError('Choose Straight lead or Observed arc')
        if self.hil_enabled:
            raise ValueError('Stop tracking before changing the target path')
        self.vector_path = path
        self._reset_vector_observations()

    def set_motion_coordination(self, mode):
        if mode not in ('vector', 'independent'):
            raise ValueError('Choose coordinated vector or independent axes')
        if self.hil_enabled:
            raise ValueError('Stop tracking before changing motion coordination')
        self.heading_hint = None
        self.motion_coordination = mode
        self._reset_vector_observations()
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0.0, 0.0)
        self.hil_closeout_axis_latched = [False, False]
        self.hil_dominant_axis = None
        self.hil_axis_priority_state['active_axis'] = None
        self._reset_tracking_motion_profile()

    def set_hil_axis_priority(self, enabled, switch_ratio=1.15,
                              secondary_axis_scale=0.0):
        """Configure dominant-axis-first acquisition for independent axes."""
        if self.hil_enabled:
            raise ValueError('Stop tracking before changing axis-priority behavior')
        switch_ratio = float(switch_ratio)
        secondary_axis_scale = float(secondary_axis_scale)
        if (not math.isfinite(switch_ratio) or not 1.0 <= switch_ratio <= 3.0
                or not math.isfinite(secondary_axis_scale)
                or not 0.0 <= secondary_axis_scale <= 1.0):
            raise ValueError(
                'Axis switch ratio must be 1.0–3.0 and secondary-axis scale '
                'must be 0.0–1.0')
        self.hil_dominant_axis_priority_enabled = bool(enabled)
        self.hil_dominant_axis_ratio = switch_ratio
        self.hil_secondary_axis_scale = secondary_axis_scale
        self.hil_dominant_axis = None
        self.hil_axis_priority_state = {
            'enabled': bool(enabled), 'active_axis': None,
            'switch_ratio': switch_ratio,
            'secondary_axis_scale': secondary_axis_scale,
            'raw_error_degrees': [0.0, 0.0],
            'input_correction_degrees': [0.0, 0.0],
            'output_correction_degrees': [0.0, 0.0]}

    def _prioritize_independent_axis(self, azimuth_correction,
                                     elevation_correction,
                                     azimuth_error=None,
                                     elevation_error=None):
        """Apply dominant-axis-first policy with switch hysteresis.

        Selection uses calibrated raw mount-space errors so derivative braking
        cannot accidentally change which physical axis is farther away. The
        returned values remain the already damped corrections.
        """
        corrections = [float(azimuth_correction), float(elevation_correction)]
        errors = [
            abs(float(azimuth_error if azimuth_error is not None
                      else azimuth_correction)),
            abs(float(elevation_error if elevation_error is not None
                      else elevation_correction))]
        active = self.hil_dominant_axis
        if self.hil_dominant_axis_priority_enabled:
            deadband = 0. if self.precision_track else self.hil_correction_deadband
            if max(errors) <= deadband:
                active = None
            elif active not in (0, 1) or errors[active] <= deadband:
                active = 0 if errors[0] >= errors[1] else 1
            else:
                other = 1 - active
                if errors[other] > errors[active] * self.hil_dominant_axis_ratio:
                    active = other
            self.hil_dominant_axis = active
            if active in (0, 1):
                other = 1 - active
                corrections[other] *= self.hil_secondary_axis_scale
        else:
            active = None
            self.hil_dominant_axis = None
        self.hil_axis_priority_state = {
            'enabled': self.hil_dominant_axis_priority_enabled,
            'active_axis': ('azimuth' if active == 0 else
                            'elevation' if active == 1 else None),
            'switch_ratio': self.hil_dominant_axis_ratio,
            'secondary_axis_scale': self.hil_secondary_axis_scale,
            'raw_error_degrees': [float(azimuth_error or 0.0),
                                  float(elevation_error or 0.0)],
            'input_correction_degrees': [float(azimuth_correction),
                                         float(elevation_correction)],
            'output_correction_degrees': list(corrections)}
        return tuple(corrections)

    def _apply_closeout_capture_brake(self, center_error_px,
                                      azimuth_error, elevation_error,
                                      azimuth_correction,
                                      elevation_correction, *, coordinated=False, moving=False):
        """Suppress the last coarse step once an axis is acceptably close.

        The measured 2x2 mapping may rotate image X/Y relative to the mount, so
        allocate the total pixel error between mount axes in proportion to the
        calibrated mount-space error vector. An axis enters capture inside the
        inner radius and does not resume until it exceeds the larger release
        radius. This is deliberately a hold, not a fake claim of zero error.
        """
        errors = [float(azimuth_error), float(elevation_error)]
        corrections = [float(azimuth_correction), float(elevation_correction)]
        norm = math.hypot(*errors)
        if norm <= 1e-12:
            axis_error_px = [0.0, 0.0]
        else:
            axis_error_px = [
                abs(error) / norm * max(0.0, float(center_error_px))
                for error in errors]
        capture_px = .5 * self.precision_jitter_px if self.precision_track else self.hil_closeout_capture_px
        release_px = self.precision_jitter_px if self.precision_track else self.hil_closeout_release_px
        newly_latched_axes = [False, False]
        for axis in (0, 1):
            capture_error = center_error_px if coordinated or self.precision_track else axis_error_px[axis]
            if moving:
                self.hil_closeout_axis_latched[axis] = False
            elif self.hil_closeout_axis_latched[axis]:
                if capture_error > release_px or (not self.precision_track and capture_error == release_px):
                    self.hil_closeout_axis_latched[axis] = False
            elif capture_error <= capture_px:
                self.hil_closeout_axis_latched[axis] = True
                newly_latched_axes[axis] = True
            if self.hil_closeout_axis_latched[axis]:
                corrections[axis] = 0.0
        self.hil_closeout_state = {
            'capture_radius_px': capture_px,
            'release_radius_px': release_px,
            'axis_error_px': axis_error_px,
            'latched_axes': list(self.hil_closeout_axis_latched),
            'newly_latched_axes': newly_latched_axes,
            'braking': any(self.hil_closeout_axis_latched)}
        priority_errors = tuple(
            0.0 if latched else error
            for error, latched in zip(errors, self.hil_closeout_axis_latched))
        return tuple(corrections), priority_errors, any(newly_latched_axes)

    def set_hil_max_tracking_slew(self, degrees_per_second):
        """Set the available correction-speed ceiling, not a target step."""
        degrees_per_second = float(degrees_per_second)
        if (not math.isfinite(degrees_per_second)
                or not .001 <= degrees_per_second <= 5):
            raise ValueError('Maximum tracking correction rate must be 0.001–5 degrees per second')
        previous = self.hil_max_tracking_slew_deg_s
        if degrees_per_second == previous:
            return
        self.hil_max_tracking_slew_deg_s = degrees_per_second
        # Cancel a finite target built with the previous authority. Tracking
        # remains requested and resumes through the new motion profile.
        if self.hil_enabled and self.hil_controller:
            self.hil_controller.freeze()
        self.hil_current_target = None
        self.hil_previous_target = None
        self.hil_target_rate = None
        self._reset_tracking_motion_profile()
        self._audit(
            'tracking_slew_ceiling_changed', origin='operator',
            previous_deg_s=previous, requested_deg_s=degrees_per_second,
            tracking_remains_enabled=bool(self.hil_enabled))

    def _reset_tracking_motion_profile(self):
        self.precision_progress.clear()
        self.hil_motion_profile_speed_deg_s = 0.0
        self.hil_motion_profile_direction = (0.0, 0.0)
        self.hil_motion_profile_last_update = None
        self.hil_motion_profile_state = {
            'requested_ceiling_deg_s': self.hil_max_tracking_slew_deg_s,
            'effective_speed_deg_s': 0.0,
            'phase': 'idle',
        }

    def set_hil_approach_taper(self, enabled, zone_px=120,
                               minimum_scale=.12, exponent=1.5,
                               ramp_up_seconds=.75,
                               ramp_down_seconds=.25):
        """Configure bounded finite-target deceleration near image center."""
        if self.hil_enabled:
            raise ValueError('Stop tracking before changing approach taper')
        zone_px, minimum_scale, exponent, ramp_up_seconds, ramp_down_seconds = map(
            float, (zone_px, minimum_scale, exponent, ramp_up_seconds,
                    ramp_down_seconds))
        if (not math.isfinite(zone_px) or not 10 <= zone_px <= 500
                or not math.isfinite(minimum_scale)
                or not .02 <= minimum_scale <= 1
                or not math.isfinite(exponent) or not .25 <= exponent <= 4
                or not math.isfinite(ramp_up_seconds)
                or not .1 <= ramp_up_seconds <= 5
                or not math.isfinite(ramp_down_seconds)
                or not .05 <= ramp_down_seconds <= 5):
            raise ValueError(
                'Approach zone must be 10–500 pixels, minimum step 0.02–1.0, '
                'taper exponent 0.25–4.0, acceleration 0.1–5 seconds, and '
                'deceleration 0.05–5 seconds')
        self.hil_approach_taper_enabled = bool(enabled)
        self.hil_approach_zone_px = zone_px
        self.hil_approach_minimum_scale = minimum_scale
        self.hil_approach_exponent = exponent
        self.hil_approach_ramp_up_seconds = ramp_up_seconds
        self.hil_approach_ramp_down_seconds = ramp_down_seconds
        self.hil_approach_current_scale = minimum_scale
        self.hil_approach_last_update = None
        self.hil_approach_last_direction = (0, 0)
        self.hil_approach_taper_state = {
            'enabled': bool(enabled), 'error_px': None, 'scale': 1.0,
            'zone_px': zone_px, 'minimum_scale': minimum_scale,
            'exponent': exponent, 'ramp_up_seconds': ramp_up_seconds,
            'ramp_down_seconds': ramp_down_seconds}
        self.hil_previous_target = None
        self.hil_current_target = None

    def _approach_taper_scale(self, error_px, delta_azimuth=0.0,
                              delta_elevation=0.0, now=None):
        now = time.monotonic() if now is None else float(now)
        if not self.hil_approach_taper_enabled:
            desired_scale = 1.0
        else:
            ratio = max(0.0, min(
                1.0, float(error_px) / self.hil_approach_zone_px))
            desired_scale = (self.hil_approach_minimum_scale +
                             (1.0 - self.hil_approach_minimum_scale) *
                             ratio ** self.hil_approach_exponent)
        direction = (
            1 if delta_azimuth > 1e-12 else -1 if delta_azimuth < -1e-12 else 0,
            1 if delta_elevation > 1e-12 else -1 if delta_elevation < -1e-12 else 0)
        previous_direction = self.hil_approach_last_direction
        reversed_axis = any(
            old and new and old != new
            for old, new in zip(previous_direction, direction))
        if reversed_axis:
            self.hil_approach_current_scale = self.hil_approach_minimum_scale
            self.hil_approach_last_update = now
        if self.hil_approach_last_update is None:
            self.hil_approach_current_scale = (
                self.hil_approach_minimum_scale
                if any(direction) and self.hil_approach_taper_enabled else
                desired_scale)
            delta_time = 0.0
        else:
            delta_time = max(0.0, min(1.0,
                now - self.hil_approach_last_update))
        current = self.hil_approach_current_scale
        if desired_scale > current:
            current = min(desired_scale, current + delta_time *
                          (1.0 - self.hil_approach_minimum_scale) /
                          self.hil_approach_ramp_up_seconds)
        elif desired_scale < current:
            current = max(desired_scale, current - delta_time *
                          (1.0 - self.hil_approach_minimum_scale) /
                          self.hil_approach_ramp_down_seconds)
        self.hil_approach_current_scale = current
        self.hil_approach_last_update = now
        if any(direction):
            self.hil_approach_last_direction = direction
        scale = current
        self.hil_approach_taper_state = {
            'enabled': self.hil_approach_taper_enabled,
            'error_px': float(error_px), 'scale': scale,
            'desired_scale': desired_scale,
            'zone_px': self.hil_approach_zone_px,
            'minimum_scale': self.hil_approach_minimum_scale,
            'exponent': self.hil_approach_exponent,
            'ramp_up_seconds': self.hil_approach_ramp_up_seconds,
            'ramp_down_seconds': self.hil_approach_ramp_down_seconds,
            'direction': list(direction), 'reversal_reset': reversed_axis}
        return scale

    def set_initial_trajectory_learning(self, enabled, window_seconds=2.0):
        if self.hil_enabled:
            raise ValueError('Turn motor output OFF before changing initial trajectory learning')
        window_seconds = float(window_seconds)
        if window_seconds not in (1.0, 2.0, 3.0, 5.0, 10.0):
            raise ValueError('Initial trajectory window must be 1, 2, 3, 5, or 10 seconds')
        self.hil_initial_trajectory_enabled = bool(enabled)
        self.hil_initial_trajectory_window = window_seconds
        self.hil_initial_trajectory = {
            'valid': False,
            'message': ('Waiting for a stable locked feature while motor output is OFF.'
                        if enabled else 'Initial trajectory learning is OFF.')}

    def _update_initial_trajectory(self, selected, now):
        if (not self.hil_initial_trajectory_enabled or self.hil_enabled or
                not selected or
                (self.ui_mode == 'live' and
                 not self.orientation_calibration.get('valid'))):
            return
        window = self.hil_initial_trajectory_window
        samples = [item for item in self.feature_samples
                   if now - item[0] <= window]
        if len(samples) < 8 or samples[-1][0] - samples[0][0] < window * .75:
            self.hil_initial_trajectory = {
                'valid': False, 'sample_count': len(samples),
                'window_seconds': window,
                'message': 'Collecting stable pre-motion feature trajectory…'}
            return
        times = np.asarray([item[0] - samples[0][0] for item in samples])
        xs = np.asarray([item[1] for item in samples])
        ys = np.asarray([item[2] for item in samples])
        vx, x0 = np.polyfit(times, xs, 1)
        vy, y0 = np.polyfit(times, ys, 1)
        residual = np.hypot(xs - (vx * times + x0),
                            ys - (vy * times + y0))
        rms = float(np.sqrt(np.mean(residual ** 2)))
        span = float(times[-1] - times[0])
        path = float(math.hypot(vx, vy) * span)
        confidence = max(0.0, min(1.0, 1.0 - rms / max(2.0, path)))
        width = self.telemetry.get('width', self.width)
        height = self.telemetry.get('height', self.height)
        azimuth_rate, elevation_rate = self._mount_delta_from_pixels(
            float(vx), float(vy), width, height)
        valid = confidence >= .60 and rms <= 5.0
        self.hil_initial_trajectory = {
            'valid': valid, 'sample_count': len(samples),
            'window_seconds': window, 'observed_seconds': span,
            'pixel_rate': {'x_px_s': float(vx), 'y_px_s': float(vy)},
            'mount_rate': {'azimuth_deg_s': float(azimuth_rate),
                           'elevation_deg_s': float(elevation_rate)},
            'residual_rms_px': rms, 'confidence': confidence,
            'message': (('Initial slow-motion trajectory ready.' if valid else
                         'Initial trajectory was noisy; keep the lock still '
                         'or reacquire and collect another window.'))}

    def _apply_outer_loop(self, desired, marker):
        azimuth, elevation = desired
        horizon = (self.hil_auto_horizon if self.hil_control_preset == 'auto'
                   else self.hil_prediction_horizon)
        az_error = el_error = 0.0
        if marker:
            az_error = (azimuth - marker['azimuth_degrees'] + 180) % 360 - 180
            el_error = elevation - marker['elevation_degrees']
        if self.hil_control_preset == 'auto' and self.hil_target_rate and marker:
            estimates = []
            for error, rate in ((az_error, self.hil_target_rate['azimuth_deg_s']),
                                (el_error, self.hil_target_rate['elevation_deg_s'])):
                if abs(rate) >= .1 and error * rate > 0:
                    estimates.append(min(1.0, abs(error / rate)))
            if estimates:
                estimate = sum(estimates) / len(estimates)
                self.hil_auto_horizon = .9 * self.hil_auto_horizon + .1 * estimate
                horizon = self.hil_auto_horizon
        rate = self.hil_target_rate or {'azimuth_deg_s': 0.0, 'elevation_deg_s': 0.0}
        # The vector waypoint already includes the approach and field limits.
        if self.motion_coordination == 'vector':
            horizon = 0.0
        commanded_azimuth = azimuth + rate['azimuth_deg_s'] * horizon
        commanded_elevation = elevation + rate['elevation_deg_s'] * horizon
        # `_damped_mount_correction` already applies the center deadband to the
        # full mapped feature error. Do not apply it again to this rate-capped
        # finite step: at 4 Hz, the default 0.0753 deg/s cap yields a 0.0188 deg
        # step, which is smaller than the 0.02 deg deadband and would otherwise
        # suppress every legitimate correction indefinitely.
        if self.hil_envelope_degrees > 0:
            limit = self.hil_envelope_degrees * .95
            az_delta = max(-limit, min(
                limit, (commanded_azimuth - 180 + 180) % 360 - 180))
            commanded_elevation = max(-limit, min(limit, commanded_elevation))
            commanded = ((180 + az_delta) % 360, commanded_elevation)
        else:
            commanded = (commanded_azimuth % 360, commanded_elevation)
        self.hil_commanded_target = {'azimuth_degrees': commanded[0],
                                     'elevation_degrees': commanded[1],
                                     'prediction_horizon_seconds': horizon,
                                     'proportional_lead': self.hil_proportional_lead,
                                     'correction_deadband_degrees': self.hil_correction_deadband}
        return commanded

    def _pixel_magnitude_from_mount_step(self, azimuth_step, elevation_step):
        """Predict image displacement for one proposed mount-space step."""
        if self.ui_mode == 'live':
            matrix = self.orientation_calibration.get('matrix_px_per_degree')
            if matrix and len(matrix) == 2:
                pixel_x = (float(matrix[0][0]) * azimuth_step +
                           float(matrix[0][1]) * elevation_step)
                pixel_y = (float(matrix[1][0]) * azimuth_step +
                           float(matrix[1][1]) * elevation_step)
                return math.hypot(pixel_x, pixel_y)
            return None
        if self.ui_mode == 'transfer':
            coefficients = self.transfer_function
            pixel_x = (float(coefficients['azimuth_x_px_per_degree']) *
                       azimuth_step +
                       float(coefficients['elevation_x_px_per_degree']) *
                       elevation_step)
            pixel_y = (float(coefficients['azimuth_y_px_per_degree']) *
                       azimuth_step +
                       float(coefficients['elevation_y_px_per_degree']) *
                       elevation_step)
            return math.hypot(pixel_x, pixel_y)
        scale = max(1e-9, self.hil_display_span_degrees * .9)
        pixel_x = azimuth_step * (self.width / 2.0) / scale
        pixel_y = elevation_step * (self.height / 2.0) / scale
        return math.hypot(pixel_x, pixel_y)

    def _rate_limited_optical_target(self, marker, delta_azimuth,
                                     delta_elevation, rate_scale=1.0,
                                     pixel_error=None, following_step_px=0.):
        """Advance a finite target with an accelerating/braking speed profile.

        Native motor position commands can sit inside mechanical backlash. If
        every camera cycle recomputes the same tiny rate-capped target from an
        unchanged encoder marker, the requested target never travels far
        enough to take up that backlash and centering appears dead. Retain the
        previous finite target as the next base, but treat the selected slew
        level only as a maximum velocity. Acceleration, remaining distance and
        stopping distance choose the actual increment.
        """
        desired_azimuth = (marker['azimuth_degrees'] + delta_azimuth) % 360
        desired_elevation = marker['elevation_degrees'] + delta_elevation
        # Accumulate until this correction produces fresh encoder motion on
        # each axis.  A historical ``engaged`` flag is not sufficient: the
        # native controller can accept a small target inside its confirmation
        # tolerance without moving, leaving the optical loop stuck forever on
        # the same sub-threshold request.  As soon as the encoder advances by
        # a measurable amount, rebase from that new marker so command targets
        # cannot wind up beyond real mount motion.
        current = self.hil_current_target or {}
        axis_specs = (
            ('azimuth', 'azimuth_degrees', True),
            ('elevation', 'elevation_degrees', False))
        bases = []
        encoder_advanced = False
        for state_name, value_name, wraps in axis_specs:
            state = self.hil_backlash_state[state_name]
            marker_value = float(marker[value_name])
            observed_base = state.get('finite_target_marker_degrees')
            if observed_base is None:
                marker_advanced = False
                state['finite_target_marker_degrees'] = marker_value
            else:
                marker_delta = (marker_value - float(observed_base))
                if wraps:
                    marker_delta = (marker_delta + 180) % 360 - 180
                marker_advanced = abs(marker_delta) >= .002
                if marker_advanced:
                    encoder_advanced = True
                    state['finite_target_marker_degrees'] = marker_value
            if value_name not in current or marker_advanced:
                bases.append(marker_value)
            else:
                bases.append(float(current[value_name]))
        base_azimuth, base_elevation = bases
        remaining_azimuth = (
            desired_azimuth - base_azimuth + 180) % 360 - 180
        remaining_elevation = desired_elevation - base_elevation
        rate_scale = max(.01, min(1.0, float(rate_scale)))
        magnitude = math.hypot(remaining_azimuth, remaining_elevation)
        now = time.monotonic()
        nominal_period = 1.0 / max(1.0, self.hil_dispatch_rate_hz)
        first_step = self.hil_motion_profile_last_update is None
        if first_step:
            elapsed = nominal_period
        else:
            # Delayed camera/browser work must not create one large catch-up
            # command when processing resumes.
            elapsed = max(.02, min(
                nominal_period * 1.5,
                now - self.hil_motion_profile_last_update))
        self.hil_motion_profile_last_update = now
        if magnitude <= 1e-12:
            self._reset_tracking_motion_profile()
            return (base_azimuth % 360, base_elevation)

        direction = (remaining_azimuth / magnitude,
                     remaining_elevation / magnitude)
        old_direction = self.hil_motion_profile_direction
        # Compare physical correction headings. The numerical step back from an
        # earlier finite endpoint can reverse while the feature is on the same side.
        requested_length = math.hypot(delta_azimuth, delta_elevation)
        requested_direction = ((delta_azimuth / requested_length, delta_elevation / requested_length)
                               if requested_length else (0., 0.))
        direction_dot = sum(a * b for a, b in zip(requested_direction, old_direction))
        reversed_target = (any(old_direction) and direction_dot <= 0.0)
        if reversed_target and following_step_px and self.vector_observation['state'] == 'following arc':
            # Cross-track corrections may reverse one axis while both old and
            # new waypoints still advance along the observed target tangent.
            tangent = self.vector_observation['rate_deg_s']
            if np.dot(tangent, old_direction) > 0 and np.dot(tangent, requested_direction) > 0:
                reversed_target = False
        if reversed_target:
            # A center crossing or axis reversal cancels the old latched
            # position target before building a correction from fresh encoder
            # feedback on the new side.
            if self.hil_controller:
                self.hil_controller.freeze()
            base_azimuth = float(marker['azimuth_degrees'])
            base_elevation = float(marker['elevation_degrees'])
            remaining_azimuth = float(delta_azimuth)
            remaining_elevation = float(delta_elevation)
            magnitude = math.hypot(remaining_azimuth, remaining_elevation)
            if magnitude <= 1e-12:
                self._reset_tracking_motion_profile()
                return (base_azimuth % 360, base_elevation)
            direction = (remaining_azimuth / magnitude,
                         remaining_elevation / magnitude)
            self.hil_motion_profile_speed_deg_s = 0.0
            first_step = True

        requested_ceiling = self.hil_max_tracking_slew_deg_s
        speed_ceiling = requested_ceiling * rate_scale
        # High levels remain available for sustained large errors. Approach
        # their ceiling in roughly 0.75 seconds; the independent pixel-space
        # field guard below limits how much of that speed any one dispatch may
        # consume, so acceleration need not be artificially sluggish.
        acceleration = max(.05, min(2.0, requested_ceiling / .75))
        deceleration = max(
            acceleration,
            requested_ceiling / max(.25, self.hil_approach_ramp_down_seconds))
        braking_speed = math.sqrt(max(0.0, 2.0 * deceleration * magnitude))
        desired_speed = min(speed_ceiling, braking_speed,
                            magnitude / max(elapsed, 1e-6))
        current_speed = self.hil_motion_profile_speed_deg_s
        if first_step:
            # Establish a known baseline, then allow this first dispatch to
            # accelerate. The field guard remains the hard image-space bound.
            current_speed = min(desired_speed, .0753 * rate_scale)
        if desired_speed > current_speed:
            current_speed = min(
                desired_speed, current_speed + acceleration * elapsed)
            phase = 'accelerating'
        elif desired_speed < current_speed:
            current_speed = max(
                desired_speed, current_speed - deceleration * elapsed)
            phase = 'braking'
        else:
            phase = 'holding'
        step = min(magnitude, max(0.0, current_speed * elapsed))
        # During stationary-field centering an encoder update can arrive before
        # the mount reaches the last waypoint. Carry only its outstanding
        # forward component into the new heading, then advance one normal step.
        # Never extend an unobserved move, a reversal, or the final approach.
        carried = 0.
        if (self.motion_coordination == 'vector' and encoder_advanced and
                not first_step and not following_step_px and direction_dot > .9 and
                pixel_error is not None and pixel_error > self.hil_closeout_release_px and
                marker.get('age_seconds', 0.) <= 2 * nominal_period and
                all(key in current for _, key, _ in axis_specs) and
                magnitude > 3 * step and not reversed_target):
            outstanding_az = (current['azimuth_degrees'] - base_azimuth + 180) % 360 - 180
            outstanding_el = current['elevation_degrees'] - base_elevation
            forward = outstanding_az * direction[0] + outstanding_el * direction[1]
            if forward > 0 and sum(a * b for a, b in zip(direction, requested_direction)) > .9:
                carried = min(forward, step)
                step += carried
        step_azimuth = direction[0] * step
        step_elevation = direction[1] * step
        predicted_pixels = self._pixel_magnitude_from_mount_step(
            step_azimuth, step_elevation)
        maximum_pixels = None
        field_limited = False
        if pixel_error is not None and predicted_pixels is not None:
            # No one dispatch may consume more than 35% of the observed error
            # or 80 pixels. Large sustained errors can still use repeated
            # Rate-8/9 pulses, while interception automatically becomes finer.
            maximum_pixels = max(3.0, min(80.0, float(pixel_error) * .35 + (following_step_px or 0.)))
            if predicted_pixels > maximum_pixels:
                field_scale = maximum_pixels / predicted_pixels
                step *= field_scale
                step_azimuth *= field_scale
                step_elevation *= field_scale
                predicted_pixels = maximum_pixels
                carried *= field_scale
                current_speed = (step - carried) / max(elapsed, 1e-6)
                field_limited = True
        self.hil_field_guard_state = {
            'enabled': True, 'limited': field_limited,
            'maximum_step_pixels': maximum_pixels,
            'predicted_step_pixels': predicted_pixels,
            'remaining_error_pixels': (float(pixel_error)
                                       if pixel_error is not None else None),
        }
        self.hil_motion_profile_speed_deg_s = current_speed
        self.hil_motion_profile_direction = requested_direction
        self.hil_motion_profile_state = {
            'requested_ceiling_deg_s': requested_ceiling,
            'tapered_ceiling_deg_s': speed_ceiling,
            'effective_speed_deg_s': current_speed,
            'acceleration_deg_s2': acceleration,
            'deceleration_deg_s2': deceleration,
            'remaining_distance_degrees': magnitude,
            'command_step_degrees': step,
            'command_velocity_deg_s': (step_azimuth / elapsed, step_elevation / elapsed),
            'carried_waypoint_degrees': carried,
            'elapsed_seconds': elapsed,
            'phase': phase,
            'reversal_brake': reversed_target,
            'field_guard_limited': field_limited,
        }
        return ((base_azimuth + step_azimuth) % 360,
                base_elevation + step_elevation)

    @staticmethod
    def _focus_score(gray):
        # Native pixel spacing preserves sensitivity to blur. Sample small patches
        # across the field so an off-center feature still contributes.
        height, width = gray.shape[:2]
        if gray.size <= 320 * 240:
            patches = [gray]
        else:
            patches = [gray[y:y + 80, x:x + 80]
                       for y in np.linspace(0, max(0, height - 80), 4, dtype=int)
                       for x in np.linspace(0, max(0, width - 80), 4, dtype=int)]
        return float(np.mean([cv2.meanStdDev(cv2.Laplacian(patch, cv2.CV_16S))[1][0, 0] ** 2
                              for patch in patches]))

    def _update_frame_motion(self, gray, observed_monotonic):
        """Estimate coherent output-side image translation between frames."""
        height, width = gray.shape[:2]
        scale = min(1.0, 192.0 / max(width, height))
        started = time.monotonic()
        size = (max(32, round(width * scale)), max(24, round(height * scale)))
        # Retain the correlation grid used by the continuity checks. A cheap
        # integer box reduction first avoids the expensive full-frame resize.
        factor = 4 if scale <= .25 else 2 if scale <= .5 else 1
        if factor > 1 and width % factor == height % factor == 0:
            gray = cv2.resize(gray, (width // factor, height // factor),
                              interpolation=cv2.INTER_AREA)
        sample = cv2.resize(gray, size, interpolation=cv2.INTER_AREA).astype(np.float32)
        sample -= float(np.mean(sample))
        prepared = time.monotonic()
        previous = self.frame_motion_reference
        previous_monotonic = self.frame_motion_state.get('monotonic')
        self.frame_motion_reference = sample
        if previous is None or previous.shape != sample.shape:
            self.frame_motion_state = {
                'available': False, 'shift_px': [0.0, 0.0],
                'response': 0.0, 'monotonic': float(observed_monotonic),
            }
            return (prepared - started) * 1000, 0.0
        try:
            (shift_x, shift_y), response = cv2.phaseCorrelate(previous, sample)
        except cv2.error:
            response = 0.0
            shift_x = shift_y = 0.0
        shift_x *= width / size[0]
        shift_y *= height / size[1]
        credible = (math.isfinite(response) and response >= .08 and
                    math.isfinite(shift_x) and math.isfinite(shift_y) and
                    math.hypot(shift_x, shift_y) <= max(width, height) * .20)
        self.frame_motion_state = {
            'available': bool(credible),
            'shift_px': [float(shift_x), float(shift_y)],
            'response': float(response) if math.isfinite(response) else 0.0,
            'previous_monotonic': previous_monotonic,
            'monotonic': float(observed_monotonic),
        }
        return (prepared - started) * 1000, (time.monotonic() - prepared) * 1000

    def _apply_live_backlash_takeup(self, marker, delta_azimuth,
                                    delta_elevation, arc_residual=None):
        """Take up slack while retaining an estimated position in its band.

        ``slack_fraction`` is zero at the negative gear face and one at the
        positive face. Commanded travel without encoder travel moves the
        estimate through that interval. Encoder travel in a direction confirms
        the corresponding face is engaged. A direction reversal therefore
        uses only the estimated remaining slack instead of blindly applying a
        full backlash pulse every time.
        """
        if self.backlash_control == 'firmware':
            return delta_azimuth, delta_elevation
        # Backlash probing is deliberately independent of the selected high
        # tracking ceiling. A level-7/8/9 ceiling must not turn an unknown-face
        # probe into a large one-cycle position request. The motion profiler
        # may accelerate only after encoder onset confirms engagement.
        effective_speed = max(
            .01, float(self.hil_motion_profile_state.get(
                'effective_speed_deg_s', 0.0)))
        correction_step = max(.002, min(
            .02, effective_speed / max(1.0, self.hil_dispatch_rate_hz)))
        adjusted = [float(delta_azimuth), float(delta_elevation)]
        for index, name in enumerate(('azimuth', 'elevation')):
            raw = adjusted[index]
            direction = 1 if raw > 1e-12 else -1 if raw < -1e-12 else 0
            state = self.hil_backlash_state[name]
            marker_value = (float(marker['azimuth_degrees']) if index == 0
                            else float(marker['elevation_degrees']))
            if direction == 0:
                continue
            prior = self._directional_backlash_prior(index)
            positive = max(1e-6, float(prior['positive_degrees']))
            negative = max(1e-6, float(prior['negative_degrees']))
            state.setdefault('slack_fraction', None)
            state.setdefault('confirmed_direction', 0)
            state.setdefault('last_marker_degrees', marker_value)
            state.setdefault('last_target_degrees', None)
            state['positive_backlash_degrees'] = positive
            state['negative_backlash_degrees'] = negative
            state['source'] = prior.get('source', 'configured prior')

            last_marker = float(state.get('last_marker_degrees', marker_value))
            marker_step = ((marker_value - last_marker + 180) % 360 - 180
                           if index == 0 else marker_value - last_marker)
            target_value = None
            if self.hil_current_target:
                target_value = float(self.hil_current_target[
                    'azimuth_degrees' if index == 0 else 'elevation_degrees'])
            last_target = state.get('last_target_degrees')
            target_step = 0.0
            if target_value is not None and last_target is not None:
                target_step = ((target_value - float(last_target) + 180) % 360 - 180
                               if index == 0 else
                               target_value - float(last_target))
            elif target_value is not None:
                # First finite target after startup/reselection: measure its
                # commanded slack travel from the encoder marker at which this
                # direction began rather than discarding the first step.
                origin = float(state.get(
                    'reversal_marker_degrees', marker_value))
                target_step = ((target_value - origin + 180) % 360 - 180
                               if index == 0 else target_value - origin)

            if direction != state.get('direction'):
                state['direction'] = direction
                state['confirmed_direction'] = (
                    state.get('confirmed_direction')
                    if state.get('confirmed_direction') == direction else 0)
                state['reversal_marker_degrees'] = marker_value
                state['commanded_takeup_degrees'] = 0.0
                state['probe_extra_degrees'] = 0.0
                state['optical_motion_samples_px'] = []

            phase = state.get('slack_fraction')
            if phase is None:
                # Unknown startup face: use the conservative opposite-face
                # prior, then continuously refine from commands, encoder travel
                # and coherent whole-frame translation.
                phase = 0.0 if direction > 0 else 1.0
            command_phase = state.get('commanded_slack_fraction', phase)
            if abs(target_step) > 1e-12:
                command_phase += (target_step /
                                  (positive if target_step > 0 else negative))
            command_phase = max(0.0, min(1.0, command_phase))
            encoder_phase = state.get('encoder_slack_fraction', phase)
            if abs(marker_step) > 1e-12:
                encoder_phase += (marker_step /
                                  (positive if marker_step > 0 else negative))
            encoder_phase = max(0.0, min(1.0, encoder_phase))
            # Encoder evidence dominates; command history supplies a bounded
            # estimate between reply cycles without being allowed to declare a
            # mechanical face engaged by itself.
            phase = max(0.0, min(
                1.0, .75 * encoder_phase + .25 * command_phase))
            state['commanded_slack_fraction'] = command_phase
            state['encoder_slack_fraction'] = encoder_phase

            frame_motion = self.frame_motion_state
            frame_time = frame_motion.get('monotonic')
            if (frame_motion.get('available') and frame_time is not None and
                    frame_time != state.get('last_frame_motion_monotonic')):
                matrix = self.orientation_calibration.get(
                    'matrix_px_per_degree') or []
                try:
                    axis_vector = (float(matrix[0][index]),
                                   float(matrix[1][index]))
                except (IndexError, TypeError, ValueError):
                    axis_vector = (0.0, 0.0)
                vector_size = math.hypot(*axis_vector)
                if vector_size > 1e-9:
                    shift = frame_motion['shift_px']
                    projection = direction * (
                        float(shift[0]) * axis_vector[0] +
                        float(shift[1]) * axis_vector[1]) / vector_size
                    samples = list(state.get('optical_motion_samples_px', []))
                    samples.append(float(projection))
                    samples = samples[-5:]
                    state['optical_motion_samples_px'] = samples
                    state['last_optical_projection_px'] = projection
                    threshold = max(1.0, self.vibration_threshold_px)
                    coherent = (len(samples) >= 3 and
                                sum(value > .10 for value in samples[-3:]) >= 2 and
                                sum(max(0.0, value) for value in samples[-3:]) >=
                                threshold)
                    signed_travel = marker_value - float(state.get('reversal_marker_degrees', marker_value))
                    if index == 0:
                        signed_travel = (signed_travel + 180.) % 360. - 180.
                    if coherent and (not self.precision_track or direction * signed_travel >= .002):
                        if state.get('confirmed_direction') != direction:
                            observed = abs(
                                marker_value - float(state.get(
                                    'reversal_marker_degrees', marker_value)))
                            state['observed_onset_degrees'] = observed
                            self._audit(
                                'live_backlash_optically_engaged',
                                origin='optical-controller', axis=name,
                                direction=direction,
                                observed_onset_degrees=observed,
                                configured_prior_degrees=(
                                    positive if direction > 0 else negative),
                                frame_motion_response=frame_motion.get('response'))
                        state['confirmed_direction'] = direction
                        phase = 1.0 if direction > 0 else 0.0
                        encoder_phase = phase
                        command_phase = phase
                state['last_frame_motion_monotonic'] = frame_time

            remaining = ((1.0 - phase) * positive if direction > 0
                         else phase * negative)
            confirmed = state.get('confirmed_direction') == direction
            if not confirmed:
                takeup = min(remaining, correction_step)
                # A finite target is absolute. Repeating marker + the same small
                # offset cannot traverse a known dead zone. Extend the reach only
                # on distinct fresh replies showing a stationary encoder.
                reply_times = marker.get('reply_times')
                direction_changed = state.get('takeup_direction') != direction
                if direction_changed or abs(marker_step) >= .002:
                    state['takeup_reach_degrees'] = 0.
                state['takeup_direction'] = direction
                if self.precision_track and reply_times:
                    reply = reply_times[index]
                    previous = state.get('takeup_reply_time')
                    if previous is None or reply - previous >= .15:
                        state['takeup_reply_time'] = reply
                        if (previous is not None and reply - previous <= self.hil_feedback_timeout_seconds
                                and not direction_changed and abs(marker_step) < .002 and target_value is not None
                                and marker.get('axis_age_seconds', [marker.get('age_seconds', 0.)] * 2)[index]
                                    <= max(.5, 2 / max(1., self.hil_dispatch_rate_hz))):
                            # A tiny previous endpoint update can occur while the gears
                            # are stationary. Use the fresh encoder interval to budget
                            # the next take-up increment independently of that update.
                            interval = min(reply - previous, 1. / max(1., self.hil_dispatch_rate_hz))
                            increment = min(.02, remaining * .25,
                                            self.hil_max_tracking_slew_deg_s * interval)
                            state['takeup_reach_degrees'] = min(remaining,
                                max(takeup, state.get('takeup_reach_degrees', 0.)) + increment)
                    takeup = min(remaining, max(takeup, state.get('takeup_reach_degrees', 0.)))
                if arc_residual is not None:
                    # At a turn, following the target can reverse one motor
                    # even if that axis is already centered or ahead. Add
                    # extra take-up only against the outstanding optical gap.
                    takeup = min(takeup, max(0., direction * arc_residual[index]))
                adjusted[index] = raw + direction * takeup
                state['commanded_takeup_degrees'] = max(
                    float(state.get('commanded_takeup_degrees', 0.0)), takeup)
            else:
                state['takeup_reach_degrees'] = 0.
                state['takeup_direction'] = direction
            state['slack_fraction'] = phase
            state['remaining_takeup_degrees'] = 0.0 if confirmed else remaining
            state['engaged'] = confirmed
            state['engagement_confidence'] = (
                'optically-confirmed' if confirmed else
                'estimated-at-face' if remaining <= correction_step * .5 else
                'taking-up-slack')
            state['last_marker_degrees'] = marker_value
            state['last_target_degrees'] = target_value
        return tuple(adjusted)

    def set_feature_roi(self, x, y, width, height):
        if self.tracking_mode != 'feature-roi':
            raise ValueError('Select Feature ROI tracking mode first')
        frame_width = self.telemetry.get('width', self.width)
        frame_height = self.telemetry.get('height', self.height)
        values = [float(value) for value in (x, y, width, height)]
        if (not all(math.isfinite(value) for value in values)
                or not all(0 <= value <= 1 for value in values)
                or values[2] < .01 or values[3] < .01
                or values[0] + values[2] > 1 or values[1] + values[3] > 1):
            raise ValueError('Drag a valid feature box inside the video')
        self.heading_hint = None
        self.precision_samples.clear()
        learning_was_active = bool(
            self.orientation_calibration_thread and
            self.orientation_calibration_thread.is_alive())
        self._manual_target_changed('Target lock manually changed')
        self.feature_roi_pending = tuple(round(value) for value in
                                         (values[0] * frame_width,
                                          values[1] * frame_height,
                                          values[2] * frame_width,
                                          values[3] * frame_height))
        self.feature_initial_size = self.feature_roi_pending[2:]
        if (self.ui_mode == 'demo' and self.synthetic_scene == 'moon' and
                self.synthetic_scene_state.get('center')):
            center_x, center_y = self.synthetic_scene_state['center']
            selected_x = self.feature_roi_pending[0] + self.feature_roi_pending[2] / 2
            selected_y = self.feature_roi_pending[1] + self.feature_roi_pending[3] / 2
            self.synthetic_lock_offset = [selected_x - center_x,
                                          selected_y - center_y]
        self.feature_tracker = None
        self.feature_selected_id = None
        self._reset_feature_guard(clear_reference=True)
        # Clicking a new live feature is the recovery path after the previous
        # feature leaves the frame. Keep the Bridge/motor link armed; the next
        # frame initializes this replacement tracker while the control loop has
        # no selected target and therefore cannot use the discarded feature.
        self.hil_previous_target = None
        self.hil_control_error_state = None
        self.hil_filtered_error_rate = (0.0, 0.0)
        if not learning_was_active:
            self.hil_error = 'New optical target selected; initializing feature lock.'

    @staticmethod
    def _feature_detection(bbox, confidence=1.0):
        x, y, width, height = (float(value) for value in bbox)
        return {'track_id': 1, 'x': x + width / 2, 'y': y + height / 2,
                'bbox': [round(x), round(y), round(width), round(height)],
                'area': width * height, 'brightness': 0.0,
                'confidence': float(confidence),
                'missed': 0, 'selected': True}

    @staticmethod
    def _extract_feature_patch(gray, bbox):
        frame_height, frame_width = gray.shape[:2]
        x, y, width, height = (round(float(value)) for value in bbox)
        if (width < 4 or height < 4 or x < 0 or y < 0 or
                x + width > frame_width or y + height > frame_height):
            return None
        return gray[y:y + height, x:x + width].copy()

    def _feature_similarity(self, gray, bbox):
        candidate = self._extract_feature_patch(gray, bbox)
        reference = self.feature_reference_patch
        if candidate is None or reference is None:
            return None
        if candidate.shape != reference.shape:
            candidate = cv2.resize(candidate, (reference.shape[1], reference.shape[0]))
        # Normalized correlation resists uniform exposure changes.  A nearly
        # textureless ROI is never promoted to a credible reacquisition.
        if float(np.std(reference)) < 4 or float(np.std(candidate)) < 4:
            return 0.0
        return float(cv2.matchTemplate(
            candidate, reference, cv2.TM_CCOEFF_NORMED)[0, 0])

    def _check_learning_identity(self, selected, gray, observed):
        """Keep a displaced lookalike out of training while the original is still visible."""
        if (not selected or self.tracking_mode != 'feature-roi' or
                not self.orientation_calibration_thread or not self.orientation_calibration_thread.is_alive()):
            return selected
        bbox = tuple(selected['bbox'])
        anchor = self.learning_identity_anchor
        if anchor is not None:
            previous_time, previous_bbox = anchor
            dx = selected['x'] - (previous_bbox[0] + previous_bbox[2] / 2)
            dy = selected['y'] - (previous_bbox[1] + previous_bbox[3] / 2)
            tolerance = max(3., self.vibration_threshold_px)
            if math.hypot(dx, dy) > 2 * tolerance:
                motion = self.frame_motion_state
                sx, sy = motion.get('shift_px', (0., 0.))
                scene_agrees = (motion.get('available') and motion.get('response', 0.) >= .35
                                and motion.get('previous_monotonic') == previous_time
                                and motion.get('monotonic') == observed
                                and math.hypot(dx - sx, dy - sy) <= tolerance)
                if not scene_agrees:
                    old_score = self._feature_similarity(gray, previous_bbox)
                    new_score = self._feature_similarity(gray, bbox)
                    if (old_score is not None and old_score >= .80 and
                            (new_score is None or new_score < old_score + .05)):
                        self._audit('learning_feature_jump_rejected', phase=self.orientation_calibration.get('phase'),
                                    trusted_box=previous_bbox, candidate_box=bbox,
                                    original_score=old_score, candidate_score=new_score, shift_px=[dx, dy])
                        self.feature_tracker = None
                        self.feature_reacquiring = True
                        self.feature_reacquire_candidate = None
                        self.feature_reacquire_confirmations = 0
                        self.feature_last_confirmed = (
                            previous_bbox[0] + previous_bbox[2] / 2,
                            previous_bbox[1] + previous_bbox[3] / 2, previous_time)
                        self.feature_samples.clear()
                        return None
        self.learning_identity_anchor = (observed, bbox)
        return selected

    def _feature_candidate_is_credible(self, bbox, similarity, now=None):
        """Reject tracker drift without making the normal lock less sensitive."""
        if similarity is None or not math.isfinite(similarity):
            return False
        threshold = max(self.feature_similarity_threshold,
                        min(.55, self.feature_similarity_baseline * .45))
        if similarity < threshold:
            return False
        x, y, width, height = (float(value) for value in bbox)
        center = (x + width / 2, y + height / 2)
        now = time.monotonic() if now is None else float(now)
        if self.feature_last_confirmed:
            previous_x, previous_y, previous_time = self.feature_last_confirmed
            jump = math.hypot(center[0] - previous_x, center[1] - previous_y)
            diagonal = max(8.0, math.hypot(width, height))
            predicted = 0.0
            if len(self.feature_samples) >= 2:
                first, last = self.feature_samples[-2], self.feature_samples[-1]
                dt = max(.001, last[0] - first[0])
                velocity = math.hypot(last[1] - first[1], last[2] - first[2]) / dt
                predicted = velocity * max(.001, now - previous_time)
            if jump > max(diagonal * 3.0, diagonal + predicted * 3.0):
                return False
        self.feature_similarity_baseline = (
            .95 * self.feature_similarity_baseline + .05 * similarity)
        self.feature_last_confirmed = (center[0], center[1], now)
        return True

    def _update_training_diagnostics(self, axis, **fields):
        """Publish JSON-safe, live learning evidence for UI/API/MCP clients.

        This is diagnostic state only: readers never own the telescope socket
        and cannot gate the learning worker.  Per-axis history is retained so a
        final generic failure does not erase the exact rejected trials.
        """
        axis_key = str(axis).lower()
        with self.lock:
            diagnostics = dict(
                self.orientation_calibration.get('training_diagnostics') or {})
            current = dict(diagnostics.get(axis_key) or {})
            current.update(fields)
            current['axis'] = str(axis)
            current['updated_monotonic'] = time.monotonic()
            diagnostics[axis_key] = current
            self.orientation_calibration['training_diagnostics'] = diagnostics
        self._audit('learning_diagnostics_updated', origin='learning-worker',
                    axis=axis_key, diagnostics=current)

    def _feature_reacquisition_match(self, gray, now=None):
        """Match the saved patch inside the credible part of the field."""
        reference = self.feature_reference_patch
        if reference is None or float(np.std(reference)) < 4:
            return None
        frame_height, frame_width = gray.shape[:2]
        ref_height, ref_width = reference.shape[:2]
        if ref_width > frame_width or ref_height > frame_height:
            return None
        prediction = self._expected_vector_point(time.monotonic() if now is None else now)
        left = top = 0
        if prediction is not None:
            # Search around the last credible path. Repeated misses cannot
            # expand this window indefinitely or move its center to an impostor.
            _, last_x, last_y = self.vector_image_sample
            x, y = prediction
            radius = max(2 * self.vibration_threshold_px,
                         min(.25 * math.hypot(ref_width, ref_height),
                             .04 * min(frame_width, frame_height)))
            left = max(0, math.floor(min(x, last_x) - radius - ref_width / 2))
            top = max(0, math.floor(min(y, last_y) - radius - ref_height / 2))
            right = min(frame_width, math.ceil(max(x, last_x) + radius + ref_width / 2))
            bottom = min(frame_height, math.ceil(max(y, last_y) + radius + ref_height / 2))
            if right - left < ref_width or bottom - top < ref_height:
                return None
            gray = gray[top:bottom, left:right]
        origin_x, origin_y = left, top
        scores = cv2.matchTemplate(gray, reference, cv2.TM_CCOEFF_NORMED)
        if prediction is not None:
            # A diagonal path's enclosing rectangle also contains unrelated
            # features far to either side. Score only the strip around it.
            path = np.zeros(scores.shape, dtype=np.uint8)
            offset_x, offset_y = origin_x + ref_width / 2, origin_y + ref_height / 2
            start = (round(last_x - offset_x), round(last_y - offset_y))
            end = (round(x - offset_x), round(y - offset_y))
            cv2.line(path, start, end, 1, max(1, math.ceil(2 * radius)))
            scores[path == 0] = -1
        _, best, _, location = cv2.minMaxLoc(scores)
        threshold = max(.60, min(.82, self.feature_similarity_baseline * .70))
        if not math.isfinite(best) or best < threshold:
            return None
        remaining = scores.copy()
        radius_x, radius_y = max(2, ref_width // 2), max(2, ref_height // 2)
        left, top = max(0, location[0] - radius_x), max(0, location[1] - radius_y)
        right = min(remaining.shape[1], location[0] + radius_x + 1)
        bottom = min(remaining.shape[0], location[1] + radius_y + 1)
        remaining[top:bottom, left:right] = -1
        second = float(np.max(remaining)) if remaining.size else -1.0
        if best - second < .05:
            return None
        return ((float(origin_x + location[0]), float(origin_y + location[1]),
                 float(ref_width), float(ref_height)), float(best))

    def _mount_step_patch_match(self, gray):
        """Look outside the short path only with independent surrounding image evidence."""
        original = self.feature_reference_patch
        if (not self.hil_enabled or self.motion_coordination != 'vector'
                or self.vector_scene_reference is None or original is None
                or self.vector_image_sample is None or self.optical_loss_deadline is None
                or time.monotonic() - self.hil_last_submit > self._optical_recovery_seconds() + .5):
            return None
        _, x, y = self.vector_image_sample
        h, w = original.shape
        radius = int(.25 * min(gray.shape))
        left, top = max(0, int(x-w/2)-radius), max(0, int(y-h/2)-radius)
        roi = gray[top:min(gray.shape[0], int(y+h/2)+radius),
                   left:min(gray.shape[1], int(x+w/2)+radius)]
        if min(h, w) < 8 or roi.shape[0] < h or roi.shape[1] < w or original.std() < 4:
            return None
        # Quarter-scale discovery keeps the recovery search affordable on the Pi.
        small = cv2.resize(roi, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        patch = cv2.resize(original, None, fx=.25, fy=.25, interpolation=cv2.INTER_AREA)
        scores = cv2.matchTemplate(small, patch, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (sx, sy) = cv2.minMaxLoc(scores)
        scores[max(0,sy-h//8):sy+h//8+1, max(0,sx-w//8):sx+w//8+1] = -1
        if peak < .75 or peak - float(scores.max()) < .05:
            return None
        ax, ay = max(0, sx*4-6), max(0, sy*4-6)
        neighborhood = roi[ay:sy*4+h+7, ax:sx*4+w+7]
        if neighborhood.shape[0] < h or neighborhood.shape[1] < w:
            return None
        scores = cv2.matchTemplate(neighborhood, original, cv2.TM_CCOEFF_NORMED)
        _, score, _, (rx, ry) = cv2.minMaxLoc(scores)
        bx, by = left+ax+rx, top+ay+ry
        if score < .80 or not self._background_supports_step(gray, bx+w/2-x, by+h/2-y):
            return None
        return (bx, by, w, h), float(score)

    def _attempt_feature_reacquisition(self, gray, feature_frame):
        """Require two consistent matches to the original patch before resuming."""
        match = self._feature_reacquisition_match(gray) or self._mount_step_patch_match(gray)
        if not match:
            self.feature_reacquire_candidate = None
            self.feature_reacquire_confirmations = 0
            return None
        bbox, score = match
        x, y, width, height = bbox
        center = (x + width / 2, y + height / 2)
        previous = self.feature_reacquire_candidate
        consistent = bool(previous and math.hypot(
            center[0] - previous[0], center[1] - previous[1])
            <= max(8.0, math.hypot(width, height)))
        self.feature_reacquire_candidate = center
        self.feature_reacquire_confirmations = (
            self.feature_reacquire_confirmations + 1 if consistent else 1)
        if self.feature_reacquire_confirmations < 2:
            return None
        try:
            tracker = create_feature_tracker(self.feature_algorithm,
                                             self.feature_lock_size)
        except (cv2.error, RuntimeError, TypeError, ValueError) as error:
            self.feature_error = (
                f'{self.feature_algorithm} reacquisition is unavailable; camera capture '
                f'continues: {error}')
            self.feature_reacquire_confirmations = 0
            return None
        # OpenCV's Python bindings require native integer coordinates here.
        # Template matching returns floats (and can return NumPy scalar types),
        # which KCF rejects as an unparseable boundingBox.
        bbox = tuple(int(round(float(value))) for value in bbox)
        try:
            initialized = tracker.init(feature_frame, bbox)
        except (cv2.error, TypeError, ValueError) as error:
            self.feature_error = f'Feature tracker could not accept reacquisition box: {error}'
            self.feature_reacquire_confirmations = 0
            return None
        if initialized is False:
            self.feature_reacquire_confirmations = 0
            return None
        self.feature_tracker = tracker
        self.feature_initial_size = (round(width), round(height))
        self.feature_invalid_frames = 0
        self.feature_reacquiring = False
        self.feature_reacquire_candidate = None
        self.feature_reacquire_confirmations = 0
        self.feature_similarity_baseline = max(.60, score)
        self.feature_error = None
        self.feature_last_confirmed = (center[0], center[1], time.monotonic())
        self._reset_vector_observations()
        return self._feature_detection(bbox, score)

    def _optical_recovery_seconds(self):
        # Three missed observations and two independent patch confirmations
        # must fit even when processing full-resolution frames on a slow Pi.
        period = float(np.median(self.optical_frame_periods)) if self.optical_frame_periods else 0.
        return max(1., self.hil_coast_seconds, min(5., 6 * period))

    def _cancel_optical_loss_timer(self):
        if self.optical_motion_timer is not None:
            self.optical_motion_timer.cancel()
        self.optical_motion_timer = None
        if self.optical_loss_timer is not None:
            self.optical_loss_timer.cancel()
        self.optical_loss_timer = None
        self.optical_loss_deadline = None

    def _expire_optical_lock(self):
        if self.orientation_calibration_thread and self.orientation_calibration_thread.is_alive():
            self._cancel_optical_loss_timer()
            self.optical_last_seen = None
            return
        recovery_seconds = self._optical_recovery_seconds()
        self.clear_target()
        self.optical_selection_expired = True
        self.hil_error = 'Target lost. Select it again, then click Start Tracking.'
        self.center_request = {'status': 'lost', 'message': self.hil_error}
        self._audit('optical_target_expired', recovery_seconds=recovery_seconds,
                    motor_coast_seconds=self.hil_coast_seconds)
        self.frame_ready.notify_all()

    def _resolve_optical_lock(self, selected, now):
        """Called under the frame lock, once per observation, before motor dispatch."""
        # Keep the last credible precision samples over a short identity check.
        # No rejected frame enters the median. A longer gap starts a new filter.
        if (self.optical_last_seen is None or
                now - self.optical_last_seen > min(.75, self.hil_coast_seconds)):
            self.precision_samples.clear()
        if self.optical_selection_expired:
            return None
        deadline = self.optical_loss_deadline
        if deadline is not None and now >= deadline:
            self._expire_optical_lock()
            return None
        if selected is not None:
            if deadline is not None and self.optical_last_seen is not None:
                self._audit('optical_lock_reacquired', gap_seconds=now - self.optical_last_seen,
                            coast_seconds=self.hil_coast_seconds, motor_requested=self.hil_enabled)
            if self.optical_last_seen is not None and deadline is None and now > self.optical_last_seen:
                self.optical_frame_periods.append(now - self.optical_last_seen)
            self._cancel_optical_loss_timer()
            self.optical_last_seen = now
            self.optical_last_box = tuple(selected['bbox'])
            return selected
        if self.optical_last_seen is None or deadline is not None:
            return None
        if self.orientation_calibration_thread and self.orientation_calibration_thread.is_alive():
            return None  # The calibration worker owns its probe and abort sequence.
        deadline = self.optical_last_seen + self._optical_recovery_seconds()
        if now >= deadline:
            self._expire_optical_lock()
            return None
        self.optical_loss_deadline = deadline
        self._audit('optical_recovery_started', method=self.motion_coordination,
                    feature_algorithm=self.feature_algorithm, invalid_frames=self.feature_invalid_frames,
                    motion_requested=self.hil_enabled, last_box=self.optical_last_box,
                    age_since_lock_seconds=now - self.optical_last_seen,
                    recovery_seconds=self._optical_recovery_seconds(),
                    vector_state=self.vector_observation.get('state'),
                    vector_identity=dict(self.vector_identity))

        # Enforce the shorter motor timeout even if the camera stops
        # delivering frames before the original patch can be confirmed.
        if self.hil_enabled and self.hil_controller and self.hil_coast_seconds < self._optical_recovery_seconds():
            def stop_coast():
                with self.frame_ready:
                    if self.optical_motion_timer is motion_timer and self.hil_enabled:
                        self.hil_controller.freeze()

            motion_timer = threading.Timer(
                max(0., self.optical_last_seen + self.hil_coast_seconds - now), stop_coast)
            motion_timer.daemon = True
            self.optical_motion_timer = motion_timer
            motion_timer.start()

        def expire():
            with self.frame_ready:
                if self.optical_loss_timer is timer and not self.stop_event.is_set():
                    self._expire_optical_lock()

        # One timer per dropout also expires the selection if capture stalls
        # during recovery. A canceled callback cannot clear a newer selection.
        timer = threading.Timer(deadline - now, expire)
        timer.daemon = True
        self.optical_loss_timer = timer
        timer.start()
        return None

    def _hil_update(self, selected, width, height):
        if not self.hil_controller:
            if not (self.hil_host or self.hil_route_target):
                return {'available': False, 'enabled': False,
                        'description': 'Display-only mode; no motor endpoint was supplied.'}
            return {
                'available': True, 'enabled': False,
                'host': self.hil_host, 'port': self.hil_port,
                'route_target': self.hil_route_target,
                'connection': ('recovering' if self.bridge_service_restart_in_progress
                               else 'disconnected'),
                'motion': 'idle', 'armed': False, 'marker': None,
                'encoder_positions': {}, 'link_action_pending': self.hil_link_action,
                'bridge': dict(
                    self.bridge_status,
                    dashboard_connection=('recovering' if self.bridge_service_restart_in_progress
                                          else 'disconnected'),
                    dashboard_reconnections=0,
                    dashboard_manual_reconnects=self.bridge_manual_reconnects,
                    automatic_recovery_count=self.bridge_automatic_recovery_count,
                    automatic_recovery_wait_seconds=(
                        self._automatic_recovery_wait_seconds()),
                    client_recovery_in_progress=self.bridge_client_recovery_in_progress,
                    service_restart_in_progress=self.bridge_service_restart_in_progress,
                    service_restart_count=self.bridge_service_restart_count,
                    service_restart_result=self.bridge_service_restart_result,
                    service_restart_elapsed_seconds=(
                        time.monotonic() - self.bridge_service_restart_started
                        if self.bridge_service_restart_in_progress and
                        self.bridge_service_restart_started is not None else None),
                    service_restart_estimated_remaining_seconds=(max(
                        0.0, self.bridge_service_restart_estimate_seconds -
                        (time.monotonic() - self.bridge_service_restart_started))
                        if self.bridge_service_restart_in_progress and
                        self.bridge_service_restart_started is not None else None),
                    service_last_restart_duration_seconds=(
                        self.bridge_service_last_restart_duration),
                    dashboard_last_error=self.hil_error),
                'error': self.hil_error,
                'description': ('Motor endpoint is configured but its client is stopped. '
                                'Use Recover Bridge and Motor Link.')}
        status = self.hil_controller.status()
        if (status.get('connection') == 'live'
                and self.hil_error == 'Dashboard bridge connection restarted; waiting for both fresh encoders.'):
            self.hil_error = None
        marker = hil_marker_from_status(status, width, height,
                                        self.hil_display_span_degrees / 2)
        feedback_live = status.get('feedback_live')
        if feedback_live is None:
            # Compatibility with older controller/status providers that did
            # not expose encoder freshness independently of socket state.
            feedback_live = status.get('connection') == 'live'
        self._update_initial_trajectory(selected, time.monotonic())
        if self.hil_enabled:
            if self.motion_coordination == 'vector' and (
                    not feedback_live or status.get('connection') != 'live'
                    or self.hil_reference_rebasing or self.manual_lock_hold):
                # Never fit across an encoder outage or a manual hold. A
                # single rejected image simply contributes no sample; the
                # observer expires its own history after a longer optical gap.
                self.vector_mount_samples.clear()
            if self.hil_reference_rebasing:
                self.hil_controller.freeze()
                self.hil_error = ('Rebasing the relative encoder marker at the center cross; '
                                  'the motor link remains armed.')
            elif self.manual_lock_hold:
                self.hil_controller.freeze()
                self.hil_error = ('PURPLE MANUAL LOCK HOLD — motor correction '
                                  'frozen while the green automatic lock remains visible.')
            elif status.get('connection') != 'live':
                # A transient dashboard-to-Bridge interruption must not clear
                # the operator's ON request.  The controller reconnects in its
                # own worker; freeze target traffic while it does so, retain
                # the armed UI state, and resume from fresh encoder feedback.
                self.hil_controller.freeze()
                self.hil_error = ('Motor link interrupted; corrections are frozen while the '
                                  'Bridge connection recovers. Tracking remains ON.')
                if self.center_request.get('status') in (
                        'requested', 'acquiring', 'correcting'):
                    self.center_request = {
                        'status': 'waiting-feedback',
                        'message': ('Center request retained; reconnecting the dashboard '
                                    'motor client before correction resumes.')}
            elif not feedback_live:
                # The low-level scheduler may continue dispatching promptly
                # through individual delayed replies, but once the configured
                # encoder watchdog declares both/current feedback stale the
                # optical layer no longer has a trustworthy position reference.
                # Retain the user's ON request and warm socket, but freeze all
                # motion until fresh feedback resumes.  Explicit OFF/Stop also
                # clears the ON request through manual_stop/set_hil_enabled.
                self.hil_controller.freeze()
                self.hil_error = (
                    'Encoder watchdog: one or both replies are stale. Motion is '
                    'frozen, tracking remains ON, and scheduled polling continues. '
                    'Use Recover Telescope Link if replies do not resume.')
                if self.center_request.get('status') in (
                        'requested', 'acquiring', 'correcting', 'waiting-feedback'):
                    self.center_request = {
                        'status': 'waiting-feedback',
                        'message': ('Center request retained; waiting for fresh azimuth '
                                    'and elevation encoder replies.')}
            else:
                try:
                    if not status.get('local_reference_set'):
                        # PositionController intentionally clears local offsets
                        # after reconnect because it cannot know whether the
                        # telescope power-cycled.  In this optical session the
                        # dashboard has a stronger continuity signal: the last
                        # confirmed encoder-referenced optical lock. Restore
                        # that local frame instead of disabling output.
                        reference = self.hil_last_locked_marker
                        if not reference and self.hil_current_target:
                            reference = self.hil_current_target
                        if reference:
                            self.hil_controller.reference(
                                reference['azimuth_degrees'],
                                reference['elevation_degrees'])
                            status = self.hil_controller.status()
                            marker = hil_marker_from_status(
                                status, width, height,
                                self.hil_display_span_degrees / 2)
                            self.hil_error = ('Motor feedback resumed; the last optical-session '
                                              'reference was restored automatically.')
                    target_now = time.monotonic()
                    target = None
                    slow_goto = False
                    if selected:
                        if marker:
                            self.hil_last_locked_marker = {
                                'azimuth_degrees': marker['azimuth_degrees'],
                                'elevation_degrees': marker['elevation_degrees'],
                                'utc_epoch_s': time.time()}
                        self.hil_return_started = None
                        if not marker:
                            raise RuntimeError(
                                'Fresh encoder feedback is required for tracking corrections')
                        axis_age = [float(status.get('positions', {}).get(axis, {}).get('age_seconds') or 0.)
                                    for axis in ('Azimuth', 'Elevation')]
                        marker['age_seconds'] = max(axis_age)
                        marker['reply_times'] = [target_now - age for age in axis_age]
                        marker['axis_age_seconds'] = axis_age
                        if (self.ui_mode == 'live' and
                                not self.orientation_calibration.get('valid')):
                            raise RuntimeError(
                                'Camera-to-mount mapping is unavailable')
                        anchor_x = self.aim_point[0] * width
                        anchor_y = self.aim_point[1] * height
                        error_x = selected['x'] - anchor_x
                        error_y = selected['y'] - anchor_y
                        center_error = math.hypot(error_x, error_y)
                        if self.center_request.get('status') in (
                                'requested', 'acquiring', 'correcting',
                                'waiting-feedback'):
                            if center_error <= max(
                                    3.0, self.vibration_threshold_px):
                                self.center_request = {
                                    'status': 'complete',
                                    'message': ('Selected feature is centered within '
                                                f'{center_error:.1f} pixels.')}
                            else:
                                self.center_request = {
                                    'status': 'correcting',
                                    'message': ('Center correction active: selected '
                                                f'feature is {center_error:.1f} pixels '
                                                'from frame center.')}
                        observation_error = None
                        if self.precision_track:
                            observation_error = self._mount_delta_from_pixels(error_x, error_y, width, height)
                            error_x, error_y = self._precision_error(error_x, error_y, target_now)
                            center_error = math.hypot(error_x, error_y)
                        raw_azimuth_error, raw_elevation_error = (
                            self._mount_delta_from_pixels(
                                error_x, error_y, width, height))
                        finite_target = None
                        dispatch_due = (target_now - self.hil_last_submit >=
                                        1 / self.hil_dispatch_rate_hz)
                        if dispatch_due or self.motion_coordination == 'independent':
                            finite_target = self._apply_shared_dynamic_tracking(
                                marker, center_error,
                                raw_azimuth_error, raw_elevation_error,
                                target_now, observation_error)
                        if finite_target is not None:
                            azimuth, elevation = finite_target
                            # With a narrow field even a large pixel error can be
                            # well inside the angular cutoff. Reserve slow GoTo for
                            # the last few jitter radii, with hysteresis in both units.
                            previous_slow = (self.hil_current_target or {}).get('slow_goto', False)
                            fine_limit = .25 if previous_slow else .20
                            fine_pixels = self.precision_jitter_px * (6 if previous_slow else 4)
                            slow_goto = (self.precision_track and
                                         center_error <= fine_pixels and
                                         math.hypot(raw_azimuth_error, raw_elevation_error) <= fine_limit)
                        if finite_target is not None and self.motion_coordination == 'vector':
                            coast_az, coast_el = self.vector_observation['rate_deg_s']
                            self.hil_target_rate = (
                                {'azimuth_deg_s': coast_az, 'elevation_deg_s': coast_el}
                                if coast_az or coast_el else None)
                        elif finite_target is not None and self.hil_previous_target:
                            previous_time, previous_azimuth, previous_elevation = self.hil_previous_target
                            delta_time = target_now - previous_time
                            if delta_time > 0:
                                self.hil_target_rate = {
                                    'azimuth_deg_s': ((azimuth - previous_azimuth + 180) % 360 - 180) / delta_time,
                                    'elevation_deg_s': (elevation - previous_elevation) / delta_time,
                                }
                        if finite_target is not None:
                            self.hil_previous_target = (target_now, azimuth, elevation)
                            self.hil_last_visible_target = (target_now, azimuth, elevation)
                            target = (azimuth, elevation)
                        elif (not dispatch_due and self.motion_coordination == 'vector'
                              and self.hil_last_visible_target and self.hil_current_target):
                            # Measure the coast timeout from the last credible
                            # camera frame, even between command dispatches.
                            self.hil_last_visible_target = (target_now, *self.hil_last_visible_target[1:])
                        if feedback_live:
                            self.hil_error = None
                    elif (self.hil_loss_mode == 'predictive-coast'
                          and self.hil_last_visible_target and self.hil_current_target
                          and (self.hil_target_rate or self.motion_coordination == 'vector')
                          and target_now - self.hil_last_visible_target[0] <= self.hil_coast_seconds):
                        lost_for = target_now - self.hil_last_visible_target[0]
                        _seen, last_azimuth, last_elevation = self.hil_last_visible_target
                        slow_goto = self.hil_current_target.get('slow_goto', False)
                        if self.hil_target_rate:
                            target = ((last_azimuth + self.hil_target_rate['azimuth_deg_s'] * lost_for) % 360,
                                      last_elevation + self.hil_target_rate['elevation_deg_s'] * lost_for)
                            self.hil_error = f'Predictive coast active for {lost_for:.2f}s; awaiting selected track.'
                        else:
                            # A stationary object's drift is zero even while the
                            # mount is centering it. Finish the last finite move.
                            target = (last_azimuth, last_elevation)
                            self.hil_error = f'Finishing last centering step during reacquisition ({lost_for:.2f}s).'
                    elif self.hil_loss_mode == 'return-last-lock' and self.hil_last_locked_marker:
                        if self.hil_return_started is None:
                            self.hil_return_started = target_now
                        return_origin = (self.optical_last_seen if self.optical_loss_deadline is not None
                                         else self.hil_return_started)
                        if target_now - return_origin <= self.hil_coast_seconds:
                            target = (self.hil_last_locked_marker['azimuth_degrees'],
                                      self.hil_last_locked_marker['elevation_degrees'])
                            self.hil_error = ('Lock lost; returning to the last encoder position '
                                              'where the feature was confirmed, then searching there.')
                        else:
                            if status.get('motion') != 'paused':
                                self.hil_controller.freeze()
                            self.hil_error = ('Returned toward the last confirmed lock position; '
                                              'motion is frozen while the armed link waits for a credible target.')
                    else:
                        if status.get('motion') != 'paused':
                            self.hil_controller.freeze()
                        self.hil_error = ('Target lost; motion is frozen, but the motor link remains armed. '
                                          'A credible reacquisition resumes tracking automatically.')
                    if (target is not None and target_now - self.hil_last_submit
                            >= 1 / self.hil_dispatch_rate_hz):
                        if not status.get('armed'):
                            self.hil_controller.arm()
                        self.hil_sequence += 1
                        commanded_target = self._apply_outer_loop(target, marker)
                        self.hil_controller.submit(
                            commanded_target[0], commanded_target[1],
                            self.hil_sequence, time.time(), ttl=.75, slow=slow_goto,
                            coordinated=self.motion_coordination == 'vector')
                        self.hil_current_target = {'azimuth_degrees': target[0],
                                                   'elevation_degrees': target[1],
                                                   'slow_goto': slow_goto}
                        self.hil_last_submit = target_now
                except (ConnectionError, RuntimeError, ValueError) as error:
                    # Keep the requested tracking state through recoverable
                    # feedback/mapping interruptions. Freeze motion until the
                    # next fresh cycle rather than forcing another user click.
                    self.hil_controller.freeze()
                    self.hil_error = (f'{error}; corrections are frozen and will retry while '
                                      'tracking remains ON.')
        encoder_error = None
        if marker and self.hil_current_target:
            encoder_error = {
                'azimuth_degrees': ((self.hil_current_target['azimuth_degrees']
                                     - marker['azimuth_degrees'] + 180) % 360 - 180),
                'elevation_degrees': (self.hil_current_target['elevation_degrees']
                                      - marker['elevation_degrees']),
            }
        return {'available': True, 'enabled': self.hil_enabled,
                'host': self.hil_host, 'port': self.hil_port,
                'route_target': self.hil_route_target,
                'envelope_degrees': self.hil_envelope_degrees,
                'travel_envelope_enabled': self.hil_envelope_degrees > 0,
                'display_span_degrees': self.hil_display_span_degrees,
                'dispatch_rate_hz': self.hil_dispatch_rate_hz,
                'max_tracking_slew_deg_s': self.hil_max_tracking_slew_deg_s,
                'tracking_motion_profile': dict(
                    self.hil_motion_profile_state),
                'field_of_view_guard': dict(self.hil_field_guard_state),
                'whole_frame_motion': dict(self.frame_motion_state),
                'backlash_compensation': {
                    name: dict(value)
                    for name, value in self.hil_backlash_state.items()},
                'feedback_poll_rate_hz': status.get(
                    'configured_feedback_poll_rate_hz', 4),
                'feedback_timeout_seconds': status.get(
                    'feedback_timeout_seconds', self.hil_feedback_timeout_seconds),
                'connection': status.get('connection'), 'motion': status.get('motion'),
                'feedback_live': feedback_live,
                'armed': status.get('armed'), 'marker': marker,
                'encoder_positions': status.get('positions', {}),
                'cycle_count': status.get('cycle_count'),
                'cycle_overruns': status.get('cycle_overruns'),
                'encoder_poll_count': status.get('encoder_poll_count'),
                'encoder_read_counts': status.get('encoder_read_counts'),
                'encoder_read_retries': status.get('encoder_read_retries'),
                'runtime_rx_count': status.get('runtime_rx_count'),
                'target_confirmation': status.get('target_confirmation'),
                'last_achieved_cycle_rate_hz': status.get('last_achieved_cycle_rate_hz'),
                'target_rate': self.hil_target_rate,
                'current_target': self.hil_current_target,
                'commanded_target': self.hil_commanded_target,
                'control_preset': self.hil_control_preset,
                'prediction_horizon_seconds': (self.hil_auto_horizon
                                                if self.hil_control_preset == 'auto'
                                                else self.hil_prediction_horizon),
                'proportional_lead': self.hil_proportional_lead,
                'derivative_damping_seconds': self.hil_derivative_damping,
                'correction_deadband_degrees': self.hil_correction_deadband,
                'control_terms': self.hil_control_terms,
                'approach_taper': dict(self.hil_approach_taper_state),
                'closeout_capture': dict(self.hil_closeout_state),
                'axis_priority': dict(self.hil_axis_priority_state),
                'motion_coordination': self.motion_coordination,
                'vector_path': self.vector_path,
                'observed_target_motion': dict(self.vector_observation),
                'target_identity_check': dict(self.vector_identity),
                'initial_trajectory': dict(self.hil_initial_trajectory,
                    enabled=self.hil_initial_trajectory_enabled,
                    configured_window_seconds=self.hil_initial_trajectory_window),
                'manual_lock_hold': (dict(self.manual_lock_hold)
                                     if self.manual_lock_hold else None),
                'center_request': dict(self.center_request),
                'reference_rebasing': self.hil_reference_rebasing,
                'encoder_error': encoder_error,
                'loss_mode': self.hil_loss_mode,
                'coast_seconds': self.hil_coast_seconds,
                'last_locked_encoder_position': self.hil_last_locked_marker,
                'vibration_filter': {'enabled': self.vibration_filter_enabled,
                                     'threshold_px': self.vibration_threshold_px},
                'dynamic_tracking_profiles': [
                    {'name': name,
                     'saved_utc_epoch_s': settings.get('saved_utc_epoch_s')}
                    for name, settings in sorted(self.dynamic_tracking_profiles.items())],
                'active_dynamic_tracking_profile': self.active_dynamic_tracking_profile,
                # Compatibility field retained for older clients. Divergence
                # detection is now warning-only and never latches a Stop.
                'divergence_stop_latched': False,
                'divergence_warning_active': (
                    self.orientation_divergence_warning_active),
                'rate_warning': status.get('rate_warning'),
                'orientation_calibration': dict(self.orientation_calibration),
                'soft_start_ramp_seconds_remaining': (max(
                    0, 10 - (time.monotonic() - self.soft_start_ramp_started))
                    if self.soft_start_ramp_started else None),
                'link_action_pending': self.hil_link_action,
                'bridge': dict(self.bridge_status,
                               dashboard_connection=status.get('connection'),
                               dashboard_reconnections=status.get('reconnections'),
                               dashboard_manual_reconnects=self.bridge_manual_reconnects,
                               automatic_recovery_count=self.bridge_automatic_recovery_count,
                               automatic_recovery_wait_seconds=(
                                   self._automatic_recovery_wait_seconds()),
                               client_recovery_in_progress=self.bridge_client_recovery_in_progress,
                               service_restart_in_progress=self.bridge_service_restart_in_progress,
                               service_restart_count=self.bridge_service_restart_count,
                               service_restart_result=self.bridge_service_restart_result,
                               service_restart_elapsed_seconds=(
                                   time.monotonic() - self.bridge_service_restart_started
                                   if self.bridge_service_restart_in_progress and
                                   self.bridge_service_restart_started is not None else None),
                               service_restart_estimated_remaining_seconds=(max(
                                   0.0, self.bridge_service_restart_estimate_seconds -
                                   (time.monotonic() - self.bridge_service_restart_started))
                                   if self.bridge_service_restart_in_progress and
                                   self.bridge_service_restart_started is not None else None),
                               service_last_restart_duration_seconds=(
                                   self.bridge_service_last_restart_duration),
                               dashboard_last_error=status.get('last_error')),
                'error': self.hil_error or status.get('last_error'),
                'description': (('Live camera feature plus encoder feedback; optical output remains experimental.'
                                 if self.ui_mode == 'live' else
                                 'Synthetic target plus real encoder feedback; this is not optical closed-loop tracking.'))}

    def _check_orientation_sanity(self, error_x, error_y, hil):
        marker = hil.get('marker')
        if self.orientation_divergence_warning_active:
            self.orientation_history.clear()
            return
        if (self.ui_mode != 'live' or not self.hil_enabled or not marker
                or error_x is None or error_y is None):
            self.orientation_history.clear()
            return
        now = time.monotonic()
        if now < self.orientation_overshoot_grace_until:
            self.orientation_history.clear()
            return
        sample = (now, float(error_x), float(error_y),
                  marker['azimuth_degrees'], marker['elevation_degrees'])
        self.orientation_history.append(sample)
        oldest = next((item for item in self.orientation_history
                       if now - item[0] >= 1.2), None)
        if not oldest:
            return
        _then, old_x, old_y, old_az, old_el = oldest
        _now, new_x, new_y, new_az, new_el = sample
        az_motion = (new_az - old_az + 180) % 360 - 180
        el_motion = new_el - old_el
        old_error = math.hypot(old_x, old_y)
        new_error = math.hypot(new_x, new_y)
        mount_motion = math.hypot(az_motion, el_motion)
        if (old_error >= 8 and new_error >= old_error * 1.25
                and mount_motion >= .02):
            if self.orientation_divergence_warning_active:
                return
            interval = [item for item in self.orientation_history
                        if item[0] >= oldest[0]]
            minimum_error = min(
                math.hypot(item[1], item[2]) for item in interval)
            crossed_aim_point = old_x * new_x + old_y * new_y < 0
            approached_substantially = minimum_error <= old_error * .70
            if crossed_aim_point or approached_substantially:
                # Correctly directed motion can pass the aim point and produce
                # a larger error on the opposite side. Magnitude-only logic
                # called that divergence even though it was ordinary
                # overshoot. Leave control active so braking/reversal can
                # settle it, and give that response two seconds before
                # evaluating a fresh wrong-way interval.
                self.orientation_overshoot_grace_until = now + 2.0
                message = (
                    'OVERSHOOT OBSERVED — tracking approached or crossed the '
                    f'aim point (minimum {minimum_error:.1f} px) before error '
                    f'grew to {new_error:.1f} px. Direction is not classified '
                    'as divergent; dynamic braking remains active.')
                self.orientation_sanity = {
                    'status': 'overshoot-observed',
                    'message': message,
                    'old_error_px': old_error,
                    'minimum_error_px': minimum_error,
                    'new_error_px': new_error,
                    'crossed_aim_point': crossed_aim_point,
                    'grace_seconds': 2.0}
                self._audit(
                    'tracking_overshoot_observed',
                    origin='orientation-sanity',
                    old_error_px=old_error,
                    minimum_error_px=minimum_error,
                    new_error_px=new_error,
                    crossed_aim_point=crossed_aim_point,
                    mount_motion_degrees=mount_motion)
                self.orientation_history.clear()
                return
            # Never negate either a provisional or measured matrix in response
            # to one divergent interval. A moving object can simply be
            # outrunning the current correction, so this evidence is warning
            # only: preserve the mapping and continue issuing corrections.
            self.orientation_divergence_warning_active = True
            growth_percent = (new_error / max(old_error, 1e-9) - 1) * 100
            message = (
                'DIVERGENCE WARNING — tracking error grew from '
                f'{old_error:.1f} to {new_error:.1f} px ({growth_percent:.0f}%) '
                f'after {mount_motion:.3f}° of confirmed encoder motion. '
                'Tracking continues because the target may be moving faster than '
                'the current correction. Click STOP TRACKING only if the motion '
                'is not credible. This warning clears when tracking is restarted.')
            self.orientation_sanity = {
                'status': 'divergence-warning',
                'message': message,
                'old_error_px': old_error,
                'new_error_px': new_error,
                'growth_ratio': new_error / max(old_error, 1e-9),
                'mount_motion_degrees': mount_motion,
                'thresholds': {
                    'minimum_starting_error_px': 8.0,
                    'growth_ratio': 1.25,
                    'minimum_encoder_motion_degrees': .02,
                    'observation_seconds': 1.2}}
            self._audit(
                'tracking_divergence_warning', origin='orientation-sanity',
                old_error_px=old_error, new_error_px=new_error,
                growth_ratio=new_error / max(old_error, 1e-9),
                mount_motion_degrees=mount_motion,
                mapping_provisional=bool(
                    self.orientation_calibration.get('provisional')))
            self.orientation_history.clear()

    def _record(self, telemetry, selected):
        if self.record_requested and not self.record_writer:
            self._open_recording()
        if not self.record_requested and self.record_writer:
            self._close_recording()
        if not self.record_writer:
            return
        bbox = selected['bbox'] if selected else ['', '', '', '']
        self.record_writer.writerow((
            telemetry['utc_epoch_s'], telemetry['monotonic_ns'], telemetry['frame'],
            telemetry['state'], telemetry['selected_track_id'],
            selected['x'] if selected else '', selected['y'] if selected else '',
            telemetry['error_x_px'], telemetry['error_y_px'], *bbox,
            selected['confidence'] if selected else '',
            selected['brightness'] if selected else '', len(telemetry['objects']),
            telemetry['capture_fps'], telemetry['processing_ms']))

    def _run(self):
        """Supervise capture without coupling camera health to HTTP availability."""
        retry_delay = 1.0
        while not self.stop_event.is_set():
            starting_frame = int(self.telemetry.get('frame', -1) or -1)
            self._capture_once()
            if self.stop_event.is_set():
                break
            ending_frame = int(self.telemetry.get('frame', -1) or -1)
            if ending_frame != starting_frame and ending_frame >= 0:
                retry_delay = 1.0
            else:
                retry_delay = min(15.0, retry_delay * 1.7)
            self.camera_recovery_status = (
                f'Camera offline; background retry in {retry_delay:.1f} seconds. '
                'The web dashboard and motor-link controls remain available.')
            self.camera_recovery_result = 'background retry active'
            if self.stop_event.wait(retry_delay):
                break

    def _capture_once(self):
        published_at = deque()
        focus_sample_time = None
        frame_index = 0
        last_processed_monotonic = None
        sequence = skipped = 0
        consecutive_capture_timeouts = 0
        try:
            # A previous source can fail before the frame loop gets a chance to
            # observe ``desired_source``.  Adopt the requested source before
            # opening so camera recovery can switch from a failed CSI device to
            # USB/V4L2 or native ASI without restarting the whole service.
            with self.lock:
                self.source = self.desired_source
                self.camera_reopen_requested = False
            if self.capture is None:
                self.capture = self._start_capture()
            while not self.stop_event.is_set():
                cycle = time.monotonic()
                acquired_ns = time.monotonic_ns()
                with self.lock:
                    desired_source = self.desired_source
                    reopen_camera = self.camera_reopen_requested
                    self.camera_reopen_requested = False
                if desired_source != self.source or reopen_camera:
                    self._close_capture()
                    self.source = desired_source
                    self.capture = self._start_capture()
                    sequence = skipped = 0
                    published_at.clear()
                    focus_sample_time = None
                    self.frame_motion_reference = None
                frame = None
                raw_fps = None
                if isinstance(self.capture, CameraFrameBuffer):
                    if last_processed_monotonic is not None and self.requested_fps > 0:
                        self.stop_event.wait(max(0., 1 / self.requested_fps - (cycle - last_processed_monotonic)))
                    if self.stop_event.is_set():
                        break
                    cycle = time.monotonic()
                    try:
                        sample = self.capture.latest(sequence)
                    except TimeoutError:
                        consecutive_capture_timeouts += 1
                        if self.source != 'picamera2' or consecutive_capture_timeouts > 3:
                            raise
                        with self.frame_ready:
                            self._resolve_optical_lock(None, time.monotonic())
                            self.camera_recovery_status = 'CSI camera timed out. Reopening the camera and waiting for fresh frames.'
                            self.camera_recovery_result = 'background retry active'
                            self.telemetry = dict(self.telemetry, state='CAMERA RECOVERY',
                                                  error='CSI capture timeout; reopening camera')
                            self.frame_ready.notify_all()
                        self._close_capture()
                        if self.stop_event.wait(1):
                            break
                        self.capture = self._start_capture()
                        sequence = skipped = 0
                        continue
                    if sample is None:
                        continue
                    consecutive_capture_timeouts = 0
                    new_sequence, acquired_ns, frame, self.camera_metadata, raw_fps = sample
                    skipped += new_sequence - sequence - 1
                    sequence = new_sequence
                    last_processed_monotonic = cycle
                    color = cv2.COLOR_RGB2GRAY if self.source == 'picamera2' else cv2.COLOR_BGR2GRAY
                    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, color)
                elif self.source == 'synthetic':
                    gray = self._synthetic(frame_index)
                else:
                    ok, frame = self.capture.read()
                    if not ok:
                        raise RuntimeError('Camera/video source stopped returning frames')
                    gray = frame if frame.ndim == 2 else cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                    if (self.requested_fps > 0 and last_processed_monotonic is not None
                            and cycle - last_processed_monotonic < 1 / self.requested_fps):
                        continue
                    last_processed_monotonic = cycle
                capture_done = time.monotonic()
                self._adjust_locked_gain_exposure(gray, cycle)
                self._adjust_frame_limited_auto(gray, cycle)
                gray = self._apply_image_curve(gray)
                gray = self._apply_image_orientation(gray)
                controls_done = time.monotonic()
                gray, camera_transient_filtered = self._filter_camera_transient(gray)
                preview = gray
                if not camera_transient_filtered and frame is not None and frame.ndim == 3:
                    preview = self._apply_image_orientation(self._apply_image_curve(frame))
                statistics_done = time.monotonic()
                # Use the tracker's frame timestamp so correlation can identify
                # the exact pair of images even on slow full-resolution cycles.
                motion_resize_ms, motion_compare_ms = self._update_frame_motion(gray, acquired_ns / 1e9)
                motion_done = time.monotonic()
                image_statistics = self.camera_last_credible_statistics
                if cycle - self.audit_last_camera_sample >= 1.0:
                    self.audit_last_camera_sample = cycle
                    self._audit(
                        'camera_image_sample', origin='camera-worker',
                        frame=frame_index, camera_device=self.device,
                        image_statistics=image_statistics,
                        exposure_metadata=dict(self.camera_metadata),
                        transient_filtered=camera_transient_filtered)
                height, width = gray.shape[:2]
                tracking_start = time.monotonic()
                with self.lock:
                    if self.tracking_mode == 'threshold':
                        objects = self.tracker.detect(
                            gray, selected_prediction=self._expected_vector_point(acquired_ns / 1e9),
                            retain_selected=self.optical_loss_deadline is not None)
                        selected_id = self.tracker.selected_id
                    else:
                        feature_frame = (gray if self.feature_algorithm == 'TEMPLATE'
                                         else cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR))
                        if self.feature_roi_pending:
                            roi = tuple(int(round(float(value)))
                                        for value in self.feature_roi_pending)
                            self.feature_roi_pending = None
                            try:
                                candidate_tracker = create_feature_tracker(
                                    self.feature_algorithm, self.feature_lock_size)
                                initialized = candidate_tracker.init(feature_frame, roi)
                            except (cv2.error, RuntimeError, TypeError, ValueError) as error:
                                initialized = False
                                self.feature_error = (
                                    f'{self.feature_algorithm} feature tracking is unavailable; '
                                    'using thresholded-object tracking without interrupting '
                                    f'the camera: {error}')
                                self.feature_tracker = None
                                self.feature_selected_id = None
                                self.feature_reacquiring = False
                                self.tracking_mode = 'threshold'
                                objects = self.tracker.detect(gray)
                                center_x = roi[0] + roi[2] / 2
                                center_y = roi[1] + roi[3] / 2
                                try:
                                    self.tracker.select_at(center_x, center_y)
                                except ValueError:
                                    self.tracker.clear_selection()
                            else:
                                self.feature_tracker = candidate_tracker
                            if initialized is False:
                                self.feature_tracker = None
                                if self.tracking_mode == 'feature-roi':
                                    self.feature_reacquiring = True
                                    objects = []
                            else:
                                self.feature_error = None
                                self.feature_selected_id = 1
                                self.feature_reference_patch = self._extract_feature_patch(gray, roi)
                                self._reset_feature_guard(clear_reference=False)
                                self.feature_last_confirmed = (
                                    roi[0] + roi[2] / 2, roi[1] + roi[3] / 2,
                                    time.monotonic())
                                objects = [self._feature_detection(roi)]
                        elif self.feature_tracker:
                            try:
                                found, bbox = self.feature_tracker.update(feature_frame)
                            except (cv2.error, RuntimeError, TypeError, ValueError) as error:
                                found, bbox = False, None
                                self.feature_error = (
                                    f'{self.feature_algorithm} tracker stopped; attempting '
                                    f'to reacquire without interrupting the camera: {error}')
                            if found and self.feature_lock_size and self.feature_initial_size:
                                # Keep the feature-box dimensions separate from the
                                # camera-frame dimensions. Reusing width/height here
                                # caused telemetry to report the ROI as the full frame;
                                # every subsequent click then shrank the coordinate
                                # system again and visually magnified the overlay.
                                box_x, box_y, box_width, box_height = bbox
                                locked_width, locked_height = self.feature_initial_size
                                bbox = (box_x + box_width / 2 - locked_width / 2,
                                        box_y + box_height / 2 - locked_height / 2,
                                        locked_width, locked_height)
                            similarity = self._feature_similarity(gray, bbox) if found else None
                            if (found and self._feature_candidate_is_credible(
                                    bbox, similarity)):
                                self.feature_error = None
                                self.feature_invalid_frames = 0
                                self.feature_reacquiring = False
                                objects = [self._feature_detection(bbox, similarity)]
                            else:
                                objects = []
                                self.feature_invalid_frames += 1
                                if self.feature_invalid_frames >= 3:
                                    self.feature_tracker = None
                                    self.feature_reacquiring = True
                                    self.feature_reacquire_candidate = None
                                    self.feature_reacquire_confirmations = 0
                        elif (self.feature_reference_patch is not None
                              and self.feature_selected_id is not None):
                            self.feature_reacquiring = True
                            reacquired = self._attempt_feature_reacquisition(
                                gray, feature_frame)
                            objects = [reacquired] if reacquired else []
                        else:
                            objects = []
                        selected_id = (self.tracker.selected_id
                                       if self.tracking_mode == 'threshold'
                                       else self.feature_selected_id)
                    if self.ui_mode == 'hybrid':
                        hybrid = self._hybrid_target(gray, frame_index)
                        objects = [hybrid]
                        selected_id = 1
                    elif self.ui_mode == 'transfer':
                        transfer = self._transfer_target(gray)
                        objects = [transfer]
                        selected_id = 1
                    selected = next((item for item in objects
                                     if item['track_id'] == selected_id), None)
                    selected = (None if self.optical_selection_expired else
                                self._filter_selected(selected, acquired_ns / 1e9, gray))
                    selected = self._resolve_optical_lock(selected, time.monotonic())
                    if selected is None and selected_id is not None:
                        # The UI and annotated snapshots color the selected ID
                        # green. Never publish a rejected box as that feature.
                        objects = [item for item in objects if item['track_id'] != selected_id]
                    self.last_selected = selected
                    if selected:
                        self.feature_samples.append((acquired_ns / 1e9,
                                                     float(selected['x']),
                                                     float(selected['y'])))
                    if self.optical_selection_expired:
                        selected_id = None
                        state = 'LOST'
                    elif self.optical_loss_deadline is not None:
                        state = 'REACQUIRING'
                    elif selected_id is None:
                        state = 'SEARCHING'
                    elif selected:
                        state = 'LOCKED'
                    elif (self.tracking_mode == 'threshold'
                          and self.tracker.selected_id in self.tracker.tracks):
                        state = 'COASTING'
                    elif self.feature_reacquiring:
                        state = 'REACQUIRING'
                    else:
                        state = 'LOST'
                    anchor_x = self.aim_point[0] * width
                    anchor_y = self.aim_point[1] * height
                    error_x = selected['x'] - anchor_x if selected else None
                    error_y = selected['y'] - anchor_y if selected else None
                    if selected:
                        self.errors.append((time.monotonic(), error_x, error_y))
                    tracking_done = time.monotonic()
                    hil = self._hil_update(selected, width, height)
                    self._check_orientation_sanity(error_x, error_y, hil)
                # Camera controls may call into a hardware SDK. Keep that work
                # outside the main state lock while using the credible selected
                # target—not merely a requested or reacquiring target—as the gate.
                self._update_target_lock_exposure(
                    state == 'LOCKED' or (not self.target_lock_exposure_persistent and
                                          self.optical_loss_deadline is not None), cycle)
                mount_done = time.monotonic()
                # The 4-neighbor Laplacian of a uint8 frame fits in int16.
                if focus_sample_time is None or mount_done - focus_sample_time >= .5:
                    focus_score = self._focus_score(gray)
                    focus_sample_time = mount_done
                focus_done = time.monotonic()
                telemetry = {
                    'utc_epoch_s': time.time(), 'monotonic_ns': acquired_ns,
                    'frame': frame_index, 'width': width, 'height': height,
                    'state': state,
                    'motor_output': ('ENABLED' if hil.get('enabled') else 'DISABLED'),
                    'hardware_loop': hil,
                    'objects': objects, 'selected_track_id': selected_id,
                    'tracking_mode': self.tracking_mode,
                    'feature_reacquiring': self.feature_reacquiring,
                    'feature_invalid_frames': self.feature_invalid_frames,
                    'feature_similarity_baseline': self.feature_similarity_baseline,
                    'tracking_error': self.feature_error,
                    'ui_mode': self.ui_mode,
                    'aim_mode': self.aim_mode,
                    'aim_point': {'x': self.aim_point[0], 'y': self.aim_point[1]},
                    'image_orientation': {
                        'horizontal': ('reversed' if self.image_horizontal_reversed else 'normal'),
                        'vertical': ('reversed' if self.image_vertical_reversed else 'normal')},
                    'orientation_sanity': dict(self.orientation_sanity),
                    'orientation_calibration': dict(self.orientation_calibration),
                    'transfer_function_test': (dict(self.transfer_state)
                                               if self.ui_mode == 'transfer' else None),
                    'camera_device': self.device,
                    'camera_transient_filtered': camera_transient_filtered,
                    'camera_transient_rejected_count': (
                        self.camera_transient_rejected_count),
                    'camera_transient_last': self.camera_transient_last,
                    'camera_image_statistics': image_statistics,
                    'camera_role': self.camera_role,
                    'camera_settings': {'width': self.width, 'height': self.height,
                                        'fps': self.requested_fps},
                    'target_lock_exposure': self._target_lock_exposure_snapshot(cycle),
                    'camera_auto': {
                        'available': self.source in ('picamera2', 'picamera', 'zwoasi'),
                        'enabled': self.camera_auto_exposure,
                        'strategy': self.camera_exposure_strategy,
                        'frame_exposure_limit_us': self.camera_exposure_limit_us,
                        'gain_locked': self.camera_gain_locked,
                        'agc_locked': (not self.camera_auto_exposure and
                                       not self.camera_gain_locked),
                        'exposure_value': self.camera_exposure_value,
                        'manual_exposure_time_us': self.camera_manual_exposure_us,
                        'manual_analogue_gain': self.camera_manual_gain,
                        'exposure_time_us': self.camera_metadata.get('ExposureTime'),
                        'analogue_gain': self.camera_metadata.get('AnalogueGain'),
                        'digital_gain': self.camera_metadata.get('DigitalGain'),
                        'limits': {
                            name: dict(self.camera_control_ranges[name])
                            for name in ('ExposureValue', 'ExposureTime', 'AnalogueGain')
                            if name in self.camera_control_ranges
                        },
                        'capabilities': dict(self.camera_capabilities),
                    },
                    'image_curve': {'black': self.curve_black,
                                    'white': self.curve_white,
                                    'gamma': self.curve_gamma},
                    'focus_score': focus_score,
                    'focus_sample_age_seconds': focus_done - focus_sample_time,
                    'cameras': self.cameras,
                    'feature_algorithm': self.feature_algorithm,
                    'feature_lock_size': self.feature_lock_size,
                    'error_x_px': error_x, 'error_y_px': error_y,
                    'threshold': self.tracker.threshold,
                    'polarity': self.tracker.polarity,
                    'detector': {
                        'threshold': self.tracker.threshold,
                        'polarity': self.tracker.polarity,
                        'min_area': self.tracker.min_area,
                        'max_objects': self.tracker.max_objects,
                        'max_missed_frames': self.tracker.max_missed,
                    },
                    'recording': self.record_requested,
                    'record_path': str(self.record_path) if self.record_path else None,
                    'synthetic_blink': dict(self.synthetic_blink),
                    'synthetic_scene': dict(self.synthetic_scene_state,
                        scene=self.synthetic_scene,
                        tracker_error=(
                            [selected['x'] - self.synthetic_scene_state['ground_truth'][0],
                             selected['y'] - self.synthetic_scene_state['ground_truth'][1]]
                            if selected and self.synthetic_scene_state.get('ground_truth')
                            else None)),
                }
                with self.frame_ready:
                    if not camera_transient_filtered:
                        self.preview_frame = preview
                    published = time.monotonic()
                    published_at.append(published)
                    while len(published_at) > 2 and published - published_at[1] >= 3.:
                        published_at.popleft()
                    interval = published - published_at[0]
                    telemetry['capture_fps'] = (len(published_at) - 1) / interval if interval > 0 else None
                    telemetry['processing_ms'] = (published - cycle) * 1000
                    boundaries = (cycle, capture_done, controls_done, statistics_done, tracking_start,
                                  tracking_done, mount_done, focus_done, published)
                    names = ('capture_and_metadata', 'camera_controls_and_transform', 'brightness',
                             'frame_motion_and_audit', 'tracking_and_lock', 'mount_and_exposure_lock',
                             'focus', 'publication_prep')
                    telemetry['pipeline_ms'] = {name: round((end - start) * 1000, 3)
                                                for name, start, end in zip(names, boundaries, boundaries[1:])}
                    telemetry['frame_motion_detail_ms'] = {
                        'prepare': motion_resize_ms, 'compare': motion_compare_ms,
                        'audit': (tracking_start - motion_done) * 1000}
                    telemetry.update(raw_capture_fps=raw_fps, raw_frame_sequence=sequence,
                                     raw_frames_skipped=skipped,
                                     frame_age_at_publication_ms=(published - acquired_ns / 1e9) * 1000)
                    if self.camera_metadata.get('sdk_read_ms'):
                        telemetry['zwo_sdk_read_ms'] = self.camera_metadata['sdk_read_ms']
                    self.telemetry = telemetry
                    if not self.camera_recovery_in_progress:
                        self.camera_recovery_status = (
                            f'Camera live: {self.device} is delivering fresh '
                            f'{width}x{height} frames.')
                        self.camera_recovery_result = 'live'
                    self._record(telemetry, selected)
                    self.frame_ready.notify_all()
                frame_index += 1
                if self.source == 'synthetic':
                    self.stop_event.wait(max(0, 1 / self.requested_fps -
                                             (time.monotonic() - cycle)))
        except Exception as error:
            with self.frame_ready:
                self._resolve_optical_lock(None, time.monotonic())
                self.telemetry = dict(
                    self.telemetry, state='CAMERA OFFLINE',
                    objects=[], error_x_px=None, error_y_px=None,
                    error=(f'Camera unavailable: {error}. Motor link remains armed; '
                           'use Recover Camera to retry capture.'))
                self.frame_ready.notify_all()
        finally:
            self._close_capture()
            self._close_recording()

    def learning_status(self):
        """Return compact, read-only learner telemetry for API/MCP observers."""
        snapshot = self.snapshot()
        calibration = snapshot.get('orientation_calibration') or {}
        selected = next((item for item in snapshot.get('objects', [])
                         if item.get('track_id') ==
                         snapshot.get('selected_track_id')), None)
        hardware = snapshot.get('hardware_loop') or {}
        return {
            'status': calibration.get('status', 'not learned'),
            'message': calibration.get('message'),
            'phase': calibration.get('phase'),
            'running': calibration.get('worker_active', calibration.get('status') == 'running'),
            'training_diagnostics': dict(
                calibration.get('training_diagnostics') or {}),
            'retained_axes': sorted(
                name for name, value in
                (calibration.get('axis_measurements') or {}).items()
                if (value or {}).get('valid')),
            'target': {
                'track_id': snapshot.get('selected_track_id'),
                'state': snapshot.get('state'),
                'centroid': ([selected.get('x'), selected.get('y')]
                             if selected else None),
                'bbox': (selected.get('bbox') if selected else None),
                'confidence': (selected.get('confidence') if selected else None),
                'error_pixels': [snapshot.get('error_x_px'),
                                 snapshot.get('error_y_px')],
            },
            'camera': {
                'device': snapshot.get('camera_device'),
                'capture_fps': snapshot.get('capture_fps'),
                'frame': snapshot.get('frame'),
                'error': snapshot.get('error'),
                'exposure_time_us': (snapshot.get('camera_auto') or {}).get(
                    'exposure_time_us'),
                'analogue_gain': (snapshot.get('camera_auto') or {}).get(
                    'analogue_gain'),
                'automatic_exposure': (snapshot.get('camera_auto') or {}).get(
                    'enabled'),
                'transient_filtered': snapshot.get(
                    'camera_transient_filtered', False),
                'transient_rejected_count': snapshot.get(
                    'camera_transient_rejected_count', 0),
                'transient_last': snapshot.get('camera_transient_last'),
            },
            'motor_link': {
                'connection': hardware.get('connection'),
                'feedback_live': hardware.get('feedback_live'),
                'positions': (hardware.get('encoder_positions') or
                              hardware.get('positions')),
                'message': (hardware.get('message') or
                            hardware.get('error')),
                'bridge_ready': (hardware.get('bridge') or {}).get('ready'),
                'telescope_upstream_state': (hardware.get('bridge') or {}).get(
                    'telescope_upstream_state'),
                'telescope_upstream_max_age_seconds': (
                    hardware.get('bridge') or {}).get(
                        'telescope_upstream_max_age_seconds'),
                'telescope_upstream_error': (hardware.get('bridge') or {}).get(
                    'dashboard_last_error'),
            },
            'observed_monotonic': time.monotonic(),
        }

    def snapshot(self):
        with self.lock:
            snapshot = dict(self.telemetry)
            capture = self.capture
            ring = capture.status() if isinstance(capture, CameraFrameBuffer) else None
            snapshot['camera_buffer'] = ring
            snapshot['camera_buffer_depth'] = self.buffer_depth
            snapshot['secondary_cameras'] = {r: w.status() for r, w in self.secondary_cameras.items()
                                             if w.thread.is_alive()}
            snapshot['raw_capture_fps'] = ring['fps'] if ring else None
            times = self.preview_times
            snapshot['preview_fps'] = ((len(times) - 1) / (times[-1] - times[0])
                                       if len(times) > 1 and times[-1] > times[0]
                                       and time.monotonic() - times[-1] < 3. else None)
            snapshot['target_reselection_required'] = self.optical_selection_expired
            snapshot['target_recovery'] = None
            if self.optical_selection_expired:
                stale_selected = snapshot.get('selected_track_id')
                snapshot.update(selected_track_id=None, error_x_px=None, error_y_px=None)
                if snapshot.get('state') not in ('CAMERA OFFLINE', 'CAMERA RECOVERY'):
                    snapshot['state'] = 'LOST'
                snapshot['objects'] = [dict(obj, selected=False) for obj in snapshot.get('objects', [])
                                       if obj.get('track_id') != stale_selected]
            elif self.optical_loss_deadline is not None and self.optical_last_box:
                now = time.monotonic()
                if snapshot.get('state') not in ('CAMERA OFFLINE', 'CAMERA RECOVERY'):
                    snapshot['state'] = 'REACQUIRING'
                snapshot.update(error_x_px=None, error_y_px=None)
                snapshot['objects'] = [obj for obj in snapshot.get('objects', [])
                                       if obj.get('track_id') != snapshot.get('selected_track_id')]
                x, y, width, height = self.optical_last_box
                center = self._expected_vector_point(now) or (x + width / 2, y + height / 2)
                snapshot['target_recovery'] = {
                    'remaining_seconds': max(0., self.optical_loss_deadline - now),
                    'bbox': [center[0] - width / 2, center[1] - height / 2, width, height]}
            # These are operator-controlled state, not frame-derived values.
            # Keep them current even when the last camera frame is stale.
            snapshot.update(
                ui_mode=self.ui_mode,
                tracking_mode=self.tracking_mode,
                motion_coordination=self.motion_coordination, vector_path=self.vector_path,
                backlash_control=self.backlash_control,
                precision=dict(enabled=self.precision_track, jitter_px=self.precision_jitter_px,
                               shake_filter=self.precision_shake_filter, state=self.precision_state),
                heading_hint=dict(self.heading_hint) if self.heading_hint else None,
                camera_device=self.device,
                camera_role=self.camera_role,
                cameras=self.cameras,
                camera_inventory_status=self.camera_inventory_status,
                audit_log={
                    'verbose': self.audit_verbose,
                    'path': str(self.audit_path) if self.audit_path else None,
                    'camera_sample_interval_seconds': 1.0,
                    'credentials_redacted': True,
                },
                orientation_calibration=dict(self.orientation_calibration, worker_active=bool(
                    self.orientation_calibration_thread and self.orientation_calibration_thread.is_alive())
                    or self.orientation_calibration.get('status') == 'running'),
                orientation_profile_history=list(
                    self.orientation_profile_history),
                manual_jog_orientation={
                    'horizontal_reversed': self.manual_jog_horizontal_reversed,
                    'vertical_reversed': self.manual_jog_vertical_reversed},
                image_curve={'black': self.curve_black,
                             'white': self.curve_white,
                             'gamma': self.curve_gamma},
                image_orientation={
                    'horizontal': ('reversed' if self.image_horizontal_reversed
                                   else 'normal'),
                    'vertical': ('reversed' if self.image_vertical_reversed
                                 else 'normal')},
                camera_auto={
                    'available': self.source in ('picamera2', 'picamera', 'zwoasi') or
                                 str(self.device).startswith(
                                     ('picamera2:', 'picamera:', 'zwoasi:')),
                    'enabled': self.camera_auto_exposure,
                    'strategy': self.camera_exposure_strategy,
                    'frame_exposure_limit_us': self.camera_exposure_limit_us,
                    'gain_locked': self.camera_gain_locked,
                    'agc_locked': (not self.camera_auto_exposure and
                                   not self.camera_gain_locked),
                    'exposure_value': self.camera_exposure_value,
                    'manual_exposure_time_us': self.camera_manual_exposure_us,
                    'manual_analogue_gain': self.camera_manual_gain,
                    'exposure_time_us': self.camera_metadata.get('ExposureTime'),
                    'analogue_gain': self.camera_metadata.get('AnalogueGain'),
                    'digital_gain': self.camera_metadata.get('DigitalGain'),
                    'limits': {
                        name: dict(self.camera_control_ranges[name])
                        for name in ('ExposureValue', 'ExposureTime', 'AnalogueGain')
                        if name in self.camera_control_ranges},
                    'capabilities': dict(self.camera_capabilities),
                })
            snapshot['camera_recovery'] = {
                'in_progress': self.camera_recovery_in_progress,
                'attempts': self.camera_recovery_count,
                'status': self.camera_recovery_status,
                'result': self.camera_recovery_result,
            }
            # A camera exception can occur before the first frame.  Build the
            # non-camera status dynamically so Live Mode, bridge diagnostics,
            # motor feedback and recovery controls remain usable.
            if (self.hil_controller or self.hil_host or self.hil_route_target) and 'hardware_loop' not in snapshot:
                snapshot.update(
                    width=self.width, height=self.height, ui_mode=self.ui_mode,
                    tracking_mode=self.tracking_mode, selected_track_id=None,
                    camera_device=self.device, cameras=self.cameras,
                    hardware_loop=self._hil_update(None, self.width, self.height))
            # Camera telemetry is frame-based and can legitimately stop
            # advancing during CSI recovery. Never let that frozen frame make
            # the live motor controller appear OFF, connected, or fresh when
            # its current state says otherwise.
            if self.hil_controller:
                live = self.hil_controller.status()
                hardware = dict(snapshot.get('hardware_loop') or {})
                hardware.update(
                    enabled=self.hil_enabled,
                    connection=live.get('connection'),
                    feedback_live=live.get('feedback_live'),
                    motion=live.get('motion'),
                    armed=live.get('armed'),
                    encoder_positions=live.get('positions', {}),
                    cycle_count=live.get('cycle_count'),
                    cycle_overruns=live.get('cycle_overruns'),
                    feedback_poll_rate_hz=live.get(
                        'configured_feedback_poll_rate_hz'),
                    encoder_poll_count=live.get('encoder_poll_count'),
                    runtime_rx_count=live.get('runtime_rx_count'),
                    target_confirmation=live.get('target_confirmation'),
                    last_achieved_cycle_rate_hz=live.get(
                        'last_achieved_cycle_rate_hz'),
                    error=self.hil_error or live.get('last_error'))
                snapshot['hardware_loop'] = hardware
                snapshot['motor_output'] = ('ENABLED' if self.hil_enabled
                                            else 'DISABLED')
            if self.precision_track:
                hardware = snapshot.get('hardware_loop') or {}
                precision = snapshot['precision']
                waiting = [axis for axis, state in self.precision_progress.items()
                           if state.get('stationary_seconds', 0.) >= 3.]
                precision['stationary_axes'] = waiting
                slow_axes = [axis for axis, state in self.precision_progress.items()
                             if state.get('no_optical_progress_seconds', 0.) >= 3. and axis not in waiting]
                precision['awaiting_optical_progress_axes'] = slow_axes
                if not self.hil_enabled:
                    precision['state'] = 'tracking off'
                elif not self.hil_controller or hardware.get('connection') != 'live' or not hardware.get('feedback_live'):
                    precision['state'] = 'corrections paused: awaiting motor feedback'
                elif snapshot.get('state') != 'LOCKED':
                    precision['state'] = 'waiting for target lock'
                elif hardware.get('motion') in ('paused', 'stale_target_stopped'):
                    precision['state'] = 'motor corrections paused'
                elif waiting:
                    precision['state'] = 'Centering requested; awaiting encoder motion on ' + ' and '.join(waiting)
                elif slow_axes:
                    precision['state'] = 'Encoder moved; awaiting optical progress on ' + ' and '.join(slow_axes)
            return snapshot

    def frame_snapshot(self, annotated=False, compact=False):
        """Return one current JPEG, optionally with server-side diagnostics.

        The raw variant is the camera image in its delivered color format
        with preview curve and orientation applied before browser overlays. The annotated variant recreates the
        persistent diagnostic overlay from the same captured frame; it is not
        the untouched sensor byte stream.
        """
        with self.preview_lock:
            with self.lock:
                preview = self.preview_frame
                state = self.snapshot() if annotated else self.telemetry
            if compact and preview is not None and preview.shape[1] > 640 and not annotated:
                original, jpeg = self.compact_preview
                if original is not preview:
                    height = max(1, round(preview.shape[0] * 640 / preview.shape[1]))
                    small = cv2.resize(preview, (640, height), interpolation=cv2.INTER_AREA)
                    ok, encoded = cv2.imencode('.jpg', small, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
                    if not ok:
                        raise RuntimeError('Compact preview encoding failed')
                    jpeg = encoded.tobytes()
                    self.compact_preview = preview, jpeg
            else:
                if preview is not None and preview is not self.preview_encoded_frame:
                    ok, encoded = cv2.imencode('.jpg', preview, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
                    if not ok:
                        raise RuntimeError('Preview JPEG encoding failed')
                    self.jpeg = encoded.tobytes()
                    self.preview_encoded_frame = preview
                jpeg = self.jpeg
            # Count each source frame once, even if clients requested both sizes.
            stamp = state.get('monotonic_ns', state.get('frame'))
            if preview is not None and jpeg and stamp != self.last_preview_stamp:
                self.last_preview_stamp = stamp
                now = time.monotonic()
                with self.lock:
                    self.preview_times.append(now)
                    while len(self.preview_times) > 1 and now - self.preview_times[0] > 3.:
                        self.preview_times.popleft()
        if not jpeg:
            raise RuntimeError('No current camera frame is available')
        if not annotated:
            return jpeg, state.get('frame', -1)
        image = cv2.imdecode(np.frombuffer(jpeg, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise RuntimeError('Current JPEG could not be decoded')
        height, width = image.shape[:2]
        aim = state.get('aim_point') or {'x': .5, 'y': .5}
        center = (round(float(aim.get('x', .5)) * width),
                  round(float(aim.get('y', .5)) * height))
        cv2.drawMarker(image, center, (220, 220, 220),
                       cv2.MARKER_CROSS, 36, 1)
        selected_id = state.get('selected_track_id')
        for item in state.get('objects', []):
            bbox = item.get('bbox') or []
            if len(bbox) < 4:
                continue
            x, y, box_width, box_height = [round(float(value)) for value in bbox]
            selected = item.get('track_id') == selected_id
            color = (138, 227, 78) if selected else (87, 200, 255)
            cv2.rectangle(image, (x, y), (x + box_width, y + box_height),
                          color, 3 if selected else 2)
            centroid = (round(float(item.get('x', x + box_width / 2))),
                        round(float(item.get('y', y + box_height / 2))))
            cv2.drawMarker(image, centroid, (8, 16, 24),
                           cv2.MARKER_CROSS, 18, 5)
            cv2.drawMarker(image, centroid, color, cv2.MARKER_CROSS, 14,
                           3 if selected else 2)
            cv2.putText(image, f"ID {item.get('track_id', '?')}",
                        (x, max(16, y - 4)), cv2.FONT_HERSHEY_SIMPLEX,
                        .5, color, 1, cv2.LINE_AA)
        recovery = state.get('target_recovery')
        if recovery and recovery['remaining_seconds'] > 0:
            x, y, w, h = map(round, recovery['bbox'])
            cv2.rectangle(image, (x, y), (x+w, y+h), (87, 200, 255), 1)
            cv2.putText(image, 'Reacquiring', (x, max(16, y-4)),
                        cv2.FONT_HERSHEY_SIMPLEX, .5, (87, 200, 255), 1)
        marker = (state.get('hardware_loop') or {}).get('marker')
        if marker:
            marker_point = (round(float(marker.get('x', 0))),
                            round(float(marker.get('y', 0))))
            cv2.circle(image, marker_point, 14, (240, 201, 76), 3)
            cv2.putText(image, 'Encoder Reported Location',
                        (marker_point[0] + 18, marker_point[1] + 5),
                        cv2.FONT_HERSHEY_SIMPLEX, .45, (240, 201, 76),
                        1, cv2.LINE_AA)
        encoded, result = cv2.imencode(
            '.jpg', image, [cv2.IMWRITE_JPEG_QUALITY, self.jpeg_quality])
        if not encoded:
            raise RuntimeError('Annotated JPEG encoding failed')
        return result.tobytes(), state.get('frame', -1)

    def mjpeg(self):
        last_frame = -1
        while not self.stop_event.is_set():
            with self.frame_ready:
                self.frame_ready.wait_for(
                    lambda last=last_frame: self.telemetry.get('frame', -1) != last or
                    self.stop_event.is_set(), timeout=1)
                if self.stop_event.is_set():
                    break
                if self.telemetry.get('frame', -1) == last_frame:
                    continue
            try:
                jpeg, last_frame = self.frame_snapshot()
            except RuntimeError:
                continue
            if jpeg:
                yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' +
                       jpeg + b'\r\n')

    def command(self, message, origin='unknown-client'):
        """Audit and execute one user, API, or automation command."""
        action = message.get('action') if isinstance(message, dict) else None
        self._audit('command_requested', origin=origin, action=action,
                    parameters=message)
        try:
            result = self._command_impl(message)
        except Exception as error:
            self._audit('command_rejected', origin=origin, action=action,
                        parameters=message, error=str(error),
                        error_type=type(error).__name__)
            raise
        self._audit('command_completed', origin=origin, action=action,
                    parameters=message, settings=self._audit_settings_snapshot())
        return result

    def _command_impl(self, message):
        action = message.get('action')
        with self.lock:
            if action == 'set_lens_shading':
                self.set_lens_shading(message['role'], message['device'], message.get('mode', message.get('enabled')))
            elif action == 'camera_color':
                ring = self.imaging_ring(message['role'], message['device'])
                ring.imaging.apply_color(ring, message['operation'], message.get('value'))
            elif action == 'cancel_camera_still':
                self.imaging_ring(message['role'], message['device']).imaging.cancel.set()
            elif action == 'start_secondary_camera':
                self.start_secondary_camera(message['device'], message['width'], message['height'],
                                            message['fps'], message['role'])
            elif action == 'stop_secondary_camera':
                worker = self.secondary_cameras.get(message['role'])
                if worker:
                    worker.stopping.set()
            elif action == 'set_camera_buffer_depth':
                self.buffer_depth = CameraFrameBuffer.validate_capacity(message.get('frames'))
                if isinstance(self.capture, CameraFrameBuffer):
                    self.capture.resize(self.buffer_depth)
                for worker in self.secondary_cameras.values():
                    worker.capacity = self.buffer_depth
                    ring = worker.ring
                    if ring:
                        ring.resize(self.buffer_depth)
            elif action == 'select_track':
                self.tracker.select(message['track_id'])
                self._manual_target_changed('Target lock manually changed')
            elif action == 'select_at':
                self.heading_hint = None
                self.precision_samples.clear()
                x = float(message['x']) * self.telemetry.get('width', self.width)
                y = float(message['y']) * self.telemetry.get('height', self.height)
                self.tracker.select_at(x, y)
                self._manual_target_changed('Target lock manually changed')
            elif action == 'clear_selection':
                self.clear_target()
            elif action == 'set_threshold':
                self.tracker.set_threshold(message['value'])
            elif action == 'set_polarity':
                self.tracker.set_polarity(message['value'])
            elif action == 'configure_detector':
                self.tracker.configure_candidates(
                    message.get('threshold', self.tracker.threshold),
                    message.get('polarity', self.tracker.polarity),
                    message.get('min_area', self.tracker.min_area),
                    message.get('max_objects', self.tracker.max_objects))
            elif action == 'set_recording':
                self.record_requested = bool(message['enabled'])
            elif action == 'set_hil_enabled':
                if bool(message['enabled']):
                    self.request_hil_enable()
                else:
                    self.set_hil_enabled(False)
            elif action == 'manual_jog':
                self.manual_jog(message['axis'], message['direction'], message['rate'],
                                message.get('gesture_id'))
            elif action == 'set_manual_jog_orientation':
                self.set_manual_jog_orientation(
                    message.get('horizontal_reversed', False),
                    message.get('vertical_reversed', False))
            elif action == 'manual_stop':
                self.manual_stop()
            elif action == 'set_hil_dispatch_rate':
                self.set_hil_dispatch_rate(message['value'])
            elif action == 'set_hil_feedback_timeout':
                self.set_hil_feedback_timeout(message['value'])
            elif action == 'set_hil_display_span':
                self.set_hil_display_span(message['value'])
            elif action == 'set_hil_travel_envelope':
                self.set_hil_travel_envelope(message.get('enabled', False),
                                             message.get('degrees', 5))
            elif action == 'set_hil_loss_behavior':
                self.set_hil_loss_behavior(message['mode'], message.get('coast_seconds', .5))
            elif action == 'set_vibration_filter':
                self.set_vibration_filter(message.get('enabled', False),
                                          message.get('threshold_px', 3))
            elif action == 'set_synthetic_blink':
                self.set_synthetic_blink(message.get('enabled', False),
                                         message['fade_out_seconds'], message['hidden_seconds'],
                                         message['fade_in_seconds'], message['period_seconds'])
            elif action == 'set_synthetic_scene':
                self.set_synthetic_scene(message['scene'])
            elif action == 'set_tracking_mode':
                self.set_tracking_mode(message['mode'], message.get('algorithm', 'CSRT'),
                                       message.get('lock_size', True))
            elif action == 'set_feature_roi':
                self.set_feature_roi(message['x'], message['y'],
                                     message['width'], message['height'])
            elif action == 'set_feature_point':
                self.set_feature_point(message['x'], message['y'],
                                       message.get('box_fraction', .12))
            elif action == 'set_operating_mode':
                self.set_operating_mode(message['mode'])
            elif action == 'set_transfer_function':
                self.set_transfer_function(
                    message['azimuth_x'], message['azimuth_y'],
                    message['elevation_x'], message['elevation_y'])
            elif action == 'simulate_orientation_learning':
                self.simulate_orientation_learning()
            elif action == 'set_aim_mode':
                self.set_aim_mode(message['mode'])
            elif action == 'center_selected':
                self.center_selected_and_enable()
            elif action == 'manual_lock_hold':
                self.set_manual_lock_hold(
                    message.get('active', False), message.get('x'),
                    message.get('y'), message.get('box_fraction', .12))
            elif action == 'zero_encoder_marker':
                self.zero_encoder_marker()
            elif action == 'align_encoder_marker_to_selected_target':
                self.align_encoder_marker_to_selected_target()
            elif action == 'set_image_orientation':
                self.set_image_orientation(message['horizontal'], message['vertical'])
            elif action == 'start_orientation_learning':
                self.request_orientation_learning(
                    message.get('step'), message.get('rate'),
                    message.get('freeze_exposure', True),
                    message.get('scope') == 'full',
                    axes=message.get('axes'),
                    verify=message.get('verify', False),
                    fine_tune=message.get('fine_tune', False),
                    advanced_fine_tune=message.get(
                        'advanced_fine_tune', False), measure_backlash=bool(message.get('measure_backlash', False)))
            elif action == 'set_backlash_seed':
                self.set_backlash_seed(
                    message['azimuth_positive'], message['azimuth_negative'],
                    message['elevation_positive'], message['elevation_negative'])
            elif action == 'abort_orientation_learning':
                self.abort_orientation_learning()
            elif action == 'clear_orientation_profile':
                self.clear_orientation_profile()
            elif action == 'reload_orientation_profile':
                self.reload_orientation_profile()
            elif action == 'load_orientation_profile_snapshot':
                self.load_orientation_profile_snapshot(
                    message['saved_utc_epoch_s'])
            elif action == 'refresh_cameras':
                self.refresh_cameras()
            elif action == 'recover_camera':
                self.recover_camera_service()
            elif action == 'set_camera':
                self.set_camera(message['device'], message['width'],
                                message['height'], message['fps'],
                                message.get('role', 'tracking'), message.get('release_secondary'))
            elif action == 'set_camera_exposure':
                self.set_camera_exposure(
                    message.get('automatic', True), message.get('exposure_value', 0),
                    message.get('exposure_time_us', 10000),
                    message.get('analogue_gain', 1),
                    message.get('strategy'))
            elif action == 'configure_target_lock_exposure':
                self.configure_target_lock_exposure(
                    message.get('enabled', True),
                    message.get('timeout_seconds', 30),
                    message.get('persistent', False), message.get('grace_seconds', .75))
            elif action == 'set_camera_agc_lock':
                self.set_camera_agc_lock(message.get('locked', True))
            elif action == 'set_camera_gain_lock':
                self.set_camera_gain_lock(message.get('locked', True))
            elif action == 'set_image_curve':
                self.set_image_curve(message['black'], message['white'],
                                     message['gamma'])
            elif action == 'refresh_bridge_status':
                self.bridge_status_next_poll = 0.0
            elif action == 'reconnect_bridge_client':
                self.reconnect_bridge_client()
            elif action == 'recover_telescope_link':
                self.recover_telescope_link()
            elif action == 'restart_bridge_service':
                self.restart_bridge_service()
            elif action == 'reset_live_view':
                self.reset_live_view()
            elif action == 'set_hil_control_strategy':
                self.set_hil_control_strategy(message['preset'],
                                              message.get('horizon', .05),
                                              message.get('proportional', .55),
                                              message.get('derivative', .10),
                                              message.get('deadband', .02))
            elif action == 'set_hil_max_tracking_slew':
                self.set_hil_max_tracking_slew(message['value'])
            elif action == 'set_hil_approach_taper':
                self.set_hil_approach_taper(
                    message.get('enabled', True),
                    message.get('zone_px', 120),
                    message.get('minimum_scale', .12),
                    message.get('exponent', 1.5),
                    message.get('ramp_up_seconds', .75),
                    message.get('ramp_down_seconds', .25))
            elif action == 'set_precision_track':
                self.set_precision_track(message['enabled'], message['jitter_px'], message['shake_filter'])
            elif action == 'set_heading_hint':
                if self.motion_coordination != 'vector' or self.hil_enabled or not self.last_selected:
                    raise ValueError('Select a target with vector tracking stopped to set a starting direction')
                dx, dy = float(message['dx']), float(message['dy'])
                length = math.hypot(dx, dy)
                if not math.isfinite(length) or length < 1:
                    raise ValueError('Drag away from the target to indicate its direction')
                self.heading_hint = dict(dx=dx/length, dy=dy/length, started=None)
            elif action == 'set_backlash_control':
                self.set_backlash_control(message.get('mode'))
            elif action == 'set_vector_path':
                self.set_vector_path(message.get('path'))
            elif action == 'set_motion_coordination':
                self.set_motion_coordination(message.get('mode'))
            elif action == 'set_hil_axis_priority':
                self.set_hil_axis_priority(
                    message.get('enabled', False),
                    message.get('switch_ratio', 1.15),
                    message.get('secondary_axis_scale', 0.0))
            elif action == 'save_dynamic_tracking_profile':
                self.save_dynamic_tracking_profile(message.get('name'))
            elif action == 'load_dynamic_tracking_profile':
                self.load_dynamic_tracking_profile(message.get('name'))
            elif action == 'set_initial_trajectory_learning':
                self.set_initial_trajectory_learning(
                    message.get('enabled', False),
                    message.get('window_seconds', 2.0))
            else:
                raise ValueError('Unknown dashboard action')
        return self.snapshot()


def recording_pnm(sample, previous):
    """Encode a single lossless PGM/PPM raster with acquisition timing in its header."""
    seq, stamp, image, _, _ = sample
    if image.ndim == 2:
        magic = 'P5'
    elif image.ndim == 3 and image.shape[2] == 3:
        magic = 'P6'
        # V4L2, legacy Pi and libcamera RGB888 buffers use B,G,R byte order.
        image = image[:, :, ::-1]
    else:
        raise ValueError('Unsupported acquisition image shape')
    if image.dtype == np.uint8:
        maximum = 255
    elif image.dtype == np.uint16:
        image = image.astype('>u2', copy=False)
        maximum = 65535
    else:
        raise ValueError('Unsupported acquisition image depth')
    height, width = image.shape[:2]
    header = (f'{magic}\n# sequence={seq} acquired_ns={stamp} skipped={seq-previous-1}\n'
              f'{width} {height}\n{maximum}\n').encode('ascii')
    return header, image.tobytes(order='C')


def create_app(engine, static_directory=None):
    try:
        from fastapi import (FastAPI, HTTPException, Request, WebSocket,
                             WebSocketDisconnect)
        from fastapi.responses import FileResponse, Response, StreamingResponse
    except ImportError as error:
        raise RuntimeError('Install the vision-dashboard optional dependencies') from error

    static_directory = Path(static_directory or
                            Path(__file__).with_name('vision_dashboard_static'))

    @asynccontextmanager
    async def lifespan(_app):
        engine.start()
        yield
        engine.stop()

    app = FastAPI(title='Celestron Telescope Optical Tracking Control',
                  lifespan=lifespan)

    @app.get('/')
    async def index():
        return FileResponse(
            static_directory / 'index.html',
            headers={'Cache-Control': 'no-store, no-cache, must-revalidate',
                     'Pragma': 'no-cache', 'Expires': '0'})

    @app.get('/video_feed')
    async def video_feed():
        return StreamingResponse(engine.mjpeg(),
                                 media_type='multipart/x-mixed-replace; boundary=frame')

    def frame_response(annotated):
        try:
            jpeg, frame_number = engine.frame_snapshot(annotated=annotated)
        except RuntimeError as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        return Response(
            content=jpeg, media_type='image/jpeg',
            headers={'Cache-Control': 'no-store',
                     'X-Telescope-Frame': str(frame_number),
                     'X-Telescope-Annotations': ('server' if annotated else 'none')})

    @app.websocket('/ws/preview')
    async def browser_preview(websocket: WebSocket, compact: bool = False):
        await websocket.accept()
        last_frame = -1

        def newest():
            with engine.frame_ready:
                advanced = engine.frame_ready.wait_for(
                    lambda: engine.stop_event.is_set() or (engine.preview_frame is not None and
                    engine.telemetry.get('frame', -1) != last_frame), timeout=1.)
            if not advanced or engine.stop_event.is_set():
                return b'', last_frame
            return engine.frame_snapshot(compact=compact)

        try:
            while not engine.stop_event.is_set():
                await websocket.receive_text()
                jpeg, last_frame = await asyncio.get_running_loop().run_in_executor(None, newest)
                await websocket.send_bytes(jpeg)
        except (WebSocketDisconnect, OSError):
            pass

    @app.get('/api/camera/{role}/frame.jpg')
    def role_snapshot(role: str):
        ring = engine.recording_ring(role)
        if not isinstance(ring, CameraFrameBuffer):
            raise HTTPException(status_code=503, detail='Camera role is offline')
        try:
            samples = ring.recent(1)
            after = samples[0][0] if samples else 0
            sample = ring.latest(after, timeout=2.)
        except Exception as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        if sample is None:
            raise HTTPException(status_code=503, detail='No new camera frame within two seconds')
        ok, image = cv2.imencode('.jpg', sample[2])
        if not ok:
            raise HTTPException(status_code=503, detail='Could not encode camera frame')
        return Response(image.tobytes(), media_type='image/jpeg', headers={
            'Cache-Control': 'no-store', 'X-Telescope-Frame': str(sample[0])})

    @app.get('/api/camera/acquisition.pnm')
    def acquisition_stream(frames: int = 0, role: str = 'active'):
        """FFmpeg-compatible lossless recording stream from one camera session."""
        if frames < 0:
            raise HTTPException(status_code=400, detail='frames must be zero or positive')
        ring = engine.recording_ring(role)
        if not isinstance(ring, CameraFrameBuffer):
            raise HTTPException(status_code=503, detail='No acquisition buffer for the selected role')
        try:
            first = ring.latest(ring.status()['sequence'], timeout=2.)
        except Exception as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        if first is None:
            raise HTTPException(status_code=503, detail='Waiting for the first camera frame')

        async def stream():
            sample = first
            sent = 0
            previous = first[0] - 1
            loop = asyncio.get_running_loop()
            while not engine.stop_event.is_set() and engine.recording_ring(role) is ring:
                if sample is not None:
                    if sample[2].shape != first[2].shape or sample[2].dtype != first[2].dtype:
                        break
                    header, pixels = await loop.run_in_executor(None, recording_pnm, sample, previous)
                    yield header
                    yield pixels
                    previous = sample[0]
                    sent += 1
                    if frames and sent >= frames:
                        break
                if ring.stopping.is_set():
                    break
                try:
                    sample = await loop.run_in_executor(None, ring.next_recording_sample, previous)
                except (RuntimeError, OSError):
                    break
        return StreamingResponse(stream(), media_type='application/octet-stream',
                                 headers={'Cache-Control': 'no-store'})

    @app.get('/api/frame/raw.jpg')
    def raw_frame():
        return frame_response(False)

    @app.get('/api/frame/annotated.jpg')
    def annotated_frame():
        return frame_response(True)

    def profile_helper():
        root = Path(os.getenv('CELESTRON_PROJECT_DIR', Path.home() / 'celestron-telescope-network-control'))
        helper = root / 'connection_profiles.py'
        if not helper.is_file():
            raise HTTPException(status_code=503, detail='Install the companion Bridge profile manager on this host')
        return str(helper)

    def profile_call(action, *args):
        try:
            result = subprocess.run([sys.executable, profile_helper(), action, *args],
                                    capture_output=True, text=True, timeout=45, check=True)
            return json.loads(result.stdout) if result.stdout.strip() else {}
        except subprocess.CalledProcessError as error:
            lines = (error.stderr or '').strip().splitlines()
            raise HTTPException(status_code=400, detail=lines[-1] if lines else 'Bridge profile request failed')
        except (OSError, subprocess.TimeoutExpired) as error:
            raise HTTPException(status_code=503, detail=str(error))

    @app.get('/api/telescope/profiles')
    def scope_profiles():
        return dict(profile_call('list'), running=engine.scope_profile_id, bridge_host=engine.hil_host,
                    link={key: engine.bridge_status.get(key) for key in (
                        'management_reachable', 'verified_proxy', 'version', 'data_port', 'management_port',
                        'scope_profile_id', 'transport', 'background_reads', 'background_read_defaults',
                        'telescope_upstream_state', 'telescope_upstream_endpoint', 'cached_positions', 'ready')})

    @app.get('/api/telescope/polling')
    def scope_polling():
        bridge = engine.bridge_status
        return {key: bridge.get(key) for key in ('management_reachable', 'transport', 'scope_profile_id',
                                                 'background_reads', 'background_read_defaults',
                                                 'background_read_error')}

    @app.post('/api/telescope/polling')
    def set_scope_polling(message: dict):
        state = scope_polling()
        if (not state['management_reachable'] or state['scope_profile_id'] != engine.scope_profile_id
                or state['transport'] != 'legacy-wifly' or not state['background_read_defaults']):
            raise HTTPException(status_code=409, detail='Wait for the active legacy Bridge to report its polling controls')
        if 'settings' not in message or message.get('profile') != engine.scope_profile_id:
            raise HTTPException(status_code=400, detail='Reopen Bridge polling for the current telescope')
        requested = message['settings']
        defaults = state['background_read_defaults']
        if requested is None and defaults['heartbeat_interval'] > 2.:
            # A running older Pi launcher still reports its original five-second default.
            requested = dict(defaults, heartbeat_enabled=True, heartbeat_interval=2.)
        if requested is not None:
            if not isinstance(requested, dict) or not isinstance(requested.get('heartbeat_interval'), (float, int)):
                raise HTTPException(status_code=400, detail='Enter a numeric Bridge idle interval')
            if not 1. <= requested['heartbeat_interval'] <= 2.:
                raise HTTPException(status_code=400, detail='Choose a Bridge idle interval between 1 and 2 seconds')
        profile_call('polling', engine.scope_profile_id, json.dumps(requested))
        return {'requested': requested or defaults}

    @app.post('/api/telescope/discover')
    def discover_scopes(message: dict = None):
        options = message or {}
        return profile_call('discover', str(options.get('mode', 'auto')), str(options.get('port', 2000)))

    @app.post('/api/telescope/profiles')
    def save_scope(message: dict):
        if message.get('id'):
            fields = {k: message.get(k) for k in ('name', 'host', 'port', 'transport', 'mac')}
            profile_call('edit', str(message['id']), json.dumps(fields))
            return profile_call('list')
        args = [str(message.get(k, '')) for k in ('name', 'host', 'port', 'transport')]
        if message.get('mac'):
            args.append(str(message['mac']))
        profile_call('save', *args)
        return profile_call('list')

    @app.post('/api/telescope/select')
    def select_scope(message: dict):
        key = message.get('id')
        catalog = profile_call('list')
        if not any(item['id'] == key for item in catalog['profiles']):
            raise HTTPException(status_code=400, detail='Unknown telescope profile')
        if key == catalog['active'] and not any(p.get('pending') for p in catalog['profiles'] if p['id'] == key):
            return {'message': 'This telescope is already selected.'}
        with engine.lock:
            if (engine.hil_enabled or (engine.hil_controller and engine.hil_controller.status().get('motion') == 'manual_jog') or
                    (engine.orientation_calibration_thread and engine.orientation_calibration_thread.is_alive())):
                raise HTTPException(status_code=409, detail='Stop tracking, jogging or learning before switching telescopes')
        try:
            subprocess.run(['systemd-run', '--user', '--collect', '--unit=telescope-profile-change',
                            sys.executable, profile_helper(), 'apply', key],
                           check=True, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as error:
            raise HTTPException(status_code=503, detail='Could not start telescope switch: ' + str(error))
        return {'message': 'Switching telescope. The dashboard will reconnect with tracking off.'}

    @app.get('/api/status')
    async def status():
        return engine.snapshot()

    @app.get('/api/learning-status')
    async def learning_status():
        """Compact live learner evidence for humans, automation and MCP."""
        return engine.learning_status()

    @app.post('/api/camera/{role}/still.png')
    def camera_still(role: str, device: str, exposure_us: int | None = None):
        try:
            image, actual = engine.imaging_still(role, device, exposure_us)
            ok, data = cv2.imencode('.png', image)
            if not ok:
                raise RuntimeError('PNG encoding failed.')
        except (ValueError, RuntimeError, OSError) as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        headers = {'Cache-Control': 'no-store'}
        if actual is not None:
            headers['X-Exposure-Us'] = str(actual)
        return Response(data.tobytes(), media_type='image/png', headers=headers)

    @app.get('/api/camera-controls')
    async def camera_controls():
        return {'camera_device': engine.device,
                'controls': dict(engine.camera_control_ranges)}

    @app.post('/api/command')
    async def command_api(message: dict, request: Request):
        """Reliable request/response command path for local automation.

        The browser keeps using the bidirectional WebSocket. Test runners and
        companion processes use this endpoint so a command cannot be lost when
        a short-lived WebSocket closes before its receive task consumes JSON.
        """
        try:
            host = request.client.host if request.client else 'unknown'
            engine.command(message, origin=f'http-api:{host}')
        except (KeyError, RuntimeError, TypeError, ValueError) as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        return {'accepted_action': message.get('action'),
                'status': engine.snapshot()}

    @app.websocket('/ws')
    async def websocket(websocket: WebSocket):
        await websocket.accept()
        last_frame = -2
        last_send = 0.0
        try:
            while True:
                snapshot = engine.snapshot()
                now = time.monotonic()
                if snapshot.get('frame') != last_frame or now - last_send >= .5:
                    await websocket.send_json(snapshot)
                    last_frame = snapshot.get('frame')
                    last_send = now
                try:
                    message = await asyncio.wait_for(websocket.receive_json(), timeout=.05)
                    try:
                        host = websocket.client.host if websocket.client else 'unknown'
                        engine.command(message, origin=f'browser-websocket:{host}')
                    except (KeyError, RuntimeError, TypeError, ValueError) as error:
                        await websocket.send_json({
                            'event': 'command_error',
                            'action': message.get('action'),
                            'message': str(error)})
                except asyncio.TimeoutError:
                    pass
        except WebSocketDisconnect:
            pass

    return app


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=('live-run', 'display-only', 'synthetic-hardware-loop'),
                        default='live-run')
    parser.add_argument('--source', choices=('auto', 'synthetic', 'v4l2', 'picamera2',
                                             'picamera', 'zwoasi', 'file'),
                        default='synthetic')
    parser.add_argument('--device', default='auto')
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--height', type=int, default=480)
    parser.add_argument('--fps', type=float, default=20)
    parser.add_argument('--threshold', type=int, default=160)
    parser.add_argument('--polarity', choices=('bright', 'dark'), default='bright')
    parser.add_argument('--jpeg-quality', type=int, default=65)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--allow-lan', action='store_true')
    parser.add_argument('--log-directory', default='vision-dashboard-logs')
    parser.add_argument('--hil-host', help='Enable guarded synthetic hardware-loop mode through this bridge host')
    parser.add_argument('--hil-route-target',
                        help=('Telescope address used to re-resolve this computer\'s current '
                              'Bridge address after DHCP/network changes'))
    parser.add_argument('--hil-port', type=int, default=2000)
    parser.add_argument('--hil-envelope-degrees', type=float, default=0)
    parser.add_argument('--hil-dispatch-rate-hz', type=float, default=4)
    parser.add_argument('--hil-feedback-timeout-seconds', type=float, default=10)
    parser.add_argument('--hil-display-span-degrees', type=float, default=5)
    return parser.parse_args()


def main():
    args = parse_args()
    if args.mode == 'synthetic-hardware-loop':
        if not args.hil_host:
            raise SystemExit('synthetic-hardware-loop mode requires --hil-host')
        args.source = 'synthetic'
        args.polarity = 'dark'
    elif args.mode == 'live-run':
        if not args.hil_host:
            raise SystemExit('live-run mode requires --hil-host')
        args.source = camera_source_for_device(args.device)
    if args.host not in ('127.0.0.1', 'localhost', '::1') and not args.allow_lan:
        raise SystemExit('Non-loopback binding requires --allow-lan; SSH tunneling is recommended')
    if not 1 <= args.jpeg_quality <= 95 or not 1 <= args.threshold <= 254:
        raise SystemExit('JPEG quality must be 1–95 and threshold 1–254')
    if not 0 <= args.hil_envelope_degrees <= 90:
        raise SystemExit('Hardware-loop envelope must be 0 (disabled)–90 degrees')
    if not 1 <= args.hil_dispatch_rate_hz <= 20:
        raise SystemExit('Hardware-loop dispatch rate must be 1–20 Hz')
    if not 3 <= args.hil_feedback_timeout_seconds <= 60:
        raise SystemExit('Hardware-loop feedback timeout must be 3–60 seconds')
    engine = VisionDashboardEngine(
        source=args.source, device=args.device, width=args.width, height=args.height,
        fps=args.fps, threshold=args.threshold, jpeg_quality=args.jpeg_quality,
        log_directory=args.log_directory, polarity=args.polarity,
        hil_host=args.hil_host, hil_port=args.hil_port,
        hil_route_target=args.hil_route_target,
        hil_envelope_degrees=args.hil_envelope_degrees,
        hil_dispatch_rate_hz=args.hil_dispatch_rate_hz,
        hil_feedback_timeout_seconds=args.hil_feedback_timeout_seconds,
        hil_display_span_degrees=args.hil_display_span_degrees,
        ui_mode=('live' if args.mode == 'live-run'
                 or args.source in ('v4l2', 'picamera2', 'zwoasi', 'file') else 'demo'))
    app = create_app(engine)
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, access_log=False,
                timeout_graceful_shutdown=3)


if __name__ == '__main__':
    main()
