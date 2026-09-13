# Walkthrough: Unified Smart Launcher & Multi-User Viewer Mode

Pelaksanaan penyatuan skrip pemula kepada satu fail **`start.bat` pintar**, pengaktifan **Read-Only Viewer Mode** untuk semakan pelbagai pengguna di OneDrive, dan paparan lencana peranan operasi di bahagian atas web dashboard.

---

## 1. Perubahan Utama yang Dilaksanakan

### A. Penyatuan Fail Launcher (`start.bat`)
- **Sebelum ini**: Terdapat 3 fail `.bat` yang berasingan (`start.bat`, `start-onedrive-local.bat`, `handover-onedrive-writer.bat`), memaksa pengguna menaip perkataan `TAKEOVER` dalam console jika berlaku pertukaran komputer.
- **Sekarang**: Hanya **SATU fail utama: [start.bat](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/start.bat)**.
  - **Autodetect OneDrive**: Jika persekitaran OneDrive dikesan, ia membaca manifest `latest.json`.
  - **Autodetect Operator**: Jika komputer ini adalah pengendali semasa (atau pangkalan data pertama), ia terus memulakan **Operator Mode** (dengan penerbitan snapshot automatik setiap 30 saat).
  - **Interactive Handover Menu**: Jika pengendali sebelum ini adalah komputer lain (contohnya `UserA` semasa beliau cuti/offline), terminal memaparkan menu interaktif yang mudah:
    ```text
    ======================================================================
     [MAKLUMAT PENGENDALI ONEDRIVE]
     Pengendali aktif sebelum ini: LAPTOP-A (UserA)
     Masa snapshot terakhir     : 2026-09-13T05:54:10+00:00
    ======================================================================

     Pilih mod operasi untuk laptop ini:

     [1] Mod Paparan Sahaja (Viewer Mode - Disyorkan untuk semakan)
         - Buka salinan snapshot terkini daripada OneDrive secara selamat
         - Lihat Executive Analytics, data CP, benchmark, dan laporan
         - Tiada risiko pertindihan data dengan pengendali utama

     [2] Ambil Alih Sebagai Pengendali (Takeover as Operator)
         - Gunakan ini jika pengendali sebelum ini offline / cuti
         - Muat turun data terkini dan jadikan laptop ini Operator baharu

     [3] Mod Tempatan Luar Talian (Local Offline Mode)
         - Buka database komputer ini sahaja tanpa sambungan OneDrive
    ======================================================================
    Pilihan anda [1/2/3] (Tekan Enter untuk pilihan 1):
    ```
- **Keserasian Ke Belakang**: [start-onedrive-local.bat](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/start-onedrive-local.bat) dan [handover-onedrive-writer.bat](file:///c:/Users/soleh/Documents/GitHub/Counterparty-RFQ-Performance-Automation-Platform/handover-onedrive-writer.bat) kini secara automatik mengalihkan pengguna ke `start.bat`.

---

## 2. Pengesahan & Ujian (Verification Results)

1. **Ujian Penuh Sistem**:
   - `python -m unittest discover -s tests -p "test_*.py"`:
     **347 tests lulus (0 gagal)** dalam masa 48.8 saat.
2. **Ujian Khusus OneDrive State & Viewer Mode**:
   - `python -m unittest tests.test_onedrive_state`:
     **10 tests lulus (0 gagal)** mengesahkan pengesanan `preflight`, pemulihan `viewer-bootstrap`, integriti checksum, dan sekatan API mutating dalam Viewer Mode.
3. **Pemeriksaan Sintaks Kod**:
   - `python -m py_compile web_app.py onedrive_state.py`: **LULUS**
   - `node --check web/app.js`: **LULUS**
   - Imbangan kurungan CSS (`styles.css`): **LULUS (901 open / 901 close)**.

---

## 3. Panduan Penggunaan Harian untuk Pasukan

| Situasi Penggunaan | Tindakan Pengguna | Status Sistem |
| :--- | :--- | :--- |
| **Pengendali RFQ Harian (Laptop Utama)** | Klik `start.bat` | Automatik buka **Operator Mode** (`🟢 Operator`). Pangkalan data disimpan di `%LOCALAPPDATA%` dan snapshot dihantar ke OneDrive setiap 30 saat. |
| **Ahli Pasukan / Pengurus yang mahu melihat Dashboard** | Klik `start.bat` $\to$ Tekan **Enter** | Automatik buka **Viewer Mode** (`🔵 Viewer (Read-Only)`). Boleh lihat Executive Analytics serentak tanpa mengganggu kerja Operator. |
| **Pertukaran Pengendali (User A cuti / User B ambil alih)** | Di Laptop B, klik `start.bat` $\to$ Pilih **`2`** | Sistem muat turun data terkini daripada OneDrive, jadikan Laptop B sebagai Operator baharu, dan sedia menerima RFQ. |
| **Pembangunan Tempatan (Offline / Tiada OneDrive)** | Klik `start.bat` | Sistem mengesan ketiadaan OneDrive dan automatik berjalan dalam Mod Tempatan Biasa. |
