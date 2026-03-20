import logging
from datetime import datetime
from google_sheets import log_trade_execution
import config

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print("Testing Google Sheets integration...")
    print(f"Sheet ID: {config.GOOGLE_SHEET_ID}")
    print(f"Service Account: {config.SERVICE_ACCOUNT_FILE}")
    
    test_data = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asset": "BTCUSD_TEST",
        "direction": "call",
        "duration": 60,
        "amount": 10.0,
        "result": "Win",
        "profit": 8.5,
        "gale_step": 0,
        "channel": "ManualTest"
    }
    
    try:
        log_trade_execution(test_data)
        print("\nSUCCESS: Test row sent. Please check your Google Sheet 'QuotexTrades'.")
    except Exception as e:
        print(f"\nFAILED: Test failed: {e}")
