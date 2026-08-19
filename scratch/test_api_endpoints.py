"""
Test all web server endpoints
"""
import urllib.request
import json

def test_url(url, data=None):
    try:
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(req) as response:
            res_data = json.loads(response.read().decode('utf-8'))
            print(f"[OK] {url} -> 200")
            return res_data
    except Exception as e:
        print(f"[FAIL] {url} -> {e}")
        return None

print("Testing GET /api/session:")
test_url("http://localhost:8080/api/session")

print("\nTesting GET /api/summary:")
test_url("http://localhost:8080/api/summary")

print("\nTesting POST /api/generate-commentary:")
test_url("http://localhost:8080/api/generate-commentary", data=b"{}")

print("\nTesting GET /api/generate-commentary:")
test_url("http://localhost:8080/api/generate-commentary")
