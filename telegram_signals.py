import asyncio
import re
import logging
import os
from datetime import datetime
from telethon import TelegramClient, events
import config
import settings
from pyquotex.stable_api import Quotex

# Configure Logging
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler('telegram_signals.log')
    ]
)
logger = logging.getLogger("TelegramSignals")

def parse_signal(text):
    text = text.upper()
    for pattern in settings.SIGNAL_PATTERNS:
        # Use DOTALL to allow matching across newlines if needed
        match = re.search(pattern, text, re.DOTALL)
        if match:
            groups = match.groupdict()
            asset = groups.get("asset")
            direction_raw = groups.get("direction")
            duration_str = groups.get("duration")
            
            # 1. Normalize Asset
            if asset:
                # Remove common separators and non-essential chars
                asset = asset.replace("/", "").replace(" ", "_").replace("-", "_").upper()
                # Normalize OTC suffix (handle -OTC, OTC, _OTC)
                if "OTC" in asset and not asset.endswith("_OTC"):
                    asset = asset.replace("OTC", "_OTC")
                asset = asset.replace("_OTC", "_otc")
                
                # Special cases for specific assets
                # e.g. SARCNY-OTC -> SARCNY_otc
                
                # Map to Quotex asset names from mapping
                asset = settings.ASSET_MAPPING.get(asset, asset)
            
            # 2. Map Direction
            direction = settings.DIRECTION_MAPPING.get(direction_raw)
            
            # 3. Parse duration to seconds
            duration = settings.DEFAULT_DURATION
            if duration_str:
                # Handle M1, M5 format
                if re.match(r"[MH]\d+", duration_str):
                    num = int(re.search(r"(\d+)", duration_str).group(1))
                    if duration_str.startswith("H"): duration = num * 3600
                    else: duration = num * 60
                else:
                    duration_match = re.search(r"(\d+)", duration_str)
                    if duration_match:
                        duration = int(duration_match.group(1)) * 60
            
            return {
                "asset": asset,
                "direction": direction,
                "duration": duration,
                "raw_direction": direction_raw
            }
    return None

class TelegramSignalBot:
    def __init__(self):
        self.quotex = None
        self.tg_client = None
        self.martingale_state = {} # {asset: step}

    async def start(self):
        logger.info("Initializing Telegram Signal Bot...")
        
        # 1. Handle Quotex Session Persistence
        session_data = None
        if config.QUOTEX_SESSION_JSON:
            import json
            try:
                session_data = json.loads(config.QUOTEX_SESSION_JSON)
                logger.info("Loaded Quotex session from environment variable.")
                # Write to disk as pyquotex expects it
                with open("session.json", "w") as f:
                    json.dump(session_data, f)
            except Exception as e:
                logger.error(f"Failed to parse QUOTEX_SESSION_JSON: {e}")

        # Initialize Quotex
        self.quotex = Quotex(
            email=config.QUOTEX_EMAIL,
            password=config.QUOTEX_PASSWORD,
            lang="en"
        )
        
        logger.info("Connecting to Quotex...")
        connected, msg = await self.quotex.connect()
        if not connected:
            logger.error(f"Quotex connection failed: {msg}")
            return

        logger.info("Quotex connected successfully.")
        
        # 2. Initialize Telegram with StringSession or local session
        from telethon.sessions import StringSession
        
        if config.TELEGRAM_STRING_SESSION:
            logger.info("Using StringSession for Telegram...")
            self.tg_client = TelegramClient(
                StringSession(config.TELEGRAM_STRING_SESSION), 
                config.API_ID, 
                config.API_HASH
            )
        else:
            logger.info("Using local session for Telegram...")
            self.tg_client = TelegramClient('quotex_bot_session', config.API_ID, config.API_HASH)
        
        @self.tg_client.on(events.NewMessage(chats=config.CHANNEL_ID))
        async def handler(event):
            await self.process_message(event)

        logger.info(f"Listening for signals in channel: {config.CHANNEL_ID}")
        await self.tg_client.start()
        await self.tg_client.run_until_disconnected()

    async def process_message(self, event):
        message_text = event.message.message
        logger.info(f"Received message: {message_text}")
        
        signal = parse_signal(message_text)
        if not signal:
            logger.info("Message is not a recognized signal. Skipping.")
            return
        
        asset = signal["asset"]
        direction = signal["direction"]
        duration = signal["duration"]
        
        logger.info(f"🚀 Detected Signal: {asset} | {direction.upper()} | {duration}s")
        
        # Execution logic
        await self.execute_trade(asset, direction, duration)

    async def execute_trade(self, asset, direction, duration):
        try:
            # Check Balance
            profile = await self.quotex.get_profile()
            balance = profile.get('demo_balance') if profile.get('is_demo') else profile.get('live_balance')
            logger.info(f"Current Balance: {balance}")

            # Calculate amount based on Martingale
            step = self.martingale_state.get(asset, 0)
            amount = settings.INITIAL_AMOUNT * (settings.MARTINGALE_MULTIPLIER ** step)
            
            if amount > balance:
                logger.error(f"Insufficient balance for trade: {amount} > {balance}")
                return

            logger.info(f"Placing trade: {asset} | {direction} | ${amount} | {duration}s")
            status, buy_info = await self.quotex.buy(amount, asset, direction, duration)
            
            if status:
                trade_id = buy_info.get('id')
                logger.info(f"✅ Trade placed successfully. ID: {trade_id}")
                
                # Wait for result
                logger.info(f"Waiting {duration} seconds for result...")
                await asyncio.sleep(duration + 2)
                
                # Check win
                win = await self.quotex.check_win(trade_id)
                if win:
                    logger.info(f"💰 WIN! Asset: {asset}")
                    self.martingale_state[asset] = 0
                else:
                    logger.info(f"❌ LOSS! Asset: {asset}")
                    if step < settings.MARTINGALE_STEPS:
                        self.martingale_state[asset] = step + 1
                        logger.info(f"Martingale increased to step {self.martingale_state[asset]} for {asset}")
                    else:
                        self.martingale_state[asset] = 0
                        logger.info(f"Max Martingale steps reached for {asset}. Resetting.")
            else:
                logger.error(f"❌ Trade failed to place: {buy_info}")

        except Exception as e:
            logger.error(f"Error executing trade: {e}", exc_info=True)

    async def stop(self):
        if self.quotex:
            await self.quotex.close()

if __name__ == "__main__":
    bot = TelegramSignalBot()
    try:
        asyncio.run(bot.start())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
    finally:
        asyncio.run(bot.stop())
