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
SMA_TREND_PERIOD = 100 # Adjusted from 200 to 100 for faster initialization
SENTIMENT_THRESHOLD = 55 # Require at least 55% sentiment alignment

async def get_details_sentiment(quotex, asset):
    """
    Fetches sentiment for the asset.
    Returns: (buy_percent, sell_percent)
    """
    try:
        # get_realtime_sentiment returns something like {'sentiment': {'buy': 40, 'sell': 60}} or similar
        # Based on example code
        market_mood = await quotex.get_realtime_sentiment(asset)
        # The structure from example: {'sentiment': {'sell': 96, 'buy': 4}}
        
        if market_mood and 'sentiment' in market_mood:
            s = market_mood['sentiment']
            return s.get('buy', 0), s.get('sell', 0)
    except Exception as e:
        print(f"Error fetching sentiment: {e}")
    return 50, 50 # Neutral default

def calculate_sma(prices, period):
    """Simple Moving Average calculation."""
    if len(prices) < period:
        return []
    return [sum(prices[i-period:i])/period for i in range(period, len(prices)+1)]

async def analyze_and_trade(quotex, asset, balance):
    """
    Analyzes candles and executes trade if strategy matches.
    """
    # 1. Fetch Candles
    # limits: need enough for SMA_TREND + 2 candles for pattern
    period = 60 # 1 minute candles
    needed = SMA_TREND_PERIOD + 10
    
    candles = await quotex.get_candles(asset, datetime.now().timestamp(), needed, period)
    if not candles:
        print("No candles data.")
        return

    # Extract closes, opens
    closes = [c['close'] for c in candles]
    opens = [c['open'] for c in candles]
    
    if len(closes) < SMA_TREND_PERIOD:
        print(f"Not enough data for SMA {SMA_TREND_PERIOD}")
        return

    # 2. Calculate Indicators
    sma_fast_values = calculate_sma(closes, SMA_FAST_PERIOD)
    sma_slow_values = calculate_sma(closes, SMA_SLOW_PERIOD)
    sma_trend_values = calculate_sma(closes, SMA_TREND_PERIOD)

    if not sma_fast_values or not sma_slow_values or not sma_trend_values:
        return

    # Get latest values (indices aligned to end of list)
    # Lists might be different lengths due to initial period cut-off
    # closes[-1] corresponds to sma_fast_values[-1]
    
    c_now = closes[-1]
    o_now = opens[-1]
    c_prev = closes[-2]
    o_prev = opens[-2]
    
    sma_fast = sma_fast_values[-1]
    sma_slow = sma_slow_values[-1]
    sma_trend = sma_trend_values[-1]

    # 3. Check Signal Script Logic
    # Strategy: 
    # CALL: Close > Open (Green) AND PrevClose < PrevOpen (Red) 
    #       AND Close > PrevOpen (Engulfing Up)
    #       AND Close > SMA_Fast > SMA_Slow > SMA_Trend (Trend alignment)
    
    is_green = c_now > o_now
    is_red = c_now < o_now
    prev_red = c_prev < o_prev
    prev_green = c_prev > o_prev
    
    # Engulfing size check
    body_now = abs(c_now - o_now)
    body_prev = abs(c_prev - o_prev)
    is_engulfing = body_now > body_prev

    signal = None

    # BULLISH SCENARIO
    if is_green and prev_red:
        if c_now > o_prev: # Basic Bullish Engulfing
            if is_engulfing:
                # Trend Check
                if c_now > sma_fast and sma_fast > sma_slow and sma_slow > sma_trend:
                    signal = "call"
                    print(f"📈 POTENTIAL CALL: Bullish Engulfing + Trend (SMA {SMA_FAST_PERIOD}>{SMA_SLOW_PERIOD}>{SMA_TREND_PERIOD})")

    # BEARISH SCENARIO
    elif is_red and prev_green:
        if c_now < o_prev: # Basic Bearish Engulfing
            if is_engulfing:
                # Trend Check
                if c_now < sma_fast and sma_fast < sma_slow and sma_slow < sma_trend:
                    signal = "put"
                    print(f"📉 POTENTIAL PUT: Bearish Engulfing + Downtrend")

    if not signal:
        print(f"Monitoring {asset}... No signal. (C:{c_now:.5f} | SMA_F:{sma_fast:.5f})", end="\r")
        return

    # 4. Check Sentiment
    buy_sent, sell_sent = await get_details_sentiment(quotex, asset)
    print(f"\n   Sentiment -> Buy: {buy_sent}% | Sell: {sell_sent}%")
    
    confirmed = False
    if signal == "call" and buy_sent >= SENTIMENT_THRESHOLD:
        confirmed = True
    elif signal == "put" and sell_sent >= SENTIMENT_THRESHOLD:
        confirmed = True
    else:
        print(f"   ❌ Rejected by Sentiment (Threshold: {SENTIMENT_THRESHOLD}%)")

    if confirmed:
        print(f"🚀 EXECUTING {signal.upper()} TRADE on {asset}!")
        amount = settings.INITIAL_AMOUNT
        duration = settings.DEFAULT_DURATION
        
        status, buy_info = await quotex.buy(amount, asset, signal, duration)
        if status:
            print(f"   ✅ Trade Placed. ID: {buy_info.get('id')}")
            # Simple check result wait
            await asyncio.sleep(duration + 2)
            print("   Trade cycle complete.")
        else:
            print("   ❌ Trade Failed.")

async def main():
    print("Starting Strategy Bot...")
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
    
    # You can loop or check multiple assets. For now, let's pick one.
    target_asset = "EURUSD" 
    
    # Check if asset is open
    check = await quotex.get_available_asset(target_asset, force_open=True)
    if not check or not check[0]: 
        # try otc
        target_asset = "EURUSD_otc"
        print(f"Switching to {target_asset}")
    
    print(f"Running strategy on {target_asset}. Press Ctrl+C to stop.")
    
    while True:
        try:
            # We run analysis every ~5 seconds? or new candle?
            # Ideally sync with candle close, but polling is easier for prototype
            await analyze_and_trade(quotex, target_asset, 0)
            await asyncio.sleep(2) 
        except KeyboardInterrupt:
            break
        except Exception as e:
            print(f"Error in loop: {e}")
            await asyncio.sleep(5)
            # Reconnect?
            if not await quotex.check_connect():
                 await quotex.connect()

    quotex.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Exiting...")
