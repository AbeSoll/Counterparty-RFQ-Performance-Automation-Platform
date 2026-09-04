import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestBandColors(unittest.TestCase):
    def test_all_badge_renderers_use_the_shared_helper(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        app = (WEB / "app.js").read_text(encoding="utf-8")

        self.assertLess(html.index("band_colors.js"), html.index("app.js"))
        self.assertEqual(app.count("window.RFQBandColors.className("), 4)
        self.assertNotIn("q.band === '-5'", app)
        self.assertNotIn("s.band === '-5'", app)

    def test_standard_band_color_classes(self):
        node = shutil.which("node")
        cscript = shutil.which("cscript")
        if not node and not cscript:
            self.skipTest("Node.js or Windows Script Host is required for frontend unit tests")

        expected = {
            "-5": "band-5",
            "-6": "band-6",
            "-7": "band-7",
            "-8": "band-8",
            "-9": "band-9",
            "-10": "band-10",
        }
        helper = WEB / "band_colors.js"
        assertions = (
            f"var expected = {json.dumps(expected)};\n"
            "for (var band in expected) {\n"
            "  var colorClass = expected[band];\n"
            "  if (RFQBandColors.className(band) !== colorClass) {\n"
            "    throw new Error(band + ' did not resolve to ' + colorClass);\n"
            "  }\n"
            "}\n"
        )
        if node:
            javascript = f"const RFQBandColors = require({json.dumps(str(helper))});\n" + assertions
            completed = subprocess.run(
                [node, "-e", javascript], cwd=ROOT, capture_output=True, text=True, check=False
            )
        else:
            escaped_path = str(helper).replace("\\", "\\\\")
            javascript = f"""
var fso = new ActiveXObject('Scripting.FileSystemObject');
var source = fso.OpenTextFile('{escaped_path}', 1).ReadAll();
eval(source);
{assertions}
"""
            with tempfile.TemporaryDirectory(dir=ROOT) as temp_dir:
                runner = Path(temp_dir) / "band_colors_test.js"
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
