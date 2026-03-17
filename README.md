# Video Transcriber Bot

Automatically watches a Google Drive folder for new video files, transcribes
them with **OpenAI Whisper**, translates to Vietnamese with **Claude**, then:

- Sends the transcript + translation to a **Telegram bot**
- Saves a row to **Google Sheets**

---

## Architecture

```
Google Drive folder (poll every 60 s)
        │
        ▼ new video detected
   Download to /tmp
        │
        ▼
   ffmpeg → extract audio (MP3, 16kHz mono, 32 kbps)
        │
        ▼
   OpenAI Whisper API  →  original transcript
        │
        ▼
   Anthropic Claude API  →  Vietnamese translation
        │
        ├──▶ Telegram Bot  (header + transcript + translation)
        │
        └──▶ Google Sheets (file name | date | transcript | translation | link)
```

---

## Prerequisites

| Tool | Purpose |
|------|---------|
| Google Cloud account | Drive API + Sheets API |
| OpenAI account | Whisper transcription |
| Anthropic account | Claude translation |
| Telegram account | Bot notifications |
| Railway account | Cloud deployment |

---

## STEP 1 — Create a Google Service Account

1. Go to [Google Cloud Console](https://console.cloud.google.com/).
2. Create a **new project** (e.g. `video-transcriber`).
3. In the sidebar → **APIs & Services → Library**, enable:
   - **Google Drive API**
   - **Google Sheets API**
4. Go to **APIs & Services → Credentials → Create Credentials → Service Account**.
5. Give it any name (e.g. `video-bot`) and click **Done**.
6. Click the service account → **Keys** tab → **Add Key → Create new key → JSON**.
7. Download the `*.json` file — this is your `service_account.json`.

> Keep this file safe — it grants API access to your Google project.

### Share your Drive folder with the service account

1. Open the Drive folder you want to watch.
2. Click **Share** and paste the service account email
   (looks like `video-bot@your-project.iam.gserviceaccount.com`).
3. Give it **Viewer** access (read-only is enough for downloading).

### Share your Google Sheet with the service account

1. Open (or create) the target Google Sheet.
2. Click **Share** and add the same service account email.
3. Give it **Editor** access (needed to append rows).

---

## STEP 2 — Get your API keys

### OpenAI (Whisper)

1. Sign in at [platform.openai.com](https://platform.openai.com/).
2. Go to **API Keys → Create new secret key**.
3. Copy the key starting with `sk-`.

### Anthropic (Claude)

1. Sign in at [console.anthropic.com](https://console.anthropic.com/).
2. Go to **Settings → API Keys → Create Key**.
3. Copy the key starting with `sk-ant-`.

### Telegram Bot

1. Open Telegram and message **@BotFather**.
2. Send `/newbot`, follow the prompts, and copy the **bot token**
   (format: `123456789:ABCdef...`).
3. Start a chat with your new bot (or add it to a group).
4. To get your **Chat ID**, message **@userinfobot** — it will reply with
   your numeric ID. For a group chat, add the bot, send a message, then
   use: `https://api.telegram.org/bot<TOKEN>/getUpdates` to find the
   group's chat ID (starts with `-100`).

---

## STEP 3 — Find your Drive Folder ID and Sheet ID

**Drive Folder ID** — the last segment of the folder URL:
```
https://drive.google.com/drive/folders/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs
                                        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
                                        This is your GOOGLE_DRIVE_FOLDER_ID
```

**Google Sheets ID** — the segment between `/d/` and `/edit`:
```
https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs/edit
                                        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
                                        This is your GOOGLE_SHEETS_ID
```

---

## STEP 4 — Local Development (optional)

```bash
# 1. Clone / enter the video-transcriber directory
cd video-transcriber

# 2. Create a virtual environment
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate

# 3. Install dependencies
pip install -r requirements.txt

# 4. Copy .env.example to .env and fill in your values
cp .env.example .env
# Edit .env with your API keys and IDs
# Place your service_account.json in this directory

# 5. (Optional) Install ffmpeg for audio extraction
#    macOS:  brew install ffmpeg
#    Ubuntu: sudo apt install ffmpeg
#    Windows: https://ffmpeg.org/download.html

# 6. Run
python main.py
```

The bot will log each step to stdout and start polling Drive immediately.

---

## STEP 5 — Deploy to Railway

### 5a. Prepare the service account JSON for Railway

Railway uses environment variables — not files. Encode your JSON:

**macOS / Linux:**
```bash
base64 -w 0 service_account.json
# Copies the entire encoded string — paste it as GOOGLE_SERVICE_ACCOUNT_JSON
```

**Windows (PowerShell):**
```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("service_account.json"))
```

### 5b. Create a Railway project

1. Sign in at [railway.app](https://railway.app/).
2. Click **New Project → Deploy from GitHub repo**.
3. Connect GitHub and select this repository.
   - If the bot is in a subdirectory (`video-transcriber/`), Railway will
     auto-detect it via `railway.toml` / `Procfile`.
4. Railway will start a first build automatically (it will fail until
   env vars are added — that's normal).

### 5c. Set Environment Variables on Railway

In your Railway service → **Variables** tab, add each variable from
`.env.example`:

| Variable | Example value |
|----------|--------------|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | `eyJhbGciOiJSU...` (base64 string) |
| `GOOGLE_DRIVE_FOLDER_ID` | `1BxiMVs0XRA5nF...` |
| `GOOGLE_SHEETS_ID` | `1BxiMVs0XRA5nF...` |
| `GOOGLE_SHEETS_WORKSHEET` | `Transcripts` |
| `OPENAI_API_KEY` | `sk-...` |
| `ANTHROPIC_API_KEY` | `sk-ant-...` |
| `TELEGRAM_BOT_TOKEN` | `123456789:ABCdef...` |
| `TELEGRAM_CHAT_ID` | `123456789` or `-100987654321` |
| `CHECK_INTERVAL` | `60` |
| `CLAUDE_MODEL` | `claude-sonnet-4-6` |
| `PROCESSED_FILES_PATH` | `/data/processed_files.json` |
| `TEMP_DIR` | `/tmp` |

### 5d. Add a Persistent Volume (recommended)

Without a volume, `processed_files.json` is reset on every restart, causing
videos to be re-processed.

1. Railway service → **Volumes** → **Add Volume**.
2. Set mount path to `/data`.
3. Redeploy the service.

### 5e. Deploy

After adding all variables:
1. Go to **Deployments** and click **Redeploy** (or push a new commit).
2. Watch the **Build Logs** — you should see:
   ```
   ✅ Configuration validated
   ✅ Google APIs connected
   📂 Watching Drive folder: ...
   ```

---

## STEP 6 — Test

1. Upload any `.mp4` / `.mov` / `.avi` / `.mkv` video to your Drive folder.
2. Wait up to 60 seconds (one poll cycle).
3. Check:
   - **Railway logs** — should show the full pipeline steps.
   - **Telegram** — you should receive 3 messages (header, transcript, translation).
   - **Google Sheets** — a new row should appear.

---

## Environment Variables Reference

| Variable | Required | Default | Description |
|----------|----------|---------|-------------|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | Yes* | — | Base64-encoded service account JSON |
| `GOOGLE_SERVICE_ACCOUNT_FILE` | Yes* | `service_account.json` | Path to JSON key file |
| `GOOGLE_DRIVE_FOLDER_ID` | Yes | — | Drive folder to watch |
| `GOOGLE_SHEETS_ID` | Yes | — | Target spreadsheet ID |
| `GOOGLE_SHEETS_WORKSHEET` | No | `Transcripts` | Worksheet/tab name |
| `OPENAI_API_KEY` | Yes | — | OpenAI API key |
| `ANTHROPIC_API_KEY` | Yes | — | Anthropic API key |
| `CLAUDE_MODEL` | No | `claude-sonnet-4-6` | Claude model ID |
| `TELEGRAM_BOT_TOKEN` | Yes | — | Telegram bot token |
| `TELEGRAM_CHAT_ID` | Yes | — | Destination chat/group ID |
| `CHECK_INTERVAL` | No | `60` | Poll frequency in seconds |
| `PROCESSED_FILES_PATH` | No | `/data/processed_files.json` | Persistence file path |
| `TEMP_DIR` | No | `/tmp` | Temp directory for downloads |

*One of the two credential options is required.

---

## Troubleshooting

### "Missing required environment variables"
Make sure all required variables are set in Railway's Variables tab.

### "Google credentials not found"
Set `GOOGLE_SERVICE_ACCOUNT_JSON` to the base64-encoded service account JSON.
Re-run the base64 encoding command and paste the full output.

### Telegram message not received
- Verify `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` are correct.
- Make sure you have started the bot (send it `/start` once).
- For group chats, confirm the bot is a member and has permission to post.

### Whisper file too large (> 25 MB)
The bot automatically extracts audio at 32 kbps mono. Most videos under 2 hours
will produce audio files well under the 25 MB limit. For longer videos the bot
splits the audio into chunks automatically.

### Google Sheets "PERMISSION_DENIED"
Confirm the service account email has **Editor** access to the spreadsheet.

### Videos are being re-processed after restart
Mount a Railway Volume at `/data` and set
`PROCESSED_FILES_PATH=/data/processed_files.json`.
