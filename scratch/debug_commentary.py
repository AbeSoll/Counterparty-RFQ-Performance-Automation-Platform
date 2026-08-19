import urllib.request
import urllib.error

url = "http://localhost:8080/api/generate-commentary"
print("Testing GET", url)
try:
    with urllib.request.urlopen(url) as resp:
        print("Status:", resp.status)
        print("Body:", resp.read().decode('utf-8'))
except urllib.error.HTTPError as e:
    print("HTTPError Code:", e.code)
    print("HTTPError Body:", e.read().decode('utf-8', errors='replace'))
except Exception as e:
    print("Exception:", e)

print("\nTesting POST", url)
try:
    req = urllib.request.Request(url, data=b"{}", headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as resp:
        print("Status:", resp.status)
        print("Body:", resp.read().decode('utf-8'))
except urllib.error.HTTPError as e:
    print("HTTPError Code:", e.code)
    print("HTTPError Body:", e.read().decode('utf-8', errors='replace'))
except Exception as e:
    print("Exception:", e)
