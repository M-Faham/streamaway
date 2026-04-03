# python server.py
import os
import json
import random
import mimetypes
import time
import threading
from pathlib import Path
from flask import Flask, Response, jsonify, request, stream_with_context

app = Flask(__name__)

with open("config.json", encoding="utf-8") as f:
    config = json.load(f)

EXTENSIONS = set(config.get("extensions", [".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v"]))
PORT = config.get("port", 7474)

STATE_FILE = "state.json"

def scan_files():
    files = []
    for folder in config["folders"]:
        p = Path(folder)
        if not p.exists():
            print(f"[warn] folder not found: {folder}")
            continue
        for f in p.rglob("*"):
            if f.suffix.lower() in EXTENSIONS and f.is_file():
                files.append(str(f))
    return files

def save_state():
    data = {
        "playlist": playlist,
        "playlist_index": playlist_index[0],
        "channel": {
            "path": channel["path"],
            "started_at": channel["started_at"],
            "vid_id": channel["vid_id"],
        }
    }
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def load_state():
    """
    Returns (playlist, index, channel_dict) from saved state, or None if no state.
    Merges newly added files into the playlist and removes deleted ones.
    """
    disk_files = set(scan_files())
    if not disk_files:
        return [], 0, {}

    if not os.path.exists(STATE_FILE):
        files = list(disk_files)
        random.shuffle(files)
        print(f"[info] fresh start — {len(files)} files")
        return files, 0, {}

    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            saved = json.load(f)
    except Exception as e:
        print(f"[warn] could not read state: {e} — starting fresh")
        files = list(disk_files)
        random.shuffle(files)
        return files, 0, {}

    # keep saved order, drop deleted files
    saved_list = [p for p in saved.get("playlist", []) if p in disk_files]
    # append any new files not seen before
    new_files = list(disk_files - set(saved_list))
    random.shuffle(new_files)
    merged = saved_list + new_files

    idx = min(saved.get("playlist_index", 0), max(0, len(merged) - 1))
    ch = saved.get("channel", {})

    # if the saved current file was deleted, clear it so we advance to next
    if ch.get("path") and not os.path.isfile(ch["path"]):
        ch = {}

    print(f"[info] restored — {len(merged)} files ({len(new_files)} new), index {idx}")
    return merged, idx, ch


# ── single shared channel state ──────────────────────────────────────────────
channel_lock = threading.Lock()
channel = {"path": None, "started_at": None, "vid_id": None}

playlist, _idx, _saved_ch = load_state()
playlist_index = [_idx]

if _saved_ch.get("path"):
    channel.update(_saved_ch)
    print(f"[channel] resuming: {Path(channel['path']).name}")

def _next_file():
    if not playlist:
        return None
    idx = playlist_index[0] % len(playlist)
    playlist_index[0] = idx + 1
    if playlist_index[0] >= len(playlist):
        random.shuffle(playlist)
        playlist_index[0] = 0
    return playlist[idx]

def advance_channel(from_id=None):
    """Advance to next video. If from_id given, only advance if it still matches."""
    with channel_lock:
        if from_id is not None and channel["vid_id"] != from_id:
            return  # already advanced by another client
        path = _next_file()
        if path:
            channel["path"] = path
            channel["started_at"] = time.time()
            channel["vid_id"] = str(random.randint(0, 2**32))
            print(f"[channel] now playing: {Path(path).name}")
            save_state()

# start first video if nothing was restored
if not channel["path"]:
    advance_channel()
# ─────────────────────────────────────────────────────────────────────────────


PLAYER_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>StreamAway</title>
<style>
* { margin: 0; padding: 0; box-sizing: border-box; }
body { background: #000; width: 100vw; height: 100vh; overflow: hidden; }
video { width: 100%; height: 100%; object-fit: contain; }
#info {
  position: fixed; bottom: 20px; left: 50%;
  transform: translateX(-50%);
  color: rgba(255,255,255,0.5);
  font: 13px/1 sans-serif;
  background: rgba(0,0,0,0.4);
  padding: 6px 14px; border-radius: 20px;
  opacity: 0; transition: opacity 0.5s;
  pointer-events: none; white-space: nowrap;
  max-width: 80vw; overflow: hidden; text-overflow: ellipsis;
}
body:hover #info { opacity: 1; }
#unmute {
  display: none;
  position: fixed; top: 50%; left: 50%;
  transform: translate(-50%, -50%);
  background: rgba(0,0,0,0.7); color: #fff;
  font: 18px/1 sans-serif; padding: 18px 36px;
  border-radius: 12px; cursor: pointer;
  border: 1px solid rgba(255,255,255,0.2);
}
</style>
</head>
<body>
<video id="v" playsinline></video>
<div id="info"></div>
<div id="unmute">🔇 Click to unmute</div>
<script>
const v = document.getElementById('v');
const info = document.getElementById('info');
const unmuteBtn = document.getElementById('unmute');

let currentId = null;

async function tryPlay() {
  try {
    v.muted = false;
    await v.play();
    unmuteBtn.style.display = 'none';
  } catch {
    // autoplay blocked with sound — play muted and show unmute button
    v.muted = true;
    await v.play().catch(() => {});
    unmuteBtn.style.display = 'block';
  }
}

unmuteBtn.addEventListener('click', () => {
  v.muted = false;
  unmuteBtn.style.display = 'none';
});

async function syncChannel(force = false) {
  try {
    const res = await fetch('/api/current');
    const data = await res.json();
    if (!data.url) return;

    if (force || data.vid_id !== currentId) {
      currentId = data.vid_id;
      v.src = data.url;
      info.textContent = data.name;
      v.addEventListener('loadedmetadata', () => {
        v.currentTime = Math.min(data.offset, v.duration - 2);
        tryPlay();
      }, { once: true });
    }
  } catch (e) { /* network blip, retry next tick */ }
}

async function onEnded() {
  // tell server to advance, passing our video id so only one client wins
  await fetch('/api/advance?from=' + currentId, { method: 'POST' });
  await syncChannel(true);
}

v.addEventListener('ended', onEnded);
v.addEventListener('error', () => {
  console.warn('playback error, advancing');
  setTimeout(onEnded, 1000);
});

// poll every 4 s to stay in sync (handles reconnects, new tabs, etc.)
syncTimer = setInterval(syncChannel, 4000);

// keyboard shortcuts
document.addEventListener('keydown', e => {
  if (e.code === 'Space')      { e.preventDefault(); v.paused ? v.play() : v.pause(); }
  if (e.code === 'ArrowRight') { v.currentTime += 30; }
  if (e.code === 'ArrowLeft')  { v.currentTime -= 10; }
  if (e.code === 'KeyN')       { onEnded(); }
});
document.addEventListener('dblclick', () => {
  document.fullscreenElement ? document.exitFullscreen()
                              : document.documentElement.requestFullscreen();
});

syncChannel(true);
</script>
</body>
</html>"""


@app.route("/")
def index():
    return PLAYER_HTML, 200, {"Content-Type": "text/html; charset=utf-8"}


@app.route("/api/current")
def api_current():
    with channel_lock:
        path = channel["path"]
        started_at = channel["started_at"]
        vid_id = channel["vid_id"]
    if not path:
        return jsonify({"error": "no files"}), 404
    offset = time.time() - started_at if started_at else 0
    name = Path(path).name
    encoded = path.replace("\\", "/")
    return jsonify({"url": f"/file?p={encoded}", "name": name,
                    "offset": round(offset, 2), "vid_id": vid_id})


@app.route("/api/advance", methods=["POST"])
def api_advance():
    from_id = request.args.get("from")
    advance_channel(from_id=from_id)
    return api_current()


@app.route("/file")
def serve_file():
    path = request.args.get("p", "")
    if not path or not os.path.isfile(path):
        return "not found", 404

    size = os.path.getsize(path)
    mime = mimetypes.guess_type(path)[0] or "video/mp4"
    range_header = request.headers.get("Range")

    if range_header:
        range_val = range_header.replace("bytes=", "").strip()
        parts = range_val.split("-")
        start = int(parts[0]) if parts[0] else 0
        end = int(parts[1]) if len(parts) > 1 and parts[1] else size - 1
        end = min(end, size - 1)
        length = end - start + 1

        def generate():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    data = f.read(min(64 * 1024, remaining))
                    if not data:
                        break
                    remaining -= len(data)
                    yield data

        headers = {
            "Content-Range": f"bytes {start}-{end}/{size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(length),
            "Content-Type": mime,
        }
        return Response(stream_with_context(generate()), 206, headers)

    def generate_full():
        with open(path, "rb") as f:
            while True:
                data = f.read(64 * 1024)
                if not data:
                    break
                yield data

    return Response(stream_with_context(generate_full()), 200, {
        "Content-Length": str(size),
        "Accept-Ranges": "bytes",
        "Content-Type": mime,
    })


def open_firewall(port):
    import subprocess
    rule_name = f"StreamAway-{port}"
    check = subprocess.run(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={rule_name}"],
        capture_output=True, text=True
    )
    if "No rules match" in check.stdout or check.returncode != 0:
        r = subprocess.run([
            "netsh", "advfirewall", "firewall", "add", "rule",
            f"name={rule_name}", "dir=in", "action=allow",
            "protocol=TCP", f"localport={port}"
        ], capture_output=True, text=True)
        if r.returncode == 0:
            print(f"[firewall] rule added for port {port}")
        else:
            print(f"[firewall] could not add rule (run as admin once to fix): {r.stderr.strip()}")
    else:
        print(f"[firewall] rule already exists for port {port}")


def print_qr(url):
    try:
        import qrcode
        qr = qrcode.QRCode(border=1)
        qr.add_data(url)
        qr.make(fit=True)
        qr.print_ascii(invert=True)
    except ImportError:
        print("  (install qrcode for QR: pip install qrcode)")


if __name__ == "__main__":
    import socket
    hostname = socket.gethostname()
    local_ip = socket.gethostbyname(hostname)
    url = f"http://{local_ip}:{PORT}"

    open_firewall(PORT)

    print(f"\n  Local:   http://localhost:{PORT}")
    print(f"  Network: {url}\n")
    print_qr(url)

    app.run(host="0.0.0.0", port=PORT, threaded=True)
