import asyncio
from telethon import TelegramClient
import config

async def main():
    # Use the same session name as main.py to reuse the login
    session_name = 'quotex_bot_session'
    
    print(f"Connecting using session '{session_name}'...")
    client = TelegramClient(session_name, config.API_ID, config.API_HASH)
    
    await client.start()
    
    print("\nfetching dialogs...\n")
    print(f"{'ID':<20} | {'Name'}")
    print("-" * 50)
    
    async for dialog in client.iter_dialogs():
        # Clean up the name for printing
        name = dialog.name.replace('\n', ' ').strip()
        print(f"{dialog.id:<20} | {name}")
        
    print("\nDone.")
    await client.disconnect()

if __name__ == '__main__':
    asyncio.run(main())
