import json
import os
import sys

# Fix encoding for Windows terminal
if sys.platform == "win32":
    sys.stdout.reconfigure(encoding='utf-8')

def export_quotex():
    if os.path.exists("session.json"):
        with open("session.json", "r") as f:
            try:
                data = json.load(f)
                print("\n" + "="*50)
                print("✅ QUOTEX_SESSION_JSON (FOR RAILWAY):")
                print("="*50)
                print(json.dumps(data))
                print("="*50)
                print("\nCopy the JSON above and set it as 'QUOTEX_SESSION_JSON' in Railway.")
            except Exception as e:
                print(f"❌ Error reading session.json: {e}")
    else:
        print("❌ Error: session.json not found locally. Please run the bot once locally to log in.")

def export_telegram():
    # We already have generate_session.py, but let's check for the local session file
    if os.path.exists("quotex_bot_session.session"):
        print("\nNote: Telegram session file exists locally.")
        print("To get the StringSession, run: python generate_session.py")
    else:
        print("\nNote: Telegram session file not found locally.")

if __name__ == "__main__":
    print("Exporting sessions for Railway deployment...")
    export_quotex()
    export_telegram()
