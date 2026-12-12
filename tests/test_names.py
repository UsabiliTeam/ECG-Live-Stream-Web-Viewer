"""Strap names: validation, uniqueness, persistence."""
import json
import tempfile
import unittest
from pathlib import Path

from ecglive.names import Names


class NamesTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = Path(self.dir.name) / "sub" / "names.json"

    def tearDown(self):
        self.dir.cleanup()

    def test_missing_file_is_empty(self):
        n = Names(self.path)
        self.assertIsNone(n.alias("X"))
        self.assertEqual(n.known(), [])

    def test_persist_and_reload(self):
        n = Names(self.path)
        n.remember("1496B436", "UUID-1", "Polar H10 1496B436")
        n.set_alias("1496B436", "P1")
        m = Names(self.path)
        self.assertEqual(m.alias("1496B436"), "P1")
        self.assertEqual(m.known(), [{"id": "1496B436", "alias": "P1", "address": "UUID-1", "name": "Polar H10 1496B436"}])

    def test_color(self):
        n = Names(self.path)
        self.assertIsNone(n.color("A"))
        n.set_color("A", 15)
        self.assertEqual(Names(self.path).color("A"), 15)
        for bad in (16, -1, 2.0, True):
            with self.assertRaises(ValueError):
                n.set_color("A", bad)

    def test_clear_alias(self):
        n = Names(self.path)
        n.set_alias("A", "P1")
        n.set_alias("A", "")
        self.assertIsNone(Names(self.path).alias("A"))

    def test_invalid_aliases(self):
        n = Names(self.path)
        for bad in ("p 1", "-p", "x" * 17, "all", "API", "ä", "p/1"):
            with self.assertRaises(ValueError, msg=bad):
                n.set_alias("A", bad)

    def test_unique_ignoring_case(self):
        n = Names(self.path)
        n.set_alias("A", "P1")
        with self.assertRaises(ValueError):
            n.set_alias("B", "p1")
        n.set_alias("A", "p1")                         # renaming itself is fine

    def test_alias_may_not_be_other_strap_id(self):
        n = Names(self.path)
        n.remember("1496B436", "U", "Polar H10 1496B436")
        with self.assertRaises(ValueError):
            n.set_alias("B", "1496b436")

    def test_known_only_with_address(self):
        n = Names(self.path)
        n.set_alias("SIM1", "demo")
        self.assertEqual(n.known(), [])

    def test_forget(self):
        n = Names(self.path)
        n.remember("A", "U", "N")
        n.forget("A")
        self.assertEqual(Names(self.path).known(), [])
        with self.assertRaises(KeyError):
            n.forget("A")

    def test_broken_file_fails_loudly(self):
        self.path.parent.mkdir(parents=True)
        for content in ("{not json", json.dumps({"x": 1}), json.dumps({"straps": []})):
            self.path.write_text(content)
            with self.assertRaises(ValueError):
                Names(self.path)


if __name__ == "__main__":
    unittest.main()
