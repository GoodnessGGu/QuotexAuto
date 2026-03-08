import os
import sys
import json
import logging
from pathlib import Path
from dotenv import load_dotenv

base_dir = Path.cwd()
env_path = base_dir / ".env"
load_dotenv(dotenv_path=env_path)

logger = logging.getLogger(__name__)

USER_AGENT = "Mozilla/5.0 (X11; Ubuntu; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/119.0"

base_dir = Path.cwd()


def credentials():
    """Loads credentials from environment variables."""
    email = os.getenv("QUOTEX_EMAIL")
    password = os.getenv("QUOTEX_PASSWORD")

    if not email or not password:
        logger.error("Email or password not found in environment variables.")
        print("Error: QUOTEX_EMAIL and QUOTEX_PASSWORD must be set in .env file.")
        sys.exit(1)

    return email, password


def resource_path(relative_path: str | Path) -> Path:
    global base_dir
    """Get absolute path to resource, works for dev and for PyInstaller"""
    if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
        base_dir = Path(sys._MEIPASS)
    return base_dir / relative_path


def load_session(user_agent):
    data_dir_env = os.getenv("DATA_DIR")
    if data_dir_env:
        data_dir = Path(data_dir_env)
        data_dir.mkdir(parents=True, exist_ok=True)
        output_file = data_dir / "session.json"
    else:
        output_file = Path(resource_path("session.json"))
        
    if os.path.isfile(output_file):
        with open(output_file) as file:
            session_data = json.loads(
                file.read()
            )
    else:
        output_file.parent.mkdir(
            exist_ok=True,
            parents=True
        )
        session_dict = {
            "cookies": None,
            "token": None,
            "user_agent": user_agent
        }
        session_result = json.dumps(session_dict, indent=4)
        output_file.write_text(
            session_result
        )
        session_data = json.loads(
            session_result
        )
    return session_data


def update_session(session_data):
    data_dir_env = os.getenv("DATA_DIR")
    if data_dir_env:
        data_dir = Path(data_dir_env)
        data_dir.mkdir(parents=True, exist_ok=True)
        output_file = data_dir / "session.json"
    else:
        output_file = Path(resource_path("session.json"))
        
    session_result = json.dumps(session_data, indent=4)
    output_file.write_text(
        session_result
    )
    session_data = json.loads(
        session_result
    )
    return session_data
