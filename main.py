import asyncio
import os
import sys
from datetime import datetime
import settings
import config
from pyquotex.stable_api import Quotex

# Re-using settings from your existing configuration
# Ensure you have settings.py configured

# Strategy Parameters
SMA_FAST_PERIOD = 3
SMA_SLOW_PERIOD = 7
SMA_TREND_PERIOD = 100 
SENTIMENT_THRESHOLD = 55 

# Assets to trade
TARGET_ASSETS = ["EURJPY_otc", "USDPKR_otc", "USDBRL_otc"]

async def get_details_sentiment(quotex, asset):
    """
    Fetches sentiment for the asset.
    Returns: (buy_percent, sell_percent)
    """
    try:
        market_mood = await quotex.get_realtime_sentiment(asset)
        if market_mood and 'sentiment' in market_mood:
            s = market_mood['sentiment']
            return s.get('buy', 0), s.get('sell', 0)
    except Exception as e:
        print(f"Error fetching sentiment for {asset}: {e}")
    return 50, 50 

def calculate_sma(prices, period):
    """Simple Moving Average calculation."""
    if len(prices) < period:
        return []
    return [sum(prices[i-period:i])/period for i in range(period, len(prices)+1)]

async def analyze_and_trade(quotex, asset, balance):
    """
    Analyzes candles and executes trade if strategy matches.
    """
    try:
        # limits: need enough for SMA_TREND + 2 candles for pattern
        period = 60 # 1 minute candles
        needed = SMA_TREND_PERIOD + 10
        
        candles = await quotex.get_candles(asset, datetime.now().timestamp(), needed, period)
        if not candles:
            # print(f"{asset}: No candles data.")
            return

        # Extract closes, opens
        closes = [c['close'] for c in candles]
        opens = [c['open'] for c in candles]
        
        if len(closes) < SMA_TREND_PERIOD:
            # print(f"{asset}: Not enough data for SMA {SMA_TREND_PERIOD}")
            return

        # Calculate Indicators
        sma_fast_values = calculate_sma(closes, SMA_FAST_PERIOD)
        sma_slow_values = calculate_sma(closes, SMA_SLOW_PERIOD)
        sma_trend_values = calculate_sma(closes, SMA_TREND_PERIOD)

        if not sma_fast_values or not sma_slow_values or not sma_trend_values:
            return

        # Get latest values (indices aligned to end of list)
        c_now = closes[-1]
        o_now = opens[-1]
        c_prev = closes[-2]
        o_prev = opens[-2]
        
        sma_fast = sma_fast_values[-1]
        sma_slow = sma_slow_values[-1]
        sma_trend = sma_trend_values[-1]

        # Strategy Logic
        is_green = c_now > o_now
        is_red = c_now < o_now
        prev_red = c_prev < o_prev
        prev_green = c_prev > o_prev
        
        body_now = abs(c_now - o_now)
        body_prev = abs(c_prev - o_prev)
        is_engulfing = body_now > body_prev

        signal = None

        # BULLISH SCENARIO
        if is_green and prev_red:
            if c_now > o_prev: 
                if is_engulfing:
                    if c_now > sma_fast and sma_fast > sma_slow and sma_slow > sma_trend:
                        signal = "call"
                        print(f"[{asset}] 📈 POTENTIAL CALL: Bullish Engulfing + Trend")

        # BEARISH SCENARIO
        elif is_red and prev_green:
            if c_now < o_prev:
                if is_engulfing:
                    if c_now < sma_fast and sma_fast < sma_slow and sma_slow < sma_trend:
                        signal = "put"
                        print(f"[{asset}] 📉 POTENTIAL PUT: Bearish Engulfing + Downtrend")

        if not signal:
            # Use carriage return for single-line status, but maybe too messy for multiple assets
            # Just print periodically or DEBUG logs
            # print(f"Monitoring {asset}... No signal. (C:{c_now:.5f})", end="\r")
            return

        # Check Sentiment
        buy_sent, sell_sent = await get_details_sentiment(quotex, asset)
        print(f"[{asset}] Sentiment -> Buy: {buy_sent}% | Sell: {sell_sent}%")
        
        confirmed = False
        if signal == "call" and buy_sent >= SENTIMENT_THRESHOLD:
            confirmed = True
        elif signal == "put" and sell_sent >= SENTIMENT_THRESHOLD:
            confirmed = True
        else:
            print(f"[{asset}] ❌ Rejected by Sentiment (Threshold: {SENTIMENT_THRESHOLD}%)")

        if confirmed:
            print(f"[{asset}] 🚀 EXECUTING {signal.upper()} TRADE!")
            amount = settings.INITIAL_AMOUNT
            duration = settings.DEFAULT_DURATION
            
            # This call might block if we wait for result
            status, buy_info = await quotex.buy(amount, asset, signal, duration)
            if status:
                print(f"[{asset}] ✅ Trade Placed. ID: {buy_info.get('id')}")
                await asyncio.sleep(duration + 2)
                print(f"[{asset}] Trade cycle complete.")
            else:
                print(f"[{asset}] ❌ Trade Failed.")
                
    except Exception as e:
        print(f"[{asset}] Error in analysis: {e}")

async def monitor_asset(quotex, asset):
    """
    Continuous monitoring loop for a single asset.
    """
    print(f"Started monitoring {asset}...")
    
    # Ensure asset is open or switch to OTC if needed
    # Note: If user explicitly asked for _otc, we trust them, but we can verify.
    check = await quotex.get_available_asset(asset, force_open=True)
    if not check or not check[0]:
        print(f"⚠️ {asset} seems closed or unavailable.")
    
    while True:
        try:
            await analyze_and_trade(quotex, asset, 0)
            await asyncio.sleep(2) # Poll every 2 seconds
        except asyncio.CancelledError:
            print(f"Stopped monitoring {asset}")
            break
        except Exception as e:
            print(f"[{asset}] Loop Error: {e}")
            await asyncio.sleep(5)
            # Simple reconnect check
            if not await quotex.check_connect():
                 await quotex.connect()

async def main():
    print(f"Starting Multi-Asset Strategy Bot: {TARGET_ASSETS}")
    quotex = Quotex(
        email=config.QUOTEX_EMAIL,
        password=config.QUOTEX_PASSWORD,
        lang="en"
    )

    print("Connecting...")
    connected, msg = await quotex.connect()
    if not connected:
        print(f"Connection failed: {msg}")
        return
    print("Connected successfully!")
    
    # create tasks for all assets
    tasks = []
    for asset in TARGET_ASSETS:
        tasks.append(asyncio.create_task(monitor_asset(quotex, asset)))
    
    try:
        # Wait for all tasks (they run forever)
        await asyncio.gather(*tasks)
    except KeyboardInterrupt:
        print("Stopping...")
    finally:
        quotex.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Exiting...")
