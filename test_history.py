import asyncio
import os
import json
import time
from dotenv import load_dotenv
from pyquotex.stable_api import Quotex

load_dotenv() 

async def main():
    session_json_str = os.getenv("QUOTEX_SESSION_JSON")
    session_data = json.loads(session_json_str)

    client = Quotex(
        email=os.getenv("QUOTEX_EMAIL", "test@example.com"),
        password=os.getenv("QUOTEX_PASSWORD", "password"),
        lang="en",
        root_path="data",
        user_agent=session_data.get("user_agent")
    )
    
    status, error = await client.connect()
    if status:
        print("Connected!")
        await client.change_account("PRACTICE")
        await asyncio.sleep(2)
        
        history = await client.get_history()
        print(f"History returned {len(history)} trades.")
        if history:
            print("Latest trade:")
            # sort by time just in case
            sorted_hist = sorted(history, key=lambda x: x.get('openTime', 0), reverse=True)
            print(json.dumps(sorted_hist[0], indent=2))
            
            # Print specifically the fields we check in telegram_bot.py
            t = sorted_hist[0]
            print("\nFields mapping in telegram_bot.py:")
            print(f"symbol: {t.get('symbol')}")
            print(f"amount: {t.get('amount')}")
            print(f"command: {t.get('command')}")
            print(f"open_time_timestamp: {t.get('open_time_timestamp')} vs openTime: {t.get('openTime')}")
    else:
        print("Failed to connect.")

    await client.close()

if __name__ == "__main__":
    asyncio.run(main())
