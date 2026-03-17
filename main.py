"""
main.py - Video Transcriber Bot
================================
Watches a Google Drive folder for new video files, transcribes them with
OpenAI Whisper, translates to Vietnamese with Claude, then:
  - Sends results to a Telegram bot
  - Appends a row to Google Sheets

Runs indefinitely, polling every CHECK_INTERVAL seconds.
"""

import io
import json
import logging
import math
import os
import subprocess
import time
from datetime import datetime
from pathlib import Path

import anthropic
import openai
import requests
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

import config as cfg
from config import (
    ANTHROPIC_API_KEY,
    CHECK_INTERVAL,
    CLAUDE_MODEL,
    GOOGLE_DRIVE_FOLDER_ID,
    GOOGLE_SHEETS_ID,
    GOOGLE_SHEETS_WORKSHEET,
    MAX_AUDIO_SIZE_MB,
    MAX_TRANSCRIPT_CHARS,
    OPENAI_API_KEY,
    PROCESSED_FILES_PATH,
    TELEGRAM_BOT_TOKEN,
    TELEGRAM_CHAT_ID,
    TEMP_DIR,
    VIDEO_EXTENSIONS,
)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# API clients (initialised lazily after validate_config)
# ---------------------------------------------------------------------------
openai_client: openai.OpenAI | None = None
anthropic_client: anthropic.Anthropic | None = None


def init_clients():
    global openai_client, anthropic_client
    openai_client = openai.OpenAI(api_key=OPENAI_API_KEY)
    anthropic_client = anthropic.Anthropic(api_key=ANTHROPIC_API_KEY)


# ===========================================================================
# Persistence: processed file IDs
# ===========================================================================

def load_processed_files() -> set:
    """Load the set of already-processed Drive file IDs from disk."""
    path = Path(PROCESSED_FILES_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists():
            with open(path) as f:
                return set(json.load(f).get("processed", []))
    except Exception as e:
        logger.warning(f"Could not load processed files list: {e}")
    return set()


def save_processed_files(processed: set):
    """Persist the set of processed file IDs to disk."""
    try:
        path = Path(PROCESSED_FILES_PATH)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            json.dump({"processed": list(processed)}, f, indent=2)
    except Exception as e:
        logger.warning(f"Could not save processed files list: {e}")


# ===========================================================================
# Google API services
# ===========================================================================

def get_drive_service(credentials):
    return build("drive", "v3", credentials=credentials)


def get_sheets_service(credentials):
    return build("sheets", "v4", credentials=credentials)


def setup_sheet_headers(sheets_service):
    """Add header row to the worksheet if it is empty."""
    headers = [["File Name", "Date/Time", "Original Transcript", "Vietnamese Translation", "Drive Link"]]
    result = sheets_service.spreadsheets().values().get(
        spreadsheetId=GOOGLE_SHEETS_ID,
        range=f"{GOOGLE_SHEETS_WORKSHEET}!A1:E1",
    ).execute()

    if not result.get("values"):
        sheets_service.spreadsheets().values().update(
            spreadsheetId=GOOGLE_SHEETS_ID,
            range=f"{GOOGLE_SHEETS_WORKSHEET}!A1:E1",
            valueInputOption="RAW",
            body={"values": headers},
        ).execute()
        logger.info("Sheet headers created.")


# ===========================================================================
# Step 1 – Detect new videos in Drive folder
# ===========================================================================

def check_new_videos(drive_service, folder_id: str, processed: set) -> list:
    """Return a list of new (unprocessed) video file metadata dicts."""
    try:
        query = (
            f"'{folder_id}' in parents "
            f"and trashed = false "
            f"and ("
            f"mimeType contains 'video/' "
            f"or name contains '.mp4' "
            f"or name contains '.mov' "
            f"or name contains '.avi' "
            f"or name contains '.mkv' "
            f"or name contains '.webm' "
            f"or name contains '.flv' "
            f"or name contains '.wmv'"
            f")"
        )
        results = drive_service.files().list(
            q=query,
            fields="files(id, name, mimeType, createdTime, webViewLink)",
            orderBy="createdTime",
        ).execute()

        all_files = results.get("files", [])
        new_files = [f for f in all_files if f["id"] not in processed]

        if new_files:
            logger.info(f"Found {len(new_files)} new video(s): {[f['name'] for f in new_files]}")
        else:
            logger.info("No new videos found.")

        return new_files

    except Exception as e:
        logger.error(f"Error checking Drive folder: {e}")
        return []


# ===========================================================================
# Step 2 – Download + audio extraction
# ===========================================================================

def download_video(drive_service, file_id: str, file_name: str) -> str:
    """Download a Drive file to TEMP_DIR. Returns the local path."""
    # Sanitise filename for the filesystem
    safe_name = "".join(c if c.isalnum() or c in "._- " else "_" for c in file_name)
    local_path = os.path.join(TEMP_DIR, f"{file_id}_{safe_name}")

    logger.info(f"Downloading '{file_name}' …")
    request = drive_service.files().get_media(fileId=file_id)

    with open(local_path, "wb") as fh:
        downloader = MediaIoBaseDownload(fh, request, chunksize=10 * 1024 * 1024)
        done = False
        while not done:
            status, done = downloader.next_chunk()
            if status:
                logger.info(f"  {int(status.progress() * 100)}% downloaded")

    size_mb = os.path.getsize(local_path) / 1024 / 1024
    logger.info(f"Download complete: {local_path} ({size_mb:.1f} MB)")
    return local_path


def extract_audio(video_path: str) -> str:
    """
    Use ffmpeg to strip video and compress audio to a small MP3.
    Falls back to the original path if ffmpeg is not available.
    """
    audio_path = video_path + "_audio.mp3"

    logger.info("Extracting audio with ffmpeg …")
    try:
        result = subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", video_path,
                "-vn",           # no video stream
                "-ar", "16000",  # 16 kHz (Whisper optimal)
                "-ac", "1",      # mono
                "-b:a", "32k",   # 32 kbps keeps 2-hour audio ≈ 14 MB
                audio_path,
            ],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode != 0:
            logger.warning(f"ffmpeg stderr: {result.stderr[-500:]}")

        size_mb = os.path.getsize(audio_path) / 1024 / 1024
        logger.info(f"Audio extracted: {audio_path} ({size_mb:.1f} MB)")
        return audio_path

    except FileNotFoundError:
        logger.warning("ffmpeg not found — sending video file directly to Whisper.")
        return video_path
    except subprocess.TimeoutExpired:
        logger.error("Audio extraction timed out — sending video file directly.")
        return video_path


# ===========================================================================
# Step 3 – Transcribe with Whisper
# ===========================================================================

def _transcribe_single(audio_path: str) -> str:
    """Send one audio file (≤25 MB) to Whisper and return the transcript text."""
    with open(audio_path, "rb") as f:
        response = openai_client.audio.transcriptions.create(
            model="whisper-1",
            file=f,
            response_format="text",
        )
    return response if isinstance(response, str) else response.text


def transcribe_audio(audio_path: str, file_name: str) -> str:
    """
    Transcribe audio. Automatically splits files larger than MAX_AUDIO_SIZE_MB
    using ffmpeg segment cutting.
    """
    size_mb = os.path.getsize(audio_path) / 1024 / 1024

    if size_mb <= MAX_AUDIO_SIZE_MB:
        logger.info(f"Transcribing ({size_mb:.1f} MB) …")
        transcript = _transcribe_single(audio_path)
        logger.info(f"Transcription complete: {len(transcript)} chars")
        return transcript

    # ---- large file: split into chunks ----
    logger.info(f"Audio is {size_mb:.1f} MB — splitting into chunks before transcription …")

    # Get duration via ffprobe
    probe = subprocess.run(
        ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
         "-of", "csv=p=0", audio_path],
        capture_output=True, text=True, timeout=30,
    )
    duration = float(probe.stdout.strip())
    num_chunks = math.ceil(size_mb / 20)  # ~20 MB per chunk
    chunk_duration = duration / num_chunks

    transcripts = []
    chunk_paths = []
    try:
        for i in range(num_chunks):
            chunk_path = audio_path + f"_chunk{i}.mp3"
            chunk_paths.append(chunk_path)
            subprocess.run(
                [
                    "ffmpeg", "-y",
                    "-i", audio_path,
                    "-ss", str(i * chunk_duration),
                    "-t", str(chunk_duration),
                    chunk_path,
                ],
                capture_output=True, timeout=300,
            )
            logger.info(f"  Transcribing chunk {i + 1}/{num_chunks} …")
            transcripts.append(_transcribe_single(chunk_path))
    finally:
        for p in chunk_paths:
            if os.path.exists(p):
                os.remove(p)

    full_transcript = " ".join(transcripts)
    logger.info(f"Chunked transcription complete: {len(full_transcript)} chars")
    return full_transcript


# ===========================================================================
# Step 4 – Translate with Claude
# ===========================================================================

def _translate_chunk(text: str) -> str:
    """Translate a single text chunk to Vietnamese using Claude."""
    message = anthropic_client.messages.create(
        model=CLAUDE_MODEL,
        max_tokens=8192,
        messages=[
            {
                "role": "user",
                "content": (
                    "Dịch đoạn transcript sau sang tiếng Việt tự nhiên, "
                    "giữ nguyên ý nghĩa, phong cách và cấu trúc câu của bản gốc. "
                    "Chỉ trả về bản dịch, không thêm giải thích hay nhận xét.\n\n"
                    + text
                ),
            }
        ],
    )
    return message.content[0].text


def translate_to_vietnamese(transcript: str) -> str:
    """Translate full transcript to Vietnamese, chunking if necessary."""
    logger.info("Translating to Vietnamese …")

    if len(transcript) <= MAX_TRANSCRIPT_CHARS:
        translation = _translate_chunk(transcript)
        logger.info(f"Translation complete: {len(translation)} chars")
        return translation

    # Split into overlapping chunks at sentence boundaries where possible
    logger.info(f"Long transcript ({len(transcript)} chars) — translating in chunks …")
    chunks = [
        transcript[i: i + MAX_TRANSCRIPT_CHARS]
        for i in range(0, len(transcript), MAX_TRANSCRIPT_CHARS)
    ]

    translations = []
    for idx, chunk in enumerate(chunks, 1):
        logger.info(f"  Translating chunk {idx}/{len(chunks)} …")
        translations.append(_translate_chunk(chunk))

    translation = " ".join(translations)
    logger.info(f"Chunked translation complete: {len(translation)} chars")
    return translation


# ===========================================================================
# Step 5a – Send to Telegram
# ===========================================================================

def _escape_html(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _tg_send(text: str):
    """Send one Telegram message (handles errors gracefully)."""
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    resp = requests.post(
        url,
        json={
            "chat_id": TELEGRAM_CHAT_ID,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        timeout=30,
    )
    if resp.status_code != 200:
        logger.error(f"Telegram error {resp.status_code}: {resp.text[:300]}")
    time.sleep(0.4)  # avoid Telegram rate-limit


def _tg_send_long(label: str, body: str, max_len: int = 3_800):
    """Send possibly-long text, splitting into multiple messages if needed."""
    escaped = _escape_html(body)
    full = f"{label}\n{escaped}" if label else escaped

    if len(full) <= max_len:
        _tg_send(full)
        return

    # Send label as first message, then text in chunks
    if label:
        _tg_send(label)
    chunks = [escaped[i: i + max_len] for i in range(0, len(escaped), max_len)]
    for i, chunk in enumerate(chunks, 1):
        suffix = f"\n<i>(phần {i}/{len(chunks)})</i>" if len(chunks) > 1 else ""
        _tg_send(chunk + suffix)


def send_telegram(file_name: str, transcript: str, translation: str, drive_link: str):
    """Send header, transcript and translation to Telegram."""
    logger.info("Sending to Telegram …")
    now = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    header = (
        f"🎬 <b>Video mới được xử lý</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━\n"
        f"📄 <b>File:</b> <code>{_escape_html(file_name)}</code>\n"
        f"🕐 <b>Thời gian:</b> {now}\n"
        f"🔗 <b>Link:</b> <a href='{drive_link}'>Xem trên Drive</a>"
    )
    _tg_send(header)
    _tg_send_long("📝 <b>Transcript gốc:</b>", transcript)
    _tg_send_long("🇻🇳 <b>Bản dịch tiếng Việt:</b>", translation)

    logger.info("Telegram messages sent.")


# ===========================================================================
# Step 5b – Save to Google Sheets
# ===========================================================================

def save_to_sheets(sheets_service, file_name: str, transcript: str,
                   translation: str, drive_link: str):
    """Append one row to the Google Sheet."""
    logger.info("Saving to Google Sheets …")
    now = datetime.now().strftime("%d/%m/%Y %H:%M:%S")

    values = [[file_name, now, transcript, translation, drive_link]]

    sheets_service.spreadsheets().values().append(
        spreadsheetId=GOOGLE_SHEETS_ID,
        range=f"{GOOGLE_SHEETS_WORKSHEET}!A:E",
        valueInputOption="RAW",
        insertDataOption="INSERT_ROWS",
        body={"values": values},
    ).execute()

    logger.info("Saved to Google Sheets.")


# ===========================================================================
# Orchestration
# ===========================================================================

def process_video(drive_service, sheets_service, file_info: dict) -> bool:
    """
    Full pipeline for a single video file.
    Returns True on success (even partial), so the file is marked processed
    and not retried endlessly.
    """
    file_id = file_info["id"]
    file_name = file_info["name"]
    drive_link = file_info.get("webViewLink", "")

    logger.info(f"\n{'=' * 55}")
    logger.info(f"  Processing: {file_name}")
    logger.info(f"{'=' * 55}")

    video_path = None
    audio_path = None

    try:
        # 1. Download
        video_path = download_video(drive_service, file_id, file_name)

        # 2. Extract audio
        audio_path = extract_audio(video_path)

        # 3. Transcribe
        transcript = transcribe_audio(audio_path, file_name)
        if not transcript.strip():
            logger.warning("Empty transcript returned — skipping output steps.")
            return True

        # 4. Translate
        translation = translate_to_vietnamese(transcript)

        # 5a + 5b. Output (run sequentially; could be parallelised with threading)
        send_telegram(file_name, transcript, translation, drive_link)
        save_to_sheets(sheets_service, file_name, transcript, translation, drive_link)

        logger.info(f"✅  Successfully processed: {file_name}")
        return True

    except Exception as e:
        logger.error(f"❌  Error processing '{file_name}': {e}", exc_info=True)
        return False

    finally:
        # Always clean up temp files
        for path in set(filter(None, [audio_path, video_path])):
            if os.path.exists(path):
                try:
                    os.remove(path)
                    logger.info(f"Deleted temp file: {path}")
                except Exception as ex:
                    logger.warning(f"Could not delete temp file '{path}': {ex}")


# ===========================================================================
# Entry point
# ===========================================================================

def main():
    logger.info("🚀  Video Transcriber Bot starting …")

    cfg.validate_config()
    init_clients()

    credentials = cfg.get_google_credentials()
    drive_service = get_drive_service(credentials)
    sheets_service = get_sheets_service(credentials)

    setup_sheet_headers(sheets_service)

    processed = load_processed_files()
    logger.info(f"✅  Loaded {len(processed)} previously processed file IDs.")
    logger.info(f"📂  Watching Drive folder: {GOOGLE_DRIVE_FOLDER_ID}")
    logger.info(f"⏱️   Poll interval: {CHECK_INTERVAL}s")
    logger.info(f"{'=' * 55}\n")

    while True:
        try:
            logger.info(f"[{datetime.now().strftime('%H:%M:%S')}] Checking for new videos …")

            new_videos = check_new_videos(drive_service, GOOGLE_DRIVE_FOLDER_ID, processed)

            for video in new_videos:
                success = process_video(drive_service, sheets_service, video)
                if success:
                    processed.add(video["id"])
                    save_processed_files(processed)

        except KeyboardInterrupt:
            logger.info("\n👋  Shutting down …")
            break
        except Exception as e:
            logger.error(f"Unhandled error in main loop: {e}", exc_info=True)

        logger.info(f"💤  Sleeping {CHECK_INTERVAL}s …\n")
        time.sleep(CHECK_INTERVAL)


if __name__ == "__main__":
    main()
