import pytest
from cp_parser.normalizers import normalize_tenor
from cp_parser.factory import CPParserFactory
from rfq_platform.domain.rules import session_tenor_band_pairs


@pytest.mark.parametrize('raw,expected', [
    ('1H27', 'H127'), ('2H-2027', 'H227'), ("1H'27", 'H127'),
    ('Cal27', 'Cal27'), ('CAL-2027', 'Cal27'), ("Cal'27", 'Cal27'),
])
def test_atm_extended_tenors_match_configured_pairs(raw, expected):
    tenor = normalize_tenor(raw)
    assert tenor == expected
    session = {'tenors': [expected], 'bands': ['-5', '-10']}
    assert session_tenor_band_pairs(session) == [
        {'tenor': tenor, 'band': '-5'}, {'tenor': tenor, 'band': '-10'}]


@pytest.mark.parametrize('raw,canonical', [('1H27', 'H127'), ('2H27', 'H227'), ('Cal27', 'Cal27')])
def test_extended_preset_quotes_survive_parser_scope_filter(raw, canonical):
    result = CPParserFactory().parse('ANZ', f'{raw} 90/85 & 80 1.25 & 2.50',
        active_tenors=[canonical], active_bands=['-5', '-10'], expected=2)
    assert [(q.tenor, q.band, q.premium) for q in result.quotes] == [
        (canonical, '-5', 1.25), (canonical, '-10', 2.5)]
