"""Simulated cursor status failures must recover without saving stale valuations."""
import shutil
import subprocess
import unittest

from test_benchmark_display_precision import HARNESS, ROOT


@unittest.skipUnless(shutil.which('node'), 'Node required for capture UI tests')
class CapturePollingUITests(unittest.TestCase):
    def run_js(self, script):
        result = subprocess.run([shutil.which('node'), '-e', HARNESS + r'''
const timers = new Map(); let timerId = 0;
sandbox.setTimeout = fn => {timers.set(++timerId, fn); return timerId;};
sandbox.clearTimeout = id => timers.delete(id);
const settle = () => new Promise(setImmediate);
const tick = async () => {const [id, fn] = [...timers][0]; timers.delete(id); await fn(); await settle();};
const ok = data => ({ok:true, json:async()=>data});
''' + '\n(async()=>{\n' + script + '\n})().catch(e=>{console.error(e);process.exit(1)});'],
            cwd=ROOT, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_network_failure_retries_then_reviews_and_unlocks_without_save(self):
        self.run_js(r'''
let polls=0, previewRequests=0, saveRequests=0;
options.fetch=async(path, request)=>{
  if(path.endsWith('/start')) return ok({run_id:'r1',state:'running'});
  if(path==='/api/bbg-capture') {
    if(++polls===1) throw Error('Temporary connection failure');
    return ok({capture:{run_id:'r1',state:'completed',total:1,completed:1}});
  }
  if(path.endsWith('/preview')) {previewRequests++; return ok({structure_schema_version:2,
    complete:true,preview_id:'p1',count:1,benchmarks:{s1:exact}});}
  if(path==='/api/bbg-benchmark') {saveRequests++; return ok({});}
  throw Error(path);
};
mount([exact]); root.querySelector('[data-ready]').checked=true;
await root.querySelector('[data-run]').onclick(); await settle();
assert.match(root.querySelector('[data-status]').textContent,/Retrying status/);
assert(root.querySelector('[data-save]').disabled);
assert(root.querySelector('[data-restore]').disabled);
assert(!root.querySelector('[data-stop]').disabled);
await save(); assert.equal(saveRequests,0);
await tick();
assert.equal(previewRequests,1); assert.equal(saveRequests,0);
assert.equal(input('net_premium').value,'0.68');
assert(!root.querySelector('[data-save]').disabled);
assert(root.querySelector('[data-stop]').disabled);
assert.equal(timers.size,0);
''')

    def test_stop_after_status_failure_recovers_controls(self):
        self.run_js(r'''
let stopped=false, previewRequests=0;
options.fetch=async(path)=>{
  if(path.endsWith('/start')) return ok({run_id:'r1',state:'running'});
  if(path.endsWith('/stop')) {stopped=true; return ok({run_id:'r1',state:'stopping'});}
  if(path==='/api/bbg-capture') {
    if(!stopped) throw Error('Temporary failure');
    return ok({capture:{run_id:'r1',state:'stopped',total:1,completed:0}});
  }
  if(path.endsWith('/preview')) previewRequests++;
  throw Error(path);
};
mount([exact]); root.querySelector('[data-ready]').checked=true;
await root.querySelector('[data-run]').onclick(); await settle();
await root.querySelector('[data-stop]').onclick(); await tick();
assert.equal(previewRequests,0); assert.equal(timers.size,0);
assert(!root.querySelector('[data-save]').disabled);
assert(!root.querySelector('[data-restore]').disabled);
assert(root.querySelector('[data-stop]').disabled);
assert.equal(input('net_premium').value,'0.68');
''')

    def test_completed_capture_for_previous_rfq_never_applies_to_new_rfq(self):
        self.run_js(r'''
let completed=false, previewRequests=0;
options.fetch=async(path)=>{
  if(path.endsWith('/start')) return ok({run_id:'r1',state:'running'});
  if(path==='/api/bbg-capture') return ok({capture:{run_id:'r1',state:completed?'completed':'running'}});
  if(path.endsWith('/preview')) previewRequests++;
  throw Error(path);
};
mount([exact]); root.querySelector('[data-ready]').checked=true;
await root.querySelector('[data-run]').onclick(); await settle();
options.context={session_id:'another-rfq',expected_row_version:1};
api.mount(root,options); completed=true; await tick();
assert.equal(previewRequests,0);
assert.match(root.querySelector('[data-status]').textContent,/previous RFQ/);
assert.equal(input('net_premium').value,'0.68'); assert.equal(timers.size,0);
''')
