from cp_parser import CPParserFactory
from cp_parser.models import ParseContext
from cp_parser.universal_parser import UniversalAdaptiveParser


def test_mixed_blocks_use_exact_pairs_and_preserve_column_order():
    text = """Swap ref +7 OTM +10 OTM
Jan-27 82 2.7 4.6
Swap ref +10 OTM +5 OTM
Feb-27 81 4.5 2.5
Feb-27 81 4.5 2.5
Swap ref +6 OTM +8 OTM +10 OTM
Mar-27 80 2.6 3.8 4.4
Swap ref +10 OTM
1Q27 81 4.5
"""
    keys = ["Jan27|-7", "Jan27|-10", "Feb27|-5", "Feb27|-10",
            "Mar27|-8", "Mar27|-10", "Q127|-10"]
    context = ParseContext(
        active_tenors=["Jan27", "Feb27", "Mar27", "Q127"],
        active_bands=["-5", "-6", "-7", "-8", "-10"],
        band_widths={f"-{w}": w for w in [5, 6, 7, 8, 10]},
        expected_keys=keys,
    )
    result = CPParserFactory().parse("MS", text, context=context)
    assert {f"{q.tenor}|{q.band}" for q in result.quotes} == set(keys)
    assert result.get_quote("Feb27", "-5").premium == 2.5
    assert result.get_quote("Feb27", "-10").premium == 4.5
    assert result.get_quote("Mar27", "-8").lower_strike == 72
    assert result.get_quote("Q127", "-10").premium == 4.5
    assert not result.get_quote("Q127", "-10").is_synthetic
    assert result.diagnostics["duplicate_quote_count"] == 2
    assert result.diagnostics["out_of_scope_count"] == 1


def test_tenor_labelled_headers_do_not_leak_to_other_tenors():
    rows = UniversalAdaptiveParser()._parse_dynamic_table("""Jan-27: +7 OTM +10 OTM
Jan-27 82 2.7 4.6
Feb-27 81 2.5 4.5
Feb-27: +5 OTM +10 OTM
Feb-27 81 2.5 4.5
""")
    assert [(q.tenor, q.band) for q in rows] == [
        ("Jan27", "-7"), ("Jan27", "-10"),
        ("Feb27", "-5"), ("Feb27", "-10"),
    ]


def test_header_does_not_apply_backwards_and_incomplete_columns_are_skipped():
    rows = UniversalAdaptiveParser()._parse_dynamic_table("""Jan-27 82 2.5 4.5
Swap ref +7 OTM +10 OTM
Feb-27 81 2.7
Mar-27 80 2.7 4.5
""")
    assert [(q.tenor, q.band) for q in rows] == [
        ("Jan27", "-5"), ("Jan27", "-10"),
        ("Mar27", "-7"), ("Mar27", "-10"),
    ]
