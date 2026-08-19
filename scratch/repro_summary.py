import importlib.util
from pathlib import Path

p = Path(r'c:\Users\soleh\Documents\GitHub\Counterparty-RFQ-Performance-Automation-Platform\web_app.py')
spec = importlib.util.spec_from_file_location('web_app_mod', p)
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

mod.approved_cps = {
    'ANZ': {
        'cp_name': 'ANZ',
        'confidence': 0.9,
        'rfq_a': '17:03:35',
        'quotes': [
            {'tenor': 'Jan27', 'band': '-5', 'premium': 2.77},
            {'tenor': 'Jan27', 'band': '-10', 'premium': 4.80},
            {'tenor': 'Feb27', 'band': '-5', 'premium': 2.80},
            {'tenor': 'Feb27', 'band': '-10', 'premium': 4.78},
            {'tenor': 'Mar27', 'band': '-5', 'premium': 2.80},
            {'tenor': 'Mar27', 'band': '-10', 'premium': 4.76},
            {'tenor': 'Q127', 'band': '-5', 'premium': 2.80},
            {'tenor': 'Q127', 'band': '-10', 'premium': 4.83},
        ],
    }
}
mod.current_session.tenors = ['Jan27', 'Feb27', 'Mar27', 'Q127']
mod.current_session.bands = ['-5', '-10']
mod.current_session.rfq_t = '16:40:21'
mod.current_session.bbg_benchmarks = {
    'Jan27|-5': {'premium': 2.90},
    'Jan27|-10': {'premium': 4.95},
    'Feb27|-5': {'premium': 2.88},
    'Feb27|-10': {'premium': 4.90},
    'Mar27|-5': {'premium': 2.84},
    'Mar27|-10': {'premium': 4.82},
    'Q127|-5': {'premium': 2.87},
    'Q127|-10': {'premium': 4.90},
}

handler = mod.DashboardHandler
# Build a fake request object to call the method directly
print('about to call summary')
print(mod.approved_cps)
try:
    # Use a simple object with required methods to mimic the handler
    class Dummy:
        def _json_response(self, data, status=200):
            print('STATUS', status)
            print(data)
            return data
    h = Dummy()
    result = mod.DashboardHandler._handle_get_summary(h)
    print('result ok', result)
except Exception as e:
    import traceback
    traceback.print_exc()
