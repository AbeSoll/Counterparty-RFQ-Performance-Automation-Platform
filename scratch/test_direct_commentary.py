"""
Direct unit test for generate_executive_narrative and _compute_summary_data
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path.cwd()))

from web_app import generate_executive_narrative, current_session, approved_cps, get_isda_category

print("ISDA Category for ANZ:", get_isda_category("ANZ"))
print("ISDA Category for SUMI:", get_isda_category("SUMI"))
print("ISDA Category for TOTSA:", get_isda_category("TOTSA"))

sample_summaries = [
    {
        "cp_name": "SCB",
        "isda_category": "ISDA",
        "win_count": 7,
        "avg_delta_best": 0.0,
        "avg_delta_bbg": -0.07,
        "responsiveness_sec": 2079,
        "responsiveness_str": "00:34:39",
    },
    {
        "cp_name": "SUMI",
        "isda_category": "Non-ISDA",
        "win_count": 1,
        "avg_delta_best": 0.10,
        "avg_delta_bbg": 0.04,
        "responsiveness_sec": 2079,
        "responsiveness_str": "00:34:39",
    }
]

narrative = generate_executive_narrative(
    current_session.to_dict(),
    approved_cps,
    sample_summaries,
    {}
)

print("\n" + "="*50)
print(narrative)
print("="*50)
