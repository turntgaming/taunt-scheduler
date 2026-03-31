"""
TauntLive Web Dashboard — Flask Backend
Run: python app.py
Then open http://localhost:5000
"""

from flask import Flask, jsonify, request, render_template, Response
import json
import uuid
import subprocess
import threading
import queue
import os
import sys
from datetime import datetime, timedelta
from pathlib import Path
from supabase import create_client, Client

# ── Import core logic from taunt_stream ──
sys.path.insert(0, str(Path(__file__).parent))

DOWNLOAD_DIR = Path("downloads")
LOG_FILE = Path("stream_log.txt")
PREFETCH_MINUTES = 30

app = Flask(__name__)

# ── Supabase client ──
SUPABASE_URL = os.environ.get("SUPABASE_URL", "https://qdntpgfmpejmyjsiargp.supabase.co")
SUPABASE_KEY = os.environ.get("SUPABASE_SERVICE_KEY", "")
supa: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

# SSE log queue for real-time log streaming to browser
log_queue = queue.Queue()

# ── Playlist helpers (backed by Supabase) ──

def load_playlist():
    try:
        res = supa.table("streams").select("*").order("scheduled_at").execute()
        return res.data or []
    except Exception as e:
        push_log(f"Supabase load error: {e}", "ERROR")
        return []

def save_playlist(items):
    # No-op — individual operations (insert/update/delete) handle persistence
    pass

def update_item(item_id, updates):
    try:
        supa.table("streams").update(updates).eq("id", item_id).execute()
    except Exception as e:
        push_log(f"Supabase update error: {e}", "ERROR")

def push_log(msg, level="INFO"):
    timestamp = datetime.now().strftime("%H:%M:%S")
    entry = {"time": timestamp, "level": level, "msg": msg}
    log_queue.put(entry)
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{timestamp}] [{level}] {msg}\n")

# ── Background workers ──

active_downloads = set()
active_streams = set()
stream_procs = {}  # Track ffmpeg processes for manual stop

def run_download(item):
    item_id = item["id"]
    url = item["url"]
    push_log(f"Starting download: {item['title']}", "INFO")
    DOWNLOAD_DIR.mkdir(exist_ok=True)

    # Name file using scheduled date/time and title
    scheduled_str = item.get("scheduled_at", "")
    try:
        from datetime import datetime
        dt = datetime.fromisoformat(scheduled_str)
        date_prefix = dt.strftime("%Y-%m-%d_%I-%M%p")
    except:
        date_prefix = item_id
    safe_title = "".join(c if c.isalnum() or c in " -_" else "" for c in item.get("title", "stream"))
    safe_title = safe_title.strip().replace(" ", "_")[:50]
    filename = f"{date_prefix}_{safe_title}"
    output_template = str(DOWNLOAD_DIR / f"{filename}.%(ext)s")
    cmd = [
        "python", "-m", "yt_dlp",
        "-f", "bestvideo[height<=1080]+bestaudio/best[height<=1080]",
        "--merge-output-format", "mp4",
        "--output", output_template,
        "--no-playlist",
        "--socket-timeout", "30",
        url
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            line = line.strip()
            if line:
                push_log(line, "DL")
        proc.wait()
        if proc.returncode == 0:
            # Search by item_id OR by filename prefix
            downloaded = list(DOWNLOAD_DIR.glob(f"{item_id}.*"))
            if not downloaded:
                # Try finding by filename prefix (new naming convention)
                all_files = list(DOWNLOAD_DIR.glob("*.mp4")) + list(DOWNLOAD_DIR.glob("*.mkv")) + list(DOWNLOAD_DIR.glob("*.webm"))
                # Find most recently modified file
                if all_files:
                    downloaded = [max(all_files, key=lambda f: f.stat().st_mtime)]
            if downloaded:
                push_log(f"Download complete: {downloaded[0].name}", "OK")
                update_item(item_id, {"local_file": str(downloaded[0]), "status": "ready"})
            else:
                push_log(f"Download finished but file not found for {item_id}", "ERROR")
                update_item(item_id, {"status": "download_failed"})
        else:
            push_log(f"yt-dlp failed with code {proc.returncode}", "ERROR")
            update_item(item_id, {"status": "download_failed"})
    except FileNotFoundError:
        push_log("yt-dlp not found. Run: pip install yt-dlp", "ERROR")
        update_item(item_id, {"status": "download_failed"})
    finally:
        active_downloads.discard(item_id)

def run_stream(item):
    item_id = item["id"]
    local_file = item.get("local_file")

    if not local_file or not Path(local_file).exists():
        push_log(f"File not found for '{item['title']}': {local_file}", "ERROR")
        update_item(item_id, {"status": "stream_failed"})
        active_streams.discard(item_id)
        return

    # Read stream key from config file
    config = load_config()
    stream_key = config.get("stream_key", "")
    if not stream_key or stream_key == "YOUR_YOUTUBE_STREAM_KEY_HERE":
        push_log("Stream key not set! Configure it in Settings.", "ERROR")
        update_item(item_id, {"status": "stream_failed"})
        active_streams.discard(item_id)
        return

    rtmp_url = f"rtmp://a.rtmp.youtube.com/live2/{stream_key}"
    push_log(f"🔴 GOING LIVE: {item['title']}", "LIVE")
    update_item(item_id, {"status": "streaming", "streamed_at": datetime.now().isoformat()})

    # Build ffmpeg command with optional duration limit
    duration = item.get("duration_minutes")
    cmd = ["ffmpeg", "-re"]
    if duration:
        cmd += ["-t", str(int(duration) * 60)]
    cmd += [
        "-i", local_file,
        "-c:v", "libx264", "-preset", "veryfast",
        "-maxrate", config.get("video_bitrate", "4500k"),
        "-bufsize", "9000k", "-pix_fmt", "yuv420p",
        "-r", config.get("framerate", "30"),
        "-g", "60",
        "-c:a", "aac", "-b:a", config.get("audio_bitrate", "128k"),
        "-ar", "44100", "-f", "flv", rtmp_url
    ]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        stream_procs[item_id] = proc
        for line in proc.stdout:
            line = line.strip()
            if line and ("frame=" in line or "fps=" in line or "Error" in line):
                push_log(line, "FF")
        proc.wait()
        if proc.returncode == 0:
            push_log(f"Stream complete: {item['title']}", "OK")
            update_item(item_id, {"status": "done"})
        else:
            push_log(f"ffmpeg exited {proc.returncode}", "ERROR")
            update_item(item_id, {"status": "stream_failed"})
    except FileNotFoundError:
        push_log("ffmpeg not found. See README for install instructions.", "ERROR")
        update_item(item_id, {"status": "stream_failed"})
    finally:
        active_streams.discard(item_id)
        stream_procs.pop(item_id, None)

# ── Config file ──

CONFIG_FILE = Path("config.json")
DEFAULT_CONFIG = {
    "stream_key": "",
    "video_bitrate": "4500k",
    "audio_bitrate": "128k",
    "framerate": "30",
    "prefetch_minutes": 30
}

def load_config():
    if not CONFIG_FILE.exists():
        save_config(DEFAULT_CONFIG)
        return DEFAULT_CONFIG.copy()
    with open(CONFIG_FILE, "r") as f:
        return {**DEFAULT_CONFIG, **json.load(f)}

def save_config(cfg):
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)

# ── Scheduler ──

scheduler_running = False
scheduler_thread = None

def scheduler_loop():
    global scheduler_running
    push_log("Scheduler started", "INFO")
    while scheduler_running:
        now = datetime.now()
        items = load_playlist()
        cfg = load_config()
        prefetch = int(cfg.get("prefetch_minutes", 30))

        for item in items:
            item_id = item["id"]
            status = item.get("status", "pending")
            scheduled_str = item.get("scheduled_at")
            if not scheduled_str or status in ("done", "streaming", "download_failed"):
                continue
            try:
                scheduled_dt = datetime.fromisoformat(scheduled_str)
            except ValueError:
                continue

            prefetch_time = scheduled_dt - timedelta(minutes=prefetch)
            if now >= prefetch_time and status == "pending" and item_id not in active_downloads:
                active_downloads.add(item_id)
                update_item(item_id, {"status": "downloading"})
                t = threading.Thread(target=run_download, args=(item,), daemon=True)
                t.start()

            if now >= scheduled_dt and status == "ready" and item_id not in active_streams:
                active_streams.add(item_id)
                t = threading.Thread(target=run_stream, args=(item,), daemon=True)
                t.start()

        import time; time.sleep(15)
    push_log("Scheduler stopped", "INFO")

# ── API Routes ──

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/queue", methods=["GET"])
def get_queue():
    return jsonify(load_playlist())

@app.route("/api/queue", methods=["POST"])
def add_to_queue():
    data = request.json
    required = ["url", "title", "scheduled_at"]
    if not all(k in data for k in required):
        return jsonify({"error": "Missing fields"}), 400
    try:
        datetime.fromisoformat(data["scheduled_at"])
    except ValueError:
        return jsonify({"error": "Invalid datetime format"}), 400

    item = {
        "id": str(uuid.uuid4())[:8],
        "title": data["title"],
        "url": data["url"],
        "scheduled_at": data["scheduled_at"],
        "status": "pending",
        "local_file": None,
        "streamed_at": None,
        "description": data.get("description", ""),
        "duration_minutes": data.get("duration_minutes")
    }
    try:
        supa.table("streams").insert(item).execute()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    push_log(f"Added to queue: {item['title']}", "INFO")
    return jsonify(item), 201

@app.route("/api/queue/<item_id>", methods=["DELETE"])
def delete_item(item_id):
    try:
        supa.table("streams").delete().eq("id", item_id).execute()
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    push_log(f"Removed item {item_id} from queue", "INFO")
    return jsonify({"ok": True})

@app.route("/api/queue/<item_id>", methods=["GET"])
def get_item(item_id):
    item = next((i for i in load_playlist() if i["id"] == item_id), None)
    if not item:
        return jsonify({"error": "Not found"}), 404
    return jsonify(item)

@app.route("/api/queue/<item_id>", methods=["PATCH"])
def edit_item(item_id):
    data = request.json
    items = load_playlist()
    item = next((i for i in items if i["id"] == item_id), None)
    if not item:
        return jsonify({"error": "Not found"}), 404
    updates = {k: data[k] for k in ["title", "url", "scheduled_at", "description"] if k in data}
    try:
        supa.table("streams").update(updates).eq("id", item_id).execute()
        item.update(updates)
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    push_log(f"Edited: {item.get('title', item_id)}", "INFO")
    return jsonify(item)

@app.route("/api/queue/<item_id>/download", methods=["POST"])
def trigger_download(item_id):
    items = load_playlist()
    item = next((i for i in items if i["id"] == item_id), None)
    if not item:
        return jsonify({"error": "Not found"}), 404
    if item_id in active_downloads:
        return jsonify({"error": "Already downloading"}), 409
    active_downloads.add(item_id)
    update_item(item_id, {"status": "downloading"})
    t = threading.Thread(target=run_download, args=(item,), daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/queue/<item_id>/reset", methods=["POST"])
def reset_item(item_id):
    update_item(item_id, {"status": "pending"})
    push_log(f"Reset to pending: {item_id}", "INFO")
    return jsonify({"ok": True})

@app.route("/api/queue/<item_id>/reset_stream", methods=["POST"])
def reset_stream_item(item_id):
    update_item(item_id, {"status": "ready"})
    push_log(f"Reset to ready: {item_id}", "INFO")
    return jsonify({"ok": True})

@app.route("/api/queue/<item_id>/stop", methods=["POST"])
def stop_stream(item_id):
    import signal
    if item_id in stream_procs:
        proc = stream_procs[item_id]
        proc.terminate()
        del stream_procs[item_id]
        push_log(f"Stream manually stopped: {item_id}", "WARN")
        update_item(item_id, {"status": "done"})
        active_streams.discard(item_id)
        return jsonify({"ok": True})
    return jsonify({"error": "No active stream found"}), 404

@app.route("/api/queue/<item_id>/stream", methods=["POST"])
def trigger_stream(item_id):
    items = load_playlist()
    item = next((i for i in items if i["id"] == item_id), None)
    if not item:
        return jsonify({"error": "Not found"}), 404
    if item_id in active_streams:
        return jsonify({"error": "Already streaming"}), 409
    active_streams.add(item_id)
    t = threading.Thread(target=run_stream, args=(item,), daemon=True)
    t.start()
    return jsonify({"ok": True})

@app.route("/api/scheduler/start", methods=["POST"])
def start_scheduler():
    global scheduler_running, scheduler_thread
    if scheduler_running:
        return jsonify({"ok": True, "msg": "Already running"})
    scheduler_running = True
    scheduler_thread = threading.Thread(target=scheduler_loop, daemon=True)
    scheduler_thread.start()
    return jsonify({"ok": True})

@app.route("/api/scheduler/stop", methods=["POST"])
def stop_scheduler():
    global scheduler_running
    scheduler_running = False
    return jsonify({"ok": True})

@app.route("/api/scheduler/status", methods=["GET"])
def scheduler_status():
    return jsonify({"running": scheduler_running})

@app.route("/api/config", methods=["GET"])
def get_config():
    cfg = load_config()
    cfg["stream_key"] = "••••••" if cfg.get("stream_key") else ""
    return jsonify(cfg)

@app.route("/api/config", methods=["POST"])
def set_config():
    data = request.json
    cfg = load_config()
    for k in ["stream_key", "video_bitrate", "audio_bitrate", "framerate", "prefetch_minutes"]:
        if k in data and data[k] != "••••••":
            cfg[k] = data[k]
    save_config(cfg)
    push_log("Config updated", "INFO")
    return jsonify({"ok": True})

@app.route("/api/logs/stream")
def stream_logs():
    def generate():
        yield "data: {\"msg\": \"Connected to log stream\", \"level\": \"INFO\", \"time\": \"--:--:--\"}\n\n"
        while True:
            try:
                entry = log_queue.get(timeout=30)
                yield f"data: {json.dumps(entry)}\n\n"
            except queue.Empty:
                yield "data: {\"ping\": true}\n\n"
    return Response(generate(), mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

@app.route("/api/stats")
def get_stats():
    items = load_playlist()
    counts = {}
    for item in items:
        s = item.get("status", "pending")
        counts[s] = counts.get(s, 0) + 1
    return jsonify({
        "total": len(items),
        "pending": counts.get("pending", 0),
        "ready": counts.get("ready", 0),
        "done": counts.get("done", 0),
        "streaming": counts.get("streaming", 0),
        "failed": counts.get("download_failed", 0) + counts.get("stream_failed", 0),
        "active_downloads": len(active_downloads),
        "active_streams": len(active_streams),
    })

# ── Calendar Sync Endpoint ──
# Generates content calendar entries from scheduled streams
# Called by TNT Content Calendar dashboard via "Sync from TauntLive"

CONTENT_TEMPLATES = {
    "telegram": {
        "upcoming": "LIVE STREAM ALERT: {title} goes live {time_label}. Set your reminders! $TNT",
        "live_now": "WE'RE LIVE! {title} is streaming NOW. Tune in! $TNT",
        "recap": "Missed it? {title} just wrapped. VOD dropping soon. $TNT"
    },
    "discord": {
        "upcoming": "STREAM INCOMING: {title} — going live {time_label}. Don't miss it!",
        "live_now": "LIVE NOW: {title} is streaming! Jump in and watch.",
        "recap": "Stream complete: {title}. GG to everyone who tuned in."
    },
    "x": {
        "upcoming": "{title} goes live {time_label}. $TNT",
        "live_now": "We're live. {title} — watch now. $TNT",
        "recap": "{title} just finished streaming. Highlights incoming. $TNT"
    }
}

def generate_calendar_entries(item):
    """Generate content calendar entries for a single playlist item."""
    entries = []
    title = item.get("title", "Untitled Stream")
    scheduled_str = item.get("scheduled_at", "")
    stream_id = item.get("id", "")

    if not scheduled_str:
        return entries

    try:
        scheduled_dt = datetime.fromisoformat(scheduled_str)
    except ValueError:
        return entries

    stream_date = scheduled_dt.strftime("%Y-%m-%d")
    stream_time = scheduled_dt.strftime("%I:%M %p").lstrip("0")

    # Pre-stream promo (same day or day before)
    day_before = (scheduled_dt - timedelta(days=1)).strftime("%Y-%m-%d")

    for channel in ["telegram", "discord", "x"]:
        templates = CONTENT_TEMPLATES[channel]

        # Day-before teaser
        entries.append({
            "date": day_before,
            "channel": channel,
            "content": templates["upcoming"].format(title=title, time_label=f"tomorrow at {stream_time}"),
            "phase": "",
            "eventType": "",
            "eventDescription": "",
            "imageUrl": "",
            "source": f"tauntlive-sync:{stream_id}"
        })

        # Day-of "going live" post
        entries.append({
            "date": stream_date,
            "channel": channel,
            "content": templates["live_now"].format(title=title, time_label=f"at {stream_time}"),
            "phase": "",
            "eventType": "",
            "eventDescription": "",
            "imageUrl": "",
            "source": f"tauntlive-sync:{stream_id}"
        })

        # Post-stream recap
        entries.append({
            "date": stream_date,
            "channel": channel,
            "content": templates["recap"].format(title=title),
            "phase": "",
            "eventType": "",
            "eventDescription": "",
            "imageUrl": "",
            "source": f"tauntlive-sync:{stream_id}"
        })

    # TauntLive channel entry (the stream itself)
    entries.append({
        "date": stream_date,
        "channel": "tournament",
        "content": f"LIVE: {title} @ {stream_time}",
        "phase": "",
        "eventType": "milestone",
        "eventDescription": f"{title} — Live Stream",
        "imageUrl": "",
        "source": f"tauntlive-sync:{stream_id}"
    })

    return entries


@app.route("/api/calendar-sync", methods=["GET"])
def calendar_sync():
    """Return all playlist items as content calendar entries.
    Supports CORS so the standalone calendar HTML can call it."""
    items = load_playlist()
    all_entries = []
    for item in items:
        all_entries.extend(generate_calendar_entries(item))

    resp = jsonify(all_entries)
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


@app.route("/api/calendar-sync", methods=["OPTIONS"])
def calendar_sync_options():
    resp = Response("")
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


if __name__ == "__main__":
    print("\n  TauntLive Dashboard")
    print("  Open → http://localhost:5000\n")
    app.run(debug=False, host="0.0.0.0", port=5000, threaded=True)
