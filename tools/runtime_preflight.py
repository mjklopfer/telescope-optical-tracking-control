#!/usr/bin/env python3
"""Report runtime capabilities before starting the optical dashboard.

The checker is intentionally Python 3.7 compatible so the verified Buster
deployment can describe its degraded feature-tracker capability instead of
failing before the dashboard starts.
"""
import argparse
import ctypes.util
import importlib
import importlib.util
import json
import os
import platform
import sys
import time
from pathlib import Path


CORE_MODULES = ('fastapi', 'uvicorn', 'websockets', 'psutil')
VISION_MODULES = ('numpy', 'cv2')
CV_FUNCTIONS = ('VideoCapture', 'cvtColor', 'threshold', 'findContours',
                'imencode', 'matchTemplate', 'minMaxLoc', 'Laplacian')
TRACKERS = ('KCF', 'MOSSE', 'CSRT')


def module_report(name):
    available = importlib.util.find_spec(name) is not None
    version = None
    error = None
    if available:
        try:
            module = importlib.import_module(name)
            version = getattr(module, '__version__', None)
        except Exception as exc:  # Importability is a runtime capability.
            available = False
            error = str(exc)
    return {'available': available, 'version': version, 'error': error}


def tracker_symbols(cv2_module):
    result = {}
    legacy = getattr(cv2_module, 'legacy', None)
    for tracker in TRACKERS:
        symbol = 'Tracker%s_create' % tracker
        namespace = ('cv2' if hasattr(cv2_module, symbol) else
                     'cv2.legacy' if legacy is not None and hasattr(legacy, symbol)
                     else None)
        result[tracker] = {'available': namespace is not None,
                           'symbol': symbol, 'namespace': namespace}
    return result


def native_zwo_library():
    candidates = [
        os.environ.get('ZWO_ASI_LIB'),
        os.environ.get('ASI_CAMERA2_LIB'),
        ctypes.util.find_library('ASICamera2'),
        '/usr/local/lib/libASICamera2.so',
        '/usr/lib/libASICamera2.so',
        '/usr/lib/arm-linux-gnueabihf/libASICamera2.so',
        '/usr/lib/aarch64-linux-gnu/libASICamera2.so',
    ]
    found = next((item for item in candidates
                  if item and (not os.path.isabs(item) or os.path.isfile(item))), None)
    return {'available': found is not None, 'path_or_name': found}


def build_report():
    modules = {name: module_report(name)
               for name in CORE_MODULES + VISION_MODULES +
               ('zwoasi', 'picamera2', 'picamera')}
    cv_functions = {}
    trackers = {name: {'available': False, 'symbol': 'Tracker%s_create' % name,
                       'namespace': None} for name in TRACKERS}
    if modules['cv2']['available']:
        cv2_module = importlib.import_module('cv2')
        cv_functions = {name: hasattr(cv2_module, name) for name in CV_FUNCTIONS}
        trackers = tracker_symbols(cv2_module)
    core_ready = all(modules[name]['available'] for name in CORE_MODULES)
    vision_ready = (all(modules[name]['available'] for name in VISION_MODULES)
                    and all(cv_functions.get(name, False) for name in CV_FUNCTIONS))
    feature_ready = any(item['available'] for item in trackers.values())
    camera_backends = {
        'zwo_sdk': modules['zwoasi']['available'] and native_zwo_library()['available'],
        'picamera2': modules['picamera2']['available'],
        'legacy_picamera': modules['picamera']['available'],
        'v4l2_devices': sorted(str(path) for path in Path('/dev').glob('video*')),
    }
    issues = []
    if not core_ready:
        issues.append('Required dashboard Python modules are missing.')
    if not vision_ready:
        issues.append('Required NumPy/OpenCV vision functions are missing.')
    if not feature_ready:
        issues.append('OpenCV-contrib KCF/MOSSE/CSRT trackers are unavailable; built-in Template or automatic threshold fallback remains available.')
    supported_python = sys.version_info >= (3, 10)
    if not supported_python:
        issues.append('Python is below the supported 3.10 minimum; this is a legacy compatibility deployment.')
    status = ('blocked' if not core_ready or not vision_ready else
              'degraded' if not feature_ready or not supported_python else 'ready')
    zwo_native = native_zwo_library()
    return {
        'schema_version': 1,
        'generated_epoch_s': time.time(),
        'status': status,
        'python': {'version': platform.python_version(),
                   'executable': sys.executable,
                   'supported': supported_python},
        'platform': platform.platform(),
        'modules': modules,
        'opencv_functions': cv_functions,
        'feature_trackers': trackers,
        'capabilities': {
            'dashboard_core_ready': core_ready,
            'vision_core_ready': vision_ready,
            'full_feature_tracker_ready': feature_ready,
            'threshold_fallback_ready': vision_ready,
            'camera_backends': camera_backends,
        },
        'zwo_native_library': zwo_native,
        'issues': issues,
        'manifest': 'runtime-requirements.json',
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--json', action='store_true', help='Print JSON report.')
    parser.add_argument('--output', help='Also write the JSON report to this path.')
    parser.add_argument('--require-feature-tracker', action='store_true',
                        help='Exit nonzero unless KCF, MOSSE or CSRT is available.')
    args = parser.parse_args(argv)
    report = build_report()
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered + '\n', encoding='utf-8')
    if args.json:
        print(rendered)
    else:
        print('Runtime status: %s' % report['status'].upper())
        for issue in report['issues']:
            print('- %s' % issue)
    if report['status'] == 'blocked':
        return 2
    if args.require_feature_tracker and not report['capabilities']['full_feature_tracker_ready']:
        return 3
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
