import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch

from tools import runtime_preflight


class RuntimePreflightTests(unittest.TestCase):
    def test_tracker_symbols_check_main_and_legacy_namespaces(self):
        class Legacy:
            TrackerMOSSE_create = object()

        class Cv2:
            legacy = Legacy()
            TrackerKCF_create = object()

        result = runtime_preflight.tracker_symbols(Cv2())
        self.assertTrue(result['KCF']['available'])
        self.assertEqual(result['KCF']['namespace'], 'cv2')
        self.assertTrue(result['MOSSE']['available'])
        self.assertEqual(result['MOSSE']['namespace'], 'cv2.legacy')
        self.assertFalse(result['CSRT']['available'])

    def test_missing_contrib_is_degraded_not_blocked(self):
        available = {'fastapi', 'uvicorn', 'websockets', 'psutil', 'numpy', 'cv2'}

        def fake_module(name):
            return {'available': name in available, 'version': None, 'error': None}

        fake_cv2 = type('Cv2', (), {name: object() for name in runtime_preflight.CV_FUNCTIONS})()
        with patch.object(runtime_preflight, 'module_report', side_effect=fake_module), \
                patch.object(runtime_preflight.importlib, 'import_module', return_value=fake_cv2), \
                patch.object(runtime_preflight, 'native_zwo_library',
                             return_value={'available': False, 'path_or_name': None}), \
                patch.object(runtime_preflight.platform, 'python_version', return_value='3.11.0'), \
                patch.object(runtime_preflight.sys, 'version_info', (3, 11, 0)):
            report = runtime_preflight.build_report()
        self.assertEqual(report['status'], 'degraded')
        self.assertTrue(report['capabilities']['dashboard_core_ready'])
        self.assertTrue(report['capabilities']['threshold_fallback_ready'])
        self.assertFalse(report['capabilities']['full_feature_tracker_ready'])

    def test_zwo_native_library_honors_service_environment_path(self):
        with tempfile.TemporaryDirectory() as directory:
            library = Path(directory) / 'libASICamera2.bin'
            library.write_bytes(b'test')
            with patch.dict(runtime_preflight.os.environ,
                            {'ZWO_ASI_LIB': str(library)}, clear=False):
                result = runtime_preflight.native_zwo_library()
        self.assertTrue(result['available'])
        self.assertEqual(result['path_or_name'], str(library))


if __name__ == '__main__':
    unittest.main()
