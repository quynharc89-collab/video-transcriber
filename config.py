"""
config.py - All configuration loaded from environment variables.
Never hardcode secrets here.
"""

import os
import json
import base64
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Google credentials
# On Railway: set GOOGLE_SERVICE_ACCOUNT_JSON to the base64-encoded JSON.
# Locally:   place service_account.json next to this file and set
#            GOOGLE_SERVICE_ACCOUNT_FILE (or leave as default).
# ---------------------------------------------------------------------------
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")  # base64 or raw JSON string
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")

# Google Drive
GOOGLE_DRIVE_FOLDER_ID = os.getenv("GOOGLE_DRIVE_FOLDER_ID", "")

# Google Sheets
GOOGLE_SHEETS_ID = os.getenv("GOOGLE_SHEETS_ID", "")
GOOGLE_SHEETS_WORKSHEET = os.getenv("GOOGLE_SHEETS_WORKSHEET", "Transcripts")

# OpenAI
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")

# Anthropic
ANTHROPIC_API_KEY = os.getenv("ANTHROPIC_API_KEY", "")
CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-sonnet-4-6")

# Telegram
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "")

# Runtime settings
CHECK_INTERVAL = int(os.getenv("CHECK_INTERVAL", "60"))
PROCESSED_FILES_PATH = os.getenv("PROCESSED_FILES_PATH", "/data/processed_files.json")
TEMP_DIR = os.getenv("TEMP_DIR", "/tmp")

# Video file extensions to watch
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv"}

# Whisper / Claude chunking limits
MAX_AUDIO_SIZE_MB = 24          # Whisper API hard limit is 25 MB
MAX_TRANSCRIPT_CHARS = 15_000   # ~4 000 tokens; longer texts are translated in chunks


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def get_google_credentials():
    """
    Build a google.oauth2.service_account.Credentials object.

    Priority:
      1. GOOGLE_SERVICE_ACCOUNT_JSON env var (base64-encoded JSON string)
      2. File at GOOGLE_SERVICE_ACCOUNT_FILE
    """
    from google.oauth2 import service_account

    SCOPES = [
        "https://www.googleapis.com/auth/drive.readonly",
        "https://www.googleapis.com/auth/spreadsheets",
    ]

    if GOOGLE_SERVICE_ACCOUNT_JSON:
        # Try base64 decode first, fall back to raw JSON
        try:
            json_str = base64.b64decode(GOOGLE_SERVICE_ACCOUNT_JSON).decode("utf-8")
        except Exception:
            json_str = GOOGLE_SERVICE_ACCOUNT_JSON

        info = json.loads(json_str)
        logger.info("Google credentials loaded from GOOGLE_SERVICE_ACCOUNT_JSON env var")
        return service_account.Credentials.from_service_account_info(info, scopes=SCOPES)

    sa_file = Path(GOOGLE_SERVICE_ACCOUNT_FILE)
    if sa_file.exists():
        logger.info(f"Google credentials loaded from file: {sa_file}")
        return service_account.Credentials.from_service_account_file(str(sa_file), scopes=SCOPES)

    raise ValueError(
        "Google credentials not found.\n"
        "  - On Railway: set GOOGLE_SERVICE_ACCOUNT_JSON to the base64-encoded service account JSON.\n"
        f"  - Locally: place your service_account.json at '{GOOGLE_SERVICE_ACCOUNT_FILE}'."
    )


def validate_config():
    """Raise ValueError if any required environment variable is missing."""
    required = {
        "GOOGLE_DRIVE_FOLDER_ID": GOOGLE_DRIVE_FOLDER_ID,
        "GOOGLE_SHEETS_ID": GOOGLE_SHEETS_ID,
        "OPENAI_API_KEY": OPENAI_API_KEY,
        "ANTHROPIC_API_KEY": ANTHROPIC_API_KEY,
        "TELEGRAM_BOT_TOKEN": TELEGRAM_BOT_TOKEN,
        "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
    }
    # At least one credential source must be present
    has_creds = bool(GOOGLE_SERVICE_ACCOUNT_JSON) or Path(GOOGLE_SERVICE_ACCOUNT_FILE).exists()
    if not has_creds:
        required["GOOGLE_SERVICE_ACCOUNT_JSON (or service_account.json file)"] = ""

    missing = [k for k, v in required.items() if not v]
    if missing:
        raise ValueError(
            f"Missing required environment variables:\n  " + "\n  ".join(missing)
        )
    logger.info("All required environment variables are present.")
