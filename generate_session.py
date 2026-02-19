from telethon.sync import TelegramClient
from telethon.sessions import StringSession
import os
from dotenv import load_dotenv

load_dotenv()

API_ID = os.getenv('API_ID')
API_HASH = os.getenv('API_HASH')

if not API_ID or not API_HASH:
    print("❌ Error: API_ID and API_HASH must be set in your .env file.")
    exit(1)

print("Starting Telegram Session Generation...")
print("You will need to enter your phone number and the code sent to your Telegram.")

with TelegramClient(StringSession(), int(API_ID), API_HASH) as client:
    session_string = client.session.save()
    print("\n" + "="*50)
    print("✅ YOUR TELEGRAM STRING SESSION:")
    print("="*50)
    print(session_string)
    print("="*50)
    print("\nIMPORTANT: Copy the string above and save it as 'TELEGRAM_STRING_SESSION' in your Railway environment variables.")
    print("Do NOT share this string with anyone, as it gives full access to your Telegram account.")
