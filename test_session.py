import asyncio
import json
import os
import logging
from pyquotex.stable_api import Quotex

# Configure logging
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

async def test_session():
    if not os.path.exists("session.json"):
        print("session.json not found")
        return

    with open("session.json", "r") as f:
        session_data = json.load(f)

    print("Testing existing session.json...")
    logger.debug(f"Session data: {session_data}")
    q = Quotex(email="dummy", password="dummy") # Credentials shouldn't be needed with session
    q.set_session(
        user_agent=session_data.get("user_agent"),
        cookies=session_data.get("cookies"),
        ssid=session_data.get("token")
    )
    
    logger.debug("Attempting to connect...")
    connected, msg = await q.connect()
    if not connected:
        print(f"Failed to connect: {msg}")
        logger.error(f"Connection failed: {msg}")
        return

    logger.debug("Connected successfully!")

    print("Connected! Waiting for balance...")
    for _ in range(20):
        if q.api.account_balance:
            break
        await asyncio.sleep(0.5)

    if q.api.account_balance:
        print(f"SUCCESS: Demo: {q.api.account_balance.get('demoBalance')}, Live: {q.api.account_balance.get('liveBalance')}")
    else:
        print("No balance data received.")
    
    await q.close()

if __name__ == "__main__":
    asyncio.run(test_session())
