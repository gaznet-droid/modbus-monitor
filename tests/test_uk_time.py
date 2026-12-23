"""Dad's rule (23 Dec 2026): every ModPi time shown or typed is UK time
(Europe/London), whatever timezone the phone or browser is in. He is in India
while the kit is in the UK, so a label that follows the phone is simply wrong.

These tests audit the web pages for phone-time formatting and run the UK
wall-clock conversion helper under a non-UK device timezone.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WEB = Path(__file__).parents[1] / "router" / "web"
# Vendored libraries are not ours to pin; they format nothing for display here.
VENDORED = {"chart.umd.min.js", "three.module.min.js", "three-orbit.js"}
PAGES = sorted(p for p in list(WEB.glob("*.html")) + list(WEB.glob("*.js"))
               if p.name not in VENDORED)


class PhoneTimeAudit(unittest.TestCase):
    def test_no_phone_local_date_getters(self):
        # Local getters read the device timezone. getUTC* is fine (solar maths),
        # and ukParts reads UK fields through Intl instead.
        banned = re.compile(r"\.(getHours|getMinutes|getSeconds|getDate|getDay|"
                            r"getMonth|getFullYear|getTimezoneOffset)\(")
        for page in PAGES:
            for number, line in enumerate(page.read_text().splitlines(), 1):
                self.assertIsNone(banned.search(line),
                                  f"{page.name}:{number} uses phone time: {line.strip()}")

    def test_every_date_format_is_pinned(self):
        # A toLocale* call on a Date must name its timezone (Europe/London, or
        # UTC for labelling a server-supplied UK calendar date). Number
        # formatting has no Date on the line and is left alone.
        for page in PAGES:
            for number, line in enumerate(page.read_text().splitlines(), 1):
                if "toLocaleDateString" in line or "toLocaleTimeString" in line:
                    self.assertIn("timeZone", line,
                                  f"{page.name}:{number} unpinned: {line.strip()}")
                if "new Date" in line and "toLocaleString" in line:
                    self.assertIn("timeZone", line,
                                  f"{page.name}:{number} unpinned: {line.strip()}")

    def test_custom_range_is_uk_time(self):
        for name in ("index.html", "monitor.js"):
            text = (WEB / name).read_text()
            self.assertNotIn("Your local time", text)
            self.assertIn("ukParseInput($('dateFrom').value)", text)
            self.assertIn("ukParseInput($('dateTo').value)", text)
        self.assertIn("UK time (Europe/London), wherever you are",
                      (WEB / "index.html").read_text())


@unittest.skipUnless(shutil.which("node"), "node not available")
class UkWallClockConversion(unittest.TestCase):
    def test_conversion_under_india_phone_time(self):
        index = (WEB / "index.html").read_text()
        helper = re.search(r"(const UK_TZ=.*?const ukParseInput=.*?;\n)", index, re.S)
        self.assertIsNotNone(helper, "UK time helper not found in index.html")
        script = helper.group(1) + """
const cases = [
  // [typed UK wall time, the moment it means in UTC]
  ['2026-12-23T16:00', Date.UTC(2026, 11, 23, 16, 0)],  // winter: GMT
  ['2026-07-01T12:00', Date.UTC(2026, 6, 1, 11, 0)],    // summer: BST
  ['2026-03-29T00:30', Date.UTC(2026, 2, 29, 0, 30)],   // spring, before the gap
  ['2026-03-29T01:30', Date.UTC(2026, 2, 29, 1, 30)],   // skipped hour shifts to 02:30 BST
  ['2026-03-29T02:30', Date.UTC(2026, 2, 29, 1, 30)],   // spring, after the gap
  ['2026-10-25T01:30', Date.UTC(2026, 9, 25, 0, 30)],   // repeated hour: first, BST
  ['2026-10-25T02:30', Date.UTC(2026, 9, 25, 2, 30)],   // autumn, after the repeat
];
for (const [typed, want] of cases) {
  const got = ukParseInput(typed);
  if (got !== want) throw new Error(typed + ' -> ' + new Date(got).toISOString());
}
if (!Number.isNaN(ukParseInput(''))) throw new Error('empty input must be NaN');
if (ukInputValue(Date.UTC(2026, 11, 23, 16, 5)) !== '2026-12-23T16:05') throw new Error('winter input value');
if (ukInputValue(Date.UTC(2026, 6, 1, 11, 5)) !== '2026-07-01T12:05') throw new Error('summer input value');
if (ukFmt(Date.UTC(2026, 11, 23, 16, 5), {hour: '2-digit', minute: '2-digit'}) !== '16:05') throw new Error('UK label');
if (ukParts(Date.UTC(2026, 11, 23, 16, 5)).hour !== 16) throw new Error('UK hour');
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as handle:
            handle.write(script)
            path = handle.name
        try:
            # The phone is in India; nothing may follow it.
            env = {**os.environ, "TZ": "Asia/Kolkata"}
            result = subprocess.run(["node", path], env=env,
                                    capture_output=True, text=True, timeout=30)
        finally:
            os.unlink(path)
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
