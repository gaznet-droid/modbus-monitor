import importlib.util
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROUTER = Path(__file__).parents[1] / "router"
spec = importlib.util.spec_from_file_location("monitor", ROUTER / "monitor.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
import widget as w

NOW = 1_800_000_000_000


def plug(slug, power, stale=False, online=True):
    return {"id": slug, "ts": NOW - 5000, "power_w": power, "stale": stale, "online": online}


def plugs(a=300.0, b=200.0, c=100.0, **kw):
    return {"devices": [plug("inverter-1000", a, **kw), plug("garage-inverter", b), plug("inverter-600", c)]}


LIVE = {"latest": {"ts": NOW - 3000, "value": 450.0}, "stale": False}
EPEVER = {"stale": False, "observed_at": NOW - 60000,
          "values": {"batt_v": 25.4, "soc": 81.0, "batt_a": 10.0, "pv_w": 260.0}}
WH = {"inverter-1000": 1500.0, "garage-inverter": 700.0, "inverter-600": 300.0}


class WidgetBuildTests(unittest.TestCase):
    def test_full_summary(self):
        out = w.build(NOW, LIVE, plugs(), EPEVER, WH, 3200.0, 1100.0)
        self.assertEqual(out["solarW"], 600.0)
        self.assertEqual(out["gridW"], 450.0)
        self.assertEqual(out["loadW"], 1050.0)
        self.assertEqual(out["chargingW"], 260.0)
        self.assertEqual((out["batteryV"], out["batteryPct"], out["batteryW"]), (25.4, 81.0, 254.0))
        self.assertEqual(out["todayKwh"], {"generated": 2.5, "imported": 3.2, "exported": 1.1})
        self.assertEqual(out["ts"], NOW - 3000)

    def test_solar_is_null_unless_all_three_inverters_are_live(self):
        for kw in ({"stale": True}, {"online": False}):
            out = w.build(NOW, LIVE, plugs(**kw), EPEVER, WH, 0.0, 0.0)
            self.assertIsNone(out["solarW"])
            self.assertIsNone(out["loadW"])
            self.assertEqual(out["gridW"], 450.0)

    def test_old_readings_are_null_not_shown_as_live(self):
        old = dict(LIVE, stale=True)
        out = w.build(NOW, old, plugs(), dict(EPEVER, stale=True), WH, None, None)
        self.assertIsNone(out["gridW"])
        self.assertIsNone(out["batteryV"])
        self.assertEqual(out["solarW"], 600.0)
        self.assertEqual(out["todayKwh"]["imported"], None)

    def test_nothing_live_gives_none(self):
        self.assertIsNone(w.build(NOW, None, None, None, {}, None, None))

    def test_missing_inverter_energy_leaves_generated_null(self):
        out = w.build(NOW, LIVE, plugs(), EPEVER, dict(WH, **{"inverter-600": None}), 0.0, 0.0)
        self.assertIsNone(out["todayKwh"]["generated"])

    def test_export_is_negative_grid(self):
        out = w.build(NOW, {"latest": {"ts": NOW, "value": -200.0}, "stale": False}, plugs(), EPEVER, WH, 0.0, 0.0)
        self.assertEqual(out["gridW"], -200.0)
        self.assertEqual(out["loadW"], 400.0)


def meter(imp, exp, covered):
    return {"import_wh": imp, "export_wh": exp, "coverage_s": covered}


class WidgetWeekTests(unittest.TestCase):
    def test_house_is_import_less_export_plus_inverters(self):
        self.assertEqual(w.house_wh(meter(3000.0, 500.0, 86400), 86400, [400.0, 200.0, 0.0]), 3100.0)
        self.assertEqual(w.house_wh(meter(0.0, 500.0, 86400), 86400, [100.0, 0.0, 0.0]), 0.0)

    def test_a_day_with_gaps_or_an_unknown_inverter_is_null(self):
        self.assertIsNone(w.house_wh(meter(3000.0, 0.0, 70000), 86400, [0.0, 0.0, 0.0]))
        self.assertIsNone(w.house_wh(meter(3000.0, 0.0, 86400), 86400, [0.0, None, 0.0]))
        self.assertIsNone(w.house_wh(meter(0.0, 0.0, 0.0), 60, [0.0, 0.0, 0.0]))
        self.assertIsNotNone(w.house_wh(meter(10.0, 0.0, 100), 300, [0.0, 0.0, 0.0]))   # just after midnight

    def test_total_leaves_unknown_days_out_and_says_so(self):
        out = w.build_week(NOW, [("2026-12-20", 1500.0), ("2026-12-21", None), ("2026-12-22", 2000.0)])
        self.assertEqual((out["totalKwh"], out["daysCounted"]), (3.5, 2))
        self.assertEqual(out["days"][1], {"date": "2026-12-21", "kwh": None})
        self.assertIsNone(w.build_week(NOW, [("2026-12-21", None)]))

    def test_seven_uk_days_across_the_clock_change(self):
        now = 1792926000000                                     # 25 Oct 2026, 11:00 UK, clocks went back
        days = m.week_days(now)
        self.assertEqual([d for d, _, _ in days], ["2026-10-%d" % d for d in range(19, 26)])
        self.assertEqual(days[-1][2], now)
        self.assertEqual((now - days[-1][1]) / 3600000, 12)     # midnight to 11:00 is 12 hours that day
        self.assertTrue(all((b - a) == 86400000 for _, a, b in days[:-1]))

    def test_finished_days_are_added_up_once(self):
        calls = []

        class FakeStore:
            def energy(self, start, end):
                calls.append(start)
                return meter(1000.0, 0.0, (end - start) / 1000)

        class FakePlugs:
            def day_energy(self, slug, start, end):
                return 100.0

        finished = {}
        first = m.house_week(FakeStore(), FakePlugs(), NOW, finished)
        self.assertEqual([wh for _, wh in first], [1300.0] * 7)
        self.assertEqual(len(calls), 7)
        m.house_week(FakeStore(), FakePlugs(), NOW + 1000, finished)
        self.assertEqual(len(calls), 8)
        self.assertEqual([wh for _, wh in m.house_week(FakeStore(), None, NOW, {})], [None] * 7)


class FakeAuth:
    def enabled(self):
        return True

    def session(self, cookie):
        return None


class WidgetHttpTests(unittest.TestCase):
    def test_public_with_login_on_and_nothing_else_opens(self):
        with tempfile.TemporaryDirectory() as folder:
            store = m.Store(str(Path(folder) / "t.db"))
            store.add(int(time.time() * 1000), 321.0)
            server = m.WebServer(("127.0.0.1", 0), m.handler(store, ROUTER / "web", auth=FakeAuth()))
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            base = "http://127.0.0.1:%d" % server.server_address[1]
            try:
                with urllib.request.urlopen(base + "/api/widget") as response:
                    data = json.load(response)
                self.assertEqual(data["gridW"], 321.0)
                self.assertEqual(set(data), {"ts", "solarW", "chargingW", "gridW", "loadW", "batteryV",
                                             "batteryPct", "batteryW", "todayKwh"})
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/api/widget/week")
                self.assertEqual(error.exception.code, 503)       # open, but no plug readings here
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/api/widget/week?x=1")
                self.assertEqual(error.exception.code, 400)
                for path in ("/api/live", "/api/history?window=1h", "/api/ewelink/latest", "/api/epever/latest"):
                    with self.assertRaises(urllib.error.HTTPError) as error:
                        urllib.request.urlopen(base + path)
                    self.assertEqual(error.exception.code, 401, path)
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(base + "/api/widget?x=1")
                self.assertEqual(error.exception.code, 400)
                request = urllib.request.Request(base + "/api/widget", data=b"{}", method="POST")
                with self.assertRaises(urllib.error.HTTPError) as error:
                    urllib.request.urlopen(request)
                self.assertNotEqual(error.exception.code, 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join()


if __name__ == "__main__":
    unittest.main()
