import asyncio
from telethon import TelegramClient
from telethon.sessions import StringSession
import os
from dotenv import load_dotenv

load_dotenv()

async def main():
    api_id = os.getenv("API_ID")
    api_hash = os.getenv("API_HASH")
    
    if not api_id or not api_hash:
        print("❌ Error: API_ID and API_HASH must be set in your .env file.")
        return

    print("\n--- Telegram StringSession Generator ---")
    print("This script will help you generate a session string for Railway.")
    
    session_type = input("\nWhich session do you want to generate?\n1. User Client (for signals)\n2. Bot Client (for UI)\nSelection (1/2): ")
    
    if session_type == "1":
        client = TelegramClient(StringSession(), int(api_id), api_hash)
        print("\nLogging in as USER...")
        await client.start()
    else:
        bot_token = os.getenv("BOT_TOKEN")
        if not bot_token:
            print("❌ Error: BOT_TOKEN must be set in your .env file.")
            return
        client = TelegramClient(StringSession(), int(api_id), api_hash)
        print("\nLogging in as BOT...")
        await client.start(bot_token=bot_token)

    session_string = client.session.save()
    print("\n✅ Session Generated Successfully!")
    print("\n--- COPY THE STRING BELOW ---")
    print(session_string)
    print("----------------------------\n")
    print("⚠️  KEEP THIS STRING SECRET! Anyone with this string can access your account.")
    print("Paste this into your Railway Environment Variables as:")
    if session_type == "1":
        print("TELEGRAM_USER_SESSION")
    else:
        print("TELEGRAM_BOT_SESSION")
    
    await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
