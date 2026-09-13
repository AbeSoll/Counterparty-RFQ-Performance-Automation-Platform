# Bloomberg OVML BOP Deal Harvester — Panduan Langkah Demi Langkah

## Gambaran Keseluruhan Alur Kerja

```mermaid
flowchart LR
    A["1. Calibrate\n(Sekali sahaja)"] --> B["2. Run Bot\n(Gerakkan kursor)"]
    B --> C["3. Bot salin\nBOP IDs"]
    C --> D["4. Tampal ke\nRFQ Platform"]
    D --> E["5. Auto-Fill\nBenchmark Table"]
```

---

## Langkah 0 — Pemasangan (*Install Dependencies*)

Buka terminal / command prompt di folder projek:

```bash
pip install pyautogui pyperclip keyboard
```

> [!NOTE]
> Anda hanya perlu jalankan ini **sekali sahaja**. Pastikan Python yang sama digunakan untuk projek ini.

---

## Langkah 1 — Kalibrasi Koordinat Skrin (*Calibrate*)

Ini perlu dilakukan **sekali sahaja** (atau apabila resolusi monitor / tetingkap Bloomberg berubah).

### Apa yang berlaku:
Bot akan meminta anda **arahkan tetikus ke 11 titik** pada skrin OVML, kemudian tekan **SPACE** untuk merakam setiap koordinat.

### Arahan:

1. **Buka Bloomberg Terminal** dan navigasi ke `{OVML <GO>}` 
2. Pastikan tetingkap OVML kelihatan di skrin
3. Buka terminal kedua dan jalankan:

```bash
python bbg_ovml_bot.py calibrate
```

4. Untuk setiap medan yang diminta, **arahkan kursor tetikus** ke **TENGAH** medan tersebut dan tekan **SPACE**:

| # | Medan | Lokasi pada Skrin OVML |
|---|---|---|
| 1 | Strip Start Date | Kotak tarikh mula di sebelah "Custom" (cth. `05/01/26`) |
| 2 | Strip End Date | Kotak tarikh akhir (cth. `05/31/26`) |
| 3 | Upper Strike | Kotak "Avg Strike" dalam Striplets (cth. `51.000`) |
| 4 | Calc Button | Tab **"1) Calc"** di bahagian atas |
| 5 | Avg Price / Premium | Sel oren **"Avg Price"** dalam Striplets (cth. `0.049 P`) |
| 6 | Swap Price | Nilai **"Forward curve"** di bawah Market Data (cth. `96.874`) |
| 7 | Save Tab | Tab **"3) Save"** di bahagian atas |
| 8 | Save Deal Button | Butang "Save Deal" (dalam panel Save) |
| 9 | BOP ID Field | Kotak di mana kod BOP muncul selepas simpan |
| 10 | Confirm Button | Butang OK/Confirm pada dialog simpan (jika ada) |
| 11 | Close/Back | Butang untuk kembali ke skrin Pricing selepas simpan |

5. Tekan **ESC** untuk langkau medan yang tidak berkaitan

> [!TIP]
> **Sokongan Multi-User (OneDrive):**
> Koordinat disimpan secara dinamik mengikut username Windows anda: `config/ovml_coords_<username>.json` (cth: `config/ovml_coords_ahmadsolehin.asmadi.json`).
> Domain PETRONAS (`petronas\`) dipotong secara automatik supaya koordinat User A dan User B tidak saling menimpa (*overwrite*) walaupun menggunakan folder OneDrive yang sama.

---

## Langkah 2 — Konfigurasi Struktur (*Structures*) [Pilihan]

Secara lalai, bot dikonfigurasikan untuk **4 tenor × 2 band = 8 struktur**:
- **Tenor**: Jan27, Feb27, Mar27, Q127
- **Band**: -5, -10

Untuk menukar tenor/band:

```bash
python bbg_ovml_bot.py structures
```

Bot akan meminta senarai tenor dan band baharu.

---

## Langkah 3 — Uji Kering (*Dry Run*) [Disyorkan]

Sebelum menjalankan automasi sebenar, lakukan uji kering untuk memastikan konfigurasi betul:

```bash
python bbg_ovml_bot.py dry-run
```

Ini akan **mensimulasikan** keseluruhan proses tanpa menggerakkan kursor, dan menunjukkan 8 struktur yang akan diproses.

---

## Langkah 4 — Jalankan Automasi Sebenar (*Run*)

> [!WARNING]
> **PENTING sebelum menjalankan:**
> 1. Pastikan **Bloomberg OVML** sudah terbuka pada skrin yang betul
> 2. OVML sudah dikonfigurasi dengan: Asset = CO1 (Brent), Type = APO Put
> 3. **Jangan sentuh tetikus/papan kekunci** semasa bot berjalan
> 4. Tekan **ESC** pada bila-bila masa untuk hentikan bot serta-merta

```bash
python bbg_ovml_bot.py run
```

### Apa yang akan berlaku:

Bot akan menjalankan gelung untuk **setiap 8 struktur**:

```
Untuk setiap struktur (Jan27|-5, Jan27|-10, Feb27|-5, ...):
  → Set tarikh strip (date start + date end)
  → Klik Calc → tunggu 3 saat pengiraan
  → Salin Premium (Avg Price) ke memori
  → Salin Swap Ref (Forward Curve) ke memori
  → Klik Save → tunggu 3 saat
  → Salin kod BOP yang dijana
  → Kembali ke skrin Pricing
  → Ulang untuk struktur seterusnya
```

Setelah selesai, bot akan:
1. Paparkan senarai semua BOP ID yang dikutip
2. **Secara automatik menyalin** senarai BOP ke clipboard
3. Menyimpan hasil ke `config/bop_harvest_latest.json`

---

## Langkah 5 — Tampal BOP IDs ke Platform RFQ

1. Buka **RFQ Automation Platform** di pelayar web (`http://localhost:8080`)
2. Klik tab **"📈 Bloomberg Benchmark"**
3. Dalam panel **"⚡ Auto-Populate from Bloomberg BOP Deals"**:
   - Tekan **Ctrl+V** untuk menampal senarai BOP (sudah ada di clipboard)
   - Atau taip: `BOP10001, BOP10002, BOP10003, BOP10004, BOP10005, BOP10006, BOP10007, BOP10008`
4. Klik butang **"⚡ Fetch & Auto-Fill"**
5. Sistem akan secara automatik mengisi jadual benchmark:
   - Upper ATM Strike, Lower Strike, BBG Premium, Swap Ref, Timestamp, BOP ID
6. Semak nilai-nilai yang diisi
7. Klik **"💾 Save Benchmark"** untuk menyimpan

---

## Arahan Tambahan

### Semak Status Konfigurasi

```bash
python bbg_ovml_bot.py status
```

### Fail Konfigurasi

| Fail | Tujuan |
|---|---|
| `config/ovml_coords_<user>.json` | Koordinat piksel skrin Bloomberg per-user (cth: `ovml_coords_ahmadsolehin.asmadi.json`) |
| `config/ovml_coords.json` | Fail koordinat fallback (jika tiada fail per-user) |
| `config/ovml_structures.json` | Senarai 8 struktur (tenor × band) |
| `config/bop_harvest_latest.json` | Hasil terakhir — semua BOP ID & nilai |

### Jika Koordinat Lari

Jika anda menukar resolusi skrin, monitor, atau mengubah saiz tetingkap Bloomberg:

```bash
python bbg_ovml_bot.py calibrate
```

### Keselamatan (*Safety*)

| Kawalan | Penerangan |
|---|---|
| **ESC** | Hentikan bot serta-merta pada bila-bila masa |
| **Failsafe** | Gerakkan tetikus ke sudut atas-kiri skrin untuk memaksa berhenti |
| **5 saat countdown** | Bot menunggu 5 saat sebelum bermula — masa untuk anda beralih ke Bloomberg |
