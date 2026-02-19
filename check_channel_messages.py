import asyncio
import sys
from telethon import TelegramClient
import config

if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')

async def main():
    session_name = 'quotex_bot_session'
    print(f"Connecting to Telegram (Session: {session_name})...")
    
    client = TelegramClient(session_name, config.API_ID, config.API_HASH)
    
    await client.start()
    
    channel_id = config.CHANNEL_ID
    print(f"Fetching last 10 messages from channel: {channel_id}...")
    
    try:
        # Fetch entities to make sure we can access the channel
        entity = await client.get_entity(channel_id)
        print(f"Connected to: {entity.title}\n")
        
        print("-" * 50)
        async for message in client.iter_messages(entity, limit=10):
            print(f"Date: {message.date}")
            print(f"Message ID: {message.id}")
            print(f"Content:\n{message.text}")
            print("-" * 50)
            
    except Exception as e:
        print(f"❌ Error: {e}")
        print("\nPossible issues:")
        print("1. The CHANNEL_ID in .env might be incorrect.")
        print("2. You might not be a member of this channel.")
        print("3. Telegram might require a specific entity type (try running list_channels.py to see all available).")

    await client.disconnect()

if __name__ == '__main__':
    asyncio.run(main())
