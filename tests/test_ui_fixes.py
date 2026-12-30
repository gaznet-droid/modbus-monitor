"""Gareth's UI fixes, 27 Dec 2026.

1. Epever System box: "Make same colors as the rest of them" / "Boost v & w in".
   Those three lines were the only lit figures dimmed (half opacity once the
   roughly ten-minute-old panel reading was over three minutes old). They now
   use the same lit colours as every other box: W in in the import blue,
   Boost and V panel in the near-white detail colour. The reading time stays
   under them, so the age is still shown.
2. Energy-flow Sankey: the circled left node said "Battery" and Gareth said
   "This needs to be 600w inverter". That node is the battery-fed part of the
   600 watt inverter only (what it drew from the battery beyond what the
   Epever and charger were putting in at the time, at 90 percent efficiency);
   the rest of its output is already in the solar and mains charger bands, so
   labelling the full 600 watt output there would count it twice. It stays
   marked as an estimate: the split and the efficiency are modelled, even
   though the 600 watt plug itself has its own energy counter.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

WEB = Path(__file__).parents[1] / "router" / "web"


class EpeverColours(unittest.TestCase):
    def test_no_epever_only_dimming(self):
        index = (WEB / "index.html").read_text()
        self.assertNotIn('data-old="true"', index)
        self.assertNotIn("dataset.old", index)
        # The lit colours the three lines now share with the rest.
        self.assertIn('.sys-plan [data-state="lit"] .sys-big { fill:var(--import-color); }', index)
        self.assertIn('.sys-plan [data-state="lit"] .sys-small { fill:#e2e8f0; }', index)


class Sankey600(unittest.TestCase):
    def test_label_footnote_and_detail_agree(self):
        index = (WEB / "index.html").read_text()
        self.assertIn("['battery','600 W inverter','battery']", index)
        self.assertNotIn("['battery','Battery','battery']", index)
        self.assertIn("The 275 watt panels and the battery-fed part of the 600 watt inverter are estimates.", index)
        self.assertIn("600 watt inverter '+flowWh(v)+' · est.: the battery-fed part only", index)
        self.assertIn("The 600 watt inverter band on the left is the battery-fed part only", index)
        # Still dashed and marked est. in the drawing.
        self.assertIn("n.id==='unmetered'||n.id==='battery'?' · est.':''", index)


@unittest.skipUnless(shutil.which("node"), "node not available")
class SankeyBalance(unittest.TestCase):
    def test_house_counts_600_once(self):
        index = (WEB / "index.html").read_text()
        consts = re.search(r"(const FLOW_EFF=.*?const FLOW_RIGHT=.*?;\n)", index, re.S)
        steps = re.search(r"(function flowSteps\(.*?\n\}\n)function flowCompute", index, re.S)
        compute = re.search(r"(function flowCompute\(.*?\n\}\n)(?://[^\n]*\n)?function flowWh", index, re.S)
        self.assertIsNotNone(consts and steps and compute, "flow code not found")
        script = consts.group(1) + steps.group(1) + compute.group(1) + """
const hist = w => ({bucket_ms:300000, start:0, end:3600000,
  points:Array.from({length:12},(_,i)=>[i*300000,w]), energy:{method:'estimate',wh:null}});
const meter = w => ({...hist(w), columns:['ts','a','b','c','power_w'], step_ms:300000,
  points:Array.from({length:12},(_,i)=>[i*300000,0,0,0,w])});
// One hour: 1000 W inverter 90 W out, 600 W inverter 90 W out, Garden 0,
// Shed meter 100 W. Case A: Epever putting in 0, so the whole 600 W input
// (90/0.9 = 100 W DC) is battery-fed. Case B: Epever putting in 50 W, so
// only 50 W DC of the 600 W input is battery-fed; the rest rides the solar
// bands. Either way House must be 180 Wh: each inverter counted once.
for (const [epW, wantBattery] of [[0,100],[50,50]]) {
  const d = {o1:hist(90), oG:hist(0), o6:hist(90), ch:hist(0), fr:hist(0),
             shed:meter(100), garage:meter(0), ep:{...hist(epW), step_ms:300000}};
  const r = flowCompute(d, {start:0, end:3600000});
  const node = {}; for (const [k,v] of Object.entries(r.flows)) {
    const [a,b] = k.split('>'); node[a]=(node[a]||0)+v; node[b]=(node[b]||0)+v; }
  if (Math.abs(node.battery - wantBattery) > 0.01)
    throw new Error('Epever '+epW+' W: battery node '+node.battery+' Wh, want '+wantBattery);
  if (Math.abs(node.house - 180) > 0.01)
    throw new Error('Epever '+epW+' W: house '+node.house+' Wh, want 180 (600 counted once)');
  if (Math.abs(r.parts.o6 - 90) > 0.01)
    throw new Error('600 watt part '+r.parts.o6+' Wh, want 90');
}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            result = subprocess.run(["node", path], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            os.unlink(path)


class FlowWh(unittest.TestCase):
    """Gareth, 27 Dec: "make readings wh not kwh" (flow scope built locally;
    larger surfaces left for his checkpoint). Whole Wh everywhere the flow
    shows a figure: summary, node labels, bands, tap detail and table all
    go through flowWh, and the empty state says Wh too."""

    def test_flow_figures_in_whole_wh(self):
        index = (WEB / "index.html").read_text()
        self.assertNotIn("flowKwh", index)
        self.assertIn('<strong id="flowIn">— Wh</strong>', index)
        self.assertIn('<strong id="flowHouse">— Wh</strong>', index)
        self.assertIn("$(id).textContent='— Wh'", index)
        # est. marking survives the unit change.
        self.assertIn("flowWh(node[n.id])+(n.id==='unmetered'||n.id==='battery'?' · est.':'')", index)

    @unittest.skipUnless(shutil.which("node"), "node not available")
    def test_flow_wh_rounding(self):
        index = (WEB / "index.html").read_text()
        fn = re.search(r"(function flowWh\(wh\)\{[^}]*\})", index)
        self.assertIsNotNone(fn, "flowWh not found")
        script = fn.group(1) + """
const cases = [[0,'0 Wh'],[4.4,'4 Wh'],[9.6,'10 Wh'],[850,'850 Wh'],[11090,'11,090 Wh']];
for (const [v,want] of cases)
  if (flowWh(v) !== want) throw new Error(v+' -> '+flowWh(v)+', want '+want);
"""
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script); path = f.name
        try:
            result = subprocess.run(["node", path], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()


class HouseEnergyWhTest(unittest.TestCase):
    """Gareth, 30 Dec: "Make it wh please" on the House Energy card."""

    def test_card_reads_whole_wh_grouped(self):
        page = (WEB / "index.html").read_text()
        self.assertIn('id="dcHouseBig">— Wh<', page)
        self.assertIn("const dHouseWh=", page)
        self.assertIn("toLocaleString('en-GB')+' Wh'", page)
        house = page[page.index("function renderHouse()"):page.index("function renderDash()")]
        self.assertNotIn("kWh", house)          # no kWh display left on the card
        self.assertNotIn("toFixed(2)", house)   # bars are whole Wh, not 1.50
        for field in ("today?.wh", "dHouseNum(d.wh,d.kwh)", "vs.deltaWh",
                      "week.averageWhPerDay", "prev.totalWh", "prev.averageWhPerDay",
                      "week.highestDay.wh", "today.importedWh"):
            self.assertIn(field, house)
