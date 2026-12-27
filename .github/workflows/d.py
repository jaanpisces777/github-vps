#!/usr/bin/env python3
"""
YouTube Video Downloader API
Endpoint: POST /download
Auth: X-API-Key header
Response: JSON
"""

import os
import json
import uuid
import hashlib
from functools import wraps
from pathlib import Path
from flask import Flask, request, jsonify, send_file
import yt_dlp

app = Flask(__name__)

# ===== CONFIGURATION =====
API_KEYS = set(filter(None, os.getenv("API_KEYS", "change-me-please").split(",")))
DOWNLOAD_DIR = Path(os.getenv("DOWNLOAD_DIR", "/tmp/yt_downloads"))
MAX_FILES = int(os.getenv("MAX_FILES", "50"))
DOWNLOAD_DIR.mkdir(parents=True, exist_ok=True)

# ===== AUTH DECORATOR =====
def require_api_key(f):
    @wraps(f)
    def wrapper(*args, **kwargs):
        key = request.headers.get("X-API-Key") or request.args.get("apikey")
        if not key or key not in API_KEYS:
            return jsonify({"success": False, "error": "Invalid or missing API key"}), 401
        return f(*args, **kwargs)
    return wrapper

# ===== HELPERS =====
def cleanup_old_files():
    files = sorted(DOWNLOAD_DIR.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    for old in files[MAX_FILES:]:
        try:
            old.unlink()
        except OSError:
            pass

def is_valid_url(url: str) -> bool:
    return url.startswith(("http://", "https://")) and any(
        h in url for h in ("youtube.com", "youtu.be", "music.youtube.com")
    )

# ===== ROUTES =====
@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok", "service": "youtube-downloader"})

@app.route("/download", methods=["POST"])
@require_api_key
def download():
    """
    Request JSON:
      {
        "url": "https://www.youtube.com/watch?v=...",
        "format": "mp4",            # mp4 | mp3 | best (default: mp4)
        "quality": "720",           # 1080 | 720 | 480 | 360 | best (default: 720)
        "audio_only": false
      }
    """
    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()
    fmt = (data.get("format") or "mp4").lower()
    quality = str(data.get("quality") or "720")
    audio_only = bool(data.get("audio_only", fmt == "mp3"))

    if not url or not is_valid_url(url):
        return jsonify({"success": False, "error": "Invalid YouTube URL"}), 400

    job_id = hashlib.md5(f"{url}{fmt}{quality}".encode()).hexdigest()[:12]
    out_tmpl = str(DOWNLOAD_DIR / f"{job_id}_%(title)s.%(ext)s")

    ydl_opts = {
        "outtmpl": out_tmpl,
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "retries": 3,
        "socket_timeout": 30,
    }

    if audio_only or fmt == "mp3":
        ydl_opts.update({
            "format": "bestaudio/best",
            "postprocessors": [{
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "192",
            }],
        })
    else:
        if quality == "best":
            ydl_opts["format"] = "bv*+ba/b"
        else:
            ydl_opts["format"] = (
                f"bv*[height<={quality}][ext=mp4]+ba[ext=m4a]/"
                f"b[height<={quality}][ext=mp4]/b"
            )
        ydl_opts["merge_output_format"] = "mp4"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            # Find the final produced file
            produced = None
            for f in DOWNLOAD_DIR.glob(f"{job_id}_*"):
                if f.is_file() and not f.name.endswith((".part", ".ytdl")):
                    produced = f
                    if f.suffix.lower() in (".mp4", ".mp3", ".mkv", ".webm"):
                        break
            if not produced:
                return jsonify({"success": False, "error": "Download completed but file not found"}), 500

        cleanup_old_files()

        return jsonify({
            "success": True,
            "job_id": job_id,
            "title": info.get("title"),
            "duration_seconds": info.get("duration"),
            "thumbnail": info.get("thumbnail"),
            "uploader": info.get("uploader"),
            "source_url": url,
            "file": {
                "name": produced.name,
                "size_bytes": produced.stat().st_size,
                "path": str(produced),
                "download_endpoint": f"/file/{produced.name}",
            },
        })
    except yt_dlp.utils.DownloadError as e:
        return jsonify({"success": False, "error": f"Download failed: {str(e)}"}), 422
    except Exception as e:
        return jsonify({"success": False, "error": f"Server error: {str(e)}"}), 500

@app.route("/file/<path:name>", methods=["GET"])
@require_api_key
def get_file(name):
    target = (DOWNLOAD_DIR / name).resolve()
    if not str(target).startswith(str(DOWNLOAD_DIR.resolve())) or not target.is_file():
        return jsonify({"success": False, "error": "File not found"}), 404
    return send_file(target, as_attachment=True)

@app.route("/info", methods=["POST"])
@require_api_key
def info():
    """Return metadata without downloading."""
    data = request.get_json(silent=True) or {}
    url = data.get("url", "").strip()
    if not url or not is_valid_url(url):
        return jsonify({"success": False, "error": "Invalid YouTube URL"}), 400

    try:
        with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as ydl:
            meta = ydl.extract_info(url, download=False)
        return jsonify({
            "success": True,
            "title": meta.get("title"),
            "duration_seconds": meta.get("duration"),
            "thumbnail": meta.get("thumbnail"),
            "uploader": meta.get("uploader"),
            "view_count": meta.get("view_count"),
            "formats": [
                {"format_id": f.get("format_id"), "ext": f.get("ext"),
                 "resolution": f.get("resolution"), "filesize": f.get("filesize")}
                for f in (meta.get("formats") or [])[:20]
            ],
        })
    except Exception as e:
        return jsonify({"success": False, "error": str(e)}), 422

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "8080")))
