# Bloomberg OVML Screen Automation — User Guide

This guide explains how to automatically capture Bloomberg benchmark prices for your RFQ sessions without using the Bloomberg API.

---

## 💡 How It Works in Simple Terms

Instead of manually typing every strike, swap price, and premium into the system, or trying to connect complex API plugins, you use a simple 3-part workflow:

1. **The Web System** creates a work list (**Job File**) containing all the tenors and spread widths for your active RFQ.
2. **The Desktop Bot** (`bbg_ovml_bot.py`) runs on your Bloomberg laptop. It enters the dates in OVML, clicks **Calc**, copies the strikes, swap price, and premium, and takes a screenshot for proof.
3. **You upload the Result File** back to the web system. The system shows you a preview table to review before anything is saved.

```text
[ Web System ]                                    [ Bloomberg Laptop ]
      │                                                     │
      ├── 1. Click "Download job" ─────────────────────────►│
      │                                                     │ 2. Run bot in terminal
      │                                                     │    (bot types & copies from OVML)
      │                                                     │
      │◄── 3. Click "Import result" (select result.json) ───┘
      │
      ├── 4. Review values in the Preview Table
      │
      └── 5. Click "Apply" and "Save Benchmark"
```

---

## 🛠️ What You Need (First-Time Setup)

On the laptop that has the Bloomberg Terminal logged in:

1. **Python** installed.
2. Install the 3 required helper tools:
   ```bash
   pip install pyautogui pyperclip keyboard
   ```
3. Open **Bloomberg Terminal** and navigate to your **OVML** (Option Valuation) screen.
4. Keep the OVML window in a fixed position on your screen (do not minimize it or move it around while the bot runs).

---

## 📍 Step 1: One-Time Calibration (Do this once per laptop)

Before the bot can click and copy, it needs to know where the fields are on your screen.

1. Open your terminal / command prompt in the project folder.
2. Run:
   ```bash
   python bbg_ovml_bot.py calibrate
   ```
3. The terminal will ask you to point to each field on your Bloomberg screen:
   - Move your mouse cursor over the requested field (e.g., *Strip start date*).
   - Press the **SPACEBAR** on your keyboard.
   - The bot records the `(X, Y)` position and moves to the next field.
4. Follow the prompts for all required fields:
   - **Strip start date** (e.g., date start box)
   - **Strip end date** (e.g., date end box)
   - **Upper / ATM strike**
   - **Lower strike result**
   - **Spread width input**
   - **Calc button**
   - **Premium result**
   - **Swap / forward reference**
   - **Valuation time**
5. When finished, coordinates are automatically saved to `config/ovml_coords.json`.

> **Note:** You only need to do this **once**. You only repeat calibration if you change your screen resolution or move the Bloomberg window to another monitor.

---

## 📥 Step 2: Download the Job File from the System

1. Open the **RFQ Automation Platform** in your browser (`http://localhost:8080`).
2. Make sure the correct **RFQ Session** is selected at the top (e.g., *24 Aug 2026 RFQ1*).
3. Click on the **📈 Bloomberg Benchmark** tab.
4. In the **Screen automation hand-off** box, click:
   ```text
   [ 1. Download job ]
   ```
5. A JSON file will download to your computer, for example:
   `bbg-screen-job-20260824-01-a1764cc7.json`

---

## 🤖 Step 3: Run the Bot on Your Bloomberg Laptop

1. Place the Bloomberg OVML screen in its calibrated position.
2. Open your terminal in the project folder.
3. *(Optional Test)* To do a safe simulation without any mouse clicks or typing:
   ```bash
   python bbg_ovml_bot.py run-job <path_to_downloaded_job.json> --dry-run
   ```
4. **To run the live automation:**
   ```bash
   python bbg_ovml_bot.py run-job <path_to_downloaded_job.json>
   ```
5. **Hands off the keyboard and mouse!**
   - The bot will loop through each structure (e.g., Jan27 USD5, Jan27 USD10, Feb27, etc.).
   - For each structure, it types the dates, clicks **Calc**, waits for calculation, copies the numbers, and takes a screenshot.
6. When complete, the terminal displays:
   ```text
   HARVEST RESULTS
   Status: completed
   Result: C:\Users\...\ovml-job-results\...\result.json
   ```

> ⚠️ **Emergency Stop:** If you ever need to stop the bot immediately, simply press the **ESC** key on your keyboard.

---

## 📤 Step 4: Import the Results Back into the System

1. Return to your web browser on the **📈 Bloomberg Benchmark** tab.
2. In the **Screen automation hand-off** box, click:
   ```text
   [ 2. Import result ]
   ```
3. Select the `result.json` file generated in Step 3 (found in the output folder printed by the bot).
4. The system validates the file to ensure it matches the current RFQ date and revision.

---

## ✅ Step 5: Review and Save

1. The system immediately displays the **Bloomberg Valuation Preview** table.
2. You will see all structures with their captured values:
   - **Upper Strike** & **Lower Strike**
   - **Net Premium**
   - **Swap Reference Price**
   - **Source Valuation Time**
   - **Evidence link** (name of the screenshot taken)
3. Check the numbers against your Bloomberg screen.
4. When satisfied:
   - Click **"I reviewed these values — apply to draft"**.
   - The numbers are placed into the active benchmark table.
   - Click **"Save Benchmark"** to finalize.

---

## ❓ Frequently Asked Questions & Troubleshooting

### Q1: Can I touch the mouse while the bot is running?
**No.** The bot uses mouse and keyboard automation. Moving the mouse while it runs can cause it to click the wrong field. Let it finish, or press **ESC** to stop it.

### Q2: What if the numbers copied are blank or wrong?
Check your calibration. Run `python bbg_ovml_bot.py calibrate` again and make sure you press SPACE directly over the text area of each field.

### Q3: What if I have 2 monitors?
Keep the Bloomberg window on the same monitor where you calibrated it. If you move Bloomberg to your other screen, re-run `calibrate`.

### Q4: Does this save anything to the database automatically?
**No.** The bot only creates a local file and screenshots. Nothing is saved in the platform database until you click **Import result**, review the preview table, and click **Save Benchmark**.

### Q5: Is this limited to only -5 and -10 spread bands?
**No, it is completely dynamic.** 
- The downloaded Job File automatically takes **every tenor and every band** configured in your active RFQ (e.g., `-2.5`, `-5`, `-7.5`, `-10`, `-15`, etc.).
- When the bot runs, it automatically types the exact width for each structure into Bloomberg.
- **Screen Calibration (`calibrate`) only records the physical location** of the boxes on your screen — it does not lock or hardcode any specific numbers or bands.

### Q6: What happens if the RFQ changes while I'm running the bot?
The system checks the RFQ revision tokens. If someone modified the RFQ while you were capturing data, the system will reject the old result to prevent saving mismatched benchmark data. Simply download a fresh job and run it again.

