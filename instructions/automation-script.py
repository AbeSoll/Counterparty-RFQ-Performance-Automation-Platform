import datetime
import openpyxl
import os
from pathlib import Path
import pyautogui
import time
import pyperclip
from tabulate import tabulate  
from threading import Thread
from collections.abc import Mapping
import subprocess
import re
import ctypes
import requests
import pandas as pd
import numpy as np
import json
from typing import List, Dict, Tuple, Optional
import traceback
import keyboard


def load_local_env():
    """Load the repository's ignored .env without replacing managed values."""
    env_path = Path(__file__).resolve().parent.parent / '.env'
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding='utf-8').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        key, value = line.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_local_env()
 
class ConfigManager:
    """Manages configuration settings"""
    def __init__(self, config_file=None):
        self.config_file = config_file or os.environ.get(
            'RFQ_AUTOMATION_CONFIG',
            str(Path(__file__).resolve().with_name('action-script.py')),
        )
        self.config = self.load_config()
   
    def load_config(self) -> dict:
        """Load configuration from JSON file"""
        try:
            if not os.path.exists(self.config_file):
                raise FileNotFoundError(f"Config file '{self.config_file}' not found. Please create it first.")
           
            with open(self.config_file, 'r') as f:
                config = json.load(f)
           
            print(f"Configuration loaded from {self.config_file}")
            return config
           
        except Exception as e:
            print(f"Error loading config: {e}")
            raise
   
    def save_config(self, config: dict):
        """Save configuration to JSON file"""
        try:
            with open(self.config_file, 'w') as f:
                json.dump(config, f, indent=2)
        except Exception as e:
            print(f"Error saving config: {e}")
 
class BloombergBot:
    """Enhanced Bloomberg Options Bot"""
   
    def __init__(self):
        self.config_manager = ConfigManager()
        self.config = self.config_manager.config
        self.should_stop = False  # Flag to control bot execution
        self.initialize_variables()
        self.setup_kill_switch()
       
    def setup_kill_switch(self):
        """Setup ESC key as kill switch"""
        def on_esc():
            print("\n" + "="*60)
            print("⚠️  ESC pressed - Stopping bot...")
            print("="*60)
            self.should_stop = True
       
        # Register ESC key handler
        keyboard.add_hotkey('esc', on_esc)
        print("Kill switch active: Press ESC to stop the bot at any time")
   
    def check_stop(self) -> bool:
        """Check if bot should stop"""
        if self.should_stop:
            print("Bot execution stopped by user")
            return True
        return False
       
    def initialize_variables(self):
        """Initialize all variables from config"""
        self.filename = self.config['filename']
        # Signed webhook URLs are accepted only through the environment/.env.
        webhook_env_var = self.config.get(
            'webhook_env_var', 'RFQ_POWER_AUTOMATE_WEBHOOK_URL'
        )
        self.webhook_url = os.environ.get(webhook_env_var, '').strip()
       
        # Parse current date
        date_str = self.config['current_date']
        self.current_date = datetime.datetime.strptime(date_str, '%Y-%m-%d').date()
        self.current_year = self.current_date.year
        self.current_month = self.current_date.month
       
        self.data_period = self.config['data_period']
       
        # Use specific strike pairs instead of all combinations
        self.strike_pairs = self.config['strike_pairs']
       
        # Get all unique strikes for data collection
        all_strikes = set()
        for pair in self.strike_pairs:
            all_strikes.add(pair[0])
            all_strikes.add(pair[1])
        self.strike = sorted(list(all_strikes), reverse=True)
       
        self.monitor = self.config['monitor']
        self.retry_attempts = self.config['retry_attempts']
        self.retry_delay = self.config['retry_delay']
       
        # Get coordinates for selected monitor
        self.coords = self.config['coordinates'][self.monitor]
       
        self.months = self.generate_months()
       
    def generate_months(self) -> List[str]:
        """Generate month strings for the data period"""
        months = []
        for i in range(self.data_period):
            future_month = (self.current_month + i) % 12
            future_year = self.current_year + (self.current_month + i - 1) // 12
           
            if future_month == 0:
                future_month = 12
               
            month_string = f"{future_month:02d}01{future_year % 100:02d}"
            months.append(month_string)
           
        return months
 
    def validate_environment(self) -> bool:
        """Validate that the environment is ready"""
        try:
            # Check if Bloomberg is accessible
            if not os.path.exists('C:/blp/Wintrv/wintrv.exe'):
                print("Bloomberg Terminal not found at expected path")
                return False
               
            # Test screen resolution
            screen_width, screen_height = pyautogui.size()
            print(f"Screen resolution: {screen_width}x{screen_height}")
           
            return True
        except Exception as e:
            print(f"Environment validation failed: {e}")
            return False
 
    def open_bloomberg(self) -> bool:
        """Open Bloomberg Terminal with error handling"""
        try:
            print("Opening Bloomberg Terminal...")
            subprocess.run(['start', '', 'C:/blp/Wintrv/wintrv.exe'], shell=True)
            time.sleep(3)
            return True
        except Exception as e:
            print(f"Failed to open Bloomberg: {e}")
            return False
 
    def safe_click_and_type(self, coords: List[int], text: str, clear_first: bool = True) -> bool:
        """Safely click and type with error handling"""
        try:
            for attempt in range(self.retry_attempts):
                try:
                    pyautogui.moveTo(coords, duration=0.5)
                    pyautogui.click()
                    time.sleep(0.5)
                   
                    if clear_first:
                        pyautogui.hotkey('ctrl', 'a')
                        time.sleep(0.2)
                       
                    pyautogui.write(text)
                    time.sleep(0.5)
                    return True
                except Exception as e:
                    if attempt < self.retry_attempts - 1:
                        time.sleep(self.retry_delay)
                    else:
                        raise e
        except Exception as e:
            print(f"Failed to click and type at {coords}: {e}")
            return False
 
    def extract_number(self, text: str) -> float:
        """Improved number extraction with better error handling"""
        try:
            if not text or text == '0' or text.strip() == '':
                return 0.0
               
            # Remove any non-numeric characters except decimal point and minus sign
            cleaned_text = re.sub(r'[^\d.-]', '', text.strip())
           
            if not cleaned_text:
                return 0.0
               
            # Find all numbers (including negative and decimal)
            numbers = re.findall(r'-?\d+\.?\d*', cleaned_text)
           
            if numbers:
                return float(numbers[0])
            else:
                return 0.0
               
        except (ValueError, TypeError) as e:
            print(f"Could not extract number from '{text}': {e}")
            return 0.0
 
    def setup_bloomberg_options(self) -> bool:
        """Setup Bloomberg options page"""
        try:
            print("Setting up Bloomberg options...")
           
            # Open new tab
            pyautogui.hotkey('ctrl', 't')
            time.sleep(2)
           
            # Navigate to options pricing
            if not self.safe_click_and_type(self.coords['search_bar'], 'OVML PT APO'):
                return False
               
            pyautogui.press('enter')
            time.sleep(9)
           
            # Setup delivery days
            if not self.safe_click_and_type(self.coords['delivery'], '14'):
                return False
               
            # Setup barrels
            if not self.safe_click_and_type(self.coords['barrel_1'], '1'):
                return False
               
            # Setup period
            if not self.safe_click_and_type(self.coords['period'], '1'):
                return False
               
            print("Bloomberg options setup completed")
            return True
           
        except Exception as e:
            print(f"Failed to setup Bloomberg options: {e}")
            return False
 
    def get_premium_data(self, month: str, strikes: List[int]) -> List[List]:
        """Get premium data with enhanced error handling"""
        try:
            if self.check_stop():
                return [[strike, 0.0] for strike in strikes]
           
            print(f"Getting premium data for {month}")
            premium_data = [[strike, 0.0] for strike in strikes]
           
            # Set date
            if not self.safe_click_and_type(self.coords['date_input'], month):
                print(f"Failed to set date: {month}")
                return premium_data
               
            # Get premium for each strike
            for i, strike in enumerate(strikes):
                if self.check_stop():
                    return premium_data
               
                try:
                    # Set strike
                    if not self.safe_click_and_type(self.coords['Upper_strike'], str(strike)):
                        print(f"Failed to set strike: {strike}")
                        continue
                       
                    # Calculate
                    pyautogui.moveTo(self.coords['calc'], duration=0.5)
                    pyautogui.click()
                    time.sleep(3)
                   
                    # Get premium value
                    pyautogui.moveTo(self.coords['prem'], duration=0.5)
                    pyautogui.click()
                    pyautogui.click()
                    time.sleep(0.5)
                    pyautogui.hotkey('ctrl', 'c')
                    time.sleep(0.5)
                   
                    premium_text = pyperclip.paste()
                    premium_value = self.extract_number(premium_text)
                    premium_data[i][1] = premium_value
                   
                    print(f"Strike {strike}: Premium {premium_value}")
                    time.sleep(1)
                   
                except Exception as e:
                    print(f"Error getting premium for strike {strike}: {e}")
                    continue
                   
            return premium_data
           
        except Exception as e:
            print(f"Failed to get premium data for {month}: {e}")
            return [[strike, 0.0] for strike in strikes]
 
    def get_swap_reference(self) -> float:
        """Get swap reference with error handling"""
        try:
            time.sleep(1)
           
            pyautogui.moveTo(self.coords['swap'], duration=0.5)
            pyautogui.click()
            time.sleep(0.5)
            pyautogui.hotkey('ctrl', 'c')
            time.sleep(0.5)
           
            swap_text = pyperclip.paste()
            swap_value = self.extract_number(swap_text)
           
            print(f"Swap reference: {swap_value}")
            return swap_value
           
        except Exception as e:
            print(f"Failed to get swap reference: {e}")
            return 0.0
 
    def create_excel_workbook(self) -> Tuple[openpyxl.Workbook, str]:
        """Create or load Excel workbook"""
        try:
            if os.path.exists(self.filename):
                wb = openpyxl.load_workbook(self.filename)
                print(f"Loaded existing workbook: {self.filename}")
            else:
                wb = openpyxl.Workbook()
                wb.save(self.filename)
                print(f"Created new workbook: {self.filename}")
               
            # Create sheet with timestamp
            current_datetime = datetime.datetime.now()
            sheet_title = current_datetime.strftime('%Y-%m-%d-%H-%M')
           
            # Remove existing sheet with same title
            if sheet_title in wb.sheetnames:
                wb.remove(wb[sheet_title])
               
            ws = wb.create_sheet(title=sheet_title)
           
            # Set headers
            headers = [''] + [str(strike) for strike in self.strike] + ['Swap Ref']
            ws.append(headers)
           
            # Initialize rows
            for month in self.months:
                row_data = [month] + [''] * len(self.strike) + ['']
                ws.append(row_data)
               
            return wb, sheet_title
           
        except Exception as e:
            print(f"Failed to create Excel workbook: {e}")
            raise
 
    def populate_excel_data(self, wb: openpyxl.Workbook, sheet_title: str) -> bool:
        """Populate Excel with Bloomberg data"""
        try:
            ws = wb[sheet_title]
           
            for i, month in enumerate(self.months):
                if self.check_stop():
                    print("Data collection interrupted by user")
                    return False
               
                # Get premium data
                premium_data = self.get_premium_data(month, self.strike)
               
                if self.check_stop():
                    print("Data collection interrupted by user")
                    return False
               
                # Get swap reference
                swap_ref = self.get_swap_reference()
               
                # Write data to Excel
                row_num = i + 2
               
                for strike_index, (strike, premium) in enumerate(premium_data):
                    col_num = strike_index + 2
                    ws.cell(row=row_num, column=col_num, value=premium)
                   
                # Write swap reference
                ws.cell(row=row_num, column=len(self.strike) + 2, value=swap_ref)
               
            wb.save(self.filename)
            print("Excel data populated successfully")
            return True
           
        except Exception as e:
            print(f"Failed to populate Excel data: {e}")
            return False
       
    def create_enhanced_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        try:
            table_data = []
           
            for i, month in enumerate(self.months):
                month_data = [month]
               
                # Add single leg puts
                for strike in self.strike:
                    single_leg_premium = df.iloc[i, df.columns.get_loc(str(strike))]
                    month_data.append(single_leg_premium)
               
                # Add spreads for specific pairs only
                for pair in self.strike_pairs:
                    upper_strike, lower_strike = pair
                    upper_put = df.iloc[i, df.columns.get_loc(str(upper_strike))]
                    lower_put = df.iloc[i, df.columns.get_loc(str(lower_strike))]
                    spread_premium = round(upper_put - lower_put, 2)
                    month_data.append(spread_premium)
               
                # Add swap reference
                swap_ref = df.iloc[i, df.columns.get_loc('Swap Ref')]
                month_data.append(swap_ref)
               
                table_data.append(month_data)
           
            # Create column names
            single_leg_columns = [f'{strike}P' for strike in self.strike]
            spread_columns = [f'{pair[0]}-{pair[1]}' for pair in self.strike_pairs]
            columns = (['Month'] + single_leg_columns + spread_columns + ['Swap Ref'])
           
            enhanced_df = pd.DataFrame(table_data, columns=columns)
           
            # DYNAMIC CONVERSION: Converts '010127' to 'January 2027'
            enhanced_df['Month'] = pd.to_datetime(enhanced_df['Month'], format='%m01%y').dt.strftime('%B %Y')
           
            return enhanced_df
           
        except Exception as e:
            print(f"Failed to create enhanced DataFrame: {e}")
            return pd.DataFrame()
       
    def create_quarterly_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Create quarterly averages dynamically based on available dates"""
        try:
            if df.empty:
                return pd.DataFrame()
 
            temp_df = df.copy()
            # Parse 'January 2027' back into a datetime object for accurate grouping
            temp_df['Date'] = pd.to_datetime(temp_df['Month'], format='%B %Y')
           
            # Generate period formats (e.g., '2027Q1') and reformat to 'Q1 2027'
            temp_df['Quarter'] = temp_df['Date'].dt.to_period('Q').astype(str)
            temp_df['Quarter'] = temp_df['Quarter'].apply(lambda x: f"Q{x[-1]} {x[:4]}")
           
            # Group by the new Quarter label
            numeric_cols = df.select_dtypes(include=[np.number]).columns
            quarterly_df = temp_df.groupby('Quarter')[numeric_cols].mean().round(2).reset_index()
           
            # Ensure chronological order
            return quarterly_df
 
        except Exception as e:
            print(f"Failed to create quarterly data: {e}")
            return pd.DataFrame()
       
    def create_yearly_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """Create yearly averages including 1H and 2H dynamically for all years present"""
        try:
            if df.empty:
                return pd.DataFrame()
 
            yearly_data = []
            temp_df = df.copy()
            temp_df['Date'] = pd.to_datetime(temp_df['Month'], format='%B %Y')
            numeric_cols = df.select_dtypes(include=[np.number]).columns
           
            # Identify all unique years in the dataset
            unique_years = temp_df['Date'].dt.year.unique()
           
            for year in unique_years:
                year_df = temp_df[temp_df['Date'].dt.year == year]
               
                # Full Year Logic
                if len(year_df) == 12:
                    yearly_avg = year_df[numeric_cols].mean().round(2)
                    yearly_data.append({'Year': f"Cal {year}", **yearly_avg})
                elif len(year_df) > 0:
                    yearly_avg = year_df[numeric_cols].mean().round(2)
                    yearly_data.append({'Year': f"Cal {year} (YTD)", **yearly_avg})
               
                # 1H Logic (Months 1-6)
                h1_df = year_df[year_df['Date'].dt.month <= 6]
                if len(h1_df) == 6:
                    h1_avg = h1_df[numeric_cols].mean().round(2)
                    yearly_data.append({'Year': f"1H {year}", **h1_avg})
               
                # 2H Logic (Months 7-12)
                h2_df = year_df[year_df['Date'].dt.month >= 7]
                if len(h2_df) == 6:
                    h2_avg = h2_df[numeric_cols].mean().round(2)
                    yearly_data.append({'Year': f"2H {year}", **h2_avg})
                   
            return pd.DataFrame(yearly_data) if yearly_data else pd.DataFrame()
 
        except Exception as e:
            print(f"Failed to create yearly data: {e}")
            return pd.DataFrame()
       
    def _create_styled_markdown_table(self, data: pd.DataFrame) -> str:
        """Create clean markdown table with proper alignment"""
        lines = []
       
        # Header
        header = "| " + " | ".join(str(col) for col in data.columns) + " |"
        lines.append(header)
       
        # Separator with center alignment
        separator = "| " + " | ".join(":---:" for _ in data.columns) + " |"
        lines.append(separator)
       
        # Data rows
        for idx, row in data.iterrows():
            cells = []
            for col in data.columns:
                value = row[col]
                if isinstance(value, (int, float)) and not pd.isna(value):
                    if col not in ['Month', 'Quarter', 'Year']:
                        cells.append(f"{value:.2f}")
                    else:
                        cells.append(str(value))
                else:
                    cells.append(str(value))
           
            row_line = "| " + " | ".join(cells) + " |"
            lines.append(row_line)
       
        return "\n".join(lines)
   
    def _get_message_color(self, title: str) -> str:
        """Get Adaptive Card color based on message type"""
        if "Monthly" in title:
            return "Accent"  # Blue
        elif "Quarterly" in title:
            return "Good"    # Green
        elif "Yearly" in title:
            return "Attention" # Orange/Red
        else:
            return "Default"
   
    def _get_message_icon(self, title: str) -> str:
        """Get emoji icon based on message type"""
        if "Monthly" in title:
            return "📅"
        elif "Quarterly" in title:
            return "📊"
        elif "Yearly" in title:
            return "📈"
        else:
            return "📋"
       
    def send_teams_message(self, data: pd.DataFrame, title: str, sheet_title: str = None) -> bool:
        """Send strict Adaptive Card to Power Automate via standard requests"""
        try:
            if data.empty:
                return False
           
            timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            icon = self._get_message_icon(title)
            color = self._get_message_color(title)
           
            # Generate the markdown table string
            markdown_table = self._create_styled_markdown_table(data)
           
            # Build the strict Adaptive Card JSON payload
            adaptive_card_payload = {
                "type": "AdaptiveCard",
                "$schema": "http://adaptivecards.io/schemas/adaptive-card.json",
                "version": "1.4",
                "body": [
                    {
                        "type": "TextBlock",
                        "text": f"{icon} {title}",
                        "weight": "Bolder",
                        "size": "Medium",
                        "color": color
                    },
                    {
                        "type": "FactSet",
                        "facts": [
                            {"title": "Sheet:", "value": sheet_title if sheet_title else "Bloomberg Options Data"},
                            {"title": "Time:", "value": timestamp}
                        ]
                    },
                    {
                        "type": "TextBlock",
                        "text": markdown_table,
                        "wrap": True
                    },
                    {
                        "type": "TextBlock",
                        "text": f"📍 Source: Bloomberg Terminal | 📊 Records: {len(data)}",
                        "isSubtle": True,
                        "size": "Small",
                        "weight": "Bolder"
                    }
                ]
            }
           
            if not self.webhook_url:
                print(
                    "Power Automate webhook is not configured. Set "
                    "RFQ_POWER_AUTOMATE_WEBHOOK_URL in the environment."
                )
                return False

            print(f"Sending Adaptive Card for {title} to Power Automate...")
            response = requests.post(
                self.webhook_url,
                json=adaptive_card_payload,
                timeout=15,
            )
           
            if response.status_code in [200, 202]:
                print(f"✓ Successfully triggered flow for: {title}")
                return True
            else:
                # Avoid logging workflow response bodies because they can
                # contain operational identifiers or diagnostic material.
                print(f"✗ Failed. Status: {response.status_code}")
                return False
               
        except Exception as e:
            print(f"Failed to send Teams message: {e}")
            print(traceback.format_exc())
            return False
       
    def run_data_collection(self) -> bool:
        """Main data collection process"""
        try:
            print("\n" + "="*60)
            print("Starting Bloomberg data collection...")
            print("⚠️  Press ESC at any time to stop the bot")
            print("="*60 + "\n")
           
            if self.check_stop():
                return False
           
            if not self.validate_environment():
                return False
           
            if self.check_stop():
                return False
           
            if not self.open_bloomberg():
                return False
           
            if self.check_stop():
                return False
           
            if not self.setup_bloomberg_options():
                return False
           
            if self.check_stop():
                return False
           
            wb, sheet_title = self.create_excel_workbook()
           
            if self.check_stop():
                return False
           
            if not self.populate_excel_data(wb, sheet_title):
                return False
           
            if self.check_stop():
                return False
           
            df = pd.read_excel(self.filename, sheet_name=sheet_title)
           
            enhanced_df = self.create_enhanced_dataframe(df)
            if enhanced_df.empty:
                return False
           
            if self.check_stop():
                return False
           
            # Send messages with sheet title
            success_count = 0
            if self.send_teams_message(enhanced_df, "Bloomberg Options Data - Monthly", sheet_title):
                success_count += 1
           
            if self.check_stop():
                return False
           
            quarterly_df = self.create_quarterly_data(enhanced_df)
            if not quarterly_df.empty:
                if self.send_teams_message(quarterly_df, "Bloomberg Options Data - Quarterly", sheet_title):
                    success_count += 1
           
            if self.check_stop():
                return False
           
            yearly_df = self.create_yearly_data(enhanced_df)
            if not yearly_df.empty:
                if self.send_teams_message(yearly_df, "Bloomberg Options Data - Yearly Analysis", sheet_title):
                    success_count += 1
           
            print(f"\n✓ Successfully sent {success_count} message(s) to Teams")
            print("Data collection completed successfully")
            return True
           
        except Exception as e:
            print(f"Data collection failed: {e}")
            print(traceback.format_exc())
            return False
 
def main():
    """Main execution function"""
    try:
        print("\n" + "="*60)
        print("Bloomberg Options Bot")
        print("="*60)
       
        bot = BloombergBot()
       
        result = bot.run_data_collection()
       
        # Cleanup keyboard hook
        keyboard.unhook_all()
       
        if bot.should_stop:
            ctypes.windll.user32.MessageBoxW(0,
                "Bot was stopped by user (ESC pressed)",
                "Bloomberg Pricing Bot - Stopped",
                0x30)
        elif result:
            ctypes.windll.user32.MessageBoxW(0,
                "Bot completed successfully!",
                "Bloomberg Pricing Bot",
                0x1000)
        else:
            ctypes.windll.user32.MessageBoxW(0,
                "Bot encountered errors. Check console.",
                "Bloomberg Pricing Bot",
                0x30)
           
    except Exception as e:
        print(f"Main execution failed: {e}")
        print(traceback.format_exc())
        keyboard.unhook_all()
        ctypes.windll.user32.MessageBoxW(0, f"Critical error: {str(e)}", "Bloomberg Pricing Bot", 0x10)

if __name__ == '__main__':
    main()


