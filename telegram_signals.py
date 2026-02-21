
import asyncio
import re
import logging
import json
import os
from datetime import datetime
import pytz
from telethon import TelegramClient, events, Button
from telethon.sessions import StringSession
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

def parse_signal_universal(text, patterns):
    text = text.upper()
    for pattern in patterns:
        match = re.search(pattern, text, re.DOTALL)
        if match:
            groups = match.groupdict()
            asset_raw = groups.get("asset")
            direction_raw = groups.get("direction")
            duration_str = groups.get("duration")
            entry_str = groups.get("entry")
            
            asset = asset_raw.replace("/", "").replace(" ", "").replace("-", "").replace("_", "")
            asset = asset.replace("(", "").replace(")", "").upper()
            
            if "OTC" in asset and not asset.endswith("OTC"):
                # If OTC is in the name but not at the end (e.g. USDIDR(OTC)M1)
                # This part is a bit tricky, usually it's like USDIDR_OTC or USDIDR OTC
                asset = asset.replace("OTC", "") + "OTC"
            
            if asset.endswith("OTC"):
                asset = asset[:-3] + "_otc"
            
            asset = settings.ASSET_MAPPING.get(asset, asset)
            
            direction = settings.DIRECTION_MAPPING.get(direction_raw)
            duration = settings.DEFAULT_DURATION
            if duration_str:
                if re.match(r"[MH]\d+", duration_str):
                    num = int(re.search(r"(\d+)", duration_str).group(1))
                    duration = num * 3600 if duration_str.startswith("H") else num * 60
                else:
                    duration_match = re.search(r"(\d+)", duration_str)
                    if duration_match: duration = int(duration_match.group(1)) * 60
            
            return {"asset": asset, "direction": direction, "duration": duration, "entry_time": entry_str}
    return None

class TelegramSignalBot:
    def __init__(self):
        self.quotex = None
        self.user_client = None  # Client A: Scans channels using your session
        self.bot_client = None   # Client B: Interactive UI using Bot Token
        self.martingale_state = {}
        self.active_trades = {}
        self.account_type = "DEMO"
        self.channels_config = []
        self.user_id = None # Your Telegram user ID for restricted access
        self.load_config()

    def load_config(self):
        try:
            if not os.path.exists('channels_config.json'):
                default_config = [
                    {
                        "channel_id": -1003715857717,
                        "name": "Elite Trader",
                        "enabled": True,
                        "patterns": [
                            "(?P<asset>\\b(?!TRADER|ELITE)[A-Z]{6}(?:-OTC| OTC|_OTC)?\\b).*?(?P<duration>[MH]\\d+|\\d+\\s*M(IN)?).*?(?P<entry>\\d{1,2}:\\d{2}(?::\\d{2})?).*?(?P<direction>CALL|PUT|BUY|SELL|UP|DOWN|COMPRA|VENDA|VERDE|VERMELHO)",
                            "(?P<asset>\\b(?!TRADER|ELITE)[A-Z]{6}(?:-OTC| OTC|_OTC)?\\b).*?(?P<duration>[MH]\\d+|\\d+\\s*M(IN)?).*?(?P<direction>CALL|PUT|BUY|SELL|UP|DOWN|COMPRA|VENDA|VERDE|VERMELHO)"
                        ]
                    }
                ]
                with open('channels_config.json', 'w') as f:
                    json.dump(default_config, f, indent=4)
            
            with open('channels_config.json', 'r') as f:
                self.channels_config = json.load(f)
                
            if os.path.exists('bot_state.json'):
                with open('bot_state.json', 'r') as f:
                    state = json.load(f)
                    self.account_type = state.get("account_type", "DEMO")
                    enabled_map = state.get("enabled_channels", {})
                    for ch in self.channels_config:
                        ch["enabled"] = enabled_map.get(str(ch["channel_id"]), ch.get("enabled", True))
        except Exception as e:
            logger.error(f"Config load error: {e}")

    def save_state(self):
        state = {
            "account_type": self.account_type,
            "enabled_channels": {str(ch["channel_id"]): ch["enabled"] for ch in self.channels_config}
        }
        with open('bot_state.json', 'w') as f:
            json.dump(state, f)

    async def start(self):
        logger.info("Initializing Hybrid Mode (User Scout + Bot Controller)... [V2.1 Patch]")
        self.quotex = Quotex(email=config.QUOTEX_EMAIL, password=config.QUOTEX_PASSWORD, lang="en")
        try:
            connected, msg = await self.quotex.connect()
        except Exception as e:
            return logger.error(f"Critical Quotex connection error: {e}. Check if you need to redeploy!")
            
        if not connected: return logger.error(f"Quotex fail: {msg}")
        
        # 1. Initialize User Client (The Scout)
        session = StringSession(config.TELEGRAM_STRING_SESSION) if config.TELEGRAM_STRING_SESSION else 'quotex_bot_session'
        self.user_client = TelegramClient(session, config.API_ID, config.API_HASH)
        
        # 2. Initialize Bot Client (The Controller)
        if not config.TELEGRAM_BOT_TOKEN:
            return logger.error("TELEGRAM_BOT_TOKEN missing! Hybrid Mode requires both a User session and a Bot token.")
        self.bot_client = TelegramClient('bot_ui_session', config.API_ID, config.API_HASH)

        # Registration: User Client watches for signals
        @self.user_client.on(events.NewMessage)
        async def signal_sniffer(event):
            if not event.is_private:
                await self.handle_channel_signal(event)

        # Registration: Bot Client handles interactive UI
        @self.bot_client.on(events.NewMessage)
        async def bot_command_handler(event):
            if event.is_private:
                await self.handle_user_command(event)

        @self.bot_client.on(events.CallbackQuery)
        async def bot_callback_handler(event):
            await self.handle_callback(event)

        # Start both concurrently
        await asyncio.gather(
            self.user_client.start(),
            self.bot_client.start(bot_token=config.TELEGRAM_BOT_TOKEN)
        )
        
        # Get your own ID to restrict Bot Client to only you
        me = await self.user_client.get_me()
        self.user_id = me.id
        
        logger.info(f"Hybrid Mode Active. User: {me.first_name} | Bot: @{(await self.bot_client.get_me()).username}")
        logger.info("Control your bot by messaging it directly.")
        
        # Keep both running
        await asyncio.gather(
            self.user_client.run_until_disconnected(),
            self.bot_client.run_until_disconnected()
        )

    async def handle_user_command(self, event):
        # Security: Only respond to the account that owns the API_ID
        if event.sender_id != self.user_id:
            return logger.warning(f"Unauthorized access attempt by {event.sender_id}")

        text = event.message.message.lower()
        if text == "/start":
            buttons = [
                [Button.text("💰 Balance"), Button.text("📊 Status")],
                [Button.text("🔄 Switch Account"), Button.text("📡 Channels")],
                [Button.text("🚨 EMERGENCY STOP")]
            ]
            await event.respond(f"**Quotex Hybrid Controller**\nAccount: `{self.account_type}`\nScanner: ACTIVE", buttons=buttons)
        
        elif "balance" in text:
            profile = await self.quotex.get_profile()
            bal = profile.demo_balance if self.account_type == "DEMO" else profile.live_balance
            await event.respond(f"**Current {self.account_type} Balance:** `${bal:,.2f}`")
            
        elif "status" in text:
            if not self.active_trades:
                return await event.respond("No active or scheduled trades.")
            report = "**Active/Scheduled Trades:**\n"
            for asset, data in self.active_trades.items():
                now_tz = datetime.now(pytz.timezone(config.SIGNAL_TIMEZONE))
                rem = (data['target_dt'] - now_tz).total_seconds()
                status = f"Firing in {int(rem)}s" if rem > 0 else "Executing..."
                report += f"• `{asset}`: {data['direction'].upper()} ${data['amount']} ({status})\n"
            await event.respond(report)
            
        elif "switch account" in text:
            self.account_type = "REAL" if self.account_type == "DEMO" else "DEMO"
            self.save_state()
            await event.respond(f"Switched to **{self.account_type}** account.")

        elif "channels" in text:
            msg = "**Monitored Channels (Scout view):**\n"
            buttons = []
            for ch in self.channels_config:
                status = "✅" if ch['enabled'] else "❌"
                msg += f"{status} {ch['name']} (`{ch['channel_id']}`)\n"
                action = "Disable" if ch['enabled'] else "Enable"
                buttons.append([Button.inline(f"{action} {ch['name']}", data=f"toggle_{ch['channel_id']}")])
            await event.respond(msg, buttons=buttons)
        
        elif "emergency" in text:
            count = len(self.active_trades)
            self.active_trades.clear()
            await event.respond(f"🚨 **EMERGENCY STOP!** Cancelled {count} pending tasks.")

    async def handle_callback(self, event):
        if event.sender_id != self.user_id: return
        data = event.data.decode()
        if data.startswith("toggle_"):
            ch_id = int(data.split("_")[1])
            for ch in self.channels_config:
                if ch["channel_id"] == ch_id:
                    ch["enabled"] = not ch["enabled"]
                    self.save_state()
                    await event.answer(f"{ch['name']} {'Enabled' if ch['enabled'] else 'Disabled'}")
                    # Update menu
                    msg = "**Monitored Channels (Scout view):**\n"
                    buttons = []
                    for c in self.channels_config:
                        st = "✅" if c['enabled'] else "❌"
                        msg += f"{st} {c['name']} (`{c['channel_id']}`)\n"
                        act = "Disable" if c['enabled'] else "Enable"
                        buttons.append([Button.inline(f"{act} {c['name']}", data=f"toggle_{c['channel_id']}")])
                    await event.edit(msg, buttons=buttons)
                    break

    async def handle_channel_signal(self, event):
        ch_id = event.chat_id
        config_ch = next((c for c in self.channels_config if str(c["channel_id"]) == str(ch_id) or str(c["channel_id"]) in str(ch_id)), None)
        if not config_ch or not config_ch["enabled"]: return

        message_text = event.message.message
        signal = parse_signal_universal(message_text, config_ch["patterns"])
        if not signal: return

        asset = signal["asset"]
        direction = signal["direction"]
        duration = signal["duration"]
        entry_time_str = signal.get("entry_time")

        tz = pytz.timezone(config.SIGNAL_TIMEZONE)
        now = datetime.now(tz)
        target_dt = None
        
        if entry_time_str:
            parts = list(map(int, entry_time_str.split(':')))
            target_dt = now.replace(hour=parts[0], minute=parts[1], second=parts[2] if len(parts)>2 else 0, microsecond=0)
            if (target_dt - now).total_seconds() < -5: return logger.warning(f"Late: {asset}")
        
        amount = settings.INITIAL_AMOUNT * (settings.MARTINGALE_MULTIPLIER ** self.martingale_state.get(asset, 0))
        self.active_trades[asset] = {"target_dt": target_dt or now, "amount": amount, "direction": direction, "duration": duration}
        
        # Notify user via Bot Client
        await self.bot_client.send_message(self.user_id, f"📡 **Signal Detected!**\nChannel: `{config_ch['name']}`\nAsset: `{asset}`\nEntry: `{entry_time_str or 'Immediate'}`\nWait: `{int((target_dt-now).total_seconds()) if target_dt else 0}s`")
        
        asyncio.create_task(self.execute_trade_precision(asset, direction, duration, target_dt))

    async def execute_trade_precision(self, asset, direction, duration, target_dt=None):
        try:
            profile = await self.quotex.get_profile()
            bal = profile.demo_balance if self.account_type == "DEMO" else profile.live_balance
            step = self.martingale_state.get(asset, 0)
            amount = settings.INITIAL_AMOUNT * (settings.MARTINGALE_MULTIPLIER ** step)
            
            if amount > bal:
                self.active_trades.pop(asset, None)
                await self.bot_client.send_message(self.user_id, f"❌ **Low Balance** for `{asset}` (${amount})")
                return

            if target_dt:
                tz = pytz.timezone(config.SIGNAL_TIMEZONE)
                while True:
                    diff = (target_dt - datetime.now(tz)).total_seconds()
                    if diff <= 0.05: break
                    await asyncio.sleep(min(diff/2, 0.05))

            logger.info(f"Firing: {asset} | {direction} | ${amount} ({self.account_type})")
            self.quotex.account_type = self.account_type
            status, buy_info = await self.quotex.buy(amount, asset, direction, duration)
            self.active_trades.pop(asset, None)
            
            if status:
                trade_id = buy_info.get('id')
                await self.bot_client.send_message(self.user_id, f"✅ **Trade Fired!**\nAsset: `{asset}`\nStatus: Waiting result...")
                
                await asyncio.sleep(duration + 2)
                if await self.quotex.check_win(trade_id):
                    logger.info(f"WIN: {asset}")
                    self.martingale_state[asset] = 0
                    await self.bot_client.send_message(self.user_id, f"💰 **WIN!** Asset: `{asset}`")
                else:
                    logger.info(f"LOSS: {asset}")
                    self.martingale_state[asset] = step + 1 if step < settings.MARTINGALE_STEPS else 0
                    await self.bot_client.send_message(self.user_id, f"😢 **LOSS!** Asset: `{asset}`. Martingale: `{self.martingale_state[asset]}`")
        except Exception as e:
            logger.error(f"Trade Err: {e}")
            self.active_trades.pop(asset, None)

if __name__ == "__main__":
    bot = TelegramSignalBot()
    asyncio.run(bot.start())
