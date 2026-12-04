"""Subtitle parsing (SRT/VTT) and dual-language ASS/SRT rendering."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any


_TS_RE = re.compile(
    r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})\s*-->\s*(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{1,3})"
)
_TAG_RE = re.compile(r"<[^>]+>")


def _to_seconds(h: str | None, m: str, s: str, ms: str) -> float:
    hours = int(h) if h else 0
    millis = int(ms.ljust(3, "0")[:3])
    return hours * 3600 + int(m) * 60 + int(s) + millis / 1000.0


def parse_srt_or_vtt(path: Path) -> list[dict[str, Any]]:
    """Parse an SRT or WebVTT file into normalized subtitle entries."""
    text = path.read_text(encoding="utf-8", errors="ignore").lstrip("\ufeff")
    lines = text.splitlines()
    entries: list[dict[str, Any]] = []

    i = 0
    n = len(lines)
    while i < n:
        m = _TS_RE.search(lines[i])
        if not m:
            i += 1
            continue
        start = _to_seconds(m.group(1), m.group(2), m.group(3), m.group(4))
        end = _to_seconds(m.group(5), m.group(6), m.group(7), m.group(8))
        i += 1
        body_lines: list[str] = []
        while i < n and lines[i].strip() != "":
            cleaned = _TAG_RE.sub("", lines[i]).strip()
            if cleaned and not cleaned.startswith("NOTE"):
                body_lines.append(cleaned)
            i += 1
        joined = " ".join(body_lines).strip()
        joined = re.sub(r"\s+", " ", joined)
        if not joined:
            continue
        # Deduplicate rolling VTT duplicates
        if entries and entries[-1]["orig"] == joined and abs(start - entries[-1]["end"]) < 0.25:
            entries[-1]["end"] = max(entries[-1]["end"], end)
            continue
        entries.append(
            {
                "index": len(entries) + 1,
                "start": round(start, 3),
                "end": round(max(end, start + 0.2), 3),
                "orig": joined,
                "zh": "",
            }
        )
    return entries


def _fmt_srt_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    ms = int(round((seconds - int(seconds)) * 1000))
    total_s = int(seconds)
    if ms >= 1000:
        total_s += 1
        ms = 0
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _fmt_ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    cs = int(round((seconds - int(seconds)) * 100))
    total_s = int(seconds)
    if cs >= 100:
        total_s += 1
        cs = 0
    h = total_s // 3600
    m = (total_s % 3600) // 60
    s = total_s % 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _esc_ass(text: str) -> str:
    return (
        text.replace("\\", r"\\")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", r"\N")
        .replace("\n", r"\N")
    )


def export_bilingual_srt(
    subtitles: list[dict[str, Any]],
    out_path: Path,
    mode: str = "bilingual_zh_top",
) -> Path:
    blocks: list[str] = []
    for idx, item in enumerate(subtitles, start=1):
        start = _fmt_srt_time(float(item.get("start", 0)))
        end = _fmt_srt_time(float(item.get("end", 0)))
        orig = (item.get("orig") or "").strip()
        zh = (item.get("zh") or "").strip()
        if mode == "zh_only":
            body = zh or orig
        elif mode == "bilingual_en_top":
            body = f"{orig}\n{zh}".strip() if (orig and zh) else (zh or orig)
        else:
            body = f"{zh}\n{orig}".strip() if (orig and zh) else (zh or orig)
        blocks.append(f"{idx}\n{start} --> {end}\n{body}")
    out_path.write_text("\n\n".join(blocks) + "\n", encoding="utf-8")
    return out_path


def export_bilingual_ass(
    subtitles: list[dict[str, Any]],
    out_path: Path,
    video_width: int = 1920,
    video_height: int = 1080,
    mode: str = "bilingual_zh_top",
    font_name: str = "Noto Sans CJK SC",
    zh_size: int = 52,
    orig_size: int = 34,
    margin_v: int = 42,
    bg_box: bool = True,
) -> Path:
    """Generate a clean, publication-grade bilingual ASS subtitle file."""
    play_res_x = video_width if video_width > 0 else 1920
    play_res_y = video_height if video_height > 0 else 1080
    # Scale font sizes proportionally if video is portrait or non-1080p
    scale = min(play_res_x / 1920.0, play_res_y / 1080.0)
    if scale <= 0:
        scale = 1.0
    eff_zh_size = max(20, int(round(zh_size * scale)))
    eff_orig_size = max(14, int(round(orig_size * scale)))
    eff_margin_v = max(18, int(round(margin_v * scale)))
    eff_margin_h = max(36, int(round(64 * scale)))

    # BorderStyle: 3 = opaque box (with semi-transparent alpha BackColour), 1 = outline + drop shadow
    border_style = 3 if bg_box else 1
    outline_zh = max(1.5, round(2.6 * scale, 1)) if not bg_box else max(2.0, round(4.0 * scale, 1))
    outline_orig = max(1.2, round(2.0 * scale, 1)) if not bg_box else max(1.8, round(3.0 * scale, 1))
    shadow = 0 if bg_box else max(1.0, round(1.8 * scale, 1))
    back_colour = "&H78000000" if bg_box else "&H80000000"
    outline_colour = "&H78000000" if bg_box else "&H00121212"

    # Secondary line sits lower; primary line sits slightly above using MarginV offset
    # Using single combined Dialogue with inline style overrides keeps multi-line wrap aligned cleanly!
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
ScaledBorderAndShadow: yes
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{eff_zh_size},&H00FFFFFF,&H000000FF,{outline_colour},{back_colour},1,0,0,0,100,100,0,0,{border_style},{outline_zh},{shadow},2,{eff_margin_h},{eff_margin_h},{eff_margin_v},1
Style: OrigOnly,{font_name},{eff_orig_size},&H00E8EEF5,&H000000FF,{outline_colour},{back_colour},0,0,0,0,100,100,0,0,{border_style},{outline_orig},{shadow},2,{eff_margin_h},{eff_margin_h},{eff_margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []
    for item in subtitles:
        start = _fmt_ass_time(float(item.get("start", 0)))
        end = _fmt_ass_time(float(item.get("end", 0)))
        orig = _esc_ass((item.get("orig") or "").strip())
        zh = _esc_ass((item.get("zh") or "").strip())
        if not orig and not zh:
            continue

        if mode == "zh_only":
            text = zh or orig
        elif mode == "bilingual_en_top":
            if orig and zh:
                text = (
                    f"{{\\fs{eff_orig_size}\\b0\\c&H00D8E4F0&}}{orig}"
                    f"\\N{{\\fs{eff_zh_size}\\b1\\c&H00FFFFFF&}}{zh}"
                )
            else:
                text = zh or orig
        else:  # bilingual_zh_top (default)
            if orig and zh:
                text = (
                    f"{{\\fs{eff_zh_size}\\b1\\c&H00FFFFFF&}}{zh}"
                    f"\\N{{\\fs{eff_orig_size}\\b0\\c&H00D8E4F0&}}{orig}"
                )
            else:
                text = zh or orig

        events.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{text}")

    out_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")
    return out_path
