import sys
sys.path.insert(0, ".")
from cp_parser.normalizers import normalize_tenor

tests = [
    ("Jan-27",        "Jan27"),
    ("27-Jan",        "Jan27"),
    ("Q1-27",         "Q127"),
    ("1Q27",          "Q127"),
    ("Jan27-Mar27",   "Q127"),
    ("Apr27-Jun27",   "Q227"),
    ("Apr-28",        "Apr28"),
    ("Q2-28",         "Q228"),
    ("Q3 29",         "Q329"),
    ("Q4-30",         "Q430"),
    ("Dec30",         "Dec30"),
    ("September 2028","Sep28"),
    ("2Q28",          "Q228"),
    ("3Q29",          "Q329"),
    ("H1-27",         "H127"),
    ("H228",          "H228"),
    ("Jul27-Sep27",   "Q327"),
    ("Oct27-Dec27",   "Q427"),
    ("Jun28",         "Jun28"),
    ("Oct-29",        "Oct29"),
]

p = f = 0
for raw, exp in tests:
    r = normalize_tenor(raw)
    ok = r == exp
    if ok:
        p += 1
    else:
        f += 1
    status = "PASS" if ok else "FAIL"
    print("  {}  {:<25s} -> {:<10s}  (expected {})".format(status, repr(raw), repr(r), repr(exp)))

print("\n  {} passed, {} failed".format(p, f))
