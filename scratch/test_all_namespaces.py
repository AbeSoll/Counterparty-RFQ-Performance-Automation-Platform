import zipfile
import re

z = zipfile.ZipFile("instructions/FY2027 PCHP CP P&R Analysis.xlsx")

ns_set = set()
for fname in z.namelist():
    if fname.endswith(".xml") or fname.endswith(".rels"):
        content = z.read(fname).decode("utf-8")
        for m in re.finditer(r'xmlns(?::([a-zA-Z0-9_\-]+))?="([^"]+)"', content):
            prefix = m.group(1) or ""
            uri = m.group(2)
            ns_set.add((prefix, uri))

print("ALL NAMESPACES FOUND IN TEMPLATE:")
for prefix, uri in sorted(ns_set):
    print(f"  prefix='{prefix}' -> '{uri}'")
