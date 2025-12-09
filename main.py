import asyncio
import re
import sys
from datetime import datetime, timedelta
from telethon import TelegramClient, events
from pyquotex.stable_api import Quotex
import config

# Regex pattern based on user provided format
# Example: NZD/CHF;10:55;PUT
# We also handle optional whitespace
SIGNAL_PATTERN = re.compile(r"(?P<asset>[A-Z]{3}/[A-Z]{3});(?P<time>\d{2}:\d{2});(?P<direction>PUT|CALL)", re.IGNORECASE)

# Global client variables
quotex_client = None
telegram_client = None

def parse_signal(message_text):
    """
    Parses the telegram message to extract signal details.
    """
    match = SIGNAL_PATTERN.search(message_text)
    if match:
        data = match.groupdict()
        direction = data['direction'].upper()
        # Map direction to API expectations
        direction_str = "call" if direction == "CALL" else "put"
        
        # Map asset name
        raw_asset = data['asset'].upper()
        asset_name = config.ASSET_MAPPING.get(raw_asset, raw_asset.replace("/", "")) # Fallback to removing slash
        
        return {
            "asset": asset_name,
            "time": data['time'],
            "direction": direction_str,
            "duration": 300 # Default to 5 minutes based on "5-minute expiration" in example
        }
    return None

async def wait_until(target_time_str):
    """
    Waits until the specified HH:MM time.
    Returns True if waited successfully, False if time is in the past (too late).
    """
    now = datetime.now()
    target_time = datetime.strptime(target_time_str, "%H:%M").replace(
        year=now.year, month=now.month, day=now.day
    )
    
    # If target time is effectively now (within seconds) or future
    if target_time < now:
        # Check if it's arguably close (e.g., we received it 10s late) or if it's for tomorrow?
        # Assuming intraday signals. If heavily in past, ignore.
        if (now - target_time).total_seconds() > 60:
            print(f"Signal time {target_time_str} is in the past. Ignoring.")
            return False
            
    wait_seconds = (target_time - now).total_seconds()
    if wait_seconds > 0:
        print(f"Waiting {wait_seconds:.2f} seconds until {target_time_str}...")
        await asyncio.sleep(wait_seconds)
    
    return True

async def check_result(asset, direction, duration, buy_info):
    """
    Monitors the trade result. 
    This simplifies the polling logic from examples/trade_bot.py
    """
    # Simply wait for the duration + buffer to check profit
    # Or start polling near the end.
    # The example polls price to determine win/loss early or at end.
    
    print(f"Monitoring trade for {duration} seconds...")
    await asyncio.sleep(duration + 2) # Wait for expiry
    
    # Check balance or last deal to confirm win/loss?
    # This API seems to lack a direct "get_trade_result_by_id".
    # We can infer from balance change or assume logic based on price check like in example.
    
    # Let's use the price checking logic from the example for higher accuracy
    open_price = buy_info['openPrice']
    if not open_price: # Fallback
         return 'Unknown'

    current_price = await quotex_client.get_realtime_price(asset)
    # This might return list of recent ticks
    if current_price:
        last_price = current_price[-1]['price']
        print(f"Open: {open_price}, Close (approx): {last_price}")
        
        if direction == "call":
             return "Win" if last_price > open_price else "Loss" if last_price < open_price else "Doji"
        else:
             return "Win" if last_price < open_price else "Loss" if last_price > open_price else "Doji"
    
    return "Unknown"
    

async def execute_martingale_trade(signal):
    """
    Executes the trade logic with Martingale.
    """
    asset = signal['asset']
    direction = signal['direction']
    duration = signal['duration'] # 5 minutes
    
    amount = config.INITIAL_AMOUNT
    
    # Wait for entry time
    if not await wait_until(signal['time']):
        return

    # Check asset availability
    asset_check = await quotex_client.get_available_asset(asset, force_open=True)
    if not asset_check or not asset_check[2]: # asset_check[2] is 'open' bool usually
         print(f"Asset {asset} is closed or unavailable.")
         return

    current_martingale_step = 0
    max_steps = config.MARTINGALE_STEPS
    
    while current_martingale_step <= max_steps:
        print(f"Executing Trade | Step: {current_martingale_step} | Asset: {asset} | Dir: {direction} | Amt: {amount}")
        
        # Ensure connection
        if not await quotex_client.check_connect():
             await quotex_client.connect()
        
        status, buy_info = await quotex_client.buy(amount, asset, direction, duration)
        
        if not status:
            print("Error placing trade. Retrying or aborting step.")
            # Could retry immediate, but for simplicity we break or retry same step
            break 
            
        print(f"Trade placed. ID: {buy_info.get('id')}")
        
        # Wait for outcome
        result = await check_result(asset, direction, duration, buy_info)
        print(f"Trade Result: {result}")
        
        if result == "Win":
            print("Profit! Routine complete.")
            break
        elif result == "Doji":
            print("Doji. Retrying same amount?")
            # Usually Doji means refund, so we might not increase martingale step or amount
            # Depending on strategy. Let's just break or retry same.
            break 
        else: # Loss
            print("Loss. preparing Martingale...")
            current_martingale_step += 1
            amount *= 2 # Double the amount
            # Martingale trade usually happens immediately after previous closes
            # So next loop iteration will place trade immediately.
            
            if current_martingale_step > max_steps:
                print("Max Martingale steps reached. Stopping.")
    

async def main():
    global quotex_client, telegram_client
    
    # 1. Initialize Quotex
    print("Connecting to Quotex...")
    quotex_client = Quotex(
        email=config.QUOTEX_EMAIL,
        password=config.QUOTEX_PASSWORD,
        lang="en"
    )
    connected, msg = await quotex_client.connect()
    if not connected:
        print(f"Failed to connect to Quotex: {msg}")
        return
    print("Quotex Connected!")

    # 2. Initialize Telegram
    # 2. Initialize Telegram
    print("Connecting to Telegram...")
    print(f"Configured CHANNEL_ID: {config.CHANNEL_ID}")
    
    # Using a session file usually creates 'anon.session'
    telegram_client = TelegramClient('quotex_bot_session', config.API_ID, config.API_HASH)
    
    # Listen to ALL messages but filter inside to handle ID format variations robustly
    @telegram_client.on(events.NewMessage) 
    async def handler(event):
        chat_id = event.chat_id
        text = event.raw_text
        
        # Robust ID matching
        # Telethon might return -100.. for channels, but user might provide positive ID.
        # We check exact match, negative match, or -100 prefix match.
        possible_ids = [config.CHANNEL_ID]
        if isinstance(config.CHANNEL_ID, int):
            if config.CHANNEL_ID > 0:
                possible_ids.append(-config.CHANNEL_ID) # -123456
                possible_ids.append(int(f"-100{config.CHANNEL_ID}")) # -100123456
            else:
                # If it's already negative, it might be the full ID
                pass
        
        if chat_id not in possible_ids:
             # Reduce noise: only print if it looks like a signal or if user really wants to see everything
             # print(f"DEBUG: Ignoring message from {chat_id} (Not in {possible_ids})")
             return

        print(f"✅ New Message in Target Channel ({chat_id}): {text[:50]}...")
        signal = parse_signal(text)
        if signal:
            print(f"🚀 Signal Detected: {signal}")
            await execute_martingale_trade(signal)
        else:
            print(f"⚠️ No valid signal found in message: '{text}'")

    await telegram_client.start()
    print(f"Telegram Listener Started. Watching for Channel ID: {config.CHANNEL_ID} (and variants)")
    print("Waiting for signals...")
    
    # Run forever
    await telegram_client.run_until_disconnected()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nExiting...")
