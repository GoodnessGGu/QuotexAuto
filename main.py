import asyncio
import os
import sys
from datetime import datetime, timedelta
import settings
import config
from pyquotex.stable_api import Quotex

# Rich Imports
from rich.console import Console
from rich.live import Live
from rich.table import Table
from rich.layout import Layout
from rich.console import Group
from rich import box

# Re-using settings from your existing configuration
# Ensure you have settings.py configured

# Strategy Parameters
SMA_FAST_PERIOD = 3
SMA_SLOW_PERIOD = 7
SMA_TREND_PERIOD = 100 
SENTIMENT_THRESHOLD = 55 

# Stochastic Parameters
STOCH_K_PERIOD = 14
STOCH_D_PERIOD = 3
STOCH_SMOOTH_PERIOD = 3
STOCH_OVERBOUGHT = 80
STOCH_OVERSOLD = 20

# Assets to trade
TARGET_ASSETS = ["EURJPY_otc", "USDPKR_otc", "USDBRL_otc", "NZDCHF_otc", "EURGBP_otc", "USDJPY_otc", "EURUSD_otc", "GBPJPY_otc"]

# Global Status for Dashboard
# Format: {asset: {"status": "...", "price": "...", "signal": "...", "sentiment": "...", "stoch": "...", "step": 0}}
ASSET_STATUS = {asset: {"status": "Initializing", "price": "-", "signal": "-", "sentiment": "-", "stoch": "-", "step": 0} for asset in TARGET_ASSETS}

# Trade History: List of dicts {time, asset, type, result, profit}
TRADE_HISTORY = []
MAX_HISTORY_ROWS = 10

# Global Vars
START_TIME = None
CURRENT_BALANCE = 0.0
console = Console()

def generate_dashboard():
    """Generates the main dashboard table + history table."""
    title = f"🚀 Multi-Asset Strategy Bot | 💰 Balance: ${CURRENT_BALANCE:.2f}"
    if START_TIME:
        uptime = datetime.now() - START_TIME
        upt_str = str(uptime).split('.')[0] # Remove microseconds
        title += f" | ⏱️ Run Time: {upt_str}"

    # MAIN STATUS TABLE
    table = Table(title=title, box=box.ROUNDED)
    table.add_column("Asset", style="cyan", no_wrap=True)
    table.add_column("Status", style="magenta")
    table.add_column("Price", style="green")
    table.add_column("Signal", style="yellow")
    table.add_column("Stoch", style="dim")
    table.add_column("Risk", style="red") # Martingale Step/Amount
    table.add_column("Sent.", style="blue")
    
    for asset in TARGET_ASSETS:
        info = ASSET_STATUS[asset]
        
        # Calculate next trade amount for display
        step = info.get("step", 0)
        amt = settings.INITIAL_AMOUNT * (settings.MARTINGALE_MULTIPLIER ** step)
        risk_str = f"${amt} (S:{step})"
        
        table.add_row(
            asset, 
            info["status"], 
            str(info["price"]), 
            info["signal"],
            info.get("stoch", "-"),
            risk_str,
            info["sentiment"]
        )
        
    # HISTORY TABLE
    history_table = Table(title="📜 Recent Trade History", box=box.SIMPLE_HEAD)
    history_table.add_column("Time", style="dim")
    history_table.add_column("Asset", style="cyan")
    history_table.add_column("Type", style="bold")
    history_table.add_column("Result", style="bold")
    
    # Show last N trades
    for trade in reversed(TRADE_HISTORY[-MAX_HISTORY_ROWS:]):
        res_style = "green" if "WIN" in trade["result"] else "red" if "LOSS" in trade["result"] else "white"
        history_table.add_row(
            trade["time"],
            trade["asset"],
            trade["type"].upper(),
            f"[{res_style}]{trade['result']}[/{res_style}]"
        )
        
    return Group(table, history_table)

async def get_details_sentiment(quotex, asset):
    try:
        market_mood = await quotex.get_realtime_sentiment(asset)
        if market_mood and 'sentiment' in market_mood:
            s = market_mood['sentiment']
            return s.get('buy', 0), s.get('sell', 0)
    except Exception:
        pass
    return 50, 50 

def calculate_sma(prices, period):
    if len(prices) < period:
        return []
    return [sum(prices[i-period:i])/period for i in range(period, len(prices)+1)]

def calculate_stochastic(highs, lows, closes, period, k_smooth, d_smooth):
    if len(closes) < period:
        return [], []
    k_values = []
    for i in range(period, len(closes) + 1):
        window_highs = highs[i-period:i]
        window_lows = lows[i-period:i]
        curr_close = closes[i-1]
        highest_high = max(window_highs)
        lowest_low = min(window_lows)
        if highest_high == lowest_low: k = 50 
        else: k = ((curr_close - lowest_low) / (highest_high - lowest_low)) * 100
        k_values.append(k)
        
    if k_smooth > 1: smoothed_k = calculate_sma(k_values, k_smooth)
    else: smoothed_k = k_values
    d_values = calculate_sma(smoothed_k, d_smooth)
    return smoothed_k, d_values

async def update_balance(quotex):
    """Periodically updates global balance."""
    global CURRENT_BALANCE
    while True:
        try:
            profile = await quotex.get_profile()
            if profile:
                 # Debug keys
                 # console.log(f"Profile Keys: {list(profile.keys())}")
                 # console.log(f"Demo Balance: {profile.get('demo_balance')}")
                 # console.log(f"Live Balance: {profile.get('live_balance')}")
                 
                 CURRENT_BALANCE = profile.get('demo_balance', 0) if profile.get('is_demo') else profile.get('live_balance', 0)
                 
                 # Force update strictly for debug if still 0
                 if CURRENT_BALANCE == 0:
                     # Fallback to check if keys are different
                     if 'demoBalance' in profile: CURRENT_BALANCE = profile['demoBalance']
                     elif 'balance' in profile: CURRENT_BALANCE = profile['balance']
        except Exception:
            pass
        await asyncio.sleep(10)

async def check_result(quotex, asset, direction, buy_info):
    try:
        open_price = buy_info.get('openPrice')
        outcome = "UNKNOWN"
        
        if not open_price:
             outcome = "Unknown (No Open)"
        else:
            needed = 1
            period = 60
            candles = await quotex.get_candles(asset, datetime.now().timestamp(), needed, period)
            if candles:
                current_price = candles[-1]['close']
                outcome = "DOJI ⚪"
                if direction == "call":
                    if current_price > open_price: outcome = "WIN 🟢"
                    elif current_price < open_price: outcome = "LOSS 🔴"
                elif direction == "put":
                    if current_price < open_price: outcome = "WIN 🟢"
                    elif current_price > open_price: outcome = "LOSS 🔴"
                # console.log(f"[{asset}] Debug: {open_price} -> {current_price} = {outcome}")
            else:
                 outcome = "Unknown (No Quotes)"
        
        console.log(f"[{asset}] Result: {outcome}")
        
        # Add to history
        TRADE_HISTORY.append({
            "time": datetime.now().strftime("%H:%M:%S"),
            "asset": asset,
            "type": direction,
            "result": outcome
        })
        
        # SMART MARTINGALE LOGIC
        if "WIN" in outcome:
            ASSET_STATUS[asset]["step"] = 0
            console.log(f"[{asset}] Profit! Resetting Martingale to Step 0.")
        elif "LOSS" in outcome:
            current_step = ASSET_STATUS[asset]["step"]
            if current_step < settings.MARTINGALE_STEPS:
                ASSET_STATUS[asset]["step"] += 1
                console.log(f"[{asset}] Loss. Increasing Martingale to Step {ASSET_STATUS[asset]['step']}.")
            else:
                ASSET_STATUS[asset]["step"] = 0 # Reset if max reached
                console.log(f"[{asset}] Max Steps Reached. Resetting logic.")
        # Doji -> Keep same step
        
        return outcome
    except Exception as e:
        console.log(f"[{asset}] Error checking result: {e}")
        return "Error"

async def analyze_and_trade(quotex, asset, balance):
    try:
        ASSET_STATUS[asset]["status"] = "Fetching Data..."
        
        period = 60 
        needed = SMA_TREND_PERIOD + 150 
        
        candles = await quotex.get_candles(asset, datetime.now().timestamp(), needed, period)
        if not candles:
            ASSET_STATUS[asset]["status"] = "No Candles"
            return
        
        # Start-of-candle sync logic: analyze finished candles
        completed_candles = candles[:-1] 
        if not completed_candles: return

        closes = [c['close'] for c in completed_candles]
        opens = [c['open'] for c in completed_candles]
        highs = [c['high'] for c in completed_candles]
        lows = [c['low'] for c in completed_candles]
        
        if len(closes) < SMA_TREND_PERIOD:
            ASSET_STATUS[asset]["status"] = f"Loading History ({len(closes)}/{SMA_TREND_PERIOD})"
            return

        # Indicators
        sma_fast_values = calculate_sma(closes, SMA_FAST_PERIOD)
        sma_slow_values = calculate_sma(closes, SMA_SLOW_PERIOD)
        sma_trend_values = calculate_sma(closes, SMA_TREND_PERIOD)
        k_vals, d_vals = calculate_stochastic(highs, lows, closes, STOCH_K_PERIOD, STOCH_SMOOTH_PERIOD, STOCH_D_PERIOD)

        if not sma_fast_values or not sma_slow_values or not sma_trend_values or not k_vals or not d_vals:
            ASSET_STATUS[asset]["status"] = "Calculating..."
            return

        c_now, o_now = closes[-1], opens[-1]
        c_prev, o_prev = closes[-2], opens[-2]
        
        sma_fast = sma_fast_values[-1]
        sma_slow = sma_slow_values[-1]
        sma_trend = sma_trend_values[-1]
        k_fast, d_slow = k_vals[-1], d_vals[-1]
        
        ASSET_STATUS[asset]["price"] = f"{c_now:.5f}"
        ASSET_STATUS[asset]["stoch"] = f"{k_fast:.0f}/{d_slow:.0f}"

        # Pattern
        is_green = c_now > o_now
        is_red = c_now < o_now
        prev_red = c_prev < o_prev
        prev_green = c_prev > o_prev
        is_engulfing = abs(c_now - o_now) > abs(c_prev - o_prev)

        signal = None
        signal_desc = "-"
        stoch_ok_call = k_fast < STOCH_OVERBOUGHT and k_fast > d_slow
        stoch_ok_put = k_fast > STOCH_OVERSOLD and k_fast < d_slow

        if is_green and prev_red and c_now > o_prev:
            if is_engulfing and c_now > sma_fast > sma_slow > sma_trend:
                if stoch_ok_call:
                    signal = "call"
                    signal_desc = "Bull Engulfing + Stoch✅"
                else: signal_desc = "Call Denied (Stoch)"

        elif is_red and prev_green and c_now < o_prev:
            if is_engulfing and c_now < sma_fast < sma_slow < sma_trend:
                if stoch_ok_put:
                    signal = "put"
                    signal_desc = "Bear Engulfing + Stoch✅"
                else: signal_desc = "Put Denied (Stoch)"

        ASSET_STATUS[asset]["signal"] = signal_desc

        if not signal:
            ASSET_STATUS[asset]["status"] = "Monitoring..."
            return

        # Sentiment
        buy_sent, sell_sent = await get_details_sentiment(quotex, asset)
        ASSET_STATUS[asset]["sentiment"] = f"B:{buy_sent}%"
        
        confirmed = False
        if signal == "call" and buy_sent >= SENTIMENT_THRESHOLD: confirmed = True
        elif signal == "put" and sell_sent >= SENTIMENT_THRESHOLD: confirmed = True
        else: ASSET_STATUS[asset]["status"] = f"Sentiment REJECT ({SENTIMENT_THRESHOLD}%)"

        if confirmed:
            # CALCULATE AMOUNT BASED ON STEP
            current_step = ASSET_STATUS[asset]["step"]
            amount = settings.INITIAL_AMOUNT * (settings.MARTINGALE_MULTIPLIER ** current_step)
            
            ASSET_STATUS[asset]["status"] = f"EXECUTING {signal.upper()} (${amount})! 🚀"
            console.log(f"[{asset}] 🚀 EXECUTING {signal.upper()} | Step: {current_step} | Amount: ${amount}")
            
            duration = settings.DEFAULT_DURATION
            status, buy_info = await quotex.buy(amount, asset, signal, duration)
            
            if status:
                console.log(f"[{asset}] ✅ Trade Placed. ID: {buy_info.get('id')}")
                for i in range(duration, 0, -1):
                    ASSET_STATUS[asset]["status"] = f"🟢 Trade Active | {i}s ({amount}$)"
                    await asyncio.sleep(1)
                
                ASSET_STATUS[asset]["status"] = "Verifying Result..."
                await asyncio.sleep(2) 
                
                outcome = await check_result(quotex, asset, signal, buy_info)
                ASSET_STATUS[asset]["status"] = f"Last: {outcome}"
            else:
                ASSET_STATUS[asset]["status"] = "Execution Failed ❌"
                console.log(f"[{asset}] ❌ Trade Failed.")
                
    except Exception as e:
        ASSET_STATUS[asset]["status"] = f"Error: {str(e)[:15]}"

async def monitor_asset(quotex, asset, delay_offset=0):
    ASSET_STATUS[asset]["status"] = "Starting..."
    # Initial stagger
    await asyncio.sleep(delay_offset)
    
    check = await quotex.get_available_asset(asset, force_open=True)
    if not check or not check[0]:
        ASSET_STATUS[asset]["status"] = "Unavailable ⚠️"
        console.log(f"[{asset}] Warning: Asset unavailable.")
    
    while True:
        try:
            now = datetime.now()
            # Sync to next minute start (xx:01) + offset to stagger load
            # Base sleep to next minute
            base_sleep = 60 - now.second + 1
            if base_sleep > 60: base_sleep = 1
            
            # Add stagger offset (e.g. 0s, 0.5s, 1s...)
            total_sleep = base_sleep + delay_offset
            
            ASSET_STATUS[asset]["status"] = f"Wait {total_sleep:.1f}s..."
            await asyncio.sleep(total_sleep)
            
            await analyze_and_trade(quotex, asset, 0)
            
            # Wait a bit to ensure we don't loop tight if things go fast
            await asyncio.sleep(2) 

        except asyncio.CancelledError: break
        except Exception as e:
            ASSET_STATUS[asset]["status"] = "Loop Error"
            await asyncio.sleep(5)
            if not await quotex.check_connect(): await quotex.connect()

async def main():
    global START_TIME
    console.print(f"Starting Multi-Asset Strategy Bot: {TARGET_ASSETS}", style="bold green")
    START_TIME = datetime.now()
    
    quotex = Quotex(
        email=config.QUOTEX_EMAIL,
        password=config.QUOTEX_PASSWORD,
        lang="en"
    )

    console.print("Connecting...", style="bold yellow")
    connected, msg = await quotex.connect()
    if not connected:
        console.print(f"Connection failed: {msg}", style="bold red")
        return
    console.print("Connected successfully!", style="bold green")
    
    tasks = []
    # Asset Tasks with STAGGER
    # We stagger them by 0.5 seconds each to avoid flooding API at exact :01 second
    for i, asset in enumerate(TARGET_ASSETS):
        tasks.append(asyncio.create_task(monitor_asset(quotex, asset, delay_offset=i * 0.8)))
        
    # Balance update task
    tasks.append(asyncio.create_task(update_balance(quotex)))
    
    try:
        with Live(generate_dashboard(), refresh_per_second=4) as live:
            while True:
                live.update(generate_dashboard())
                await asyncio.sleep(0.25)
    except KeyboardInterrupt:
        console.print("Stopping...", style="bold red")
    finally:
        quotex.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Exiting...")
