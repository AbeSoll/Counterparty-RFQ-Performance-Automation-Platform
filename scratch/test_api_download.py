import urllib.request
import subprocess

url = "http://localhost:8080/api/export-monthly-excel?month=2026-08"
out_file = "scratch/test_api_downloaded.xlsx"
urllib.request.urlretrieve(url, out_file)
print(f"Downloaded from API: {out_file}")

cmd = f'powershell -Command "$e = New-Object -ComObject Excel.Application; $e.Visible = $false; $e.DisplayAlerts = $false; try {{ $w = $e.Workbooks.Open((Resolve-Path \'{out_file}\').Path); Write-Host \'[API DOWNLOAD COM OK]\'; $w.Close($false) }} catch {{ Write-Host \'[API DOWNLOAD COM FAIL]\' }} finally {{ $e.Quit() }}"'
res = subprocess.run(cmd, shell=True, capture_output=True, text=True)
print("COM Output:", res.stdout.strip())
