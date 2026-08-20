import sys
sys.path.insert(0, ".")
import json
from pathlib import Path
from cp_parser.factory import CPParserFactory

sessions_dir = Path("data/sessions")
for f in sessions_dir.glob("*.json"):
    with open(f, "r", encoding="utf-8") as fp:
        data = json.load(fp)
    
    approved = data.get("approved_cps", {})
    clean_approved = {}
    for raw_k, cp_data in approved.items():
        canonical_name = CPParserFactory.normalize_cp_name(raw_k)
        cp_data["cp_name"] = canonical_name
        clean_approved[canonical_name] = cp_data
        
    data["approved_cps"] = clean_approved
    with open(f, "w", encoding="utf-8") as fp:
        json.dump(data, fp, indent=2)
    print(f"Sanitized {f.name}: {len(clean_approved)} CPs -> {list(clean_approved.keys())}")
