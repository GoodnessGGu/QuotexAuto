"""
Trading Settings Configuration
Modify these values to customize your trading strategy
"""

# Trading Parameters
INITIAL_AMOUNT = 50  # Initial trade amount in USD
MARTINGALE_STEPS = 2  # Maximum number of martingale steps (0 = no martingale, 1 = one retry, etc.)
MARTINGALE_MULTIPLIER = 2  # How much to multiply the amount on each loss (2 = double)

# Trade Duration
DEFAULT_DURATION = 300  # Default trade duration in seconds (300 = 5 minutes)

# Asset Mapping
# Map signal asset names to Quotex asset names if they differ
ASSET_MAPPING = {
    "NZD/CHF": "NZDCHF",
    "EUR/USD": "EURUSD",
    "GBP/USD": "GBPUSD",
    "USD/JPY": "USDJPY",
    # Add more mappings as needed
}

# Risk Management
MAX_DAILY_LOSS = None  # Maximum daily loss in USD (None = no limit)
MAX_CONCURRENT_TRADES = 1  # Maximum number of simultaneous trades

# Logging
ENABLE_DEBUG_LOGS = True  # Enable detailed debug logging
LOG_TRADE_DETAILS = True  # Log full trade request/response details
