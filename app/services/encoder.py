"""FFmpeg hardsub burning and video compression with real-time progress."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable


def encode_hardsub_video(
    source_video: Path,
    ass_path: Path,
    output_video: Path,
    duration: float = 0.0,
    max_height: int = 1080,
    crf: int = 23,
    preset: str = "medium",
    audio_bitrate: str = "192k",
    threads: int = 3,
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> Path:
    """Burn ASS subtitles into video and compress with H.264/AAC."""
    work_dir = output_video.parent
    # Use filename relative to work_dir so FFmpeg's ass filter never hits colon/escape issues
    ass_rel = ass_path.name if ass_path.parent == work_dir else str(ass_path)

    # Scale down only if video exceeds max_height, keeping even dimensions for x264
    scale_filter = f"scale=-2:'min({max_height},ih)'"
    vf = f"{scale_filter},ass={ass_rel}"

    cmd = [
        "ffmpeg",
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source_video),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        preset,
        "-crf",
        str(crf),
        "-pix_fmt",
        "yuv420p",
        "-threads",
        str(max(1, threads)),
        "-c:a",
        "aac",
        "-b:a",
        audio_bitrate,
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output_video),
    ]

    if on_log:
        on_log(
            f"开始 FFmpeg 压制与双语字幕烧录 (CRF={crf}, preset={preset}, max_height={max_height}p, threads={threads})"
        )

    proc = subprocess.Popen(
        cmd,
        cwd=str(work_dir),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    last_pct = -1.0
    last_log_pct = -10.0
    assert proc.stdout is not None
    for line in proc.stdout:
        line = line.strip()
        if line.startswith("out_time_us=") and duration > 0:
            raw_us = line.split("=", 1)[1]
            if raw_us.isdigit():
                cur_sec = int(raw_us) / 1_000_000.0
                pct = min(99.0, (cur_sec / duration) * 100.0)
                if pct - last_pct >= 1.5:
                    last_pct = pct
                    if on_progress:
                        on_progress(pct, f"FFmpeg 双语压制中 ({pct:.1f}%)")
                if on_log and (pct - last_log_pct >= 10.0):
                    last_log_pct = pct
                    on_log(f"[压制 {pct:.1f}%] 已处理 {cur_sec:.0f}s / {duration:.0f}s")
        elif line == "progress=end":
            if on_progress:
                on_progress(100.0, "视频压制完成")

    stderr_out = proc.stderr.read() if proc.stderr else ""
    ret = proc.wait()
    if ret != 0 or not output_video.exists() or output_video.stat().st_size == 0:
        raise RuntimeError(f"FFmpeg 压制失败 (code={ret}): {stderr_out.strip()[:500]}")

    return output_video
