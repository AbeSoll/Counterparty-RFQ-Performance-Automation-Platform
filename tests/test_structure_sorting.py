import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestStructureSorting(unittest.TestCase):
    def test_pairwise_quantity_groups_sort_and_keep_presets_concise(self):
        script = r'''
const assert=require('assert'), sorting=require(process.argv[1]);
const terms=(tenor,qty,strikes)=>({tenor,monthly_quantities_bbl:[qty],delivery_months:['2027-01'],strikes,show_schedule:false,quote_basis:'monthly',settlement_convention:'ICE'});
const input=[terms("CAL'27",'500000','79/69'),terms("Q1'27",'500000','87/77'),terms("CAL'27",'25000','72/62'),terms("CAL'27",'500000','72/65')];
const snapshot=JSON.stringify(input), groups=sorting.groupPairwiseEvidenceDetails(input);
assert.equal(JSON.stringify(input),snapshot);
assert.equal(groups.length,3);
assert.equal(groups[0].heading,"Q1'27");
assert.equal(groups[1].quantity,'25,000 bbl/month');
assert.equal(groups[2].quantity,'500,000 bbl/month');
assert.deepEqual(groups[2].details,['72/65','79/69']);
assert(!groups[2].heading.includes('2027-01'));
const custom=sorting.groupPairwiseEvidenceDetails([{...input[0],tenor:'Custom27',show_schedule:true}]);
assert.equal(custom[0].heading,'Custom27 (2027-01)');
'''
        result = subprocess.run(['node', '-e', script, str(WEB / 'structure_sorting.js')], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_all_structure_tables_use_display_only_sorting(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        script = (WEB / "app.js").read_text(encoding="utf-8")
        bbg_renderer = script[
            script.index("function renderBbgTable") : script.index("async function handleSaveBbgBenchmarks")
        ]
        parse_renderer = script[
            script.index("function renderParseResults") : script.index("function handleCellEdit")
        ]
        summary_renderer = script[
            script.index("function renderSummaryDashboard") : script.index("function defaultCumulativeMonth")
        ]

        self.assertLess(html.index("structure_sorting.js"), html.index("app.js"))
        self.assertIn("sortStructuresForDisplay(getSessionPairs())", bbg_renderer)
        self.assertIn("sortStructuresForDisplay(data.quotes)", parse_renderer)
        self.assertIn("sortStructuresForDisplay(data.structures || [])", summary_renderer)
        self.assertNotIn("state.session.tenor_band_pairs =", bbg_renderer)
        self.assertNotIn("state.session.tenor_band_pairs =", parse_renderer)
        self.assertNotIn("state.session.tenor_band_pairs =", summary_renderer)

    def test_business_order_and_input_preservation(self):
        node = shutil.which("node")
        cscript = shutil.which("cscript")
        if not node and not cscript:
            self.skipTest("Node.js or Windows Script Host is required for frontend unit tests")

        structures = [
            {"tenor": "Q227", "band": "-8"},
            {"tenor": "Jan27", "band": "-9"},
            {"tenor": "Q127", "band": "-6"},
            {"tenor": "Feb27", "band": "-8"},
            {"tenor": "Jan27", "band": "-6"},
            {"tenor": "Mar27", "band": "-9"},
            {"tenor": "Q127", "band": "-8"},
            {"tenor": "Feb27", "band": "-6"},
            {"tenor": "Mar27", "band": "-6"},
            {"tenor": "Apr27", "band": "-6"},
        ]
        expected = [
            "Jan27|-6", "Jan27|-9", "Feb27|-6", "Feb27|-8",
            "Mar27|-6", "Mar27|-9", "Apr27|-6", "Q127|-6",
            "Q127|-8", "Q227|-8",
        ]
        assertions = """
function assertEqual(actual, expected, label) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(label + ': expected ' + JSON.stringify(expected) + ', got ' + JSON.stringify(actual));
  }
}
var structures = STRUCTURES;
var original = JSON.stringify(structures);
var sorted = RFQStructureSorting.sortStructuresForDisplay(structures);
assertEqual(sorted.map(function (structure) { return structure.tenor + '|' + structure.band; }), EXPECTED, 'business display order');
assertEqual(JSON.stringify(structures), original, 'stored structure order');
assertEqual(RFQStructureSorting.sortTenors(["Cal'27", "2h27", "Q1 '27", "H127", "Jan27", "Q427", "Cal26"]),
  ["Cal26", "Jan27", "Q1 '27", "Q427", "H127", "2h27", "Cal'27"], 'months then quarters then halves then Cal per year');
var periods = [
 {period_id:'cal', label:"Cal'27", delivery_months:['2027-01']},
 {period_id:'h2', label:'2H27', delivery_months:['2027-07']},
 {period_id:'q1', label:'Q127', delivery_months:['2027-01','2027-02','2027-03']},
 {period_id:'h1', label:'1H27', delivery_months:['2027-01']}
];
var beforePeriods = JSON.stringify(periods);
assertEqual(RFQStructureSorting.sortPeriodsForDisplay(periods).map(function(p){return p.period_id;}), ['q1','h1','h2','cal'], 'period order');
var exact = [{structure_id:'a',period_id:'cal',buy_put_strike:'72',sell_put_strike:'62'},
 {structure_id:'b',period_id:'q1',buy_put_strike:'79',sell_put_strike:'69'},
 {structure_id:'c',period_id:'q1',buy_put_strike:'72',sell_put_strike:'65'},
 {structure_id:'d',period_id:'q1',buy_put_strike:'72',sell_put_strike:'62'}];
var beforeExact = JSON.stringify(exact);
assertEqual(RFQStructureSorting.sortExactStructuresForDisplay(exact, periods).map(function(s){return s.structure_id;}), ['d','c','b','a'], 'exact identities and strikes');
assertEqual(JSON.stringify(exact), beforeExact, 'exact stored order unchanged');
assertEqual(JSON.stringify(periods), beforePeriods, 'period stored order unchanged');
assertEqual(RFQStructureSorting.isStandardPeriod(periods[2]), true, 'standard quarter needs no repeated months');
assertEqual(RFQStructureSorting.isStandardPeriod(periods[0]), false, 'partial Cal must retain custom schedule');
assertEqual(RFQStructureSorting.isStandardPeriod({label:'Jan27',delivery_months:['2027-02']}), false, 'mislabelled month must retain schedule');
assertEqual(RFQStructureSorting.isStandardPeriod({label:'Winter27',delivery_months:['2027-01']}), false, 'custom label must retain schedule');
var evidence = ["CAL'27 · 87/77", "1H'27 · 79/69", "Q1'27 · 72/65", "2H'27 · 72/62", "Q1'27 · 72/62", "1H'27 · 72/65", "CAL'27 · 72/62"];
var beforeEvidence = JSON.stringify(evidence);
var grouped = RFQStructureSorting.groupPairwiseEvidenceLabels(evidence);
assertEqual(grouped.map(function(g){return g.heading;}), ["Q1'27", "1H'27", "2H'27", "CAL'27"], 'evidence tenors in business order');
assertEqual(grouped[0].details, ['72/62', '72/65'], 'strikes sorted within tenor');
assertEqual(grouped[3].details, ['72/62', '87/77'], 'Cal last with sorted strikes');
assertEqual(JSON.stringify(evidence), beforeEvidence, 'evidence source order unchanged');
var custom = RFQStructureSorting.groupPairwiseEvidenceLabels(['Custom27 · 72/62 (2027-02)', 'Custom27 · 72/62 (2027-01)']);
assertEqual(custom.map(function(g){return g.heading;}), ['Custom27 (2027-01)', 'Custom27 (2027-02)'], 'custom schedules stay distinct');
assertEqual(RFQStructureSorting.sortTenors([
  "Cal'27", "2H'27", "Dec27", "Q4'27", "1H'27", "Q3'27", "Q2'27", "Q1'27", "Nov27", "Oct27",
  "Sep27", "Aug27", "Jul27", "Jun27", "May27", "Apr27", "Mar27", "Feb27", "Jan27"
]), [
  "Jan27", "Feb27", "Mar27", "Apr27", "May27", "Jun27", "Jul27", "Aug27", "Sep27", "Oct27", "Nov27", "Dec27",
  "Q1'27", "Q2'27", "Q3'27", "Q4'27", "1H'27", "2H'27", "Cal'27"
], 'full ascending tenor sequence Jan-Dec, Q1-Q4, 1H, 2H, Cal');
var scrambledCandidates = [
  {candidate_id:'c1', period_label:"CAL'27", buy_put_strike:'79', sell_put_strike:'69'},
  {candidate_id:'c2', period_label:"2H'27", buy_put_strike:'72', sell_put_strike:'62'},
  {candidate_id:'c3', period_label:"Jan'27", buy_put_strike:'72', sell_put_strike:'62'},
  {candidate_id:'c4', period_label:"Q1'27", buy_put_strike:'72', sell_put_strike:'65'},
  {candidate_id:'c5', period_label:"1H'27", buy_put_strike:'72', sell_put_strike:'62'},
  {candidate_id:'c6', period_label:"Q1'27", buy_put_strike:'72', sell_put_strike:'62'}
];
var sortedCands = RFQStructureSorting.sortCandidatesForDisplay(scrambledCandidates, {delivery_periods:periods, requested_structures:exact});
assertEqual(sortedCands.map(function(c){return c.candidate_id;}), ['c3', 'c6', 'c4', 'c5', 'c2', 'c1'], 'candidates sorted in ascending tenor and strike order');
""".replace("STRUCTURES", json.dumps(structures)).replace("EXPECTED", json.dumps(expected))

        sorting_path = WEB / "structure_sorting.js"
        if node:
            javascript = f"const RFQStructureSorting = require({json.dumps(str(sorting_path))});\n" + assertions
            completed = subprocess.run(
                [node, "-e", javascript], cwd=ROOT, capture_output=True, text=True, check=False
            )
        else:
            escaped_path = str(sorting_path).replace("\\", "\\\\")
            javascript = f"""
var fso = new ActiveXObject('Scripting.FileSystemObject');
var source = fso.OpenTextFile('{escaped_path}', 1).ReadAll();
eval(source);
{assertions}
"""
            with tempfile.TemporaryDirectory(dir=ROOT) as temp_dir:
                runner = Path(temp_dir) / "structure_sorting_test.js"
                runner.write_text(javascript, encoding="utf-8")
                completed = subprocess.run(
                    [cscript, "//Nologo", str(runner)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)


if __name__ == "__main__":
    unittest.main()
