import asyncio
from pyquotex.stable_api import Quotex
import config
import logging
import json

# Minimal logging
logging.basicConfig(level=logging.ERROR)

async def main():
    q = Quotex(
        email=config.QUOTEX_EMAIL,
        password=config.QUOTEX_PASSWORD,
        lang="en"
    )
    
    print("Connecting...")
    connected, msg = await q.connect()
    if not connected:
        print(f"Failed to connect: {msg}")
        return

    # Wait for the first balance update
    print("Waiting for balance update...")
    for _ in range(50):
        if q.api.account_balance:
            break
        await asyncio.sleep(0.2)

    if q.api.account_balance:
        print("\n--- RAW ACCOUNT DATA ---")
        print(json.dumps(q.api.account_balance, indent=2))
        print("--- END RAW DATA ---\n")
        
        demo = q.api.account_balance.get("demoBalance", "N/A")
        live = q.api.account_balance.get("liveBalance", "N/A")
        
        print(f"Calculated Demo Balance: ${demo}")
        print(f"Calculated Live Balance: ${live}")
    else:
        print("No balance message received from server.")

    await q.close()

if __name__ == "__main__":
    asyncio.run(main())
