import asyncio
from telethon import TelegramClient
from telethon.tl.types import Channel
import config

async def main():
    print("Connecting to Telegram...")
    # Use the same session as the bot to reuse credentials
    client = TelegramClient('quotex_bot_session', config.API_ID, config.API_HASH)
    
    await client.start()
    print("\n--- Your Telegram Channels ---\n")
    
    # Iterate through all dialogs and filter for channels
    async for dialog in client.iter_dialogs():
        if dialog.is_channel:
            try:
                print(f"Name: {dialog.name}")
            except UnicodeEncodeError:
                # Fallback for environments with strict encoding (like some Windows shells)
                print(f"Name: {dialog.name.encode('ascii', 'ignore').decode('ascii')} [Emoji Removed]")
            print(f"ID: {dialog.id}")
            print("-" * 20)

    print("\nDone. Use these IDs in your .env or config.")
    await client.disconnect()

if __name__ == "__main__":
    asyncio.run(main())
