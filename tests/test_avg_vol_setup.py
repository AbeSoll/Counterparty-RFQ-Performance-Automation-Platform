"""One-time Avg Vol setup with synthetic fields, references and local configs."""
from copy import deepcopy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bbg_avg_vol_setup as setup
import bbg_bop_api
from rfq_platform.application.bop_benchmarks import fetch_bop_benchmarks
from tests.test_bop_benchmarks import fixture


PAIR = ('BOPJAN72 Comdty', 'BOPJAN65 Comdty')


def report(*, sell='28.5', status='returned_unverified', finished=True):
    fields = ['TEST_AVG_VOL', 'TEST_OTHER_VOL', 'TEST_PREMIUM']
    return dict(scan_finished=finished, probe_fields=fields,
        field_metadata=dict(fields=[dict(fieldInfo=dict(mnemonic=f,
            description='Option average volatility in percent' if f != 'TEST_PREMIUM' else 'Option premium',
            documentation='Synthetic field definition')) for f in fields]),
        observations={security:{field:dict(status=status, value=value) for field, value in
            [('TEST_AVG_VOL', '31.123456789' if side == 0 else sell),
             ('TEST_OTHER_VOL','99'), ('TEST_PREMIUM','31.123456789' if side == 0 else sell)]}
            for side, security in enumerate(PAIR)})


class AvgVolSetupTests(unittest.TestCase):
    def test_discovery_matches_both_exact_percentages_and_checks_definitions(self):
        with patch.object(setup.BenchmarkDiscovery, 'inspect', return_value=report()) as inspect:
            found = setup.find_candidates(object(), PAIR, '31.123456789%', '28.500%')
        self.assertEqual([r['field'] for r in found], ['TEST_AVG_VOL'])
        self.assertEqual(inspect.call_args.kwargs['legs'], [PAIR[1]])
        self.assertEqual(inspect.call_args.kwargs['searches'], setup.SEARCHES)

    def test_one_wrong_leg_partial_values_and_fraction_units_never_match(self):
        for evidence in (report(sell='28.50001'), report(sell='0.285'),
                         report(status='field_error'), report(sell=None)):
            with self.subTest(evidence=evidence), patch.object(setup.BenchmarkDiscovery, 'inspect', return_value=evidence):
                self.assertEqual(setup.find_candidates(object(), PAIR, '31.123456789', '28.5'), [])
        with patch.object(setup.BenchmarkDiscovery, 'inspect', return_value=report(finished=False)):
            with self.assertRaises(setup.SetupError):
                setup.find_candidates(object(), PAIR, '31', '28')

    def test_only_existing_buy_sell_order_is_accepted(self):
        _, config, _ = fixture()
        self.assertEqual(setup.configured_pair(config, 'BOPJAN72', 'BOPJAN65'), PAIR)
        for pair in (PAIR[::-1], ('BOPJAN72','BOPJAN72'), ('BOPUNKNOWN','BOPJAN65')):
            with self.subTest(pair=pair), self.assertRaises(setup.SetupError):
                setup.configured_pair(config, *pair)

    def test_saved_mapping_is_read_by_the_normal_fetch_and_keeps_both_values(self):
        session, config, client = fixture()
        original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original)
            backup = setup.save_mapping(path, original, 'TEST_AVG_VOL')
            self.assertEqual(backup.read_bytes(), original)
            with patch.object(bbg_bop_api, 'bop_config_path', return_value=path), \
                 patch.object(bbg_bop_api, 'load_bloomberg_config', return_value=({}, [])), \
                 patch.object(bbg_bop_api, 'BloombergClient', return_value=client):
                updated, provider, errors = bbg_bop_api.bop_api_resources()
            self.assertFalse(errors)
            for side, value in zip(('72','65'), ('31.123456789','28.5')):
                client.response['securities']['BOPJAN'+side+' Comdty']['fields']['TEST_AVG_VOL'] = value
            result = fetch_bop_benchmarks(session, updated, provider)
            self.assertTrue(result['complete'], result)
            q = result['benchmarks']['s1']
            self.assertEqual(q['upper_avg_vol'], '31.123456789')
            self.assertEqual(q['lower_avg_vol'], '28.5')
            self.assertIn('TEST_AVG_VOL', client.calls[0][1])
            self.assertEqual(updated['mappings'], config['mappings'])
            self.assertEqual(updated['fields']['premium'], config['fields']['premium'])
            self.assertNotIn('31.123456789', path.read_text())
            self.assertFalse(list(Path(folder).glob('*.lock')))

    def test_stale_config_is_not_overwritten_and_owned_lock_is_released(self):
        _, config, _ = fixture(); original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original+b' ')
            with self.assertRaises(setup.SetupError):
                setup.save_mapping(path, original, 'TEST_AVG_VOL')
            self.assertEqual(path.read_bytes(), original+b' ')
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_another_setup_lock_is_preserved(self):
        _, config, _ = fixture(); original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original)
            lock = path.with_name(path.name+'.avg-vol.lock'); lock.write_bytes(b'other setup')
            with self.assertRaises(setup.SetupError):
                setup.save_mapping(path, original, 'TEST_AVG_VOL')
            self.assertEqual(lock.read_bytes(), b'other setup')
            self.assertEqual(path.read_bytes(), original)

    def test_failed_replace_retains_original_and_backup_without_stale_lock(self):
        _, config, _ = fixture(); original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original)
            with patch.object(setup.os, 'replace', side_effect=OSError('synthetic failure')), self.assertRaises(OSError):
                setup.save_mapping(path, original, 'TEST_AVG_VOL')
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(len(list(Path(folder).glob('*.avg-vol-backup-*.json'))), 1)
            self.assertFalse(list(Path(folder).glob('*.lock')))
            self.assertFalse(list(Path(folder).glob('*.tmp')))

    def test_cli_cancel_never_saves_or_prints_reference_values(self):
        _, config, _ = fixture(); original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original)
            output = io.StringIO()
            with patch.object(setup, 'load_bloomberg_config', return_value=({}, [])), \
                 patch.object(setup, 'BloombergClient') as client, \
                 patch.object(setup, 'bop_config_path', return_value=path), \
                 patch.object(setup, 'getpass', side_effect=[*PAIR, '31.123456789', '28.5']), \
                 patch.object(setup.sys.stdin, 'isatty', return_value=True), \
                 patch.object(setup, 'find_candidates', return_value=[dict(field='TEST_AVG_VOL',description='Synthetic',documentation='Synthetic')]), \
                 patch('builtins.input', side_effect=['1','no']), \
                 patch.object(setup, 'save_mapping') as save, redirect_stdout(output):
                client.return_value.available = True
                self.assertEqual(setup.main([]), 0)
                save.assert_not_called()
            self.assertEqual(path.read_bytes(), original)
            self.assertNotIn('31.123456789', output.getvalue())
            self.assertNotIn('28.5', output.getvalue())

    def test_missing_sdk_never_opens_configuration(self):
        output = io.StringIO()
        with patch.object(setup, 'load_bloomberg_config', return_value=({}, [])), \
             patch.object(setup, 'BloombergClient') as client, \
             patch.object(setup, 'bop_config_path') as path, redirect_stdout(output):
            client.return_value.available = False
            self.assertEqual(setup.main([]), 2)
            path.assert_not_called()
        self.assertIn('logged-in Bloomberg workstation', output.getvalue())

    def test_noninteractive_setup_stops_before_reference_inputs(self):
        output = io.StringIO()
        with patch.object(setup, 'load_bloomberg_config', return_value=({}, [])), \
             patch.object(setup, 'BloombergClient') as client, \
             patch.object(setup.sys.stdin, 'isatty', return_value=False), \
             patch.object(setup, 'getpass') as reference_input, redirect_stdout(output):
            client.return_value.available = True
            self.assertEqual(setup.main([]), 2)
            reference_input.assert_not_called()
        self.assertIn('interactive Windows console', output.getvalue())

    def test_cli_confirm_saves_only_after_exact_candidate_comparison(self):
        _, config, _ = fixture(); original = json.dumps(config).encode()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)/'bloomberg-bop.json'; path.write_bytes(original)
            output = io.StringIO()
            with patch.object(setup, 'load_bloomberg_config', return_value=({}, [])), \
                 patch.object(setup, 'BloombergClient') as client, \
                 patch.object(setup, 'bop_config_path', return_value=path), \
                 patch.object(setup, 'getpass', side_effect=[*PAIR, '31.123456789', '28.5']), \
                 patch.object(setup.sys.stdin, 'isatty', return_value=True), \
                 patch.object(setup.BenchmarkDiscovery, 'inspect', return_value=report()), \
                 patch('builtins.input', side_effect=['1','yes']), redirect_stdout(output):
                client.return_value.available = True
                self.assertEqual(setup.main([]), 0)
            saved = json.loads(path.read_text())
            self.assertEqual(saved['fields']['volatility'], 'TEST_AVG_VOL')
            self.assertEqual(saved['volatility_unit'], 'percent')
            self.assertEqual(saved['mappings'], config['mappings'])
            self.assertIn('Check setup, then Fetch Bloomberg', output.getvalue())
            for value in (*PAIR, '31.123456789', '28.5'):
                self.assertNotIn(value, output.getvalue())


if __name__ == '__main__':
    unittest.main()
