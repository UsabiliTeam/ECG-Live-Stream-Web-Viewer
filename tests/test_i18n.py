"""The texts in web/i18n.json against the code: every language has the same keys and placeholders, and every key the pages or the
server use exists. A missing text would make a page throw (i18n.js t() fails loudly), so this is checked here, not in the browser."""
import json
import re
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent / "ecglive"
WEB = PKG / "web"
TEXTS = json.loads((WEB / "i18n.json").read_text(encoding="utf-8"))
JS = {p.name: p.read_text(encoding="utf-8") for p in WEB.glob("*.js")}
HTML = {p.name: p.read_text(encoding="utf-8") for p in WEB.glob("*.html")}


def placeholders(text):
    return set(re.findall(r"\{(\w+)\}", text))


def js_list(source, name):
    m = re.search(rf"const {name} = \[([^\]]*)\]", source)
    assert m, name
    return re.findall(r'"(\w+)"', m.group(1))


class TextsTest(unittest.TestCase):
    def test_languages_match(self):
        self.assertEqual(set(TEXTS), {"de", "en"})
        self.assertEqual(set(TEXTS["de"]), set(TEXTS["en"]))
        for key in TEXTS["de"]:
            self.assertEqual(placeholders(TEXTS["de"][key]), placeholders(TEXTS["en"][key]), key)
            for lang in TEXTS:
                self.assertTrue(TEXTS[lang][key].strip(), (lang, key))

    def used_keys(self):
        keys = set()
        for src in JS.values():
            keys |= set(re.findall(r'\bt\("([\w.]+)"', src))                              # t("key", ...)
            keys |= {f"problem.{c}" for c in re.findall(r'problemText\(\{ code: "(\w+)"', src)}
            for a, b in re.findall(r'\bt\([\w.]+ \? "([\w.]+)" : "([\w.]+)"', src):       # t(cond ? "a" : "b")
                keys |= {a, b}
        for src in HTML.values():
            keys |= set(re.findall(r'data-i18n(?:-[\w-]+)?="([\w.]+)"', src))
        views = JS["view.js"]
        keys |= {f"panel.{p}" for p in js_list(views, "PANEL_NAMES")}
        keys |= {f"window.{w}" for w in re.findall(r"(\w+): \[\d+, \d+, \d+\]", views)}     # WINDOWS entries
        keys |= {f"state.{s}" for s in js_list(JS["common.js"], "STATES")}
        m = re.search(r"const RESP_STATE = \{(.*?)\n\};", views, re.S)                 # breathing state -> [short, long] keys
        assert m, "RESP_STATE"
        keys |= set(re.findall(r'"([\w.]+)"', m.group(1)))
        for src in (p.read_text(encoding="utf-8") for p in PKG.glob("*.py")):
            keys |= {f"problem.{c}" for c in re.findall(r'Problem\(\s*"(\w+)"', src)}
        return keys

    def test_every_used_key_has_a_text(self):
        used = self.used_keys()
        self.assertGreater(len(used), 100)                      # the scan itself works
        self.assertEqual(used - set(TEXTS["de"]), set())

    def test_conditional_keys_are_seen(self):
        # t(cond ? "a" : "b") forms must be found by the scan above; spot-check a few known ones
        used = self.used_keys()
        for key in ("control.serverUp", "control.serverDown", "ecg.captionPeaks", "ecg.caption", "window.rmssd",
                    "state.noData", "resp.wait", "resp.state.none", "problem.network", "problem.bluetooth_denied", "problem.unknown_strap"):
            self.assertIn(key, used)

    def test_no_unused_texts(self):
        self.assertEqual(set(TEXTS["de"]) - self.used_keys(), set())


if __name__ == "__main__":
    unittest.main()
