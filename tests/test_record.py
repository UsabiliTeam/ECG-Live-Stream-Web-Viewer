"""The recorder against a real server with a simulated strap: header line, message filters, no overwriting, bad input."""
import io
import json
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import AioHTTPTestCase

from ecglive.hub import Hub
from ecglive.names import Names
from ecglive.record import Recorder, record
from ecglive.server import make_app
from ecglive.settings import Settings


class RecordTest(AioHTTPTestCase):
    async def get_application(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.hub = Hub(Names(Path(self.tmp.name) / "names.json"), Settings(Path(self.tmp.name) / "settings.json"))
        self.hub.add_sim(1)
        return make_app(self.hub)

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.tmp.cleanup()

    def url(self):
        return str(self.client.make_url("/ws")).replace("http://", "ws://")

    async def test_records_header_and_filtered_messages(self):
        out = Path(self.tmp.name) / "sub" / "rec.jsonl"
        counts = await record(self.url(), out, seconds=1.5, types=["straps", "ecg"])
        lines = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual(lines[0]["type"], "recording")
        self.assertEqual(lines[0]["types"], ["ecg", "straps"])
        self.assertEqual({m["type"] for m in lines[1:]}, {"straps", "ecg"})
        self.assertGreater(counts["ecg"], 0)
        self.assertEqual(sum(counts.values()), len(lines) - 1)
        self.assertTrue(all("_t" in m for m in lines[1:]))
        ecg = [m for m in lines if m["type"] == "ecg"]
        self.assertTrue(all("t" in m and m["fs"] == 130 for m in ecg))

    async def test_never_overwrites(self):
        out = Path(self.tmp.name) / "rec.jsonl"
        out.write_text("earlier\n")
        with self.assertRaises(FileExistsError):
            await record(self.url(), out, seconds=0.5)
        self.assertEqual(out.read_text(), "earlier\n")

    async def test_bad_input_fails_loudly(self):
        out = Path(self.tmp.name) / "x.jsonl"
        for kw in ({"types": ["ecgg"]}, {"seconds": 0}):
            with self.assertRaises(ValueError):
                await record(self.url(), out, **kw)
        with self.assertRaises(ValueError):
            await record("http://localhost:1/ws", out, seconds=1)
        self.assertFalse(out.exists())


class RecorderFilterTest(unittest.TestCase):
    def test_who_by_name_or_id_keeps_context(self):
        f = io.StringIO()
        r = Recorder(f, who=["P1"])
        r.add({"type": "straps", "straps": [{"id": "AAAA0001", "alias": "p1"}, {"id": "BBBB0002", "alias": None}]}, 1.0)
        r.add({"type": "ecg", "id": "AAAA0001"}, 2.0)
        r.add({"type": "ecg", "id": "BBBB0002"}, 3.0)
        r.add({"type": "config"}, 4.0)
        kept = [json.loads(x) for x in f.getvalue().splitlines()]
        self.assertEqual([(m["type"], m.get("id")) for m in kept], [("straps", None), ("ecg", "AAAA0001"), ("config", None)])
        r2 = Recorder(io.StringIO(), who=["bbbb0002"])
        self.assertTrue(r2.keep({"type": "acc", "id": "BBBB0002"}))


if __name__ == "__main__":
    unittest.main()
