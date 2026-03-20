
import asyncio
import json
import os
import sys
from pathlib import Path
from dotenv import load_dotenv

# Add current dir to path to import local modules
sys.path.append(r"c:\Users\GushEx\Documents\QuotexAuto")

from pyquotex.stable_api import Quotex
import config

async def main():
    # Setup Quotex client
    user_agent = config.QUOTEX_USER_AGENT or "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/119.0"
    
    # Handle session JSON
    if config.QUOTEX_SESSION_JSON:
        session_data = json.loads(config.QUOTEX_SESSION_JSON)
        session_file = Path(r"c:\Users\GushEx\Documents\QuotexAuto\data\session.json")
        session_file.parent.mkdir(parents=True, exist_ok=True)
        with open(session_file, "w") as f:
            json.dump(session_data, f, indent=4)

    client = Quotex(
        email=config.QUOTEX_EMAIL,
        password=config.QUOTEX_PASSWORD,
        lang="en",
        root_path=r"c:\Users\GushEx\Documents\QuotexAuto\data",
        user_agent=user_agent
    )
    
    connected, msg = await client.connect()
    if not connected:
        print(f"Failed to connect: {msg}")
        return

    print("Connected to Quotex. Fetching history...")
    history = await client.get_history()
    
    print("\n--- HISTORY SUMMARY ---")
    print(f"Total trades: {len(history)}")
    
    if history:
        # Print keys of the first trade
        first_trade = history[0]
        print(f"Keys: {list(first_trade.keys())}")
        print("\n--- FIRST 3 TRADES ---")
        for i, trade in enumerate(history[:3]):
            print(f"Trade {i}:")
            print(json.dumps(trade, indent=2))
            
    await client.api.close()

if __name__ == "__main__":
    asyncio.run(main())
