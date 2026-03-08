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
DATA_DIR = Path(os.getenv("DATA_DIR", "."))
STATE_FILE = DATA_DIR / "bot_state.json"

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

def print_signal_summary(channel_name, asset, time_str, direction):
    icon = "🟢 UP" if direction.lower() == "call" else "🔴 DOWN"
    print(f"\n{CLR['CYAN']}{'='*40}{CLR['END']}")
    print(f"{CLR['BOLD']}📡 NEW SIGNAL DETECTED{CLR['END']}")
    print(f"{CLR['BLUE']}Source:    {CLR['END']}{channel_name}")
    print(f"{CLR['BLUE']}Asset:     {CLR['END']}{asset}")
    print(f"{CLR['BLUE']}Time:      {CLR['END']}{time_str} (UTC-3)")
    print(f"{CLR['BLUE']}Direction: {CLR['END']}{icon}")
    print(f"{CLR['CYAN']}{'='*40}{CLR['END']}\n")

def format_seconds(seconds):
    hours, rem = divmod(int(seconds), 3600)
    minutes, seconds = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {seconds}s"
    return f"{minutes}m {seconds}s"

state = load_state()

# Clients
user_client = TelegramClient(str(DATA_DIR / 'quotex_bot_session'), config.API_ID, config.API_HASH)
bot_client = TelegramClient(str(DATA_DIR / 'interactive_bot_ui_session'), config.API_ID, config.API_HASH)
quotex_client = None
START_TIME = datetime.now()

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
channel_names = {} # id -> name mapping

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
            print(f"{CLR['GREEN']}{CLR['BOLD']}✅ Quotex Connected Successfully!{CLR['END']}")
            await quotex_client.change_account(state["account_mode"])
        else:
            print(f"{CLR['RED']}{CLR['BOLD']}❌ Quotex Connection Failed: {msg}{CLR['END']}")
            logger.error(f"Quotex connection failed: {msg}")

# --- LOGIC UTILS ---

async def wait_until(target_time_str, offset_seconds=0):
    try:
        signal_tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now_signal_tz = datetime.now(signal_tz)
        
        target_time_naive = datetime.strptime(target_time_str, "%H:%M")
        target_time = signal_tz.localize(target_time_naive.replace(
            year=now_signal_tz.year, month=now_signal_tz.month, day=now_signal_tz.day
        ))
        
        if target_time < now_signal_tz - timedelta(minutes=1):
            target_time = target_time + timedelta(days=1)
            
        now_local = datetime.now().astimezone()
        target_time_local = target_time.astimezone(now_local.tzinfo)
        
        wait_seconds = (target_time_local - now_local).total_seconds() - offset_seconds
        
        if wait_seconds < -60:
            return False # Already passed
            
        if wait_seconds > 0:
            if offset_seconds == 0:
                print(f"{CLR['YELLOW']}⏳ Precision wait: {wait_seconds:.2f}s remaining...{CLR['END']}")
            else:
                readable_wait = format_seconds(wait_seconds)
                print(f"{CLR['YELLOW']}⏳ Waiting {readable_wait} until warm-up phase...{CLR['END']}")
            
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
    asset = signal['asset']
    direction = signal['direction']
    duration = signal['duration']
    time_str = signal['time']
    
    # 1. Warm-up Phase (10 seconds before trade)
    if not await wait_until(time_str, offset_seconds=10):
        return
    
    print(f"{CLR['CYAN']}⚙️ Warm-up: Preparing connection for {asset}...{CLR['END']}")
    await init_quotex()
    if not await quotex_client.check_connect():
        await quotex_client.connect()
    
    # Check if bot is still running
    if not state["is_running"]:
        logger.info(f"Bot stopped during warm-up. Trade cancelled.")
        return
        
    # 2. Precision Wait (Wait until exactly time_str)
    if not await wait_until(time_str, offset_seconds=0):
        return
    
    amount = state["trade_amount"]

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

@bot_client.on(events.NewMessage(pattern='/start'))
async def start_handler(event):
    await send_main_menu(event.chat_id)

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
        elif text == "📡 Channels":
            await handle_channels(event)
        elif text == "🔄 Switch Account":
            await handle_switch_account(event)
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
        elif data == b"channels":
            await handle_channels(event)
        elif data == b"switch_account":
            await handle_switch_account(event)
        elif data.startswith(b"ch_toggle_"):
            await handle_toggle_channel(event)
    except Exception as e:
        if "MessageNotModifiedError" in str(e):
            pass 
        else:
            logger.error(f"Error in callback: {e}")

async def handle_balance(event):
    await init_quotex()
    if not quotex_client:
        if hasattr(event, 'answer'):
            await event.answer("Quotex not connected.", alert=True)
        else:
            await event.reply("Quotex not connected.")
        return
    
    # Force a refresh via HTTP API for maximum accuracy
    try:
        profile = await quotex_client.get_profile()
        demo = profile.demo_balance
        live = profile.live_balance
    except Exception as e:
        logger.error(f"Error fetching profile via HTTP: {e}")
        # Fallback to websocket data if HTTP fails
        for _ in range(5):
            if quotex_client.api.account_balance:
                break
            await asyncio.sleep(0.5)
            
        balance = quotex_client.api.account_balance
        if balance:
            demo = balance.get("demoBalance", 0)
            live = balance.get("liveBalance", 0)
        else:
            if hasattr(event, 'answer'):
                await event.answer("Could not fetch balance.", alert=True)
            else:
                await event.reply("Could not fetch balance.")
            return
            
    mode = state["account_mode"]
    curr_balance = demo if mode == "PRACTICE" else live
    msg = f"**Current Balance ({mode})**\n\n💰 Balance: `${curr_balance}`\n📈 Demo: `${demo}`\n💵 Live: `${live}`"
    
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

    msg = f"**Bot Status**\n\n⏱ **Uptime**: `{uptime_str}`\n"
    
    if not active_trades:
        msg += "\nNo active trades at the moment."
    else:
        msg += f"\n**Active Trades ({len(active_trades)})**\n"
        for trade_id, trade in active_trades.items():
            time_left = trade['expiry'] - now
            seconds = int(time_left.total_seconds())
            if seconds < 0: seconds = 0
            timer = f"{seconds // 60:02d}:{seconds % 60:02d}"
            msg += f"🔹 {trade['asset']} | {trade['direction'].upper()} | `${trade['amount']}` | ⏳ {timer}\n"
    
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
    msg_text = "Manage your signal channels (Toggle ON/OFF):"
    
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
    
    msg = f"Switched to {new_mode} account."
    if hasattr(event, 'answer'):
        await event.answer(msg, alert=True)
    else:
        await event.reply(msg)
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
            
            channel_name = channel_names.get(event.chat_id, f"ID: {event.chat_id}")
            # Print Pretty Summary
            print_signal_summary(channel_name, signal['asset'], signal['time'], direction)
            
            # Start tracking (Signal found, exit loop)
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
    print(f"\n{CLR['HEADER']}{'='*50}{CLR['END']}")
    print(f"{CLR['BOLD']}🤖 BOT INTERFACE ONLINE{CLR['END']}")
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
