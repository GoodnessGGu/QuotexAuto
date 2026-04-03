import asyncio
import re
import sys
from datetime import datetime, timedelta
import pytz
from telethon import TelegramClient, events
from pyquotex.stable_api import Quotex
import config
import settings

# Regex pattern based on user provided format
# Example: NZD/CHF;10:55;PUT or NZD/CHF OTC;10:55;PUT or NZD/CHF (OTC);10:55;PUT
# Also handles spaces: USD/ARS; 17:45; PUT
SIGNAL_PATTERN = re.compile(r"(?P<asset>[A-Z]{3}/[A-Z]{3})(?P<otc>\s+(?:OTC|\(OTC\)))?\s*;\s*(?P<time>\d{2}:\d{2})\s*;\s*(?P<direction>PUT|CALL)", re.IGNORECASE)

# Global client variables
quotex_client = None
telegram_client = None
processed_signals = set()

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
        raw_asset = data['asset'].upper() # e.g. EUR/USD
        is_otc = bool(data['otc'])
        
        asset_name = settings.ASSET_MAPPING.get(raw_asset, raw_asset.replace("/", "")) # Fallback to removing slash
        
        if is_otc:
            asset_name = f"{asset_name}_otc"
        
        return {
            "asset": asset_name, # e.g. EURUSD or EURUSD_otc
            "time": data['time'],
            "direction": direction_str,
            "duration": settings.DEFAULT_DURATION
        }
    return None

async def wait_until(target_time_str):
    """
    Waits until the specified HH:MM time, handling timezone conversion.
    Returns True if waited successfully, False if time is in the past (too late).
    """
    try:
        # 1. Get current time in local system timezone (timezone aware)
        # using astimezone() without arguments converts to local system timezone
        now = datetime.now().astimezone() 
        
        # 2. Parse target time and attach the SIGNAL timezone
        target_time_naive = datetime.strptime(target_time_str, "%H:%M")
        
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        
        # Combine with TODAY's date but attach signal timezone
        target_time = signal_tz.localize(target_time_naive.replace(
            year=now.year, month=now.month, day=now.day
        ))
        
        # 3. Convert target time to LOCAL system timezone for comparison
        target_time_local = target_time.astimezone(now.tzinfo)
        
        print(f"DEBUG: Signal Time ({config.SIGNAL_TIMEZONE}): {target_time}, Local Trade Time: {target_time_local}, Now: {now}")

        # If target time is effectively now (within seconds) or future
        if target_time_local < now:
            if (now - target_time_local).total_seconds() > 60:
                print(f"Signal time {target_time_str} ({target_time_local.strftime('%H:%M:%S')} local) is in the past. Ignoring.")
                return False
                
        wait_seconds = (target_time_local - now).total_seconds()
        if wait_seconds > 0:
            print(f"Waiting {wait_seconds:.2f} seconds until {target_time_str} (Signal TZ)...")
            await asyncio.sleep(wait_seconds)
        
        return True
    except Exception as e:
        print(f"Error in timezone calculation: {e}. Check your SIGNAL_TIMEZONE setting.")
        return False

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
    duration = signal['duration']
    
    amount = settings.INITIAL_AMOUNT
    
    # Wait for entry time
    if not await wait_until(signal['time']):
        return

    async def check_asset_open(asset_name):
        """Helper to check if valid and open. Returns (is_open, actual_asset_name)"""
        try:
            check = await quotex_client.get_available_asset(asset_name, force_open=True)
            if settings.ENABLE_DEBUG_LOGS:
                print(f"DEBUG: Check {asset_name}: {check}")
            if not check: return (False, asset_name)
            
            # Extract actual asset name from response
            actual_name = asset_name
            if isinstance(check, (tuple, list)) and len(check) >= 1:
                actual_name = check[0]  # First element is usually the actual asset name
            
            is_open = False
            if isinstance(check, (tuple, list)):
                if len(check) > 2:
                    is_open = bool(check[2])
                elif len(check) == 2 and isinstance(check[1], (tuple, list)) and len(check[1]) >= 3:
                    is_open = bool(check[1][2])
            else:
                is_open = bool(check)
            
            return (is_open, actual_name)
        except Exception as e:
            print(f"Error checking asset {asset_name}: {e}")
            return (False, asset_name)

    # Check asset availability with smart fallback
    is_open, actual_asset = await check_asset_open(asset)
    
    # If API returned a different asset name (e.g., USDARS -> USDARS_otc), use it
    if actual_asset != asset and is_open:
        print(f"ℹ️ API returned variant: {asset} -> {actual_asset}")
        asset = actual_asset
    
    if not is_open:
        print(f"Asset {asset} is CLOSED. Attempting fallback...")
        alt_asset = None
        if "_otc" in asset:
            alt_asset = asset.replace("_otc", "")
        else:
            alt_asset = f"{asset}_otc"
            
        if alt_asset:
            print(f"Checking fallback asset: {alt_asset}...")
            is_open_alt, actual_alt = await check_asset_open(alt_asset)
            if is_open_alt:
                 print(f"✅ Fallback successful! Switching {asset} -> {actual_alt}")
                 asset = actual_alt
            else:
                 print(f"❌ Fallback asset {alt_asset} is also CLOSED. Aborting trade.")
                 return
        else:
             return

    current_martingale_step = 0
    max_steps = settings.MARTINGALE_STEPS
    
    while current_martingale_step <= max_steps:
        print(f"Executing Trade | Step: {current_martingale_step} | Asset: {asset} | Dir: {direction} | Amt: {amount}")
        
        # Ensure connection is being handled by the watchdog
        # Avoid manual await quotex_client.connect() here to prevent conflicts
        # unless it's a critical synchronization point.
        
        status, buy_info = await quotex_client.buy(amount, asset, direction, duration)
        
        if not status:
            print(f"❌ Error placing trade. Status: {status}")
            if settings.LOG_TRADE_DETAILS:
                print(f"   Trade Details: Asset={asset}, Amount={amount}, Direction={direction}, Duration={duration}")
                print(f"   API Response: {buy_info}")
            
            # Check if it's an asset availability issue
            recheck = await check_asset_open(asset)
            if not recheck:
                print(f"   Asset {asset} became unavailable during trade attempt.")
            
            print("   Aborting this trade attempt.")
            break 
            
        print(f"✅ Trade placed. ID: {buy_info.get('id')}")
        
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
            amount *= settings.MARTINGALE_MULTIPLIER
            # Martingale trade usually happens immediately after previous closes
            # So next loop iteration will place trade immediately.
            
            if current_martingale_step > max_steps:
                print("Max Martingale steps reached. Stopping.")
    

async def connection_watchdog():
    """
    Background task to ensure Quotex remains connected.
    """
    global quotex_client
    print("Starting Connection Watchdog...")
    while True:
        try:
            is_connected = await quotex_client.check_connect()
            if not is_connected:
                print("⚠️ Watchdog: Quotex disconnected. Attempting safe reconnection...")
                success, msg = await quotex_client.connect()
                if success:
                    print(f"✅ Watchdog: Reconnected successfully: {msg}")
                else:
                    print(f"❌ Watchdog: Reconnection failed: {msg}")
            
            # Check every 20 seconds
            await asyncio.sleep(20)
        except Exception as e:
            print(f"Error in Connection Watchdog: {e}")
            await asyncio.sleep(5)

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
            # Dedup check
            sig_key = (signal['asset'], signal['time'], signal['direction'])
            if sig_key in processed_signals:
                print(f"⚠️ Duplicate signal detected (Already processed): {sig_key}. Ignoring.")
                return
            
            processed_signals.add(sig_key)
            print(f"🚀 Signal Detected: {signal}")
            
            # Clean up old signals from cache to prevent memory growth (optional, simple approach)
            if len(processed_signals) > 100:
                processed_signals.clear() # crude clearing, or remove if date changed
                processed_signals.add(sig_key)

            await execute_martingale_trade(signal)
        else:
            print(f"⚠️ No valid signal found in message: '{text}'")

    await telegram_client.start()
    print(f"Telegram Listener Started. Watching for Channel ID: {config.CHANNEL_ID} (and variants)")
    
    # 3. Start Watchdog
    asyncio.create_task(connection_watchdog())
    
    print("Waiting for signals...")
    
    # Run forever
    await telegram_client.run_until_disconnected()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nExiting...")
