import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("web_app_mod", ROOT / "web_app.py")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_get_isda_category_returns_expected_groups():
    assert MODULE.get_isda_category("SCBB") == "ISDA"
    assert MODULE.get_isda_category("SUMI") == "Non-ISDA"
    assert MODULE.get_isda_category("TOTSA") == "Non-ISDA"


def test_generate_executive_narrative_is_safe_and_non_empty():
    text = MODULE.generate_executive_narrative(
        {"session_id": "2026-08-18-AM"},
        {},
        [],
        {}
    )
    assert isinstance(text, str)
    assert len(text.strip()) > 0
