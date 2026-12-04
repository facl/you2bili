"""Local faster-whisper transcription with multi-connection chunked model download & strict RAM management."""
from __future__ import annotations

import gc
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable

import httpx

from ..config import MODELS_DIR

_NEEDED_FILES = {
    "config.json",
    "model.bin",
    "tokenizer.json",
    "vocabulary.txt",
    "vocabulary.json",
    "preprocessor_config.json",
}

_CHUNK_BYTES = 16 * 1024 * 1024  # 16 MB per Range chunk (avoids CDN single-stream throttling)
_DOWNLOAD_WORKERS = 6


def _hf_endpoints() -> list[str]:
    custom = os.environ.get("HF_ENDPOINT", "").strip().rstrip("/")
    defaults = ["https://hf-mirror.com", "https://huggingface.co"]
    if custom:
        return [custom] + [e for e in defaults if e != custom]
    return defaults


def _probe_remote_file(urls: list[str]) -> tuple[str, int, bool]:
    """Return (working_url, content_length, supports_range)."""
    last_err: Exception | None = None
    for url in urls:
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.head(url, headers={"User-Agent": "SubForge/1.0"})
                if resp.status_code < 400:
                    total = int(resp.headers.get("Content-Length") or 0)
                    accept_ranges = resp.headers.get("Accept-Ranges", "").lower()
                    if total > 0:
                        return url, total, (accept_ranges != "none")
                # Some mirrors ignore HEAD; test 1-byte Range GET
                with client.stream(
                    "GET", url, headers={"User-Agent": "SubForge/1.0", "Range": "bytes=0-0"}
                ) as g:
                    if g.status_code == 206:
                        cr = g.headers.get("Content-Range", "")
                        if "/" in cr:
                            total = int(cr.rsplit("/", 1)[1])
                            return url, total, True
                    elif g.status_code == 200:
                        total = int(g.headers.get("Content-Length") or 0)
                        return url, total, False
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"无法获取模型文件元信息: {last_err}")


def _download_small_file(urls: list[str], dest: Path) -> None:
    last_err: Exception | None = None
    for url in urls:
        try:
            with httpx.Client(timeout=30.0, follow_redirects=True) as client:
                resp = client.get(url, headers={"User-Agent": "SubForge/1.0"})
                resp.raise_for_status()
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(resp.content)
                return
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"下载 {dest.name} 失败: {last_err}")


def _download_parallel_chunks(
    urls: list[str],
    dest: Path,
    total_bytes: int,
    label: str,
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> None:
    """Download a large file via concurrent 16 MB Range chunks using POSIX pwrite."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    state_file = dest.with_suffix(dest.suffix + ".chunks.json")

    num_chunks = (total_bytes + _CHUNK_BYTES - 1) // _CHUNK_BYTES
    completed: set[int] = set()
    if part.exists() and part.stat().st_size == total_bytes and state_file.exists():
        try:
            saved = json.loads(state_file.read_text(encoding="utf-8"))
            if saved.get("total_bytes") == total_bytes and saved.get("chunk_bytes") == _CHUNK_BYTES:
                completed = set(int(i) for i in saved.get("completed", []))
        except Exception:
            completed = set()

    if not part.exists() or part.stat().st_size != total_bytes:
        with part.open("wb") as f:
            f.truncate(total_bytes)
        completed = set()

    # Track live bytes per chunk for accurate progress & speed
    chunk_progress: dict[int, int] = {}
    for idx in range(num_chunks):
        c_start = idx * _CHUNK_BYTES
        c_end = min(total_bytes - 1, c_start + _CHUNK_BYTES - 1)
        chunk_progress[idx] = (c_end - c_start + 1) if idx in completed else 0

    lock = threading.Lock()
    bytes_initial = sum(chunk_progress.values())
    t_start = time.time()
    t_last = {"ui": 0.0, "log": 0.0}

    def report_progress() -> None:
        now = time.time()
        with lock:
            dl = sum(chunk_progress.values())
            pct = min(99.5, (dl / total_bytes) * 100.0)
            elapsed = max(0.2, now - t_start)
            speed_mb = max(0.0, (dl - bytes_initial) / elapsed) / (1024 * 1024)
            dl_mb = dl / (1024 * 1024)
            tot_mb = total_bytes / (1024 * 1024)
            msg = (
                f"并行下载模型 {label}: {dl_mb:.1f}/{tot_mb:.1f} MB "
                f"({pct:.1f}% · {speed_mb:.1f} MB/s · {len(completed)}/{num_chunks}片)"
            )
            do_ui = on_progress is not None and (now - t_last["ui"] >= 1.2)
            do_log = on_log is not None and (now - t_last["log"] >= 8.0)
            if do_ui:
                t_last["ui"] = now
            if do_log:
                t_last["log"] = now
        if do_ui and on_progress:
            on_progress(pct, msg)
        if do_log and on_log:
            on_log(msg)

    def save_state() -> None:
        with lock:
            payload = {
                "total_bytes": total_bytes,
                "chunk_bytes": _CHUNK_BYTES,
                "completed": sorted(completed),
            }
        state_file.write_text(json.dumps(payload), encoding="utf-8")

    fd = os.open(str(part), os.O_RDWR)
    try:
        def fetch_chunk(idx: int) -> None:
            c_start = idx * _CHUNK_BYTES
            c_end = min(total_bytes - 1, c_start + _CHUNK_BYTES - 1)
            expected_len = c_end - c_start + 1

            last_err: Exception | None = None
            for attempt in range(5):
                url = urls[(idx + attempt) % len(urls)]
                written = 0
                t_chunk = time.time()
                try:
                    timeout = httpx.Timeout(connect=15.0, read=20.0, write=20.0, pool=15.0)
                    headers = {
                        "User-Agent": "SubForge/1.0",
                        "Range": f"bytes={c_start}-{c_end}",
                    }
                    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
                        with client.stream("GET", url, headers=headers) as resp:
                            if resp.status_code != 206:
                                raise RuntimeError(f"Range HTTP {resp.status_code}")
                            for data in resp.iter_bytes(chunk_size=256 * 1024):
                                if not data:
                                    continue
                                remain = expected_len - written
                                if remain <= 0:
                                    break
                                if len(data) > remain:
                                    data = data[:remain]
                                os.pwrite(fd, data, c_start + written)
                                written += len(data)
                                with lock:
                                    chunk_progress[idx] = written
                                report_progress()
                                # Abort throttled stream (< 80 KB/s after 8s) and retry on alternate source
                                dt = time.time() - t_chunk
                                if dt > 8.0 and (written / dt) < 80 * 1024:
                                    raise RuntimeError("单分片连接被限速 (<80 KB/s)，切换源重试")

                    if written != expected_len:
                        raise RuntimeError(f"分片不完整 ({written}/{expected_len})")

                    with lock:
                        completed.add(idx)
                        chunk_progress[idx] = expected_len
                    save_state()
                    report_progress()
                    return
                except Exception as exc:
                    last_err = exc
                    with lock:
                        chunk_progress[idx] = 0
                    time.sleep(1.5 * (attempt + 1))

            raise RuntimeError(f"分片 #{idx} 下载失败: {last_err}")

        pending = [i for i in range(num_chunks) if i not in completed]
        if on_log:
            on_log(
                f"启动 {_DOWNLOAD_WORKERS} 线程分片加速下载 `{label}` ({total_bytes / (1024*1024):.1f} MB，共 {num_chunks} 片)..."
            )
        with ThreadPoolExecutor(max_workers=_DOWNLOAD_WORKERS) as pool:
            futures = [pool.submit(fetch_chunk, i) for i in pending]
            for fut in as_completed(futures):
                fut.result()
    finally:
        os.close(fd)

    part.rename(dest)
    state_file.unlink(missing_ok=True)
    if on_log:
        on_log(f"模型文件 {dest.name} 并行下载完成 ({dest.stat().st_size / (1024*1024):.1f} MB)")


def ensure_local_whisper_model(
    model_name: str,
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> Path:
    """Download CTranslate2 faster-whisper files via parallel Range HTTP (fast & unthrottled)."""
    from faster_whisper.utils import _MODELS

    repo_id = _MODELS.get(model_name, model_name)
    safe_dir_name = model_name.replace("/", "_")
    local_dir = MODELS_DIR / f"ct2-{safe_dir_name}"
    local_dir.mkdir(parents=True, exist_ok=True)

    if (local_dir / "model.bin").exists() and (local_dir / "config.json").exists():
        if on_log:
            size_mb = (local_dir / "model.bin").stat().st_size / (1024 * 1024)
            on_log(f"命中本地已缓存的 Whisper 模型 `{model_name}` ({size_mb:.0f} MB)")
        return local_dir

    endpoints = _hf_endpoints()
    if on_log:
        on_log(f"本地尚未缓存 `{model_name}`，正在拉取模型文件列表（支持 hf-mirror 与官方源自动加速）...")
    if on_progress:
        on_progress(1.0, f"首次获取 Whisper {model_name} 模型文件列表...")

    meta: dict[str, Any] | None = None
    last_err: Exception | None = None
    for ep in endpoints:
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.get(f"{ep}/api/models/{repo_id}")
                resp.raise_for_status()
                meta = resp.json()
                break
        except Exception as exc:
            last_err = exc
    if meta is None:
        raise RuntimeError(f"无法访问 HuggingFace 模型列表: {last_err}")

    siblings = [s.get("rfilename", "") for s in meta.get("siblings", [])]
    targets = [f for f in siblings if f in _NEEDED_FILES]
    if "model.bin" not in targets:
        targets.append("model.bin")
    targets.sort(key=lambda x: (1 if x == "model.bin" else 0, x))

    for fname in targets:
        dest = local_dir / fname
        if dest.exists() and dest.stat().st_size > 0:
            continue
        urls = [f"{ep}/{repo_id}/resolve/main/{fname}" for ep in endpoints]
        if fname != "model.bin":
            _download_small_file(urls, dest)
            continue

        _, total_bytes, supports_range = _probe_remote_file(urls)
        if supports_range and total_bytes > _CHUNK_BYTES:
            _download_parallel_chunks(
                urls=urls,
                dest=dest,
                total_bytes=total_bytes,
                label=model_name,
                on_progress=on_progress,
                on_log=on_log,
            )
        else:
            _download_small_file(urls, dest)

    return local_dir


class WhisperManager:
    """Lazy-loading singleton for faster-whisper to keep container RAM <= 8 GB."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._loaded_key: tuple[str, str, int] | None = None

    def _ensure_model(
        self,
        model_name: str,
        compute_type: str,
        cpu_threads: int,
        on_progress: Callable[[float, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> Any:
        key = (model_name, compute_type, cpu_threads)
        with self._lock:
            if self._model is not None and self._loaded_key == key:
                return self._model
            if self._model is not None:
                if on_log:
                    on_log(f"释放旧模型 {self._loaded_key[0]} 内存...")
                self._model = None
                self._loaded_key = None
                gc.collect()

            local_dir = ensure_local_whisper_model(
                model_name, on_progress=on_progress, on_log=on_log
            )

            if on_progress:
                on_progress(5.0, f"正在将 Whisper {model_name} 载入内存...")
            if on_log:
                on_log(
                    f"正在将 `{model_name}` 载入内存 (cpu, compute_type={compute_type}, threads={cpu_threads})..."
                )
            from faster_whisper import WhisperModel

            self._model = WhisperModel(
                str(local_dir),
                device="cpu",
                compute_type=compute_type,
                cpu_threads=cpu_threads,
                num_workers=1,
                local_files_only=True,
            )
            self._loaded_key = key
            if on_log:
                on_log(f"Whisper `{model_name}` 加载就绪，开始音频听译")
            return self._model

    def unload(self, on_log: Callable[[str], None] | None = None) -> None:
        with self._lock:
            if self._model is not None:
                name = self._loaded_key[0] if self._loaded_key else "whisper"
                self._model = None
                self._loaded_key = None
                gc.collect()
                if on_log:
                    on_log(f"已释放 Whisper 模型 ({name}) 内存，为后续压制腾出空间")

    def transcribe(
        self,
        video_path: Path,
        model_name: str = "medium",
        compute_type: str = "int8",
        cpu_threads: int = 3,
        source_lang: str = "auto",
        duration: float = 0.0,
        on_progress: Callable[[float, str], None] | None = None,
        on_log: Callable[[str], None] | None = None,
    ) -> tuple[list[dict[str, Any]], str]:
        model = self._ensure_model(
            model_name,
            compute_type,
            cpu_threads,
            on_progress=on_progress,
            on_log=on_log,
        )
        lang_arg = None if (not source_lang or source_lang == "auto") else source_lang

        if on_progress:
            on_progress(0.0, "正在分析音频流并启动 VAD 静音过滤...")
        segments_iter, info = model.transcribe(
            str(video_path),
            language=lang_arg,
            beam_size=5,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            condition_on_previous_text=True,
        )

        detected_lang = getattr(info, "language", None) or (lang_arg or "en")
        total_dur = duration if duration > 0 else float(getattr(info, "duration", 0.0) or 0.0)
        if on_log:
            on_log(
                f"检测到语种: {detected_lang} (置信度 {getattr(info, 'language_probability', 0.0):.2f})，开始逐段听译..."
            )

        subtitles: list[dict[str, Any]] = []
        last_log_ts = time.time()
        for seg in segments_iter:
            text = (seg.text or "").strip()
            if not text:
                continue
            subtitles.append(
                {
                    "index": len(subtitles) + 1,
                    "start": round(float(seg.start), 3),
                    "end": round(float(seg.end), 3),
                    "orig": text,
                    "zh": "",
                }
            )
            pct = min(99.0, (float(seg.end) / total_dur) * 100.0) if total_dur > 0 else 0.0
            if on_progress and total_dur > 0:
                on_progress(pct, f"AI 听译中 ({pct:.1f}% · 已识别 {len(subtitles)} 条)")
            now = time.time()
            if on_log and (len(subtitles) == 1 or len(subtitles) % 10 == 0 or (now - last_log_ts) >= 8.0):
                last_log_ts = now
                mm = int(seg.start // 60)
                ss = int(seg.start % 60)
                snippet = text[:70] + ("..." if len(text) > 70 else "")
                on_log(f"[听译 {pct:.1f}%] {mm:02d}:{ss:02d} ({len(subtitles)}条) -> {snippet}")

        if on_progress:
            on_progress(100.0, f"听译完成，共 {len(subtitles)} 条字幕")
        if on_log:
            on_log(f"AI 听译全部完成，共识别 {len(subtitles)} 条有效字幕")
        return subtitles, detected_lang


whisper_manager = WhisperManager()
