"""Video downloading (yt-dlp) and media probing (ffprobe/ffmpeg)."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from ..config import YT_COOKIE_PATH


def probe_video(video_path: Path) -> dict[str, Any]:
    """Probe video duration, dimensions, and file size using ffprobe."""
    cmd = [
        "ffprobe",
        "-v",
        "quiet",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    duration = 0.0
    width = 1920
    height = 1080
    if res.returncode == 0 and res.stdout:
        try:
            data = json.loads(res.stdout)
            duration = float(data.get("format", {}).get("duration") or 0.0)
            for s in data.get("streams", []):
                if s.get("codec_type") == "video":
                    width = int(s.get("width") or 1920)
                    height = int(s.get("height") or 1080)
                    if duration <= 0 and s.get("duration"):
                        duration = float(s["duration"])
                    break
        except Exception:
            pass
    size_bytes = video_path.stat().st_size if video_path.exists() else 0
    return {
        "duration": duration,
        "width": width,
        "height": height,
        "size_bytes": size_bytes,
    }


def extract_cover_frame(video_path: Path, cover_path: Path, duration: float = 0.0) -> Path | None:
    """Extract a crisp 16:9 JPG frame as default cover if no cover image exists."""
    seek_sec = min(15.0, max(1.0, duration * 0.12)) if duration > 0 else 2.0
    cmd = [
        "ffmpeg",
        "-y",
        "-ss",
        f"{seek_sec:.2f}",
        "-i",
        str(video_path),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        str(cover_path),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if res.returncode == 0 and cover_path.exists() and cover_path.stat().st_size > 0:
        return cover_path
    return None


def download_youtube(
    url: str,
    job_dir: Path,
    max_height: int = 1080,
    proxy: str = "",
    prefer_native_subtitles: bool = True,
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Download video, cover thumbnail, and optional native subtitles via yt-dlp."""
    job_dir.mkdir(parents=True, exist_ok=True)
    out_tmpl = str(job_dir / "source.%(ext)s")

    def _hook(d: dict[str, Any]) -> None:
        if not on_progress:
            return
        status = d.get("status")
        if status == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            downloaded = d.get("downloaded_bytes") or 0
            pct = (downloaded / total * 100.0) if total > 0 else 0.0
            speed = d.get("_speed_str") or ""
            on_progress(min(99.0, pct), f"正在下载视频 ({pct:.1f}% {speed})".strip())
        elif status == "finished":
            on_progress(100.0, "下载完成，正在封装媒体文件")

    fmt = (
        f"bestvideo[height<={max_height}][ext=mp4]+bestaudio[ext=m4a]/"
        f"bestvideo[height<={max_height}]+bestaudio/"
        f"best[height<={max_height}]/best"
    )

    ydl_opts: dict[str, Any] = {
        "format": fmt,
        "outtmpl": out_tmpl,
        "merge_output_format": "mp4",
        "writethumbnail": True,
        "postprocessors": [
            {"key": "FFmpegThumbnailsConvertor", "format": "jpg"},
        ],
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [_hook],
        "retries": 5,
        "fragment_retries": 5,
    }

    if prefer_native_subtitles:
        # Only download creator-uploaded manual subtitles (skip auto-captions which are noisy)
        ydl_opts["writesubtitles"] = True
        ydl_opts["writeautomaticsub"] = False
        ydl_opts["subtitleslangs"] = ["en", "en-US", "en-GB", "ja", "ko", "fr", "de", "es"]
        ydl_opts["subtitlesformat"] = "vtt/srt/best"

    if proxy and proxy.strip():
        ydl_opts["proxy"] = proxy.strip()

    if YT_COOKIE_PATH.exists() and YT_COOKIE_PATH.stat().st_size > 10:
        ydl_opts["cookiefile"] = str(YT_COOKIE_PATH)
        if on_log:
            on_log("已加载 YouTube cookies.txt")

    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(url, download=True)

    # Locate downloaded video file
    video_path = job_dir / "source.mp4"
    if not video_path.exists():
        candidates = [
            p
            for p in job_dir.glob("source.*")
            if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}
        ]
        if not candidates:
            raise RuntimeError("yt-dlp 未产出可用的视频文件")
        video_path = candidates[0]

    # Locate thumbnail
    cover_path: Path | None = None
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        cand = job_dir / f"source{ext}"
        if cand.exists() and cand.stat().st_size > 0:
            cover_path = cand
            break

    # Locate downloaded manual subtitle (if any)
    native_sub_path: Path | None = None
    for p in sorted(job_dir.glob("source.*")):
        if p.suffix.lower() in {".vtt", ".srt"}:
            native_sub_path = p
            break

    probe = probe_video(video_path)
    if cover_path is None:
        cover_path = extract_cover_frame(video_path, job_dir / "cover.jpg", probe["duration"])

    return {
        "video_path": video_path,
        "cover_path": cover_path,
        "native_sub_path": native_sub_path,
        "orig_title": (info.get("title") or "").strip(),
        "orig_uploader": (info.get("uploader") or info.get("channel") or "").strip(),
        "orig_description": (info.get("description") or "").strip()[:1500],
        "duration": probe["duration"] or float(info.get("duration") or 0.0),
        "width": probe["width"],
        "height": probe["height"],
        "size_bytes": probe["size_bytes"],
    }
