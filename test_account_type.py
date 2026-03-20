import asyncio
import os
import json
from dotenv import load_dotenv

# We need to simulate the Quotex client connection
from pyquotex.stable_api import Quotex

# Load the local .env to safely test
load_dotenv(".env.example") # using example to avoid credentials but we'll provide the json manually
load_dotenv() 

async def main():
    session_json_str = os.getenv("QUOTEX_SESSION_JSON")
    if not session_json_str:
        print("Missing QUOTEX_SESSION_JSON")
        return

    session_data = json.loads(session_json_str)

    client = Quotex(
        email=os.getenv("QUOTEX_EMAIL", "test@example.com"),
        password=os.getenv("QUOTEX_PASSWORD", "password"),
        lang="en",
        root_path="data",
        user_agent=session_data.get("user_agent")
    )
    
    print("Connecting...")
    status, error = await client.connect()
    if status:
        print(f"Connected successfully!")
        print(f"Default internal account type (isDemo): {client.api.account_type}")
        
        await client.change_account("PRACTICE")
        await asyncio.sleep(2)
        print(f"Account type after 'PRACTICE': {client.api.account_type}")

        await client.change_account("REAL")
        await asyncio.sleep(2)
        print(f"Account type after 'REAL': {client.api.account_type}")

        print("\nAttempting a test buy as PRACTICE...")
        await client.change_account("PRACTICE")
        await asyncio.sleep(2)
        
        # We'll just trace the payload structure and intercept before sending if possible, 
        # or just try a $1 trade which shouldn't fail due to "not_money" on demo.
        status, info = await client.buy(1, "EURUSD_otc", "call", 60)
        print(f"Buy status: {status}, info: {info}")
    else:
        print(f"Connection failed: {error}")

if __name__ == "__main__":
    asyncio.run(main())
