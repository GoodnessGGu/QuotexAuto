import asyncio
import signal
import sys
import codecs

# Force UTF-8 for console output on Windows
if sys.platform == 'win32':
    sys.stdout.reconfigure(encoding='utf-8')
    sys.stderr.reconfigure(encoding='utf-8')

import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytz
from telethon import TelegramClient, events, Button
from telethon.sessions import StringSession
from telethon.errors import FloodWaitError
from pyquotex.stable_api import Quotex
from google_sheets import log_trade_execution

import config
import settings

# Logging configuration
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Suppress noisy third-party loggers
logging.getLogger('websocket').setLevel(logging.WARNING)        # Hides "Sending ping" spam
logging.getLogger('telethon').setLevel(logging.WARNING)         # Hides internal update/diff messages
logging.getLogger('urllib3').setLevel(logging.WARNING)          # Hides HTTP retry noise

# State persistence
DATA_DIR = Path(os.getenv("DATA_DIR", "."))
STATE_FILE = DATA_DIR / "bot_state.json"

def load_state():
    # Load all configured channels from config.CHANNELS
    config_channels = list(config.CHANNELS.values())
    
    default_state = {
        "enabled_channels": config_channels,
        "account_mode": "PRACTICE",
        "trade_amount": settings.INITIAL_AMOUNT,
        "max_gale": settings.MARTINGALE_STEPS,
        "is_running": True,
        "sentiment_edge": False,
        "trade_history": []
    }
    if STATE_FILE.exists():
        try:
            with open(STATE_FILE, 'r') as f:
                saved = json.load(f)
                # Map old keys if they exist
                if "account_type" in saved:
                    saved["account_mode"] = saved.pop("account_type")
                if isinstance(saved.get("enabled_channels"), dict):
                    saved["enabled_channels"] = [int(k) for k, v in saved["enabled_channels"].items() if v]
                
                # Merge with defaults to ensure all keys exist
                for k, v in default_state.items():
                    if k not in saved:
                        saved[k] = v
                return saved
        except Exception as e:
            logger.error(f"Error loading state: {e}")
    return default_state

def save_state(state):
    # Convert any int keys to string for JSON if it was a dict, but we use lists
    with open(STATE_FILE, 'w') as f:
        json.dump(state, f, indent=4)


# ANSI Colors
CLR = {
    "HEADER": "\033[95m",
    "BLUE": "\033[94m",
    "CYAN": "\033[96m",
    "GREEN": "\033[92m",
    "YELLOW": "\033[93m",
    "RED": "\033[91m",
    "END": "\033[0m",
    "BOLD": "\033[1m",
}

def print_signal_summary(channel, asset, time, direction):
    """Prints a formatted summary of the detected signal."""
    try:
        icon = CLR['GREEN'] + "CALL" if direction == "call" else CLR['RED'] + "PUT"
        text = f"\n{CLR['HEADER']}--- SIGNAL DETECTED ---{CLR['END']}\n" \
               f"{CLR['BOLD']}NEW SIGNAL DETECTED{CLR['END']}\n" \
               f"{CLR['BLUE']}Source:    {CLR['END']}{channel}\n" \
               f"{CLR['BLUE']}Asset:     {CLR['END']}{asset}\n" \
               f"{CLR['BLUE']}Time:      {CLR['END']}{time} (UTC-3)\n" \
               f"{CLR['BLUE']}Direction: {CLR['END']}{icon}\n" \
               f"{CLR['CYAN']}{'='*40}{CLR['END']}\n"
        print(text)
    except UnicodeEncodeError:
        # Fallback for environments that still struggle with UTF-8
        print(f"Source:    {channel.encode('ascii', 'ignore').decode()}\n"
              f"Asset:     {asset}\n"
              f"Time:      {time}\n"
              f"Direction: {direction}")

def format_seconds(seconds):
    hours, rem = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"

_DURATION_PATTERNS = [
    re.compile(r'(\d+)\s*minute[s]?\s*(?:until\s*expir|of\s*operation)', re.IGNORECASE),
    re.compile(r'(?:time|timer|duration|expiry|exp):\s*(\d+)\s*m', re.IGNORECASE),
    re.compile(r'\bM(\d+)\b', re.IGNORECASE), # Matches "M5", "M15"
    re.compile(r'(\d+)\s*min', re.IGNORECASE)
]

def parse_duration(text: str) -> int:
    """Extract duration in seconds from signal text. Falls back to DEFAULT_DURATION."""
    for pattern in _DURATION_PATTERNS:
        m = pattern.search(text)
        if m:
            mins = int(m.group(1))
            if 1 <= mins <= 60: # Sanity check for options trading limits (1-60m)
                return mins * 60
                
    return settings.DEFAULT_DURATION

def get_progress_bar(percent, width=10):
    """Generate a visual progress bar string."""
    filled = int(width * percent / 100)
    bar = "█" * filled + "░" * (width - filled)
    return f"|{bar}| {percent:.0f}%"


state = load_state()

# Clients
from telethon.sessions import StringSession, MemorySession

user_sess = config.TELEGRAM_USER_SESSION
if user_sess:
    user_sess = user_sess.strip().strip('"').strip("'")
else:
    user_sess = str(DATA_DIR / 'quotex_bot_session')

user_client = TelegramClient(
    StringSession(user_sess) if config.TELEGRAM_USER_SESSION else user_sess, 
    config.API_ID, config.API_HASH
)

# Bot clients authenticated via BOT_TOKEN can benefit from persistent sessions to avoid re-auth limits.
bot_sess = config.TELEGRAM_BOT_SESSION
if bot_sess:
    bot_sess = bot_sess.strip().strip('"').strip("'")
else:
    bot_sess = MemorySession() # Default to memory if not provided

bot_client = TelegramClient(
    StringSession(bot_sess) if config.TELEGRAM_BOT_SESSION else bot_sess,
    config.API_ID, config.API_HASH
)
quotex_client = None
quotex_lock = asyncio.Lock() # Prevent concurrent trades on same WebSocket
START_TIME = datetime.now()

# Signal Patterns
SIGNAL_PATTERNS = {
    "list_signals": re.compile(r"(?P<time>\d{2}:\d{2});(?P<asset>[A-Z]{3,8}(?:-OTC)?);(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL);(?P<duration>\d+)", re.IGNORECASE),
    "magic_trader": re.compile(r"(?P<asset>[A-Z]{3,5}/[A-Z]{3,5})\s*;\s*(?P<time>\d{2}:\d{2})\s*;\s*(?P<direction>PUT|CALL|BUY|SELL|UP|DOWN)", re.IGNORECASE),
    "dream_signals": re.compile(r"(?P<asset>[A-Z]{3,5}/?[A-Z]{3,5})\s*(?P<otc>\(OTC\))?\s*(?P<time>\d{1,2}:\d{2})\s*(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
    "elite_trader": re.compile(r"Asset:\s*(?P<asset>[A-Z]{3,5}/[A-Z]{3,5})\s*(?P<otc>\(OTC\))?[\s\S]*Direction:.*?(?P<direction>BUY|SELL|UP|DOWN|CALL|PUT)[\s\S]*Entry:\s*(?P<time>\d{2}:\d{2})", re.IGNORECASE),
    "bell_signal": re.compile(r"Trade:\s*(?P<asset>[A-Z\s/]+)\s*(?P<otc>\(OTC\))?[\s\S]*Timer:\s*(?P<duration>\d+)\s*minute[s]?[\s\S]*Entry:\s*(?P<time>\d{1,2}:\d{2}\s*(?:AM|PM))[\s\S]*Direction:\s*(?P<direction>BUY|SELL|UP|DOWN|CALL|PUT)", re.IGNORECASE),
    "albuquerque_v3": re.compile(r"(?P<asset>[A-Z]{3,8}(?:-OTC)?)\s+(?P<time>\d{1,2}:\d{2}):(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
    "wolves_signals": re.compile(r"📊\s*(?P<asset>[A-Z]{3,5}/?[A-Z]{3,5}(?:-OTC)?)\s*(?P<time>\d{1,2}:\d{2})\s*(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
}

# Direction Mapping
DIRECTION_MAP = {
    "UP": "call",
    "DOWN": "put",
    "BUY": "call",
    "SELL": "put",
    "CALL": "call",
    "PUT": "put"
}

# Tracking
active_trades = {} # trade_id -> data
processed_signals = set()
channel_names = {} # id -> name mapping
pending_signals = {} # sig_key -> {"cancelled": bool, "msg_id": int}

def get_admin_id():
    return int(config.ADMIN_ID) if config.ADMIN_ID else None

async def init_quotex(force=False):
    global quotex_client
    
    # If forced, we reset everything
    if force:
        logger.warning("Forced Quotex re-initialization triggered.")
        if quotex_client:
            try: await quotex_client.close()
            except: pass
        quotex_client = None

    if not quotex_client:
        session_file = DATA_DIR / "session.json"
        
        # Determine User-Agent
        user_agent = config.QUOTEX_USER_AGENT or "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/119.0"

        # Handle environment-based session for Railway
        if config.QUOTEX_SESSION_JSON:
            try:
                session_data = json.loads(config.QUOTEX_SESSION_JSON)
                if config.QUOTEX_USER_AGENT:
                    session_data["user_agent"] = config.QUOTEX_USER_AGENT
                with open(session_file, "w") as f:
                    json.dump(session_data, f, indent=4)
                print(f"{CLR['CYAN']}Quotex session restored from environment variable.{CLR['END']}")
                logger.info("Quotex session restored from environment variable.")
            except Exception as e:
                logger.error(f"Failed to load QUOTEX_SESSION_JSON: {e}")

        quotex_client = Quotex(
            email=config.QUOTEX_EMAIL,
            password=config.QUOTEX_PASSWORD,
            lang="en",
            root_path=str(DATA_DIR),
            user_agent=user_agent
        )
        
        try:
            connected, msg = await quotex_client.connect()
        except Exception as e:
            connected, msg = False, str(e)
            logger.error(f"Initial connection crash: {e}")

        # If connection fails or crashes, try ONE fresh login without the session file
        if not connected:
            print(f"{CLR['YELLOW']}Retrying with fresh login... (Internal error or session expired){CLR['END']}")
            logger.warning(f"Connection failed ({msg}). Retrying with fresh login...")
            
            if session_file.exists():
                session_file.unlink() # Delete session file to force fresh login
            
            try:
                # Re-initialize for a clean state
                quotex_client = Quotex(
                    email=config.QUOTEX_EMAIL,
                    password=config.QUOTEX_PASSWORD,
                    lang="en",
                    root_path=str(DATA_DIR),
                    user_agent=user_agent
                )
                connected, msg = await quotex_client.connect()
            except Exception as e:
                connected, msg = False, str(e)
                logger.error(f"Redo connection crash: {e}")

        if connected:
            print(f"{CLR['GREEN']}{CLR['BOLD']}Quotex Connected Successfully!{CLR['END']}")
            await quotex_client.change_account(state["account_mode"])
        else:
            print(f"{CLR['RED']}{CLR['BOLD']}Quotex Connection Failed: {msg}{CLR['END']}")
            logger.error(f"Quotex connection failed: {msg}")

async def resilient_ensure_connected(force=False):
    """Verify session is alive (via balance check) and re-init if needed. Returns True if OK."""
    global quotex_client
    if not quotex_client:
        await init_quotex()
        if not quotex_client: return False

    now = time.time()
    last_msg = quotex_client.api.last_message_time or 0
    idle_time = now - last_msg

    # If forced or extremely stale, perform a full re-init
    if force or idle_time > 60:
        logger.warning(f"Forced Quotex re-initialization triggered (idle {idle_time:.1f}s).")
        await init_quotex(force=True)
        return quotex_client is not None and quotex_client.api.account_balance is not None

    # Soft check: if we got a message recently, assume we are good
    if idle_time < 20 and await quotex_client.check_connect():
        return True

    # Check connection health
    if not await quotex_client.check_connect():
        logger.warning(f"Connection lost (idle {idle_time:.1f}s). Reconnecting...")
        await quotex_client.connect()

    # Verify session integrity via balance fetch
    try:
        # Clear local cache to ensure we get a FRESH update from the socket
        quotex_client.api.account_balance = None
        
        # poll for balance with 3s timeout - using 0.5s intervals for faster verification
        for i in range(7):
            if quotex_client.api.account_balance:
                return True
            # Proactively send heartbeats to wake up the socket
            try: quotex_client.api.websocket.wss.send('2')
            except Exception as e:
                logger.error(f"WebSocket send failed ({e}). Aborting balance poll.")
                break
            await asyncio.sleep(0.5)
        
        # If no balance, try to force a profile fetch to wake it up
        try:
            profile = await asyncio.wait_for(quotex_client.get_profile(), timeout=3)
            # If HTTP works but WS doesn't, we might need a socket restart
            if profile and quotex_client.api.account_balance:
                return True
        except:
            pass

        # If still no balance, session might be stale - trigger forced re-init
        logger.error(f"Session verification failed (No Balance after {idle_time:.1f}s). Forcing re-login...")
        await init_quotex(force=True)
        return quotex_client is not None and quotex_client.api.account_balance is not None
    except Exception as e:
        logger.error(f"Error during session verification: {e}")
        return False


# --- LOGIC UTILS ---

async def wait_until(target_time_str, offset_seconds=0, telegram_msg=None, base_text=""):
    try:
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now_signal_tz = datetime.now(signal_tz)
        
        target_time_naive = datetime.strptime(target_time_str, "%H:%M")
        target_time = signal_tz.localize(target_time_naive.replace(
            year=now_signal_tz.year, month=now_signal_tz.month, day=now_signal_tz.day
        ))
        
        if target_time < now_signal_tz - timedelta(minutes=1):
            target_time = target_time + timedelta(days=1)
            
        now_local = datetime.now(pytz.utc).astimezone() # Ensure timezone aware
        target_time_local = target_time.astimezone(now_local.tzinfo)
        
        total_wait = (target_time_local - now_local).total_seconds() - offset_seconds
        
        if total_wait < -10:
            logger.warning(f"Skipping signal for {target_time_str}: Arrived too late ({abs(total_wait):.1f}s past target).")
            return False # Already passed
            
        if total_wait > 0:
            # If we are waiting for more than 12 hours, it's likely for the next day
            if total_wait > 43200:
                logger.info(f"Signal for {target_time_str} is scheduled for tomorrow (wait: {format_seconds(total_wait)}).")
            
            # If we have a telegram message, update it live
            if telegram_msg:
                start_time = time.time()
                while time.time() - start_time < total_wait:
                    remaining = total_wait - (time.time() - start_time)
                    if remaining <= 0: break
                    
                    # Update every 5 seconds if far away, every 1s if close
                    update_step = 5 if remaining > 15 else 1
                    
                    # Heartbeat during final seconds (T-5 or less) to ensure the socket is 'hot'
                    if remaining < 5:
                        try: quotex_client.api.websocket.wss.send('2')
                        except: pass

                    try:
                        time_display = format_seconds(remaining)
                        new_text = f"{base_text}\n\n⏳ **Status**: `Ready in {time_display}`"
                        await telegram_msg.edit(new_text)
                    except: pass # Catch flood errors or message deleted
                    
                    await asyncio.sleep(update_step)
            else:
                # Fallback to standard sleep
                if offset_seconds == 0:
                    print(f"{CLR['YELLOW']}⏳ Precision wait: {total_wait:.2f}s remaining...{CLR['END']}")
                else:
                    readable_wait = format_seconds(total_wait)
                    print(f"{CLR['YELLOW']}⏳ Waiting {readable_wait} until warm-up phase...{CLR['END']}")
                await asyncio.sleep(total_wait)
        
        return True
    except Exception as e:
        logger.error(f"Error in timezone calculation: {e}")
        return False

async def check_result(asset, direction, duration, buy_info, stake):
    """Wait for the official server-side trade result using check_win."""
    trade_id = buy_info.get('id')
    if not trade_id:
        logger.error("No trade ID found in buy_info. Cannot check result.")
        return 'Unknown'
    
    logger.info(f"Waiting for result on trade {trade_id} (up to {duration + 10}s)...")
    try:
        # check_win returns the net profit: positive = win, negative = loss, zero = doji
        profit = await asyncio.wait_for(
            quotex_client.check_win(trade_id),
            timeout=duration + 30
        )
        
        if profit is None:
            return 'Unknown'
            
        profit = round(float(profit), 2)
        logger.info(f"Trade {trade_id} result: profit={profit} (stake={stake})")
        
        if profit > 0:
            return 'Win', profit
        elif profit == 0:
            return 'Doji', 0.0
        else:
            return 'Loss', profit
    except asyncio.TimeoutError:
        logger.error(f"Timeout waiting for result on trade {trade_id}")
        return 'Unknown', 0.0
    except Exception as e:
        logger.error(f"Error checking result: {e}")
        return 'Unknown', 0.0

async def resilient_buy(amount, asset, direction, duration):
    """Attempt to buy, but check history if connection fails. Returns (status, buy_info)."""
    # Quick connectivity check before buying
    if not await resilient_ensure_connected():
        return False, "Failed to ensure Quotex connection"

    from pyquotex import global_value
    global_value.check_websocket_if_error = False
    global_value.websocket_error_reason = None
    
    # --- Quick Pre-Trade Asset Verification ---
    _, asset_open_info = await quotex_client.get_available_asset(asset, force_open=False)
    if not asset_open_info or asset_open_info[0] is None or not asset_open_info[2]:
        logger.error(f"Asset {asset} closed or unavailable right before entry. Aborting.")
        return False, f"Asset {asset} is closed"

    # --- WebSocket Buy attempt ---
    max_buy_attempts = 2 # Allow one rapid retry if time permits
    for attempt in range(max_buy_attempts):
        try:
            # Use a Lock to ensure only one 'buy' request is pending at a time on the WebSocket.
            async with quotex_lock:
                # Reduced timeout to 12s - binary trades need speed.
                status, buy_info = await asyncio.wait_for(
                    quotex_client.buy(amount, asset, direction, duration),
                    timeout=12
                )
            
            # Validation: If it returned a trade, is it the RIGHT one?
            if isinstance(buy_info, dict) and 'asset' in buy_info:
                b_asset = buy_info.get('asset', '').upper()
                target_clean = asset.upper().replace("-OTC", "").replace("_OTC", "").replace("/", "").strip()
                b_asset_clean = b_asset.upper().replace("-OTC", "").replace("_OTC", "").replace("/", "").strip()
                
                if b_asset_clean != target_clean:
                    logger.warning(f"API returned IRRELEVANT trade: {b_asset} vs expected {asset}. Treating as failure.")
                    status = False
                    buy_info = f"Mismatched Asset: {b_asset}"

            if status:
                return status, buy_info
            
            original_error = buy_info
            logger.warning(f"Buy attempt {attempt+1} failed via WebSocket for {asset}: {buy_info}.")
            
            # If the error is something like "Connection closed", don't retry here - let the loop end and check history
            if "Connection" in str(buy_info): break

        except asyncio.TimeoutError:
            original_error = "WebSocket Timeout"
            logger.warning(f"WebSocket attempt {attempt+1} timeout while opening {asset}.")
            if attempt == 0:
                # Rapid reconnect attempt during timeout if we haven't sent too many
                try: 
                    quotex_client.api.websocket.wss.send('2') # Heartbeat to check if alive
                except: pass
        except Exception as e:
            original_error = str(e)
            logger.exception(f"Exception during buy attempt {attempt+1} for {asset}: {e}.")
            break # Break on serious exceptions
        
        # If we failed but still very early in the candle, try one more time quickly
        # This catch is mainly for "silent" timeouts where the request was never sent.
        await asyncio.sleep(1) # Tiny pause before retry
    
    # Connection error or timeout - check history as last resort
    
    # Connection error or timeout - check history
    # 1st attempt
    await asyncio.sleep(5)
    try:
        matched_trade = await _find_trade_in_history(asset, amount, direction)
        if matched_trade:
            return True, matched_trade
        
        # 2nd attempt after longer wait (sometimes Quotex is slow)
        logger.info("Trade not found in 1st history check. Waiting 10s for 2nd check...")
        await asyncio.sleep(10)
        matched_trade = await _find_trade_in_history(asset, amount, direction)
        if matched_trade:
            return True, matched_trade
            
    except Exception as e:
        logger.error(f"Failed to fetch history for resilience: {e}")

    return False, f"{original_error}/Trade not found in history"

async def _find_trade_in_history(asset, amount, direction):
    """Helper to find a matching trade in the recent history."""
    try:
        history = await quotex_client.get_history()
        if not history:
            logger.debug("History is empty (or HTTP error).")
            return None
        
        now_ts = int(time.time())
        target_asset = asset.upper().replace("-OTC", "").replace("_OTC", "").replace("/", "").strip()
        
        for trade in history:
            t_asset_full = trade.get('symbol', '').upper()
            t_asset = t_asset_full.upper().replace("-OTC", "").replace("_OTC", "").replace("/", "").strip()
            
            t_amount = float(trade.get('amount', 0))
            t_command = trade.get('command') # 0=call, 1=put
            t_dir = "call" if t_command == 0 else "put"
            t_time = int(trade.get('open_time_timestamp', 0))
            
            if t_time > 1e11:
                t_time //= 1000

            time_diff = abs(now_ts - t_time)
            amount_diff = abs(t_amount - amount)

            # Match criteria: Same asset, same amount, same direction, within last 3 minutes (leeway)
            if (t_asset == target_asset and 
                amount_diff < 0.01 and 
                t_dir == direction and 
                time_diff < 180): 
                
                logger.info(f"Matched 'lost' trade in history: {trade.get('ticket')} (Time diff: {time_diff}s)")
                return {'id': trade.get('ticket'), 'amount': t_amount}
            
            # Log near misses for debugging
            if t_asset == target_asset and time_diff < 600:
                logger.debug(f"Near miss in history: {t_asset} {t_dir} ${t_amount} (diffs: time={time_diff}s, amt={amount_diff})")
    except:
        pass
    return None

async def resilient_check_result(asset, direction, duration, buy_info, stake):
    """Check result, but fallback to history if WebSocket check fails."""
    result, profit = await check_result(asset, direction, duration, buy_info, stake)
    if result != 'Unknown':
        return result, profit
        
    logger.warning(f"Result 'Unknown' via WebSocket for {asset}. Checking history fallback...")
    trade_id = buy_info.get('id')
    if not trade_id:
        return 'Unknown', 0.0

    # Retry history check up to 3 times if not found
    for attempt in range(3):
        try:
            history = await quotex_client.get_history()
            for trade in history:
                if str(trade.get('ticket')) == str(trade_id):
                    profit = float(trade.get('profit', 0))
                    logger.info(f"History fallback: trade {trade_id} profit={profit}")
                    if profit > 0: return 'Win', profit
                    if profit == 0: return 'Doji', 0.0
                    return 'Loss', profit
            
            logger.debug(f"Trade {trade_id} not found in history (attempt {attempt+1}/3). Retrying...")
            await asyncio.sleep(4) # Wait and retry
        except Exception as e:
            logger.error(f"Failed to fetch history result (attempt {attempt+1}): {e}")
            await asyncio.sleep(2)
        
    return 'Unknown', 0.0

async def execute_martingale_trade(signal, silent=False):
    asset = signal['asset']
    direction = signal['direction']
    duration = signal['duration']
    time_str = signal['time']
    sig_key = signal.get('sig_key')
    channel_name = signal.get('channel_name', 'Unknown')
    admin_id = get_admin_id()
    notify_msg = None  # The signal notification message
    
    dir_icon = "🟢 CALL" if direction == "call" else "🔴 PUT"
    
    # --- Send Signal Detected Notification to Admin ---
    if admin_id and sig_key and not silent:
        # Calculate wait time for display
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now_tz = datetime.now(signal_tz)
        try:
            target_naive = datetime.strptime(time_str, "%H:%M")
            target_dt = signal_tz.localize(target_naive.replace(year=now_tz.year, month=now_tz.month, day=now_tz.day))
            if target_dt < now_tz - timedelta(minutes=1):
                target_dt += timedelta(days=1)
            wait_secs = max(0, (target_dt - now_tz).total_seconds())
            wait_display = format_seconds(wait_secs)
        except:
            wait_display = "soon"

        text = (
            f"📡 **SIGNAL INCOMING**\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 **ASSET**    : `{asset}`\n"
            f"⏰ **TIME**     : `{time_str}`\n"
            f"📈 **ACTION**   : **{dir_icon}**\n"
            f"⏱️ **DURATION** : `{duration}s`\n"
            f"🛠️ **FORMAT**   : `{signal.get('source_format', 'Unknown')}`\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📡 **SOURCE**   : `{channel_name}`"
        )
        cancel_btn = [[Button.inline("❌ Cancel Trade", data=f"cancel_{sig_key}".encode())]]
        try:
            notify_msg = await bot_client.send_message(admin_id, text, buttons=cancel_btn)
        except Exception as e:
            logger.error(f"Failed to send signal notification: {e}")
    
    # --- Wait until warm-up time ---
    if not await wait_until(time_str, offset_seconds=20, telegram_msg=notify_msg, base_text=text):
        if notify_msg:
            try:
                await notify_msg.edit(notify_msg.text + "\n\n⚠️ _Signal expired — skipped._", buttons=None)
            except: pass
        pending_signals.pop(sig_key, None)
        return
    
    # Check cancellation
    if sig_key and pending_signals.get(sig_key, {}).get('cancelled'):
        print(f"{CLR['YELLOW']}Trade for {asset} was cancelled by admin.{CLR['END']}")
        pending_signals.pop(sig_key, None)
        return

    print(f"{CLR['CYAN']}Warm-up: Preparing connection for {asset}...{CLR['END']}")
    if not await resilient_ensure_connected():
        print(f"{CLR['RED']}Failed to establish stable Quotex session for {asset}.{CLR['END']}")
        pending_signals.pop(sig_key, None)
        return
    
    if not state["is_running"]:
        logger.info(f"Bot stopped during warm-up. Trade cancelled.")
        pending_signals.pop(sig_key, None)
        return

    # --- WARMUP: Resolve final asset NOW (before countdown) ---
    # Check if the asset is open; if not, switch to OTC variant immediately
    resolved_asset, asset_open_info = await quotex_client.get_available_asset(asset, force_open=True)
    
    # Guard: skip if asset doesn't exist on Quotex at all (neither regular nor OTC)
    if not asset_open_info or asset_open_info[0] is None:
        # Explicitly try the _otc variant before giving up
        otc_asset = f"{asset}_otc" if not asset.endswith("_otc") else asset
        if otc_asset != asset:
            logger.warning(f"{asset} not found. Retrying with OTC variant: {otc_asset}")
            try:
                print(f"{CLR['YELLOW']}\u26a0\ufe0f {asset} not found. Trying OTC: {otc_asset}...{CLR['END']}")
            except UnicodeEncodeError:
                print(f"WARNING: {asset} not found. Trying OTC: {otc_asset}...")
            resolved_asset, asset_open_info = await quotex_client.get_available_asset(otc_asset, force_open=True)

        # If still not found after OTC attempt, skip the trade
        if not asset_open_info or asset_open_info[0] is None:
            logger.warning(f"Asset {asset} (and OTC variant) not found in instruments. Skipping.")
            try:
                print(f"{CLR['YELLOW']}\u26d4 {asset} not found on Quotex (regular or OTC). Skipped.{CLR['END']}")
            except UnicodeEncodeError:
                print(f"SKIP: {asset} not found on Quotex (regular or OTC).")
            if admin_id:
                try:
                    await bot_client.send_message(
                        admin_id,
                        f"\u26d4 **Trade Skipped**\n`{asset}` not available on Quotex (checked regular + OTC)."
                    )
                except: pass
            if notify_msg:
                try: await notify_msg.edit(f"\u26d4 **Trade Skipped**\n`{asset}` not found (regular or OTC).", buttons=None)
                except: pass
            pending_signals.pop(sig_key, None)
            return
        # OTC variant worked - use it
        resolved_asset = otc_asset


    if resolved_asset != asset:
        try:
            print(f"{CLR['YELLOW']}\u26a0\ufe0f {asset} is closed. Switching to {resolved_asset}{CLR['END']}")
        except UnicodeEncodeError:
            print(f"SWITCH: {asset} is closed. Switching to {resolved_asset}")
        logger.info(f"Asset switch during warmup: {asset} -> {resolved_asset}")
        if admin_id:
            try:
                await bot_client.send_message(
                    admin_id,
                    f"\u26a0\ufe0f **Asset Switch**\n`{asset}` is closed \u2014 trading `{resolved_asset}` instead."
                )
            except: pass
        asset = resolved_asset
        signal['asset'] = resolved_asset  # Keep signal state consistent
        
    # --- Final Pre-Trade Re-Readiness Check (T-10s) ---
    # We call resilient_ensure_connected one last time to wake up the socket.
    # If the socket has been silent for more than 40s, we force a full re-initialization.
    idle_limit = 40
    last_msg = quotex_client.api.last_message_time or 0
    if (time.time() - last_msg) > idle_limit:
        print(f"{CLR['YELLOW']}⚡ Pre-trade recovery: Socket idle for {time.time()-last_msg:.1f}s. Re-initializing...{CLR['END']}")
        await resilient_ensure_connected(force=True)
    else:
        await resilient_ensure_connected()

    # --- Precision Wait (T-0) ---
    if not await wait_until(time_str, offset_seconds=0, telegram_msg=notify_msg, base_text=text):
        pending_signals.pop(sig_key, None)
        return

    # --- Sentiment Edge (Pullback Entry) ---
    if state.get("sentiment_edge", False):
        print(f"{CLR['CYAN']}🎯 Sentiment Edge Active: Waiting for pullback/edge...{CLR['END']}")
        if notify_msg:
            try: await notify_msg.edit(f"🎯 **Sentiment Edge Active**\nWatching `{asset}` for better entry...", buttons=None)
            except: pass
        
        edge_found = False
        start_wait = time.time()
        while time.time() - start_wait < 180: # Max 3 minutes
            # Get sentiment
            # pyquotex updates realtime_sentiment in WebSocket client
            sentiment = quotex_client.api.realtime_sentiment.get(asset)
            if sentiment:
                buy_pct = sentiment['sentiment']['buy']
                sell_pct = sentiment['sentiment']['sell']
                
                # Entry condition: Wait for price/sentiment to move slightly AGAINST the signal
                # If CALL, we want a dip (sell volume high or price low)
                if direction == "call":
                    # If sell sentiment is high (>55%), it's a dip/pullback
                    if sell_pct >= 55:
                        edge_found = True
                        print(f"{CLR['GREEN']}✅ Edge Found: Sell Sentiment {sell_pct}% (Dip recognized){CLR['END']}")
                        break
                else: # PUT
                    # If buy sentiment is high (>55%), it's a spike/pullback
                    if buy_pct >= 55:
                        edge_found = True
                        print(f"{CLR['GREEN']}✅ Edge Found: Buy Sentiment {buy_pct}% (Spike recognized){CLR['END']}")
                        break
            
            await asyncio.sleep(1)
        
        if not edge_found:
            print(f"{CLR['YELLOW']}Sentiment Edge timeout: No pullback found. Skipping trade.{CLR['END']}")
            if notify_msg:
                try: await notify_msg.edit(f"⚠️ **Sentiment Edge Skip**\nNo pullback found for `{asset}` in 3 mins.", buttons=None)
                except: pass
            pending_signals.pop(sig_key, None)
            return

    # Update notification: Executing
    if notify_msg:
        try:
            await notify_msg.edit(
                f"⚡ **EXECUTING TRADE**\n"
                f"━━━━━━━━━━━━━━━━━━\n"
                f"📊 **ASSET**  : `{asset}`\n"
                f"📈 **ACTION** : **{dir_icon}**\n"
                f"⏳ **STATUS** : `In Progress...`",
                buttons=None
            )
        except: pass
    pending_signals.pop(sig_key, None)
    
    amount = state["trade_amount"]
    current_martingale_step = 0
    max_steps = state.get("max_gale", settings.MARTINGALE_STEPS)
    gale_history = []
    
    # Asset is already resolved during warmup phase above
    while current_martingale_step <= max_steps:
        step_label = "Entry" if current_martingale_step == 0 else f"Gale {current_martingale_step}"
        print(f"{CLR['BOLD']}EXEC: {step_label} | {asset} | {direction.upper()} | ${amount:.2f}{CLR['END']}")
        
        # Update notification for Gale steps
        if current_martingale_step > 0 and notify_msg:
            try:
                await notify_msg.edit(
                    f"🔄 **MARTINGALE PROGRESS**\n"
                    f"━━━━━━━━━━━━━━━━━━\n"
                    f"📊 **STEP**   : `Gale {current_martingale_step}`\n"
                    f"💰 **AMOUNT** : `${amount:.2f}`\n"
                    f"⏳ **STATUS** : `Waiting for Open...`"
                )
            except: pass

        status, buy_info = await resilient_buy(amount, asset, direction, duration)
        
        if not status:
            logger.error(f"Error placing trade: {buy_info}")
            if admin_id:
                try:
                    await bot_client.send_message(admin_id, f"❌ **Trade Error** for `{asset}`\n`{buy_info}`")
                except: pass
            break
            
        trade_id = buy_info.get('id')
        expiry = datetime.now() + timedelta(seconds=duration)
        active_trades[trade_id] = {"asset": asset, "direction": direction, "amount": amount, "expiry": expiry}
        
        # --- Early Result Polling ---
        start_trade_time = time.time()
        poll_start_offset = 2
        while time.time() - start_trade_time < (duration - poll_start_offset):
            elapsed = time.time() - start_trade_time
            remaining = duration - elapsed
            percent = (elapsed / duration) * 100
            
            if notify_msg:
                try:
                    p_bar = get_progress_bar(percent)
                    new_text = f"{text}\n\n💹 **Status**: `Trade Live ({step_label})`\n`{p_bar}`\n⏳ `Ends in {int(remaining)}s`"
                    await notify_msg.edit(new_text)
                except: pass
            
            await asyncio.sleep(2) # Refresh bar every 2 seconds
            if remaining <= poll_start_offset: break

        # Final Verification
        if notify_msg:
            try: await notify_msg.edit(text + f"\n\n🔍 **Status**: `Verifying {step_label} (Early Detection)...`")
            except: pass

        result, profit = await resilient_check_result(asset, direction, duration, buy_info, amount)
        active_trades.pop(trade_id, None)
        
        gale_history.append({"step": step_label, "amount": amount, "result": result, "profit": profit})
        print(f"{CLR['GREEN'] if result == 'Win' else CLR['RED'] if result == 'Loss' else CLR['YELLOW']}  ↳ {step_label}: {result} (PnL: {profit:.2f}){CLR['END']}")
        
        # Log to Google Sheets
        try:
            await log_trade_execution({
                "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "asset": asset,
                "direction": direction,
                "duration": duration,
                "amount": amount,
                "result": result,
                "profit": profit,
                "gale_step": current_martingale_step,
                "channel": channel_name
            })
        except Exception as e:
            logger.error(f"Failed to log step to Google Sheets: {e}")
        
        if result in ("Win", "Doji"):
            # Stop Martingale on Win or Doji (Draw)
            break
        
        current_martingale_step += 1
        amount *= settings.MARTINGALE_MULTIPLIER
        if current_martingale_step > max_steps:
            print(f"{CLR['RED']}Max Martingale steps reached.{CLR['END']}")
    
    # --- Send Result Summary to Admin ---
    if admin_id and gale_history:
        final_trade = gale_history[-1]
        final = final_trade['result']
        
        # Calculate Total PnL across all steps (Entries + Gales)
        total_pnl = sum(g.get('profit', 0.0) for g in gale_history)
        
        # Determine the header string
        if final == "Win":
            result_header = "✅ **WIN**"
        elif final == "Doji":
            result_header = "➖ **DOJI** (Draw)"
        else:
            result_header = "❌ **LOSS**"
            
        # Add the total PnL format
        pnl_formatted = f"+${total_pnl:.2f} 🟩" if total_pnl > 0 else f"-${abs(total_pnl):.2f} 🟥" if total_pnl < 0 else "$0.00 ⬜"
        
        # Prepare history block
        gale_lines = ""
        for g in gale_history:
            g_icon = "✅" if g['result'] == "Win" else "❌" if g['result'] == "Loss" else "➖"
            g_profit = g.get('profit', 0.0)
            g_profit_str = f"(+{g_profit:.2f})" if g_profit > 0 else f"({g_profit:.2f})"
            gale_lines += f"  {g_icon} {g['step']}: `${g['amount']:.2f}` {g_profit_str}\n"
        
        summary = (
            f"🏆 **TRADE COMPLETED**\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📊 **ASSET**  : `{asset}`\n"
            f"📈 **ACTION** : **{dir_icon}**\n"
            f"✨ **RESULT** : **{result_header}**\n"
            f"💰 **NET PnL** : **{pnl_formatted}**\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"📋 **HISTORY** :\n{gale_lines}"
            f"━━━━━━━━━━━━━━━━━━"
        )
        try:
            await bot_client.send_message(admin_id, summary)
        except Exception as e:
            logger.error(f"Failed to send trade result: {e}")

    # --- Log to persistent history ---
    if gale_history:
        final_result = gale_history[-1]['result']
        history_entry = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "asset": asset,
            "direction": direction,
            "channel": channel_name,
            "result": final_result,
            "steps": len(gale_history) - 1, # 0 = Entry, 1 = Gale 1, etc.
            "history": gale_history
        }
        if "trade_history" not in state:
            state["trade_history"] = []
        state["trade_history"].append(history_entry)
        
        # Keep last 100 trades to avoid massive state file
        if len(state["trade_history"]) > 100:
            state["trade_history"] = state["trade_history"][-100:]
            
        save_state(state)

@bot_client.on(events.NewMessage(pattern='/start'))
async def start_handler(event):
    await send_main_menu(event.chat_id)

@bot_client.on(events.NewMessage(pattern=r'/amount(?:\s+(.+))?'))
async def amount_handler(event):
    admin_id = get_admin_id()
    if event.sender_id != admin_id:
        await event.reply("⛔ Unauthorized.")
        return
    match = event.pattern_match.group(1)
    if not match:
        curr = state.get("trade_amount", settings.INITIAL_AMOUNT)
        await event.reply(f"💵 **Current Trade Amount**: `${curr}`\n\nUsage: `/amount 10`")
        return
    try:
        new_amount = float(match.strip())
        if new_amount <= 0:
            raise ValueError
        state["trade_amount"] = new_amount
        save_state(state)
        await event.reply(f"✅ **Trade Amount Updated!**\n\n💵 New Amount: `${new_amount}`")
        print(f"{CLR['GREEN']}💵 Trade amount set to ${new_amount}{CLR['END']}")
    except ValueError:
        await event.reply("❌ Invalid amount. Usage: `/amount 10`")

@bot_client.on(events.NewMessage(pattern=r'/gale(?:\s+(.+))?'))
async def gale_handler(event):
    admin_id = get_admin_id()
    if event.sender_id != admin_id:
        await event.reply("⛔ Unauthorized.")
        return
    match = event.pattern_match.group(1)
    if not match:
        curr = state.get("max_gale", settings.MARTINGALE_STEPS)
        await event.reply(f"🔄 **Current Max Gale**: `{curr}`\n\nUsage: `/gale 2` (0 = no gale)")
        return
    try:
        new_gale = int(match.strip())
        if new_gale < 0:
            raise ValueError
        state["max_gale"] = new_gale
        save_state(state)
        label = "disabled" if new_gale == 0 else f"{new_gale} gale(s)"
        await event.reply(f"✅ **Max Gale Updated!**\n\n🔄 Martingale: `{label}`")
        print(f"{CLR['GREEN']}🔄 Max gale set to {new_gale}{CLR['END']}")
    except ValueError:
        await event.reply("❌ Invalid number. Usage: `/gale 2`")

@bot_client.on(events.NewMessage(pattern=r'/signals(?:\s+([\s\S]+))?'))
async def signals_dm_handler(event):
    admin_id = get_admin_id()
    if event.sender_id != admin_id:
        await event.reply("⛔ Unauthorized.")
        return
    
    text = event.pattern_match.group(1)
    if not text:
        await event.reply("📖 **Usage**: `/signals [list of signals]`\n\nExample:\n`/signals 14:15;USDCHF;PUT;5`")
        return
    
    # We can just reuse the logic from user_handler by calling it or refactoring it
    # For simplicity, we'll let user_handler detect it as a regular message if it matches patterns
    # But since it's a command, pattern.finditer(text) will work.
    await process_text_signals(text, event, is_dm=True)

@bot_client.on(events.NewMessage(pattern='/help'))
async def help_handler(event):
    amount = state.get("trade_amount", settings.INITIAL_AMOUNT)
    gale = state.get("max_gale", settings.MARTINGALE_STEPS)
    mode = state.get("account_mode", "PRACTICE")
    running = "🟢 Running" if state.get("is_running") else "🔴 Stopped"
    help_text = (
        "🤖 **Quotex Auto Bot — Commands**\n"
        "━━━━━━━━━━━━━━━━━━━━━━━\n"
        "📋 **General**\n"
        "  `/start` — Open main menu\n"
        "  `/help` — Show this message\n\n"
        "📥 **Manual Entry**\n"
        "  `/signals [list]` — Paste signals directly\n\n"
        "💰 **Settings**\n"
        f"  `/amount [value]` — Set trade amount *(current: ${amount})*\n"
        f"  `/gale [n]` — Set max Martingale gales *(current: {gale})*\n\n"
        "⚙️ **Bot Control**\n"
        "  `/shutdown` — Gracefully stop the bot\n\n"
        "📊 **Current Status**\n"
        f"  Status: {running}\n"
        f"  Account: `{mode}`\n"
        "━━━━━━━━━━━━━━━━━━━━━━━\n"
        "_You can also use the keyboard buttons in the main menu._"
    )
    await event.reply(help_text)

@bot_client.on(events.NewMessage(pattern='/shutdown'))
async def shutdown_handler(event):
    # Check if admin
    admin_id = int(config.ADMIN_ID) if config.ADMIN_ID else None
    if event.sender_id != admin_id:
        await event.reply("⛔ **Unauthorized**: Only the administrator can shutdown the bot.")
        return
        
    await event.reply("🛑 **Shutting down...** Goodbye!")
    print(f"{CLR['RED']}{CLR['BOLD']}🛑 Shutdown command received from Admin.{CLR['END']}")
    
    # Give some time for the message to be sent
    await asyncio.sleep(2)
    
    # Disconnect both clients to exit main()
    await user_client.disconnect()
    await bot_client.disconnect()

async def send_main_menu(chat_id):
    # Main menu now uses Reply Buttons (Keyboard)
    buttons = [
        [Button.text("💰 Balance"), Button.text("📊 Status")],
        [Button.text("📡 Channels"), Button.text("🔄 Switch Account")],
        [Button.text("📜 History"), Button.text("🎯 Edge: ON" if state.get("sentiment_edge") else "🎯 Edge: OFF")],
        [Button.text("🛑 Stop Bot" if state["is_running"] else "▶️ Start Bot")]
    ]
    
    mode = state["account_mode"]
    status_icon = "🟢" if state["is_running"] else "🔴"
    msg = f"**Quotex Auto Bot** {status_icon}\nMode: `{mode}`\nSelect an option from the keyboard below:"
    await bot_client.send_message(chat_id, msg, buttons=buttons)

@bot_client.on(events.NewMessage)
async def reply_handler(event):
    if event.is_private:
        text = event.raw_text
        if text == "💰 Balance":
            await handle_balance(event)
        elif text == "📊 Status":
            await handle_status(event)
        elif text == "📜 History":
            await handle_history(event)
        elif text == "📡 Channels":
            await handle_channels(event)
        elif text == "🔄 Switch Account":
            await handle_switch_account(event)
        elif "Edge:" in text:
            state["sentiment_edge"] = not state.get("sentiment_edge", False)
            save_state(state)
            await send_main_menu(event.chat_id)
        elif "Bot" in text: # Start/Stop
            state["is_running"] = not state["is_running"]
            save_state(state)
            await send_main_menu(event.chat_id)

@bot_client.on(events.CallbackQuery)
async def callback_handler(event):
    data = event.data
    chat_id = event.chat_id
    
    try:
        if data == b"main_menu":
            await send_main_menu(chat_id)
        elif data == b"balance":
            await handle_balance(event)
        elif data == b"status":
            await handle_status(event)
        elif data == b"history":
            await handle_history(event)
        elif data == b"channels":
            await handle_channels(event)
        elif data == b"switch_account":
            await handle_switch_account(event)
        elif data.startswith(b"ch_toggle_"):
            await handle_toggle_channel(event)
        elif data.startswith(b"cancel_"):
            sig_key = data.decode().replace("cancel_", "")
            if sig_key in pending_signals:
                pending_signals[sig_key]['cancelled'] = True
                await event.answer("✅ Trade cancelled!", alert=True)
                try:
                    await event.edit(
                        event.message.text + "\n\n🚫 _Trade cancelled by admin._",
                        buttons=None
                    )
                except: pass
            else:
                await event.answer("⚠️ Trade already executing or expired.", alert=True)
    except Exception as e:
        if "MessageNotModifiedError" in str(e):
            pass 
        else:
            logger.error(f"Error in callback: {e}")

async def handle_balance(event):
    # Use resilient check to reconnect if needed before fetching balance
    connected = await resilient_ensure_connected()
    if not connected:
        if hasattr(event, 'answer'):
            await event.answer("⚠️ Quotex is disconnected. Reconnecting failed.", alert=True)
        else:
            await event.reply("⚠️ Quotex is disconnected and could not be reconnected. Try again in a moment.")
        return
    
    if not quotex_client:
        if hasattr(event, 'answer'):
            await event.answer("Quotex not connected.", alert=True)
        else:
            await event.reply("Quotex not connected.")
        return
    
    # Concurrent fetch for speed
    demo, live = 0, 0
    try:
        # We try to get profile via HTTP and wait for WS balance simultaneously
        # but we give preference to whatever comes first or is most accurate.
        async def wait_for_ws_balance():
            for _ in range(4):
                if quotex_client.api.account_balance:
                    return quotex_client.api.account_balance
                await asyncio.sleep(0.5)
            return None

        # Run both: HTTP Profile and WS Balance check
        results = await asyncio.gather(
            quotex_client.get_profile(),
            wait_for_ws_balance(),
            return_exceptions=True
        )
        
        profile_res = results[0] if not isinstance(results[0], Exception) else None
        ws_balance = results[1] if not isinstance(results[1], Exception) else None

        if profile_res:
            demo = profile_res.demo_balance
            live = profile_res.live_balance
        elif ws_balance:
            demo = ws_balance.get("demoBalance", 0)
            live = ws_balance.get("liveBalance", 0)
        else:
            raise Exception("Both HTTP and WS balance fetch failed")
            
    except Exception as e:
        logger.error(f"Error fetching balance: {e}")
        if hasattr(event, 'answer'):
            await event.answer("Could not fetch balance.", alert=True)
        else:
            await event.reply("Could not fetch balance. Check connection logs.")
        return
            
    mode = state["account_mode"]
    curr_balance = demo if mode == "PRACTICE" else live
    msg = (
        f"💰 **ACCOUNT BALANCE**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 **MODE**    : `{mode}`\n"
        f"💵 **CURRENT** : `${curr_balance:.2f}`\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📈 **DEMO**    : `${demo:.2f}`\n"
        f"💎 **LIVE**    : `${live:.2f}`\n"
        f"━━━━━━━━━━━━━━━━━━"
    )
    
    buttons = [
        [Button.inline("🔄 Refresh", b"balance")],
        [Button.inline("⬅️ Back", b"main_menu")]
    ]
    
    if hasattr(event, 'reply') and not isinstance(event, events.CallbackQuery.Event):
        await event.reply(msg, buttons=buttons)
    else:
        await event.edit(msg, buttons=buttons)

async def handle_status(event):
    now = datetime.now()
    uptime_delta = now - START_TIME
    days = uptime_delta.days
    hours, rem = divmod(uptime_delta.seconds, 3600)
    minutes, seconds = divmod(rem, 60)
    uptime_str = f"{days}d {hours}h {minutes}m {seconds}s" if days > 0 else f"{hours}h {minutes}m {seconds}s"

    msg = (
        f"📊 **BOT SYSTEM STATUS**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"⏱️ **UPTIME**  : `{uptime_str}`\n"
        f"🎯 **EDGE**    : `{'ON' if state.get('sentiment_edge') else 'OFF'}`\n"
        f"━━━━━━━━━━━━━━━━━━\n"
    )
    
    if not active_trades:
        msg += "💤 **TRADES**  : `Idle`"
    else:
        msg += f"⚡ **TRADES**  : `{len(active_trades)} active`\n"
        for trade_id, trade in active_trades.items():
            time_left = trade['expiry'] - now
            seconds = int(time_left.total_seconds())
            if seconds < 0: seconds = 0
            timer = f"{seconds // 60:02d}:{seconds % 60:02d}"
            msg += f"  • {trade['asset']} | {trade['direction'].upper()} | ⏳ {timer}\n"
    
    msg += "\n━━━━━━━━━━━━━━━━━━"
    
    if hasattr(event, 'reply'):
        await event.reply(msg)
    else:
        await event.edit(msg, buttons=[Button.inline("🔄 Refresh", b"status"), Button.inline("⬅️ Back", b"main_menu")])

async def handle_channels(event):
    buttons = []
    # Using config.CHANNEL_ID as a primary one, plus any in state
    all_channels = set(state["enabled_channels"])
    if config.CHANNEL_ID: all_channels.add(config.CHANNEL_ID)
    
    for ch_id in all_channels:
        is_enabled = ch_id in state["enabled_channels"]
        status = "🟢" if is_enabled else "🔴"
        name = channel_names.get(ch_id, str(ch_id))
        label = f"{status} {name}"
        buttons.append([Button.inline(label, f"ch_toggle_{ch_id}".encode())])
    
    buttons.append([Button.inline("⬅️ Back", b"main_menu")])
    msg_text = (
        "📡 **CHANNEL MANAGEMENT**\n"
        "━━━━━━━━━━━━━━━━━━\n"
        "Toggle your signal sources ON/OFF:"
    )
    
    if hasattr(event, 'reply'):
        await event.reply(msg_text, buttons=buttons)
    else:
        await event.edit(msg_text, buttons=buttons)

async def handle_toggle_channel(event):
    ch_id_str = event.data.decode().replace("ch_toggle_", "")
    try:
        ch_id = int(ch_id_str)
    except:
        ch_id = ch_id_str
        
    if ch_id in state["enabled_channels"]:
        state["enabled_channels"].remove(ch_id)
        await event.answer(f"Channel {ch_id} Disabled")
    else:
        state["enabled_channels"].append(ch_id)
        await event.answer(f"Channel {ch_id} Enabled")
    
    save_state(state)
    await handle_channels(event)

async def handle_switch_account(event):
    new_mode = "REAL" if state["account_mode"] == "PRACTICE" else "PRACTICE"
    state["account_mode"] = new_mode
    save_state(state)
    
    if quotex_client:
        await quotex_client.change_account(new_mode)
    
    msg = (
        f"🔄 **ACCOUNT SWITCHED**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 **NEW MODE**: `{new_mode}`\n"
        f"━━━━━━━━━━━━━━━━━━"
    )
    if hasattr(event, 'answer'):
        await event.answer(msg, alert=True)
    else:
        await event.reply(msg)
    await handle_balance(event)

async def handle_history(event):
    history = state.get("trade_history", [])
    if not history:
        msg = "📜 **Trade History**\n\nNo trades logged yet. Start the bot and wait for signals!"
        if hasattr(event, 'reply'):
            await event.reply(msg)
        else:
            await event.edit(msg, buttons=[Button.inline("⬅️ Back", b"main_menu")])
        return

    total = len(history)
    wins = sum(1 for t in history if t['result'] == 'Win')
    losses = sum(1 for t in history if t['result'] == 'Loss')
    dojis = sum(1 for t in history if t['result'] == 'Doji')
    
    # Calculate Straight Wins vs Gale Wins
    straight_wins = sum(1 for t in history if t['result'] == 'Win' and t['steps'] == 0)
    gale_wins = wins - straight_wins
    
    winrate = (wins / total * 100) if total > 0 else 0
    
    # Statistics per Channel
    channel_stats = {}
    for t in history:
        chan = t['channel']
        if chan not in channel_stats:
            channel_stats[chan] = {"total": 0, "wins": 0}
        channel_stats[chan]["total"] += 1
        if t['result'] == 'Win':
            channel_stats[chan]["wins"] += 1
            
    chan_msg = ""
    # Sort channels by winrate
    sorted_channels = sorted(channel_stats.items(), key=lambda x: (x[1]['wins']/x[1]['total']), reverse=True)
    for chan, s in sorted_channels:
        wr = (s['wins'] / s['total'] * 100)
        chan_msg += f"🔹 `{chan}`: **{wr:.1f}%** ({s['wins']}/{s['total']})\n"

    msg = (
        f"📜 **PERFORMANCE HISTORY**\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🎯 **WINRATE** : `{winrate:.1f}%`\n"
        f"✅ **WINS**    : `{wins}`\n"
        f"❌ **LOSSES**  : `{losses}`\n"
        f"⚪ **DOJIS**   : `{dojis}`\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"🚀 **BREAKDOWN** :\n"
        f"  • Straight : `{straight_wins}`\n"
        f"  • Gale     : `{gale_wins}`\n"
        f"━━━━━━━━━━━━━━━━━━\n"
        f"📡 **CHANNELS** :\n"
        f"{chan_msg}"
        f"━━━━━━━━━━━━━━━━━━"
    )
    
    buttons = [
        [Button.inline("🔄 Refresh", b"history")],
        [Button.inline("⬅️ Back", b"main_menu")]
    ]
    
    if hasattr(event, 'reply'):
        await event.reply(msg, buttons=buttons)
    else:
        await event.edit(msg, buttons=buttons)

# --- SIGNAL LISTENER ---

@user_client.on(events.NewMessage)
async def user_handler(event):
    if not state["is_running"]:
        return
    
    if event.chat_id not in state["enabled_channels"]:
        return
    
    channel_label = channel_names.get(event.chat_id, str(event.chat_id))
    logger.info(f"[Signal Scan] Message from: {channel_label}")
    await process_text_signals(event.raw_text, event)

async def process_text_signals(text, event, is_dm=False):
    detected_signals = []
    
    for name, pattern in SIGNAL_PATTERNS.items():
        logger.debug(f"Testing pattern '{name}' on text...")
        for match in pattern.finditer(text):
            logger.info(f"Pattern '{name}' MATCHED!")
            data = match.groupdict()
            direction_raw = data['direction'].upper()
            direction = DIRECTION_MAP.get(direction_raw, "call")
            
            raw_asset = data['asset'].upper()
            is_otc = bool(data.get('otc')) or "-OTC" in raw_asset
            
            # Clean asset name
            clean_asset = raw_asset.replace("/", "").replace("-OTC", "").replace(" ", "")
            asset_name = settings.ASSET_MAPPING.get(raw_asset, clean_asset)
            
            if is_otc and not asset_name.endswith("_otc"):
                asset_name = f"{asset_name}_otc"
            
            channel_name = "Direct /signals" if is_dm else channel_names.get(event.chat_id, f"ID: {event.chat_id}")
            
            # Duration
            if 'duration' in data:
                duration = int(data['duration']) * 60
            else:
                duration = parse_duration(text)
                
            # Time Normalization (Handle 11:40 PM -> 23:40)
            time_str = data['time'].strip().upper()
            if "AM" in time_str or "PM" in time_str:
                try:
                    # Clean up any extra spaces before AM/PM
                    t_clean = re.sub(r'\s+', ' ', time_str)
                    t_dt = datetime.strptime(t_clean, "%I:%M %p")
                    time_str = t_dt.strftime("%H:%M")
                except Exception as e:
                    logger.error(f"Failed to parse AM/PM time '{time_str}': {e}")
            
            sig = {
                "asset": asset_name,
                "time": time_str,
                "direction": direction,
                "duration": duration,
                "source_format": name,
                "channel_name": channel_name,
            }
            detected_signals.append(sig)

    if not detected_signals:
        logger.info(f"No signals detected in text from {event.chat_id}.")
        if is_dm:
            await event.reply("❌ No valid signals found in your message.")
        return

    # Deduplicate
    unique_signals = []
    seen_keys = set()
    for sig in detected_signals:
        sig_key = f"{sig['asset']}_{sig['time']}_{sig['direction']}"
        if sig_key in seen_keys:
            continue
        if sig_key in processed_signals:
            logger.info(f"Signal already processed: {sig_key}")
            continue
            
        unique_signals.append(sig)
        seen_keys.add(sig_key)
        processed_signals.add(sig_key)

    if not unique_signals:
        logger.info(f"All signals in message from {event.chat_id} were duplicates.")
        if is_dm:
            await event.reply("⚠️ All signals in this message were already processed.")
        return

    # Sort
    unique_signals.sort(key=lambda s: datetime.strptime(s['time'], "%H:%M") if ":" in s['time'] else datetime.now())

    # Mode: if > 1 signals, use SILENT mode (summary only)
    is_batch = len(unique_signals) > 1
    
    admin_id = get_admin_id()
    if admin_id:
        num_sigs = len(unique_signals)
        first_sig = unique_signals[0]
        
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now_tz = datetime.now(signal_tz)
        target_naive = datetime.strptime(first_sig['time'], "%H:%M")
        target_dt = signal_tz.localize(target_naive.replace(year=now_tz.year, month=now_tz.month, day=now_tz.day))
        if target_dt < now_tz - timedelta(minutes=1):
            target_dt += timedelta(days=1)
        wait_secs = max(0, (target_dt - now_tz).total_seconds())
        wait_display = format_seconds(wait_secs)

        summary_text = (
            f"📥 **Signals Received!**\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📊 **Signals Found**: `{num_sigs}`\n"
            f"⏳ **Next Signal**: `{first_sig['time']}` (in ~{wait_display})\n"
            f"📡 **Source**: `{unique_signals[0]['channel_name']}`\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━"
        )
        try:
            await bot_client.send_message(admin_id, summary_text)
        except Exception as e:
            logger.error(f"Failed to send summary: {e}")

    # Process each signal
    for sig in unique_signals:
        sig_key = f"{sig['asset']}_{sig['time']}_{sig['direction']}"
        processed_signals.add(sig_key)
        if len(processed_signals) > 100:
            processed_signals.pop()

        sig['sig_key'] = sig_key
        pending_signals[sig_key] = {'cancelled': False}
        
        # Print Pretty Summary for terminal
        dur_display = format_seconds(sig['duration'])
        print_signal_summary(sig['channel_name'], sig['asset'], sig['time'], sig['direction'])
        print(f"{CLR['BLUE']}Duration:  {CLR['END']}{dur_display}")
        print(f"{CLR['BLUE']}Format:    {CLR['END']}{sig['source_format']}")
        
        # Schedule with silent=is_batch
        asyncio.create_task(execute_martingale_trade(sig, silent=is_batch))

# --- WATCHDOG ---

async def quotex_watchdog():
    """Background task that checks Quotex WebSocket health every 30s (was 60s) and reconnects if needed."""
    await asyncio.sleep(30)  # Initial delay so startup completes first
    while True:
        try:
            if quotex_client:
                # Check how long since last message
                now = time.time()
                last_msg = quotex_client.api.last_message_time or 0
                idle_time = now - last_msg
                
                is_alive = await quotex_client.check_connect()
                
                # If connection seems dead or very idle, perform a proactive check
                if not is_alive or idle_time > 45:
                    logger.warning(f"[Watchdog] Connection lost or stale (idle {idle_time:.1f}s). Reconnecting...")
                    ok = await resilient_ensure_connected(force=True)
                    if ok:
                        logger.info("[Watchdog] Quotex reconnected successfully.")
                    else:
                        logger.error("[Watchdog] Quotex reconnect FAILED. Will retry in 30s.")
                elif idle_time > 15:
                    # Connection is alive but quiet - send a tick to keep it warm
                    try:
                        quotex_client.api.websocket.wss.send('42["tick"]')
                        logger.debug("[Watchdog] Proactive tick sent.")
                    except:
                        pass
                else:
                    logger.debug(f"[Watchdog] Connection healthy (idle {idle_time:.1f}s).")
            else:
                logger.warning("[Watchdog] quotex_client is None. Initializing...")
                await init_quotex()
        except Exception as e:
            logger.error(f"[Watchdog] Unexpected error: {e}")
        
        await asyncio.sleep(30)

# --- MAIN ---

async def main():
    logger.info("Starting Clients...")
    
    # Start User Client with FloodWait Handling
    while True:
        try:
            await user_client.start()
            logger.info("User Client started successfully.")
            break
        except FloodWaitError as e:
            logger.error(f"Telegram API Flood Limit Hit for User Client. Waiting {e.seconds} seconds...")
            await asyncio.sleep(e.seconds + 1)
        except Exception as e:
            logger.error(f"Error starting User Client: {e}")
            break

    # Start Bot Client with FloodWait Handling
    while True:
        try:
            await bot_client.start(bot_token=config.BOT_TOKEN)
            logger.info("Bot Client started successfully.")
            break
        except FloodWaitError as e:
            logger.error(f"Telegram API Flood Limit Hit for Bot Token. Waiting {e.seconds} seconds...")
            await asyncio.sleep(e.seconds + 1)
        except Exception as e:
            logger.error(f"Error starting Bot Client: {e}")
            break
    
    me = await bot_client.get_me()
    print(f"\n{CLR['HEADER']}{'='*50}{CLR['END']}")
    print(f"{CLR['BOLD']}BOT INTERFACE ONLINE{CLR['END']}")
    print(f"{CLR['BLUE']}Username:  {CLR['END']}@{me.username}")
    print(f"{CLR['BLUE']}Mode:      {CLR['END']}{state['account_mode']}")
    print(f"{CLR['BLUE']}Timezone:  {CLR['END']}{config.SIGNAL_TIMEZONE}")
    print(f"{CLR['HEADER']}{'='*50}{CLR['END']}\n")
    
    # Resolve channel names
    logger.info("Resolving channel names...")
    async for dialog in user_client.iter_dialogs():
        if dialog.is_channel:
            channel_names[dialog.id] = dialog.name
            # Also handle the -100 prefix case in config
            channel_names[int(str(dialog.id).replace("-100", ""))] = dialog.name
    
    await init_quotex()
    asyncio.create_task(quotex_watchdog())  # Start background connection watchdog
    
    # Notify Admin if ADMIN_ID is set
    if config.ADMIN_ID:
        try:
            admin_id = int(config.ADMIN_ID)
            # Wait for balance to be available
            for _ in range(10):
                if quotex_client.api.account_balance:
                    break
                await asyncio.sleep(1)
            
            balance = quotex_client.api.account_balance or {}
            demo = balance.get("demoBalance", 0)
            live = balance.get("liveBalance", 0)
            mode = state["account_mode"]
            tz = config.SIGNAL_TIMEZONE
            channels_count = len(state["enabled_channels"])
            
            startup_msg = (
                "🚀 **Quotex Auto Bot Started!**\n\n"
                f"💰 **Balance ({mode})**\n"
                f"🔹 Demo: `${demo}`\n"
                f"🔹 Live: `${live}`\n\n"
                f"⚙️ **Settings**\n"
                f"📍 Timezone: `{tz}`\n"
                f"📡 Channels: `{channels_count}` active\n"
                f"🤖 Mode: `{mode}`\n\n"
                "Monitoring for signals... 📈"
            )
            
            await bot_client.send_message(admin_id, startup_msg)
            logger.info(f"Detailed notification sent to Admin (ID: {admin_id})")
        except Exception as e:
            logger.error(f"Failed to notify Admin: {e}")
    
    logger.info("Bot is running. Press Ctrl+C to stop.")
    await asyncio.gather(
        user_client.run_until_disconnected(),
        bot_client.run_until_disconnected()
    )

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Exiting...")
