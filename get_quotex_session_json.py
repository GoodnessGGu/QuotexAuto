import json
import os
import sys

def main():
    session_file = "session.json"
    if not os.path.exists(session_file):
        print(f"❌ Error: {session_file} not found in this directory.")
        print("Please run the bot once locally or verify your session.json exists.")
        return

    try:
        with open(session_file, "r") as f:
            data = json.load(f)
            
        # Ensure user_agent is present or prompt for it
        current_ua = data.get("user_agent", "Not found")
        
        print("\n--- Quotex Session Helper ---")
        print(f"Current User-Agent in session.json: \n{current_ua}\n")
        
        json_string = json.dumps(data)
        
        print("1. Copy this for Railway 'QUOTEX_SESSION_JSON':")
        print("\n" + json_string + "\n")
        
        print("2. Copy this for Railway 'QUOTEX_USER_AGENT' (to ensure a perfect match):")
        print(f"\n{current_ua}\n")
        
        print("------------------------------")
        print("⚠️  KEEP THESE SECRET!")
        print("If 'Not found' appears for User-Agent, please run the bot locally once to generate a fresh session.")
        
    except Exception as e:
        print(f"❌ Error reading session.json: {e}")

if __name__ == "__main__":
    main()
