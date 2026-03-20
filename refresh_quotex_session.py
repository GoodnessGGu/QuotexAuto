import os
import asyncio
from pyquotex.stable_api import Quotex
from dotenv import load_dotenv

load_dotenv()

async def main():
    email = os.getenv("QUOTEX_EMAIL")
    password = os.getenv("QUOTEX_PASSWORD")
    
    if not email or not password:
        print("❌ Error: QUOTEX_EMAIL and QUOTEX_PASSWORD must be in .env")
        return

    print(f"Refreshing Quotex session for: {email}...")
    
    # Initialize Quotex (this will attempt login and update session.json automatically)
    client = Quotex(
        email=email,
        password=password,
        root_path=os.getcwd()
    )
    
    connected, msg = await client.connect()
    
    if connected:
        print("✅ Session Refreshed Successfully!")
        with open("session.json", "r") as f:
            session_json = f.read()
        print("\n--- COPY THE JSON BELOW TO RAILWAY (QUOTEX_SESSION_JSON) ---")
        print(session_json)
        print("----------------------------------------------------------\n")
    else:
        print(f"❌ Failed to refresh session: {msg}")
    
    await client.close()

if __name__ == "__main__":
    asyncio.run(main())
