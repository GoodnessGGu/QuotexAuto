import json
import os

def main():
    session_file = "session.json"
    if not os.path.exists(session_file):
        print(f"❌ Error: {session_file} not found in this directory.")
        print("Please run the bot once locally or verify your session.json exists.")
        return

    try:
        with open(session_file, "r") as f:
            data = json.load(f)
            
        json_string = json.dumps(data)
        
        print("\n--- Quotex Session JSON for Railway ---")
        print("Copy the entire line below and paste it into Railway Variable: QUOTEX_SESSION_JSON")
        print("\n" + json_string + "\n")
        print("---------------------------------------")
        print("⚠️  KEEP THIS SECRET! This contains your Quotex login session.")
        
    except Exception as e:
        print(f"❌ Error reading session.json: {e}")

if __name__ == "__main__":
    main()
