"""
Trading Settings Configuration
Modify these values to customize your trading strategy
"""

# Trading Parameters
INITIAL_AMOUNT = 50  # Initial trade amount in USD
MARTINGALE_STEPS = 2  # Maximum number of martingale steps (0 = no martingale, 1 = one retry, etc.)
MARTINGALE_MULTIPLIER = 2  # How much to multiply the amount on each loss (2 = double)

# Trade Duration
DEFAULT_DURATION = 60  # Default trade duration in seconds (60 = 1 minute)

# Asset Mapping
# Map signal asset names to Quotex asset names if they differ
ASSET_MAPPING = {
    "NZD/CHF": "NZDCHF_otc",
    "EUR/USD": "EURUSD",
    "GBP/USD": "GBPUSD",
    "USD/JPY": "USDJPY",
    "USD/BRL": "USDBRL_otc",
    "EUR/JPY": "EURJPY_otc",
    "USD/PKR": "USDPKR_otc",
    "USD/ARS": "USDARS_otc",
    # Add more mappings as needed
}

# Telegram Signal Patterns
# Flexible regex patterns to capture Asset, Direction, and Duration
SIGNAL_PATTERNS = [
    # Pattern 1: Asset Direction Duration (e.g. EURUSD CALL 1M)
    r"(?P<asset>\b[A-Z]{3}/?[A-Z]{3}(?:_OTC| OTC)?\b)\s+(?P<direction>CALL|PUT|BUY|SELL|UP|DOWN|COMPRA|VENDA)\s+(?P<duration>\d+\s*[A-Z]*)",
    # Pattern 2: Direction Asset Duration (e.g. Venda EUR/USD 1 minuto)
    r"(?P<direction>CALL|PUT|BUY|SELL|UP|DOWN|COMPRA|VENDA)\s+(?P<asset>\b[A-Z]{3}/?[A-Z]{3}(?:_OTC| OTC)?\b)\s+(?P<duration>\d+\s*[A-Z]*)",
    # Pattern 3: Elite Trader Format (specifically looking for asset NOT followed by TRADER, or preceded by emoji)
    # We look for a 6-letter word that is likely an asset pair
    r"(?P<asset>\b(?!TRADER|ELITE)[A-Z]{6}(?:-OTC| OTC|_OTC)?\b).*?(?P<duration>[MH]\d+|\d+\s*M(IN)?).*?(?P<direction>CALL|PUT|BUY|SELL|UP|DOWN|COMPRA|VENDA|VERDE|VERMELHO)",
]

# Direction Mapping
DIRECTION_MAPPING = {
    "CALL": "call",
    "BUY": "call",
    "UP": "call",
    "COMPRA": "call",
    "PUT": "put",
    "SELL": "put",
    "DOWN": "put",
    "VENDA": "put",
}

# Risk Management
MAX_DAILY_LOSS = None  # Maximum daily loss in USD (None = no limit)
MAX_CONCURRENT_TRADES = 1  # Maximum number of simultaneous trades

# Logging
ENABLE_DEBUG_LOGS = True  # Enable detailed debug logging
LOG_TRADE_DETAILS = True  # Log full trade request/response details
