
import asyncio
from pyquotex.stable_api import Quotex
import logging
import os
from dotenv import load_dotenv

load_dotenv()

# Configure logging to see the browser output
logging.basicConfig(level=logging.INFO)

async def test_full_login():
    print("Testing FULL LOGIN FLOW...")
    
    email = os.getenv("QUOTEX_EMAIL")
    password = os.getenv("QUOTEX_PASSWORD")
    
    if not email or not password:
        print("ERROR: Credentials missing in .env")
        return

    bot = Quotex(email=email, password=password, lang="en")
    
    try:
        print(f"Connecting with {email}...")
        # Note: bot.connect() might prompt for PIN in terminal
        # Since we are running in background, we might catch it in logs
        connected, msg = await bot.connect()
        
        if connected:
            print(f"SUCCESS: Connected! {msg}")
            profile = await bot.get_profile()
            print(f"Profile: {profile.nick_name}, Balance: {profile.demo_balance}")
        else:
            print(f"FAILED: {msg}")
            
    except Exception as e:
        print(f"ERROR during test: {type(e).__name__}: {e}")

if __name__ == "__main__":
    asyncio.run(test_full_login())
