"""Decimal preview contract; browser interaction is checked separately."""
from pathlib import Path
import subprocess
import unittest


class TestFlexibleQuoteUI(unittest.TestCase):
    def test_price_preview_is_exact_and_distinguishes_supplied_from_calculated(self):
        script = r'''
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const ctx = {window:{}};
vm.runInNewContext(fs.readFileSync(process.argv[1], 'utf8'), ctx);
const summary = ctx.window.RFQFlexibleQuotes.priceSummary;
let s = summary({buy_leg_premium:'3.25',sell_leg_premium:'1.15'});
assert.equal(s.effective, '2.1');
assert.equal(s.label, 'Calculated from legs · no quoted net supplied');
assert.equal(s.blocked, false);
s = summary({net_premium:'0.1',buy_leg_premium:'0.3',sell_leg_premium:'0.2'});
assert.equal(s.label, 'Quoted net matches legs');
assert.equal(s.blocked, false);
s = summary({net_premium:'6',buy_leg_premium:'6.50',sell_leg_premium:'1.50'});
assert.equal(s.calculated, '5');
assert.equal(s.blocked, true);
assert.equal(summary({buy_leg_premium:'0',sell_leg_premium:'0'}).effective, '0');
assert.equal(summary({net_premium:'0'}).blocked, false);
for (const values of [{}, {buy_leg_premium:'3'}, {net_premium:'NaN'}, {net_premium:'-1'},
    {net_premium:'1'+'0'.repeat(100)}, {buy_leg_premium:'1',sell_leg_premium:'2'}]) {
    assert.equal(summary(values).blocked, true);
}
s = summary({buy_leg_premium:'0.1234567890123456789012345678',sell_leg_premium:'0.0000000000000000000000000001'});
assert.equal(s.calculated, '0.1234567890123456789012345677');
console.log('Exact decimal UI preview assertions passed');
'''
        result = subprocess.run(['node', '-e', script, str(Path(__file__).resolve().parents[1] / 'web/flexible_quotes.js')],
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
