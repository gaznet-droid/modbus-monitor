"""Daylight today on the House energy card (Dad, 24 Dec 2026: sunrise to sunset).

Total daylight for the current UK date at the house, with sunrise/sunset clock
times, from the same sun maths and coordinates as the Solar page. The line is
worked out on the page from UK wall-clock minutes, so a phone outside UK time
still sees the house's daylight, and it rolls over with the UK date.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WEB = Path(__file__).parents[1] / "router" / "web"


class DaylightCard(unittest.TestCase):
    def test_line_sits_on_house_energy_card(self):
        index = (WEB / "index.html").read_text()
        card = re.search(r'id="dcHouse".*?</article>', index, re.S)
        self.assertIsNotNone(card, "House energy card not found")
        self.assertIn('id="dcHouseDaylight"', card.group(0))
        self.assertIn("$('dcHouseDaylight').textContent=daylightLine();", index)

    def test_coordinates_match_solar_page(self):
        solar = (WEB / "solar.html").read_text()
        index = (WEB / "index.html").read_text()
        coords = re.search(r"const LAT=([\d.]+), LON=(-?[\d.]+)", solar)
        self.assertIsNotNone(coords, "Solar page coordinates not found")
        self.assertIn(f"HOUSE_LAT={coords.group(1)},HOUSE_LON={coords.group(2)}", index)


@unittest.skipUnless(shutil.which("node"), "node not available")
class DaylightMaths(unittest.TestCase):
    def test_daylight_under_india_phone_time(self):
        index = (WEB / "index.html").read_text()
        helper = re.search(r"(const UK_TZ=.*?const ukParseInput=.*?;\n)", index, re.S)
        daylight = re.search(r"(const HOUSE_LAT=.*?^}\n)", index, re.S | re.M)
        self.assertIsNotNone(helper, "UK time helper not found in index.html")
        self.assertIsNotNone(daylight, "daylight maths not found in index.html")
        script = helper.group(1) + daylight.group(1) + """
const cases = [
  // [moment, the daylight line for its UK date]
  [Date.UTC(2026, 11, 24, 12, 0), 'Daylight today 7h 41m · sunrise 08:20 · sunset 16:01'],
  [Date.UTC(2026, 5, 21, 12, 0), 'Daylight today 16h 49m · sunrise 04:47 · sunset 21:36'],
  // 23:30 UTC on 21 June is already 22 June in the UK (BST): the UK date rules.
  [Date.UTC(2026, 5, 21, 23, 30), daylightLine(Date.UTC(2026, 5, 22, 12, 0))],
];
for (const [moment, want] of cases) {
  const got = daylightLine(moment);
  if (got !== want) throw new Error(new Date(moment).toISOString() + ' -> ' + got + ' (want ' + want + ')');
}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            env = {**os.environ, "TZ": "Asia/Kolkata"}
            result = subprocess.run(["node", path], capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
