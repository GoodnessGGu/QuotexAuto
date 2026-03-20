import asyncio
import json
import os
from pathlib import Path
from pyquotex.stable_api import Quotex
from dotenv import load_dotenv

# Load credentials from .env
load_dotenv()

QUOTEX_EMAIL = os.getenv("QUOTEX_EMAIL")
QUOTEX_PASSWORD = os.getenv("QUOTEX_PASSWORD")
QUOTEX_USER_AGENT = os.getenv("QUOTEX_USER_AGENT", "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/119.0")

DATA_DIR = Path(".")

async def refresh_session():
    if not QUOTEX_EMAIL or not QUOTEX_PASSWORD:
        print("❌ Error: QUOTEX_EMAIL or QUOTEX_PASSWORD not found in .env file.")
        return

    print(f"--- Quotex Session Refresh ---")
    print(f"Email: {QUOTEX_EMAIL}")
    print(f"UA: {QUOTEX_USER_AGENT}")
    print("Connecting...")

    # Force delete local session.json to ensure fresh login
    session_file = DATA_DIR / "session.json"
    if session_file.exists():
        session_file.unlink()

    client = Quotex(
        email=QUOTEX_EMAIL,
        password=QUOTEX_PASSWORD,
        lang="en",
        root_path=str(DATA_DIR),
        user_agent=QUOTEX_USER_AGENT
    )

    try:
        connected, msg = await client.connect()
        if connected:
            print("\n✅ Login Successful!")
            
            # Read the newly generated session.json
            with open(session_file, "r") as f:
                session_data = json.load(f)
                
            # Ensure UA is in the JSON
            session_data["user_agent"] = QUOTEX_USER_AGENT
            
            json_string = json.dumps(session_data)
            
            print("\n" + "="*50)
            print("1. COPY THIS FOR RAILWAY 'QUOTEX_SESSION_JSON':")
            print("\n" + json_string + "\n")
            print("2. COPY THIS FOR RAILWAY 'QUOTEX_USER_AGENT':")
            print(f"\n{QUOTEX_USER_AGENT}\n")
            print("="*50)
            print("\nUpdate these variables on Railway and Restart the service.")
        else:
            print(f"\n❌ Login Failed: {msg}")
            if "captcha" in msg.lower() or "cloudflare" in msg.lower():
                print("Hint: Quotex is blocking automated login. Try running this on a different network or wait a while.")
    except Exception as e:
        print(f"\n❌ Error during refresh: {e}")
    finally:
        await client.close()

if __name__ == "__main__":
    asyncio.run(refresh_session())
