import os
from dotenv import load_dotenv

load_dotenv()

import sys

# Telegram Credentials
API_ID = os.getenv("API_ID")
API_HASH = os.getenv("API_HASH")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")  # Bot Token from BotFather
CHANNEL_ID = os.getenv("CHANNEL_ID")
SIGNAL_TIMEZONE = os.getenv("SIGNAL_TIMEZONE", "UTC") # Default to UTC if not set

# Try to convert CHANNEL_ID to int if it looks like one
if CHANNEL_ID and (CHANNEL_ID.isdigit() or (CHANNEL_ID.startswith('-') and CHANNEL_ID[1:].isdigit())):
    CHANNEL_ID = int(CHANNEL_ID)

if not API_ID or str(API_ID) == "your_api_id_here":
    print("❌ ERROR: API_ID is missing in .env file.")
    print("Please open .env and set API_ID, API_HASH, and CHANNEL_ID.")
    sys.exit(1)

try:
    API_ID = int(API_ID)
except ValueError:
    print("❌ ERROR: API_ID in .env must be an integer.")
    sys.exit(1)

if not API_HASH or API_HASH == "your_api_hash_here":
    print("❌ ERROR: API_HASH is missing in .env file.")
    sys.exit(1)


# Quotex Credentials
QUOTEX_EMAIL = os.getenv("QUOTEX_EMAIL")
QUOTEX_PASSWORD = os.getenv("QUOTEX_PASSWORD")

# Session Persistence (Railway/Headless)
TELEGRAM_STRING_SESSION = os.getenv("TELEGRAM_STRING_SESSION")
QUOTEX_SESSION_JSON = os.getenv("QUOTEX_SESSION_JSON")
