import asyncio
import sys
from telethon import TelegramClient
from telethon.sessions import StringSession
import os
from dotenv import load_dotenv

load_dotenv()

# Fix encoding for Windows terminal
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')

API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')

async def main():
    if not API_ID or not API_HASH:
        print("Error: API_ID and API_HASH must be set in your .env file.")
        return

    print("Starting Telegram Session Generation...")
    print("You will need to enter your phone number and the code sent to your Telegram.")

    # Using async context manager
    async with TelegramClient(StringSession(), int(API_ID), API_HASH) as client:
        session_string = client.session.save()
        print("\n" + "="*50)
        print("SUCCESS: YOUR TELEGRAM STRING SESSION:")
        print("="*50)
        print(session_string)
        print("="*50)
        print("\nIMPORTANT: Copy the string above and save it as 'TELEGRAM_STRING_SESSION' in your Railway environment variables.")
        print("Do NOT share this string with anyone, as it gives full access to your Telegram account.")

if __name__ == "__main__":
    asyncio.run(main())
