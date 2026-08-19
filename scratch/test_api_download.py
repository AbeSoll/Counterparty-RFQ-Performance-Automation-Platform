import urllib.request
import json
import zipfile
import io
import re

req = urllib.request.Request(
    "http://localhost:8080/api/export-monthly-excel",
    data=json.dumps({"month": "2026-08"}).encode("utf-8"),
    headers={"Content-Type": "application/json"}
)
res = urllib.request.urlopen(req)
content = res.read()
print("DOWNLOADED BYTES:", len(content))

z = zipfile.ZipFile(io.BytesIO(content))
print("HAS CALCCHAIN:", "xl/calcChain.xml" in z.namelist())
overrides = re.findall(r'PartName="([^"]+)"', z.read("[Content_Types].xml").decode("utf-8"))
print("CONTENT TYPES OVERRIDES:", overrides)
