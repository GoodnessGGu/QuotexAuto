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
        

    print("Connected! Switching to PRACTICE account...")
    await q.change_account("PRACTICE")
    
    # Wait for the first balance update to ensure we are ready
    print("Waiting for balance update...")
    for _ in range(50):
        if q.api.account_balance:
            break
        await asyncio.sleep(0.2)

    # List some instruments to make sure we have the latest data
    print("Fetching instruments...")
    instruments = await q.get_instruments()
    otc_assets = [i[1] for i in instruments if "_otc" in i[1]]
    print(f"Available OTC assets (sample): {otc_assets[:5]}")

    asset = "EURUSD_otc"
    # Verify if EURUSD_otc is in instruments
    if asset not in [i[1] for i in instruments]:
        if otc_assets:
            asset = otc_assets[0]
            print(f"EURUSD_otc not found, using {asset} instead.")
        else:
            print("No OTC assets found!")
            await q.close()
            return

    amount = 1
    direction = "call"
    duration = 60 # 1 minute

    print(f"Executing trade: {amount} {asset} {direction} {duration}s")
    status, result = await q.buy(amount, asset, direction, duration)
    
    if status:
        print(f"Trade successful!")
        print(f"Full result: {json.dumps(result, indent=2)}")
    else:
        print(f"Trade failed: {result}")

    await q.close()

if __name__ == "__main__":
    asyncio.run(main())
