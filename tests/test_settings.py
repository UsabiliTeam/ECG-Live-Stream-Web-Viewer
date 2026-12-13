"""Server-wide settings file."""
import json
import tempfile
import unittest
from pathlib import Path

from ecglive import config
from ecglive.settings import Settings


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "settings.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_defaults_and_persistence(self):
        s = Settings(self.path)
        self.assertEqual(s.rmssd_window_s, config.RMSSD_WINDOW_S)
        self.assertFalse(s.auto_connect)
        s.set_rmssd_window(60)
        self.assertEqual(Settings(self.path).as_dict(), {"rmssd_window_s": 60.0, "auto_connect": False})
        s.set_auto_connect(True)
        self.assertEqual(Settings(self.path).as_dict(), {"rmssd_window_s": 60.0, "auto_connect": True})

    def test_older_file_without_auto_connect_loads(self):
        self.path.write_text(json.dumps({"rmssd_window_s": 45}))
        self.assertEqual(Settings(self.path).as_dict(), {"rmssd_window_s": 45.0, "auto_connect": False})

    def test_auto_connect_must_be_a_bool(self):
        s = Settings(self.path)
        for bad in (1, 0, "true", None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                s.set_auto_connect(bad)
        self.assertFalse(s.auto_connect)

    def test_invalid_values(self):
        s = Settings(self.path)
        for bad in (config.RMSSD_WINDOW_MIN_S - 1, config.RMSSD_WINDOW_MAX_S + 1, "30", None, True, float("nan")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                s.set_rmssd_window(bad)
        self.assertEqual(s.rmssd_window_s, config.RMSSD_WINDOW_S)

    def test_broken_file_fails_loudly(self):
        for content in ("{nope", "[]", json.dumps({"rmssd_window_s": 9999}), json.dumps({"auto_connect": "yes"})):
            self.path.write_text(content)
            with self.assertRaises(ValueError):
                Settings(self.path)


if __name__ == "__main__":
    unittest.main()
