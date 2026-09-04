import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestStructureSorting(unittest.TestCase):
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
