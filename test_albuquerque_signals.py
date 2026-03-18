import asyncio
import logging
import re
from datetime import datetime, timedelta
import os
import sys
import pytz

# Add the current working directory (project root) to sys.path
sys.path.append(os.getcwd())
import config

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from pyquotex.stable_api import Quotex

# --- Configuration ---
API_ID = config.API_ID
API_HASH = config.API_HASH
TARGET_CHANNEL_ID = config.CHANNELS.get("test_channel", -1003373351023)

QUOTEX_EMAIL = config.QUOTEX_EMAIL
QUOTEX_PASSWORD = config.QUOTEX_PASSWORD
ACCOUNT_MODE = "PRACTICE"
TRADE_AMOUNT = 1.0
MARTINGALE_STEPS = 2
MARTINGALE_MULTIPLIER = 2.0

# --- Telegram Client (In-Memory for stability on Windows) ---
client = TelegramClient(
    StringSession(""), 
    API_ID, API_HASH
)

quotex_client = None

# --- Signal Patterns ---
SIGNAL_PATTERNS = {
    "list_signals": re.compile(r"(?P<time>\d{2}:\d{2});(?P<asset>[A-Z]{3,8}(?:-OTC)?);(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL);(?P<duration>\d+)", re.IGNORECASE),
    "magic_trader": re.compile(r"(?P<asset>[A-Z]{3,5}/[A-Z]{3,5}(?:-OTC|\s*\(OTC\))?)\s*;\s*(?P<time>\d{2}:\d{2})\s*;\s*(?P<direction>PUT|CALL|BUY|SELL|UP|DOWN)", re.IGNORECASE),
    "dream_signals": re.compile(r"(?P<asset>[A-Z]{6}-OTC)\s+(?P<time>\d{2}:\d{2}):(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
    "elite_trader": re.compile(r"Asset:\s*(?P<asset>[A-Z]{3,5}/[A-Z]{3,5})\s*(?P<otc>\(OTC\))?[\s\S]*Direction:.*?(?P<direction>BUY|SELL|UP|DOWN|CALL|PUT)[\s\S]*Entry:\s*(?P<time>\d{2}:\d{2})", re.IGNORECASE),
    "bell_signal": re.compile(r"Trade:\s*(?P<asset>[A-Z\s/]+)\s*(?P<otc>\(OTC\))?[\s\S]*Timer:\s*(?P<duration>\d+)\s*minute[s]?[\s\S]*Entry:\s*(?P<time>\d{1,2}:\d{2}\s*(?:AM|PM))[\s\S]*Direction:\s*(?P<direction>BUY|SELL|UP|DOWN|CALL|PUT)", re.IGNORECASE),
    "albuquerque_v3": re.compile(r"(?P<asset>[A-Z]{3,8}(?:-OTC)?)\s+(?P<time>\d{1,2}:\d{2}):(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
}

_DURATION_RE = re.compile(r'(\d+)\s*minute[s]?\s*until\s*expir', re.IGNORECASE)

def parse_duration(text: str) -> int:
    m = _DURATION_RE.search(text)
    if m:
        return int(m.group(1)) * 60
    return 60 # Default to 1 min as requested

def get_progress_bar(percent, width=10):
    """Generate a visual progress bar string."""
    filled = int(width * percent / 100)
    bar = "█" * filled + "░" * (width - filled)
    return f"|{bar}| {percent:.0f}%"

def format_seconds(seconds):
    hours, rem = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"

async def wait_until(target_time_str, offset_seconds=0):
    """Wait until a specific HH:MM time with an offset. Prints live countdowns to terminal."""
    try:
        # For simplicity in test script, we assume UTC-3 as requested
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now_signal_tz = datetime.now(signal_tz)
        
        target_time_naive = datetime.strptime(target_time_str, "%H:%M")
        target_time = signal_tz.localize(target_time_naive.replace(
            year=now_signal_tz.year, month=now_signal_tz.month, day=now_signal_tz.day
        ))
        
        if target_time < now_signal_tz - timedelta(minutes=1):
            target_time = target_time + timedelta(days=1)
            
        now_local = datetime.now(pytz.utc).astimezone()
        target_time_local = target_time.astimezone(now_local.tzinfo)
        
        total_wait = (target_time_local - now_local).total_seconds() - offset_seconds
        
        if total_wait < -60:
            return False
            
        if total_wait > 0:
            start_time = time.time()
            while time.time() - start_time < total_wait:
                remaining = total_wait - (time.time() - start_time)
                if remaining <= 0: break
                
                # Terminal animation/countdown
                update_step = 5 if remaining > 15 else 1
                sys.stdout.write(f"\r\033[K⏳ Signal Entry in: {format_seconds(remaining)}...")
                sys.stdout.flush()
                await asyncio.sleep(update_step)
            print("\n🚀 Entering Trade Phase!", flush=True)

        return True
    except Exception as e:
        print(f"Error in timezone calculation: {e}", flush=True)
        return False

# --- Logging Setup ---
logging.basicConfig(
    format='%(asctime)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

async def init_quotex():
    global quotex_client
    if not quotex_client:
        print("Connecting to Quotex...", flush=True)
        user_agent = config.QUOTEX_USER_AGENT or "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/119.0"

        if config.QUOTEX_SESSION_JSON:
            try:
                import json
                session_data = json.loads(config.QUOTEX_SESSION_JSON)
                if config.QUOTEX_USER_AGENT:
                    session_data["user_agent"] = config.QUOTEX_USER_AGENT
                with open("session.json", "w") as f:
                    json.dump(session_data, f, indent=4)
                print("Quotex session restored from ENV.", flush=True)
            except Exception as e:
                print(f"Error loading session JSON: {e}", flush=True)

        quotex_client = Quotex(
            email=QUOTEX_EMAIL, password=QUOTEX_PASSWORD, 
            lang="en", root_path=".", user_agent=user_agent
        )
        connected, msg = await quotex_client.connect()
        if connected:
            print(f"Quotex Connected! Mode: {ACCOUNT_MODE}", flush=True)
            await quotex_client.change_account(ACCOUNT_MODE)
            await asyncio.sleep(1)
            balance = quotex_client.api.account_balance
            if balance:
                print(f"Balance: ${balance.get('demoBalance' if ACCOUNT_MODE == 'PRACTICE' else 'liveBalance', 0):.2f}", flush=True)
        else:
            print(f"Quotex Connection Failed: {msg}", flush=True)

async def execute_trade_with_martingale(asset, direction, duration, time_str, format_name):
    print(f"\n[TRADE] {asset} | {direction.upper()} | {format_name} | {time_str} | {duration}s", flush=True)
    
    # Wait until signal time if it's the first entry
    success = await wait_until(time_str)
    if not success:
        print(f"Signal for {time_str} was missed or invalid.", flush=True)
        return

    amount = TRADE_AMOUNT
    current_step = 0

    while current_step <= MARTINGALE_STEPS:
        step_label = "Entry" if current_step == 0 else f"Gale {current_step}"
        print(f"[{step_label}] Buying {asset} for ${amount:.2f}", flush=True)
        
        status, buy_info = await quotex_client.buy(amount, asset, direction, duration)
        if not status:
            print(f"Error: {buy_info}", flush=True)
            break
            
        trade_id = buy_info.get('id')
        print(f"Placed! ID: {trade_id}. Waiting for result...", flush=True)
        
        # --- Early Result Polling ---
        start_trade_time = time.time()
        # End progress bar loop 2 seconds before duration
        poll_start_offset = 2 
        while time.time() - start_trade_time < (duration - poll_start_offset):
            elapsed = time.time() - start_trade_time
            remaining = duration - elapsed
            percent = (elapsed / duration) * 100
            
            p_bar = get_progress_bar(percent)
            sys.stdout.write(f"\r\033[K💹 Trade Live ({step_label}) {p_bar} | {int(remaining)}s left")
            sys.stdout.flush()
            
            await asyncio.sleep(1)
            
        print("\n🔍 Polling for result (Early Detection)...", flush=True)

        try:
            # Start polling before the official end
            payout = await asyncio.wait_for(quotex_client.check_win(trade_id), timeout=30)
            if payout is None: break
            payout = round(float(payout), 2)
            compare_amount = round(float(amount), 2)

            if payout > compare_amount:
                print(f"✅ WIN! Payout: ${payout:.2f}", flush=True)
                break
            elif payout == compare_amount:
                print(f"➖ DOJI! Returned: ${payout:.2f}", flush=True)
                break
            else:
                print(f"❌ LOSS! Final: ${payout:.2f}", flush=True)
                current_step += 1
                amount *= MARTINGALE_MULTIPLIER
                if current_step <= MARTINGALE_STEPS:
                    print(f"Starting Gale {current_step}...", flush=True)
                else:
                    print("Max Martingale reached.", flush=True)
        except Exception as e:
            print(f"Result Error: {e}", flush=True)
            break

@client.on(events.NewMessage(chats=[TARGET_CHANNEL_ID]))
async def signal_handler(event):
    raw_text = event.raw_text
    # Sanitize for console printing on Windows
    safe_text = raw_text.encode('ascii', 'ignore').decode('ascii')
    print(f"\n[NEW MESSAGE] Channel {event.chat_id}:\n{safe_text}", flush=True)
    
    detected = []
    for name, pattern in SIGNAL_PATTERNS.items():
        for match in pattern.finditer(raw_text):
            data = match.groupdict()
            direction = "call" if data['direction'].upper() in ["UP", "CALL", "BUY"] else "put"
            raw_asset = data['asset'].upper()
            is_otc = bool(data.get('otc')) or "-OTC" in raw_asset or "(OTC)" in raw_asset
            clean_asset = raw_asset.replace("/", "").replace("-OTC", "").replace(" ", "").replace("(OTC)", "")
            if is_otc and not clean_asset.endswith("_otc"):
                clean_asset = f"{clean_asset}_otc"
            
            duration = int(data['duration']) * 60 if 'duration' in data else parse_duration(raw_text)
            
            # Time Normalization (Handle 11:40 PM -> 23:40)
            time_str = data['time'].strip().upper()
            if "AM" in time_str or "PM" in time_str:
                try:
                    # Clean up any extra spaces before AM/PM
                    t_clean = re.sub(r'\s+', ' ', time_str)
                    t_dt = datetime.strptime(t_clean, "%I:%M %p")
                    time_str = t_dt.strftime("%H:%M")
                except Exception as e:
                    print(f"Failed to parse AM/PM time '{time_str}': {e}", flush=True)

            detected.append({"asset": clean_asset, "time": time_str, "direction": direction, "duration": duration, "format": name})
            
    if not detected:
        print("No signal pattern matched.", flush=True)
        return

    if not quotex_client:
        await init_quotex()

    for sig in detected:
        print(f"PARSED: {sig['asset']} | {sig['direction']} | {sig['time']} | {sig['format'].upper()}", flush=True)
        asyncio.create_task(execute_trade_with_martingale(sig['asset'], sig['direction'], sig['duration'], sig['time'], sig['format']))

async def main():
    print("Starting Albuquerque Test...", flush=True)
    print(f"Target Channel: {TARGET_CHANNEL_ID}", flush=True)
    
    # Start Telegram FIRST so we can authorize even if Quotex is slow/looping
    await client.start()
    try:
        entity = await client.get_entity(TARGET_CHANNEL_ID)
        safe_title = entity.title.encode('ascii', 'ignore').decode('ascii')
        print(f"Linked to: {safe_title}", flush=True)
    except Exception as e:
        print(f"Entity error: {e}", flush=True)
        
    await init_quotex()
    print("Listening for signals...", flush=True)
    await client.run_until_disconnected()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped.", flush=True)

