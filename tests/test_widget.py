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
        self.assertEqual(out["days"][1], {"date": "2026-12-21", "kwh": None, "wh": None,
                                          "importedKwh": None, "importedWh": None})
        self.assertEqual((out["totalKwh"], out["daysCounted"], out["ts"]), (3.5, 2, NOW))  # original fields unchanged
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
        self.assertEqual([(wh, imported) for _, wh, imported in first], [(1300.0, 1000.0)] * 7)
        self.assertEqual(len(calls), 7)
        m.house_week(FakeStore(), FakePlugs(), NOW + 1000, finished)
        self.assertEqual(len(calls), 8)
        self.assertEqual([(wh, imported) for _, wh, imported in m.house_week(FakeStore(), None, NOW, {})],
                         [(None, 1000.0)] * 7)   # imported is known from the meter alone
        calls.clear()
        self.assertEqual(len(m.house_week(FakeStore(), FakePlugs(), NOW, {}, count=14)), 14)
        self.assertEqual(len(calls), 14)

    def test_comparisons_use_finished_days_and_yesterday_at_the_same_time(self):
        days = [("2026-12-%02d" % d, wh, 500.0) for d, wh in
                zip(range(17, 24), [2000.0, None, 1000.0, 3000.0, 1000.0, 2000.0, 5000.0])]
        previous = [("2026-12-%02d" % d, 1000.0, 400.0) for d in range(10, 17)]
        out = w.build_week(NOW, days, previous, yesterday_same_time_wh=4000.0)
        self.assertEqual(out["averageKwhPerDay"], 1.8)          # finished counted days only, not today
        self.assertEqual(out["averageDaysCounted"], 5)
        self.assertEqual(out["highestDay"], {"date": "2026-12-20", "kwh": 3.0, "wh": 3000})
        self.assertEqual(out["todayVsYesterday"], {"todayKwh": 5.0, "todayWh": 5000,
                                                   "yesterdayKwh": 4.0, "yesterdayWh": 4000,
                                                   "deltaKwh": 1.0, "deltaWh": 1000, "deltaPct": 25.0})
        self.assertEqual(out["previousWeek"], {"totalKwh": 7.0, "totalWh": 7000, "daysCounted": 7,
                                               "averageKwhPerDay": 1.0, "averageWhPerDay": 1000})
        self.assertEqual(out["days"][-1]["importedKwh"], 0.5)

    def test_wh_fields_carry_whole_wh_not_ten_wh_kwh_steps(self):
        # Gareth, 30 Dec: House energy in Wh. 945 Wh imported read 0.94 kWh on the card against
        # 945 Wh at the top; the Wh fields must carry the unrounded figure, kWh fields unchanged.
        days = [("2026-12-29", 1549.6, 900.0), ("2026-12-30", 1149.6, 945.0)]
        out = w.build_week(NOW, days, None, yesterday_same_time_wh=979.4)
        self.assertEqual(out["days"][-1]["importedWh"], 945)
        self.assertEqual(out["days"][-1]["importedKwh"], 0.94)   # original field, exact meaning
        self.assertEqual(out["days"][-1]["wh"], 1150)
        self.assertEqual(out["totalWh"], 2699)
        self.assertEqual(out["averageWhPerDay"], 1550)
        self.assertEqual(out["todayVsYesterday"]["deltaWh"], 170)
        self.assertEqual(out["highestDay"]["wh"], 1550)

    def test_previous_week_is_suppressed_without_five_counted_days_each(self):
        days = [("2026-12-%02d" % d, 1000.0, None) for d in range(17, 24)]
        sparse = [("2026-12-%02d" % d, wh, None) for d, wh in
                  zip(range(10, 17), [1000.0, None, None, 1000.0, None, 1000.0, 1000.0])]
        self.assertIsNone(w.build_week(NOW, days, sparse, 1000.0)["previousWeek"])
        sparse_now = [("2026-12-%02d" % d, wh, None) for d, wh in
                      zip(range(17, 24), [1000.0, None, None, None, 1000.0, 1000.0, 1000.0])]
        full = [("2026-12-%02d" % d, 1000.0, None) for d in range(10, 17)]
        self.assertIsNone(w.build_week(NOW, sparse_now, full, 1000.0)["previousWeek"])

    def test_today_vs_yesterday_unknowns_and_zero(self):
        days = [("2026-12-22", 1000.0, None), ("2026-12-23", 500.0, None)]
        out = w.build_week(NOW, days, None, yesterday_same_time_wh=0.0)
        self.assertEqual(out["todayVsYesterday"]["deltaKwh"], 0.5)
        self.assertIsNone(out["todayVsYesterday"]["deltaPct"])   # never divide by zero
        out = w.build_week(NOW, days, None, yesterday_same_time_wh=None)
        self.assertEqual(out["todayVsYesterday"], {"todayKwh": 0.5, "todayWh": 500,
                                                   "yesterdayKwh": None, "yesterdayWh": None,
                                                   "deltaKwh": None, "deltaWh": None, "deltaPct": None})

    def test_yesterday_same_time_is_uk_wall_clock(self):
        now = 1792926000000                                     # 25 Oct 2026, 11:00 UK, clocks went back
        start, end = m.yesterday_same_time_bounds(now)
        self.assertEqual((end - start) / 3600000, 11)           # yesterday 00:00 to 11:00, wall clock
        self.assertEqual(m.datetime.fromtimestamp(end / 1000, m.LONDON).hour, 11)
        just_after = int(m.datetime(2026, 12, 23, 0, 5, tzinfo=m.LONDON).timestamp() * 1000)
        start, end = m.yesterday_same_time_bounds(just_after)
        self.assertEqual((end - start) / 60000, 5)
        self.assertEqual(m.datetime.fromtimestamp(start / 1000, m.LONDON).day, 22)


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
