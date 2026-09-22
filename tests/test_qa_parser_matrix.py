"""Collect the existing sample matrix which was previously inside __main__."""
import math
import pytest
import test_cp_parsers as samples
from cp_parser import CPParserFactory

CASES = [
    ('ANZ', 'ANZ_TEXT'), ('BNP', 'BNP_TEXT'), ('CITI', 'CITI_TEXT'),
    ('CIMB', 'CIMB_TEXT'), ('JPM', 'JPM_TEXT'), ('MACQ', 'MACQ_TEXT'),
    ('MLIL', 'MLIL_TEXT'), ('MSCG', 'MS_TEXT'), ('NATIXIS', 'NATIXIS_TEXT'),
    ('SCBB', 'SCB_COMPACT_TEXT'), ('SCBB', 'SCB_DATERANGE_TEXT'),
    ('SUMI', 'SUMI_TEXT'), ('TOTSA', 'TOTSA_TEXT'), ('ENGIE', 'ENGIE_TEXT'),
    ('ICBC', 'ICBC_TEXT'), ('MERC', 'MERC_TEXT'),
]


@pytest.mark.parametrize('cp,fixture', CASES)
def test_sample_quotes_are_complete_unique_and_finite(cp, fixture):
    result = CPParserFactory().parse(cp, getattr(samples, fixture))
    assert result.quote_count == 8, result.parse_errors
    keys = {(quote.tenor, quote.band) for quote in result.quotes}
    assert keys == {(tenor, band) for tenor in ['Jan27', 'Feb27', 'Mar27', 'Q127']
                    for band in ['-5', '-10']}
    assert all(math.isfinite(quote.premium) and quote.premium >= 0 for quote in result.quotes)


@pytest.mark.parametrize('cp', ['ANZ', 'CITI', 'QA_NEW_CP'])
@pytest.mark.parametrize('text', ['', '   ', 'No quote available today'])
def test_non_quote_text_does_not_invent_prices(cp, text):
    result = CPParserFactory().parse(cp, text)
    assert result.quote_count == 0


def test_citi_reference_premiums_remain_exact():
    result = CPParserFactory().parse('CITI', samples.CITI_TEXT)
    prices = {(q.tenor, q.band): q.premium for q in result.quotes}
    assert prices['Jan27', '-5'] == pytest.approx(2.71)
    assert prices['Jan27', '-10'] == pytest.approx(4.75)
    assert prices['Q127', '-5'] == pytest.approx(2.67)
