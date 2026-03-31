# TauntLive Stream Scheduler
**Automated video download + YouTube Live broadcast pipeline**

---

## What It Does
1. You maintain a `playlist.json` queue with video URLs + broadcast datetimes
2. The scheduler auto-downloads each video (from YouTube or Twitch) 30 minutes before its scheduled time
3. At the scheduled time, it streams the downloaded video live to your YouTube channel via RTMP
4. Status updates are tracked per item: `pending → downloading → ready → streaming → done`

---

## One-Time Setup (Windows)

### 1. Install Python 3.10+
Download from https://www.python.org/downloads/
✅ Check "Add Python to PATH" during install

### 2. Install ffmpeg
- Download the Windows build: https://ffmpeg.org/download.html → Windows builds (BtbN or gyan.dev)
- Extract and copy `ffmpeg.exe` to `C:\ffmpeg\bin\`
- Add `C:\ffmpeg\bin` to your Windows PATH:
  - Search "Environment Variables" → Edit System Variables → Path → New → `C:\ffmpeg\bin`
- Verify: open CMD and run `ffmpeg -version`

### 3. Install Python dependencies
```
pip install yt-dlp schedule colorama
```

### 4. Set your YouTube Stream Key
- Go to YouTube Studio → Go Live → Stream tab
- Copy your **Stream Key**
- Open `taunt_stream.py` and replace:
  ```python
  YOUTUBE_STREAM_KEY = "YOUR_YOUTUBE_STREAM_KEY_HERE"
  ```
  with your actual key.

---

## Daily Usage

### Add a video to the queue
```
python taunt_stream.py --add
```
You'll be prompted for the URL, title, and broadcast datetime.

### View the queue
```
python taunt_stream.py --list
```

### Pre-download everything now (optional)
```
python taunt_stream.py --download
```

### Run the scheduler (main mode — leave this running)
```
python taunt_stream.py
```
The scheduler checks every 30 seconds. Leave this running on your machine before broadcasts.

### Manually trigger a stream by ID
```
python taunt_stream.py --stream a1b2c3d4
```

---

## Playlist File (`playlist.json`)
You can edit this file directly. Each entry:
```json
{
  "id": "a1b2c3d4",          ← auto-generated, do not change
  "title": "Stream #1",       ← display name
  "url": "https://...",       ← YouTube or Twitch VOD URL
  "scheduled_at": "2026-03-15T20:00:00",  ← ISO datetime, local time
  "status": "pending",        ← do not edit manually
  "local_file": null,         ← filled in automatically after download
  "streamed_at": null         ← filled in automatically after stream
}
```

**Status values:**
| Status | Meaning |
|---|---|
| `pending` | Waiting to be downloaded |
| `downloading` | yt-dlp running |
| `ready` | Downloaded, waiting for broadcast time |
| `streaming` | Live right now |
| `done` | Broadcast complete |
| `download_failed` | yt-dlp error — check log |
| `stream_failed` | ffmpeg error — check log |

---

## Configuration (top of `taunt_stream.py`)
| Setting | Default | Description |
|---|---|---|
| `YOUTUBE_STREAM_KEY` | (required) | From YouTube Studio |
| `PREFETCH_MINUTES` | 30 | Download starts this many minutes before broadcast |
| `YT_DLP_FORMAT` | 1080p best | Quality preference |
| `FFMPEG_VIDEO_BITRATE` | 4500k | YouTube recommended for 1080p |
| `FFMPEG_AUDIO_BITRATE` | 128k | Audio quality |
| `FFMPEG_FRAMERATE` | 30 | Frames per second |

---

## Tips
- **Keep the scheduler running** in a terminal window during broadcast days
- **Set up broadcasts in YouTube Studio first** (create a scheduled live event) so your stream has a proper title/thumbnail on your channel page
- **Downloads folder** (`downloads/`) stores files by queue ID — safe to delete `done` items to free space
- **stream_log.txt** — full activity log for debugging

---

## ⚠️ Rights Notice
Only stream content you own or have explicit rights to rebroadcast. This tool is intended for TauntAI's own streamer content and licensed VODs.
