"""HTTP endpoints, fixed view addresses, origin checks and the live WebSocket, with simulated straps."""
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import AioHTTPTestCase

from ecglive.hub import Hub
from ecglive.names import Names
from ecglive.settings import Settings
from ecglive.server import make_app


class ServerTest(AioHTTPTestCase):
    async def get_application(self):
        async def scan():
            return [{"name": "Polar H10 AAAA0001", "address": "A1", "rssi": -60}]
        self.tmp = tempfile.TemporaryDirectory()
        self.hub = Hub(Names(Path(self.tmp.name) / "names.json"), Settings(Path(self.tmp.name) / "settings.json"), scan_fn=scan)
        self.hub.add_sim(1)
        return make_app(self.hub)

    async def asyncTearDown(self):
        await super().asyncTearDown()
        self.tmp.cleanup()

    def json_headers(self):
        return {"Origin": str(self.client.make_url("")).rstrip("/"), "Content-Type": "application/json"}

    async def test_pages(self):
        for path in ("/", "/all/ecg", "/p1/bpm", "/P1/ecg+tacho+rmssd", "/1496B436/all", "/static/view.js", "/static/style.css"):
            r = await self.client.get(path)
            self.assertEqual(r.status, 200, path)
            if path.count("/") == 2 and not path.startswith("/static"):
                self.assertIn("view.js", await r.text())

    async def test_pages_and_assets_are_revalidated(self):
        # regression: /static had no Cache-Control, so after an update browsers kept showing the old control page
        for path in ("/", "/p1/bpm", "/static/control.js", "/static/common.js", "/static/style.css", "/static/i18n.json"):
            r = await self.client.get(path)
            self.assertEqual((r.status, r.headers.get("Cache-Control")), (200, "no-cache"), path)
            if path.startswith("/static"):
                self.assertIn("Etag", r.headers, path)                   # revalidation is cheap: 304 when unchanged

    async def test_who_alone_redirects_to_all(self):
        r = await self.client.get("/p1", allow_redirects=False)
        self.assertEqual((r.status, r.headers["Location"]), (302, "/p1/all"))

    async def test_bad_addresses(self):
        for path in ("/p1/ECG", "/p1/ecg/x", "/a b/ecg", "/" + "x" * 17 + "/ecg", "/static/../server.py"):
            r = await self.client.get(path)
            self.assertIn(r.status, (403, 404), path)

    async def test_straps_list(self):
        data = await (await self.client.get("/api/straps")).json()
        self.assertEqual(len(data), 1)
        self.assertTrue(data[0]["simulated"])
        self.assertEqual(data[0]["label"], "Simulation 1")

    async def test_foreign_origin_refused(self):
        r = await self.client.post("/api/scan", json={}, headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        r = await self.client.get("/ws", headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)

    async def test_post_needs_json(self):
        r = await self.client.post("/api/connect", data="address=A1&name=x")
        self.assertEqual(r.status, 415)

    async def test_connect_validation(self):
        for body in ('{"address": ""}', "[1]", "nope", '{"address": "A1", "name": 3}'):
            r = await self.client.post("/api/connect", data=body, headers={"Content-Type": "application/json"})
            self.assertEqual(r.status, 400, body)

    async def test_scan_connect_disconnect(self):
        r = await self.client.post("/api/scan", json={}, headers=self.json_headers())
        self.assertEqual((await r.json())["found"][0]["address"], "A1")
        r = await self.client.post("/api/disconnect", json={"address": "nope"})
        self.assertEqual(r.status, 404)
        r = await self.client.post("/api/disconnect", json={"address": "SIM-1"})
        self.assertEqual(r.status, 200)
        self.assertEqual(self.hub.straps, {})

    async def test_alias_api(self):
        r = await self.client.post("/api/alias", json={"id": "SIM1", "alias": "p1"})
        self.assertEqual(r.status, 200)
        self.assertEqual(self.hub.strap_list()[0]["alias"], "p1")
        r = await self.client.post("/api/alias", json={"id": "SIM1", "alias": "all"})
        self.assertEqual(r.status, 400)
        self.assertEqual(await r.json(), {"code": "alias_reserved", "params": {"alias": "all"}})
        r = await self.client.post("/api/alias", json={"id": "NOPE", "alias": "x"})
        self.assertEqual(r.status, 404)
        self.assertEqual((await r.json())["code"], "unknown_strap")
        r = await self.client.post("/api/alias", json={"id": "SIM1", "alias": ""})
        self.assertEqual(r.status, 200)
        self.assertIsNone(self.hub.strap_list()[0]["alias"])

    async def test_color_api(self):
        self.hub.add_sim(1)                                              # SIM1 (from the setup) has colour 0, SIM2 colour 1
        r = await self.client.post("/api/color", json={"id": "SIM1", "color": 5})
        self.assertEqual(r.status, 200)
        self.assertEqual({s["id"]: s["color"] for s in self.hub.strap_list()}, {"SIM1": 5, "SIM2": 1})
        r = await self.client.post("/api/color", json={"id": "SIM2", "color": 5})
        self.assertEqual({s["id"]: s["color"] for s in self.hub.strap_list()}, {"SIM1": 1, "SIM2": 5})
        for body, status in (({"id": "SIM1", "color": 16}, 400), ({"id": "NOPE", "color": 1}, 404), ({"color": 1}, 400)):
            r = await self.client.post("/api/color", json=body)
            self.assertEqual(r.status, status, body)

    async def test_settings_api(self):
        r = await self.client.post("/api/settings", json={"rmssd_window_s": 60})
        self.assertEqual((r.status, (await r.json())["rmssd_window_s"]), (200, 60))
        for body in ({"rmssd_window_s": 1}, {"rmssd_window_s": "60"}, {"x": 1}, {}):
            r = await self.client.post("/api/settings", json=body)
            self.assertEqual(r.status, 400, body)

    async def test_settings_api_auto_connect(self):
        async def nothing_found():                                       # the background scan must not start a real strap
            return []
        self.hub._scan_fn = nothing_found
        r = await self.client.post("/api/settings", json={"auto_connect": True})
        self.assertEqual((r.status, (await r.json())["auto_connect"]), (200, True))
        for body in ({"auto_connect": 1}, {"auto_connect": "true"}, {"auto_connect": False, "x": 1},
                     {"auto_connect": False, "rmssd_window_s": 1}):              # two at once: refused, nothing applied
            r = await self.client.post("/api/settings", json=body)
            self.assertEqual(r.status, 400, body)
        self.assertTrue(self.hub.settings.auto_connect)
        r = await self.client.post("/api/settings", json={"auto_connect": False})
        self.assertEqual(await r.json(), {"auto_connect": False, "rmssd_window_s": 30})

    async def test_bpm_websocket_per_strap(self):
        self.hub.set_alias("SIM1", "Robert")
        sim = self.hub.straps["SIM-1"]
        origin = {"Origin": self.json_headers()["Origin"]}
        async with self.client.ws_connect("/ws/robert/bpm", headers=origin) as by_alias, \
                self.client.ws_connect("/ws/sim1/bpm") as by_id, \
                self.client.ws_connect("/ws/all/bpm") as every, \
                self.client.ws_connect("/ws/nobody/bpm") as other:
            for ws in (by_alias, by_id, every):                              # first: the current value (none yet)
                self.assertEqual(await ws.receive_json(timeout=3), {"id": "Robert", "bpm": None})
            self.hub._send_bpm(sim, 72)                                      # what a beat sends (tested in test_hub)
            for ws in (by_alias, by_id, every):
                self.assertEqual(await ws.receive_json(timeout=3), {"id": "Robert", "bpm": 72})
            with self.assertRaises(TimeoutError):
                await other.receive_json(timeout=0.2)

    async def test_bpm_websocket_refusals(self):
        r = await self.client.get("/ws/p1/bpm", headers={"Origin": "http://evil.example"})
        self.assertEqual(r.status, 403)
        for path in ("/ws/a b/bpm", "/ws/p1/ecg", "/ws/" + "x" * 17 + "/bpm"):
            r = await self.client.get(path)
            self.assertEqual(r.status, 404, path)

    async def test_allowed_origin_reads_only_the_bpm_socket(self):
        deck = {"Origin": "http://localhost:8000"}                       # config.BPM_WS_ORIGINS: the slide deck
        async with self.client.ws_connect("/ws/sim1/bpm", headers=deck) as ws:
            self.assertEqual((await ws.receive_json(timeout=3))["id"], "SIM1")
        async with self.client.ws_connect("/ws/all/bpm", headers={"Origin": "http://127.0.0.1:8000"}) as ws:
            self.assertIn("bpm", await ws.receive_json(timeout=3))
        r = await self.client.get("/ws", headers=deck)                   # the full data stream: still refused
        self.assertEqual(r.status, 403)
        r = await self.client.post("/api/disconnect", json={"address": "SIM-1"}, headers=deck)   # control: still refused
        self.assertEqual(r.status, 403)
        self.assertIn("SIM-1", self.hub.straps)
        for other in ("http://localhost:8001", "http://evil.example", "null", "http://localhost:8000/"):
            r = await self.client.get("/ws/sim1/bpm", headers={"Origin": other})
            self.assertEqual(r.status, 403, other)

    async def test_forget_api(self):
        r = await self.client.post("/api/forget", json={"id": "NOPE"})
        self.assertEqual(r.status, 404)

    async def test_websocket_streams_sim_ecg(self):
        async with self.client.ws_connect("/ws", headers={"Origin": self.json_headers()["Origin"]}) as ws:
            types = []
            ecg = None
            while ecg is None:
                m = await ws.receive_json(timeout=3)
                types.append(m["type"])
                if m["type"] == "ecg":
                    ecg = m
            self.assertEqual(types[:4], ["config", "straps", "known", "scan"])
            self.assertEqual(ecg["id"], "SIM1")
            self.assertTrue(ecg["reset"])
            self.assertEqual(len(ecg["s"]), 73)


class OriginListTest(unittest.TestCase):
    def test_check_origins(self):
        from ecglive.server import check_origins
        self.assertEqual(check_origins(["http://localhost:9000", "https://deck.example"]),
                         {"http://localhost:9000", "https://deck.example"})
        for bad in ("localhost:9000", "http://localhost:9000/", "null", "http://x/deck", "", "ftp://x"):
            with self.assertRaises(ValueError, msg=bad):
                check_origins([bad])


if __name__ == "__main__":
    unittest.main()
