import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytz
from telethon import TelegramClient, events, Button
from pyquotex.stable_api import Quotex

import config
import settings

# Logging configuration
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# State persistence
STATE_FILE = Path("bot_state.json")

def load_state():
    # Load all configured channels from config.CHANNELS
    config_channels = list(config.CHANNELS.values())
    
    default_state = {
        "enabled_channels": config_channels,
        "account_mode": "PRACTICE",
        "trade_amount": settings.INITIAL_AMOUNT,
        "is_running": True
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

state = load_state()

# Clients
user_client = TelegramClient('quotex_bot_session', config.API_ID, config.API_HASH)
bot_client = TelegramClient('interactive_bot_ui_session', config.API_ID, config.API_HASH)
quotex_client = None

# Signal Patterns
SIGNAL_PATTERNS = {
    "magic_trader": re.compile(r"(?P<asset>[A-Z]{3}/[A-Z]{3})\s*;\s*(?P<time>\d{2}:\d{2})\s*;\s*(?P<direction>PUT|CALL|BUY|SELL|UP|DOWN)", re.IGNORECASE),
    "dream_signals": re.compile(r"(?P<asset>[A-Z]{6}-OTC)\s+(?P<time>\d{2}:\d{2}):(?P<direction>UP|DOWN|PUT|CALL|BUY|SELL)", re.IGNORECASE),
    "elite_trader": re.compile(r"Asset:\s*(?P<asset>[A-Z]{3}/[A-Z]{3})\s*(?P<otc>\(OTC\))?[\s\S]*Direction:.*?(?P<direction>BUY|SELL|UP|DOWN|CALL|PUT)[\s\S]*Entry:\s*(?P<time>\d{2}:\d{2})", re.IGNORECASE),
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

async def init_quotex():
    global quotex_client
    if not quotex_client:
        quotex_client = Quotex(
            email=config.QUOTEX_EMAIL,
            password=config.QUOTEX_PASSWORD,
            lang="en"
        )
        connected, msg = await quotex_client.connect()
        if connected:
            logger.info("Quotex Connected")
            await quotex_client.change_account(state["account_mode"])
        else:
            logger.error(f"Quotex connection failed: {msg}")

# --- LOGIC UTILS ---

async def wait_until(target_time_str):
    try:
        now = datetime.now().astimezone() 
        target_time_naive = datetime.strptime(target_time_str, "%H:%M")
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        
        target_time = signal_tz.localize(target_time_naive.replace(
            year=now.year, month=now.month, day=now.day
        ))
        
        target_time_local = target_time.astimezone(now.tzinfo)
        
        if target_time_local < now:
            if (now - target_time_local).total_seconds() > 60:
                logger.warning(f"Signal time {target_time_str} is in the past. Ignoring.")
                return False
                
        wait_seconds = (target_time_local - now).total_seconds()
        if wait_seconds > 0:
            logger.info(f"Waiting {wait_seconds:.2f} seconds until {target_time_str} ({config.SIGNAL_TIMEZONE})...")
            await asyncio.sleep(wait_seconds)
        
        return True
    except Exception as e:
        logger.error(f"Error in timezone calculation: {e}")
        return False

async def check_result(asset, direction, duration, buy_info):
    logger.info(f"Monitoring trade for {duration} seconds...")
    await asyncio.sleep(duration + 2)
    
    open_price = buy_info.get('openPrice')
    if not open_price:
         return 'Unknown'

    current_price_data = await quotex_client.get_realtime_price(asset)
    if current_price_data:
        # realtime_price returns a dict with latest price info if I recall
        # In main.py it was treated as a list. Let's check.
        # stable_api.py: return self.api.realtime_price.get(asset, {})
        # If it's a dict, we need the price field.
        last_price = current_price_data.get('price')
        if not last_price and isinstance(current_price_data, list) and len(current_price_data) > 0:
            last_price = current_price_data[-1].get('price')
            
        if last_price:
            logger.info(f"Open: {open_price}, Close (approx): {last_price}")
            if direction == "call":
                 return "Win" if last_price > open_price else "Loss" if last_price < open_price else "Doji"
            else:
                 return "Win" if last_price < open_price else "Loss" if last_price > open_price else "Doji"
    
    return "Unknown"

async def execute_martingale_trade(signal):
    if not state["is_running"]:
        return

    asset = signal['asset']
    direction = signal['direction']
    duration = signal['duration']
    amount = state["trade_amount"]
    
    if not await wait_until(signal['time']):
        return

    # Connection check
    await init_quotex()
    if not await quotex_client.check_connect():
        await quotex_client.connect()

    current_martingale_step = 0
    max_steps = settings.MARTINGALE_STEPS
    
    while current_martingale_step <= max_steps:
        logger.info(f"Executing Trade | Step: {current_martingale_step} | Asset: {asset} | Dir: {direction} | Amt: {amount}")
        
        status, buy_info = await quotex_client.buy(amount, asset, direction, duration)
        
        if not status:
            logger.error(f"Error placing trade: {buy_info}")
            break 
            
        trade_id = buy_info.get('id')
        expiry = datetime.now() + timedelta(seconds=duration)
        active_trades[trade_id] = {
            "asset": asset,
            "direction": direction,
            "amount": amount,
            "expiry": expiry
        }
        
        result = await check_result(asset, direction, duration, buy_info)
        active_trades.pop(trade_id, None)
        
        logger.info(f"Trade Result: {result}")
        if result == "Win":
            break
        elif result == "Doji":
            break 
        else: # Loss
            current_martingale_step += 1
            amount *= settings.MARTINGALE_MULTIPLIER
            if current_martingale_step > max_steps:
                logger.info("Max Martingale steps reached.")

# --- UI HANDLERS ---

@bot_client.on(events.NewMessage(pattern='/start'))
async def start_handler(event):
    await send_main_menu(event.chat_id)

async def send_main_menu(chat_id):
    buttons = [
        [Button.inline("💰 Balance", b"balance"), Button.inline("📊 Status", b"status")],
        [Button.inline("📡 Channels", b"channels"), Button.inline("⚙️ Settings", b"settings")],
        [Button.inline("🔄 Switch Account", b"switch_account")],
        [Button.inline("🛑 Stop Bot" if state["is_running"] else "▶️ Start Bot", b"toggle_running")]
    ]
    mode = state["account_mode"]
    status_icon = "🟢" if state["is_running"] else "🔴"
    await bot_client.send_message(chat_id, f"**Quotex Auto Bot** {status_icon}\nMode: `{mode}`\nSelect an option:", buttons=buttons)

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
        elif data == b"channels":
            await handle_channels(event)
        elif data == b"switch_account":
            await handle_switch_account(event)
        elif data == b"toggle_running":
            state["is_running"] = not state["is_running"]
            save_state(state)
            await event.answer(f"Bot {'Started' if state['is_running'] else 'Stopped'}")
            await send_main_menu(chat_id)
        elif data.startswith(b"ch_toggle_"):
            await handle_toggle_channel(event)
    except Exception as e:
        if "MessageNotModifiedError" in str(e):
            await event.answer("No changes.")
        else:
            logger.error(f"Error in callback: {e}")
            await event.answer("An error occurred.", alert=True)

async def handle_balance(event):
    await init_quotex()
    if not quotex_client:
        await event.answer("Quotex not connected.", alert=True)
        return
    
    for _ in range(10):
        if quotex_client.api.account_balance:
            break
        await asyncio.sleep(0.5)
        
    balance = quotex_client.api.account_balance
    if balance:
        demo = balance.get("demoBalance", 0)
        live = balance.get("liveBalance", 0)
        mode = state["account_mode"]
        curr_balance = demo if mode == "PRACTICE" else live
        msg = f"**Current Balance ({mode})**\n\n💰 Balance: `${curr_balance}`\n📈 Demo: `${demo}`\n💵 Live: `${live}`"
        await event.edit(msg, buttons=[Button.inline("⬅️ Back", b"main_menu")])
    else:
        await event.answer("Could not retrieve balance.", alert=True)

async def handle_status(event):
    if not active_trades:
        msg = "No active trades at the moment."
    else:
        msg = f"**Active Trades ({len(active_trades)})**\n\n"
        now = datetime.now()
        for trade_id, trade in active_trades.items():
            time_left = trade['expiry'] - now
            seconds = int(time_left.total_seconds())
            if seconds < 0: seconds = 0
            timer = f"{seconds // 60:02d}:{seconds % 60:02d}"
            msg += f"🔹 {trade['asset']} | {trade['direction'].upper()} | `${trade['amount']}` | ⏳ {timer}\n"
    
    await event.edit(msg, buttons=[Button.inline("🔄 Refresh", b"status"), Button.inline("⬅️ Back", b"main_menu")])

async def handle_channels(event):
    buttons = []
    # Using config.CHANNEL_ID as a primary one, plus any in state
    all_channels = set(state["enabled_channels"])
    if config.CHANNEL_ID: all_channels.add(config.CHANNEL_ID)
    
    for ch_id in all_channels:
        is_enabled = ch_id in state["enabled_channels"]
        status = "🟢" if is_enabled else "🔴"
        label = f"{status} {ch_id}"
        buttons.append([Button.inline(label, f"ch_toggle_{ch_id}".encode())])
    
    buttons.append([Button.inline("⬅️ Back", b"main_menu")])
    await event.edit("Manage your signal channels (Toggle ON/OFF):", buttons=buttons)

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
    
    await event.answer(f"Switched to {new_mode} account.", alert=True)
    await handle_balance(event)

# --- SIGNAL LISTENER ---

@user_client.on(events.NewMessage)
async def user_handler(event):
    if not state["is_running"]:
        return
        
    if event.chat_id not in state["enabled_channels"]:
        return
    
    text = event.raw_text
    
    signal = None
    for name, pattern in SIGNAL_PATTERNS.items():
        match = pattern.search(text)
        if match:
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
            
            signal = {
                "asset": asset_name,
                "time": data['time'],
                "direction": direction,
                "duration": settings.DEFAULT_DURATION,
                "source_format": name
            }
            logger.info(f"✅ Signal Detected! Channel: {event.chat_id} | Format Matched: {name} | Signal: {signal}")
            break
            
    if signal:
        sig_key = (signal['asset'], signal['time'], signal['direction'])
        if sig_key in processed_signals:
            return
        
        processed_signals.add(sig_key)
        if len(processed_signals) > 100: processed_signals.pop() # Simple LRU-ish
        
        logger.info(f"🚀 Signal Detected: {signal}")
        asyncio.create_task(execute_martingale_trade(signal))

# --- MAIN ---

async def main():
    logger.info("Starting Clients...")
    await user_client.start()
    await bot_client.start(bot_token=config.BOT_TOKEN)
    
    me = await bot_client.get_me()
    logger.info(f"Bot Interface started as @{me.username}")
    
    await init_quotex()
    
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
