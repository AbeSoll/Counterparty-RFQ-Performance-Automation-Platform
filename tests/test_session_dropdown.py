import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web"


class TestSessionDropdown(unittest.TestCase):
    def test_dropdown_keeps_real_id_and_uses_display_sequence(self):
        html = (WEB / "index.html").read_text(encoding="utf-8")
        script = (WEB / "app.js").read_text(encoding="utf-8")
        loader = script[script.index("async function loadSessionList") : script.index("async function handleSwitchSession")]

        self.assertLess(html.index("session_dropdown.js"), html.index("app.js"))
        self.assertIn("withDisplaySequences(data.sessions)", loader)
        self.assertIn("opt.value = s.session_id", loader)
        self.assertIn("rfqDropdownLabel(s)", loader)

    def test_active_sessions_are_renumbered_and_sorted_for_display_without_mutation(self):
        node = shutil.which("node")
        cscript = shutil.which("cscript")
        if not node and not cscript:
            self.skipTest("Node.js or Windows Script Host is required for frontend unit tests")

        sessions = [
            {"session_id": "20260824-03", "date": "2026-08-24", "exercise_sequence": 3},
            {"session_id": "20260825-04", "date": "2026-08-25", "exercise_sequence": 4},
            {"session_id": "20260824-01", "date": "2026-08-24", "exercise_sequence": 1},
            {"session_id": "20260825-01", "date": "2026-08-25", "exercise_sequence": 1},
            {"session_id": "20260825-03", "date": "2026-08-25", "exercise_sequence": 3},
        ]
        expected = [
            ["20260825-04", 3], ["20260825-03", 2], ["20260825-01", 1],
            ["20260824-03", 2], ["20260824-01", 1],
        ]
        assertions = """
function assertEqual(actual, expected, label) {
  if (JSON.stringify(actual) !== JSON.stringify(expected)) {
    throw new Error(label + ': expected ' + JSON.stringify(expected) + ', got ' + JSON.stringify(actual));
  }
}
var sessions = SESSIONS;
var original = JSON.stringify(sessions);
var displaySessions = RFQSessionDropdown.withDisplaySequences(sessions);
assertEqual(displaySessions.map(function (session) { return [session.session_id, session.display_sequence]; }), EXPECTED, 'per-date display sequences and latest-first display order');
assertEqual(JSON.stringify(sessions), original, 'stored session data');
""".replace("SESSIONS", json.dumps(sessions)).replace("EXPECTED", json.dumps(expected))

        helper_path = WEB / "session_dropdown.js"
        if node:
            javascript = f"const RFQSessionDropdown = require({json.dumps(str(helper_path))});\n" + assertions
            completed = subprocess.run(
                [node, "-e", javascript], cwd=ROOT, capture_output=True, text=True, check=False
            )
        else:
            escaped_path = str(helper_path).replace("\\", "\\\\")
            javascript = f"""
var fso = new ActiveXObject('Scripting.FileSystemObject');
var source = fso.OpenTextFile('{escaped_path}', 1).ReadAll();
eval(source);
{assertions}
"""
            with tempfile.TemporaryDirectory(dir=ROOT) as temp_dir:
                runner = Path(temp_dir) / "session_dropdown_test.js"
                runner.write_text(javascript, encoding="utf-8")
                completed = subprocess.run(
                    [cscript, "//Nologo", str(runner)],
                    cwd=ROOT,
                    capture_output=True,
                    text=True,
                    check=False,
                )

        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_rfq_date_label_and_cumulative_filters_use_display_sequence(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("Node.js is required")
        app_path = (WEB / "app.js").resolve().as_posix()
        dropdown_path = (WEB / "session_dropdown.js").resolve().as_posix()
        test_script = f"""
const fs = require('fs');
const vm = require('vm');
const dropdownJs = fs.readFileSync('{dropdown_path}', 'utf8');
const appJs = fs.readFileSync('{app_path}', 'utf8');
const source = appJs.slice(appJs.indexOf('function formatDateDDMMYYYY('), appJs.indexOf('function classificationMeta('));

const ctx = {{
  sessionPickerData: [],
}};
vm.createContext(ctx);
vm.runInContext(dropdownJs, ctx);
vm.runInContext(source, ctx);

const session = {{ session_id: '20260924-02', date: '2026-09-24', exercise_sequence: 2, display_sequence: 1 }};
if (ctx.rfqDateLabel(session) !== '24 Sep 2026 RFQ1') {{
  throw new Error('Expected 24 Sep 2026 RFQ1, got ' + ctx.rfqDateLabel(session));
}}

ctx.sessionPickerData = [session];
const sessionWithoutDisplay = {{ session_id: '20260924-02', date: '2026-09-24', exercise_sequence: 2 }};
if (ctx.rfqDateLabel(sessionWithoutDisplay) !== '24 Sep 2026 RFQ1') {{
  throw new Error('Expected lookup to yield 24 Sep 2026 RFQ1, got ' + ctx.rfqDateLabel(sessionWithoutDisplay));
}}
"""
        res = subprocess.run([node, "-e", test_script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
