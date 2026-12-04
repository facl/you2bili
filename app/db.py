"""SQLite persistence layer for SubForge jobs, subtitles, logs, and settings."""
from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from typing import Any, Iterator

from .config import DB_PATH, DEFAULT_SETTINGS, ensure_dirs

_LOCK = threading.RLock()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    ensure_dirs()
    with _LOCK:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                id TEXT PRIMARY KEY,
                source_type TEXT NOT NULL,          -- 'youtube' | 'upload'
                source_url TEXT DEFAULT '',
                original_filename TEXT DEFAULT '',
                status TEXT NOT NULL,               -- queued|downloading|transcribing|translating|review|encoding|uploading|done|failed|cancelled
                stage_label TEXT DEFAULT '',
                progress REAL DEFAULT 0.0,
                error_message TEXT DEFAULT '',

                -- Workflow options per job
                auto_encode INTEGER DEFAULT 0,      -- 0 = pause at review, 1 = auto encode
                auto_upload INTEGER DEFAULT 0,      -- 1 = auto upload to Bilibili after encode
                translator_provider TEXT DEFAULT '',
                whisper_model TEXT DEFAULT '',
                source_lang TEXT DEFAULT 'auto',
                subtitle_mode TEXT DEFAULT '',
                video_crf INTEGER DEFAULT 23,
                video_max_height INTEGER DEFAULT 1080,

                -- Media metadata & paths
                orig_title TEXT DEFAULT '',
                orig_uploader TEXT DEFAULT '',
                orig_description TEXT DEFAULT '',
                duration REAL DEFAULT 0.0,
                width INTEGER DEFAULT 0,
                height INTEGER DEFAULT 0,
                source_video_path TEXT DEFAULT '',
                output_video_path TEXT DEFAULT '',
                cover_path TEXT DEFAULT '',
                source_size_bytes INTEGER DEFAULT 0,
                output_size_bytes INTEGER DEFAULT 0,

                -- Bilibili metadata
                bili_title TEXT DEFAULT '',
                bili_desc TEXT DEFAULT '',
                bili_tags TEXT DEFAULT '',
                bili_tid INTEGER DEFAULT 231,
                bili_copyright INTEGER DEFAULT 2,
                bili_source TEXT DEFAULT '',
                bili_bvid TEXT DEFAULT '',
                bili_aid TEXT DEFAULT '',

                -- JSON-encoded subtitles list: [{index, start, end, orig, zh}]
                subtitles_json TEXT DEFAULT '[]',

                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS job_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                ts REAL NOT NULL,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                FOREIGN KEY(job_id) REFERENCES jobs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_job_logs_job_id ON job_logs(job_id, id);
            """
        )

        # Ensure default settings exist without overwriting user values
        for k, v in DEFAULT_SETTINGS.items():
            conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)",
                (k, json.dumps(v, ensure_ascii=False)),
            )

        # Recover interrupted jobs from previous crash/restart
        conn.execute(
            """
            UPDATE jobs
            SET status = 'failed',
                stage_label = '服务重启中断，可点击重试',
                error_message = '任务在运行过程中因容器重启中断，请点击重试继续。',
                updated_at = ?
            WHERE status IN ('downloading', 'transcribing', 'translating', 'encoding', 'uploading')
            """,
            (time.time(),),
        )


def get_settings() -> dict[str, Any]:
    result = dict(DEFAULT_SETTINGS)
    with get_conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            try:
                result[row["key"]] = json.loads(row["value"])
            except Exception:
                result[row["key"]] = row["value"]
    return result


def update_settings(updates: dict[str, Any]) -> dict[str, Any]:
    with get_conn() as conn:
        for k, v in updates.items():
            if k in DEFAULT_SETTINGS:
                conn.execute(
                    "INSERT INTO settings(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (k, json.dumps(v, ensure_ascii=False)),
                )
    return get_settings()


def _row_to_job(row: sqlite3.Row, include_subtitles: bool = False) -> dict[str, Any]:
    d = dict(row)
    raw_subs = d.pop("subtitles_json", "[]") or "[]"
    try:
        subs = json.loads(raw_subs)
    except Exception:
        subs = []
    d["subtitle_count"] = len(subs)
    if include_subtitles:
        d["subtitles"] = subs
    return d


def create_job(data: dict[str, Any]) -> dict[str, Any]:
    now = time.time()
    job_id = data.get("id") or uuid.uuid4().hex[:12]
    settings = get_settings()

    record = {
        "id": job_id,
        "source_type": data["source_type"],
        "source_url": data.get("source_url", ""),
        "original_filename": data.get("original_filename", ""),
        "status": data.get("status", "queued"),
        "stage_label": data.get("stage_label", "排队等待处理"),
        "progress": float(data.get("progress", 0.0)),
        "error_message": "",
        "auto_encode": int(bool(data.get("auto_encode", False))),
        "auto_upload": int(bool(data.get("auto_upload", False))),
        "translator_provider": data.get("translator_provider") or settings["translator_provider"],
        "whisper_model": data.get("whisper_model") or settings["whisper_model"],
        "source_lang": data.get("source_lang") or "auto",
        "subtitle_mode": data.get("subtitle_mode") or settings["subtitle_mode"],
        "video_crf": int(data.get("video_crf") or settings["video_crf"]),
        "video_max_height": int(data.get("video_max_height") or settings["video_max_height"]),
        "orig_title": data.get("orig_title", ""),
        "orig_uploader": data.get("orig_uploader", ""),
        "orig_description": data.get("orig_description", ""),
        "duration": float(data.get("duration", 0.0)),
        "width": int(data.get("width", 0)),
        "height": int(data.get("height", 0)),
        "source_video_path": data.get("source_video_path", ""),
        "output_video_path": "",
        "cover_path": data.get("cover_path", ""),
        "source_size_bytes": int(data.get("source_size_bytes", 0)),
        "output_size_bytes": 0,
        "bili_title": data.get("bili_title", ""),
        "bili_desc": data.get("bili_desc", ""),
        "bili_tags": data.get("bili_tags") or str(settings["bili_default_tags"]),
        "bili_tid": int(data.get("bili_tid") or settings["bili_default_tid"]),
        "bili_copyright": int(data.get("bili_copyright") or settings["bili_default_copyright"]),
        "bili_source": data.get("bili_source") or data.get("source_url", ""),
        "bili_bvid": "",
        "bili_aid": "",
        "subtitles_json": "[]",
        "created_at": now,
        "updated_at": now,
    }

    cols = ", ".join(record.keys())
    placeholders = ", ".join(["?"] * len(record))
    with get_conn() as conn:
        conn.execute(f"INSERT INTO jobs({cols}) VALUES ({placeholders})", list(record.values()))
    return get_job(job_id, include_subtitles=False)  # type: ignore


def get_job(job_id: str, include_subtitles: bool = True) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if not row:
            return None
        return _row_to_job(row, include_subtitles=include_subtitles)


def list_jobs(limit: int = 100) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
        return [_row_to_job(r, include_subtitles=False) for r in rows]


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    if "subtitles" in fields:
        subs = fields.pop("subtitles")
        fields["subtitles_json"] = json.dumps(subs, ensure_ascii=False)
    fields["updated_at"] = time.time()
    assignments = ", ".join(f"{k} = ?" for k in fields.keys())
    values = list(fields.values()) + [job_id]
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {assignments} WHERE id = ?", values)
    return get_job(job_id, include_subtitles=False)


def delete_job(job_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
        return cur.rowcount > 0


def next_queued_job() -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM jobs WHERE status IN ('queued', 'queued_encode', 'queued_upload') "
            "ORDER BY created_at ASC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return _row_to_job(row, include_subtitles=True)


def add_log(job_id: str, message: str, level: str = "INFO") -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT INTO job_logs(job_id, ts, level, message) VALUES (?, ?, ?, ?)",
            (job_id, time.time(), level, message),
        )


def get_logs(job_id: str, limit: int = 200) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT id, ts, level, message FROM job_logs WHERE job_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (job_id, limit),
        ).fetchall()
        return [dict(r) for r in reversed(rows)]
