import json
import logging
import os
from datetime import datetime
import gspread
from google.oauth2.service_account import Credentials
import config

logger = logging.getLogger(__name__)

# Scopes required for Google Sheets and Drive
SCOPES = [
    'https://www.googleapis.com/auth/spreadsheets',
    'https://www.googleapis.com/auth/drive'
]

def get_gspread_client():
    """Initialize and return a gspread client using service account info."""
    service_account_info = config.SERVICE_ACCOUNT_FILE
    
    if not service_account_info:
        logger.error("No SERVICE_ACCOUNT_FILE or content provided in config.")
        return None

    try:
        # Check if it's a JSON string (likely for Railway)
        if service_account_info.strip().startswith('{'):
            creds_dict = json.loads(service_account_info)
            creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        else:
            # Assume it's a file path
            if not os.path.exists(service_account_info):
                logger.error(f"Service account file not found: {service_account_info}")
                return None
            creds = Credentials.from_service_account_file(service_account_info, scopes=SCOPES)
            
        return gspread.authorize(creds)
    except Exception as e:
        logger.error(f"Failed to initialize Google Sheets client: {e}")
        return None

import asyncio

def log_trade_execution_sync(data: dict):
    """
    Log a trade execution to Google Sheets (Synchronous version).
    Expected keys in data:
        timestamp, asset, direction, duration, amount, result, profit, gale_step, channel
    """
    if not config.GOOGLE_SHEET_ID:
        logger.debug("Google Sheet ID not configured. Skipping log.")
        return

    client = get_gspread_client()
    if not client:
        return

    try:
        spreadsheet = client.open_by_key(config.GOOGLE_SHEET_ID)
        
        # Try to find or create the "QuotexTrades" sheet
        try:
            worksheet = spreadsheet.worksheet("QuotexTrades")
        except gspread.exceptions.WorksheetNotFound:
            # Create sheet and add header
            worksheet = spreadsheet.add_worksheet(title="QuotexTrades", rows="1000", cols="10")
            header = [
                "Timestamp", "Asset", "Direction", "Duration (s)", 
                "Amount", "Result", "Profit", "Gale Step", "Channel"
            ]
            worksheet.append_row(header)
            # Format header (bold)
            worksheet.format('A1:I1', {'textFormat': {'bold': True}})

        # Prepare row data
        row = [
            data.get("timestamp", datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
            data.get("asset", "Unknown"),
            data.get("direction", "Unknown").upper(),
            data.get("duration", 0),
            round(float(data.get("amount", 0)), 2),
            data.get("result", "Unknown"),
            round(float(data.get("profit", 0)), 2),
            data.get("gale_step", 0),
            data.get("channel", "Unknown")
        ]
        
        worksheet.append_row(row)
        logger.info(f"Successfully logged trade to Google Sheets: {data.get('asset')} {data.get('result')}")
        
    except Exception as e:
        logger.error(f"Error logging to Google Sheets: {e}")

async def log_trade_execution(data: dict):
    """Async wrapper for logging to Google Sheets."""
    await asyncio.to_thread(log_trade_execution_sync, data)

if __name__ == "__main__":
    # Test simple logging
    logging.basicConfig(level=logging.INFO)
    test_data = {
        "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "asset": "TEST_ASSET",
        "direction": "call",
        "duration": 60,
        "amount": 1.0,
        "result": "Win",
        "profit": 0.85,
        "gale_step": 0,
        "channel": "TestChannel"
    }
    asyncio.run(log_trade_execution(test_data))
