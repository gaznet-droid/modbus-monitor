"""Gareth, 28 Dec 2026: full 600 W inverter in Generation total + UK time label.

He chose the full output knowing some was already counted at the panels and
some may come from the mains-charged battery, so the card must say so and
must not claim pure generation. A missing 600 W figure makes the total
unavailable, never zero. Display times were already Europe/London; they now
say "UK time" so Dad in India can tell at a glance.
"""
import unittest
from pathlib import Path

WEB = Path(__file__).parents[1] / "router" / "web"


class Generation600(unittest.TestCase):
    def setUp(self):
        self.index = (WEB / "index.html").read_text()

    def test_600_is_a_generation_part(self):
        self.assertIn("inv600:['600 W inverter','#f97316']", self.index)
        self.assertIn("...(v.ids.includes('inv600')?['inv600']:[])", self.index)
        self.assertIn("['shed','garage','combo','inv600']", self.index)
        self.assertIn("plug('inverter-600')", self.index)
        self.assertIn("history.inv600=inv600", self.index)
        # Line total adds it; missing 600 W reading breaks the line, not zero.
        self.assertIn("const gardenAt=plugAt('combo'),inv600At=plugAt('inv600');", self.index)
        self.assertIn("Number.isFinite(iy)?p.y+gy+dy+iy:null", self.index)
        # Headline total needs every part finite (existing rule, now incl. 600).
        self.assertIn("used.every(e=>Number.isFinite(e?.estimated_kwh))", self.index)

    def test_honest_labelling(self):
        self.assertIn("Estimated · includes full 600 W inverter supply", self.index)
        self.assertIn("All solar + 600 W inverter power", self.index)
        self.assertIn("label:'All solar + 600 W inverter'", self.index)
        self.assertIn("not pure generation", self.index)
        self.assertIn("already counted when the panels generated it", self.index)
        self.assertIn("may come from the mains-charged battery", self.index)
        self.assertNotIn("heading').textContent=single()?'All solar power'", self.index)

    def test_uk_time_labels(self):
        self.assertIn("'Latest reading '+homeTime(Math.max(...seen))+' UK time'", self.index)
        self.assertIn("'at '+homeTime(epever.observed_at)+' UK time'", self.index)
        self.assertIn("+' UK time. Graphs show '", self.index)
        # Pinning itself unchanged.
        self.assertIn("const UK_TZ='Europe/London';", self.index)


if __name__ == "__main__":
    unittest.main()
