import shutil
import subprocess
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TestBbgLinkedFields(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node.js is required for frontend unit tests")
    def test_sync_derivation_and_clear_contract(self):
        javascript = r"""
const assert = require('assert');
const fields = require('./web/bbg_fields.js');
assert.deepStrictEqual(
  fields.deriveReference('atm_strike', '74.715', '-5'),
  { action: 'sync', reference: '74.715' }
);
assert.deepStrictEqual(
  fields.deriveReference('atm_strike', '60.', '-5'),
  { action: 'sync', reference: '60.' }
);
assert.deepStrictEqual(
  fields.deriveReference('swap_ref', '', '-10'),
  { action: 'clear', reference: '' }
);
assert.deepStrictEqual(
  fields.deriveReference('lower_strike', '69.715', '-5'),
  { action: 'sync', reference: '74.715' }
);
assert.deepStrictEqual(
  fields.deriveReference('lower_strike', '68.715', '-6'),
  { action: 'sync', reference: '74.715' }
);
assert.deepStrictEqual(
  fields.deriveReference('lower_strike', '66.715', '-8'),
  { action: 'sync', reference: '74.715' }
);
assert.strictEqual(fields.shiftStrike('74.715', -6), '68.715');
assert.strictEqual(fields.shiftStrike('74.715', -8), '66.715');
assert.strictEqual(fields.shiftStrike('74.715', -10), '64.715');
"""
        completed = subprocess.run(
            [shutil.which("node"), "-e", javascript],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main()
