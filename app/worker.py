"""Single-worker FIFO job orchestrator keeping working memory <= 8 GB."""
from __future__ import annotations

import gc
import threading
import time
from pathlib import Path
from typing import Any

from . import db
from .config import JOBS_DIR
from .services.bilibili import upload_video_to_bilibili
from .services.downloader import download_youtube, extract_cover_frame, probe_video
from .services.encoder import encode_hardsub_video
from .services.subtitle_fmt import (
    export_bilingual_ass,
    export_bilingual_srt,
    parse_srt_or_vtt,
)
from .services.transcriber import whisper_manager
from .services.translator import translate_metadata, translate_subtitles


class PipelineWorker:
    """Processes one heavy media job at a time to strictly control RAM & CPU."""

    def __init__(self) -> None:
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_job_id: str | None = None

    @property
    def active_job_id(self) -> str | None:
        return self._active_job_id

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, name="subforge-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def notify(self) -> None:
        self._wake_event.set()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            job = db.next_queued_job()
            if not job:
                self._wake_event.wait(timeout=2.0)
                self._wake_event.clear()
                continue

            self._active_job_id = job["id"]
            try:
                self._process_job(job)
            except Exception as exc:
                db.add_log(job["id"], f"任务异常终止: {exc}", level="ERROR")
                db.update_job(
                    job["id"],
                    status="failed",
                    stage_label="执行失败",
                    error_message=str(exc)[:1000],
                )
            finally:
                self._active_job_id = None
                gc.collect()

    def _process_job(self, job: dict[str, Any]) -> None:
        job_id = job["id"]
        status = job["status"]
        settings = db.get_settings()
        job_dir = JOBS_DIR / job_id
        job_dir.mkdir(parents=True, exist_ok=True)

        def log(msg: str, level: str = "INFO") -> None:
            db.add_log(job_id, msg, level=level)

        def prog(pct: float, label: str) -> None:
            db.update_job(job_id, progress=round(pct, 1), stage_label=label)

        if status == "queued_upload":
            self._run_upload(job, settings, log, prog)
            return

        if status == "queued_encode":
            self._run_encode(job, settings, job_dir, log, prog)
            refreshed = db.get_job(job_id, include_subtitles=True)
            if refreshed and refreshed.get("auto_upload"):
                self._run_upload(refreshed, settings, log, prog)
            else:
                db.update_job(job_id, status="done", progress=100.0, stage_label="压制完成（可下载或一键投稿）")
            return

        # Standard full pipeline starting from queued
        native_sub_path: Path | None = None
        source_video = Path(job["source_video_path"]) if job.get("source_video_path") else None

        # Step 1: Acquire video
        if job["source_type"] == "youtube" and (not source_video or not source_video.exists()):
            db.update_job(job_id, status="downloading", progress=2.0, stage_label="准备下载 YouTube 视频...")
            log(f"开始下载 YouTube 链接: {job['source_url']}")
            dl = download_youtube(
                url=job["source_url"],
                job_dir=job_dir,
                max_height=int(job.get("video_max_height") or settings["yt_max_height"]),
                proxy=str(settings.get("yt_proxy") or ""),
                prefer_native_subtitles=bool(settings.get("prefer_native_subtitles", True)),
                on_progress=prog,
                on_log=log,
            )
            source_video = dl["video_path"]
            native_sub_path = dl["native_sub_path"]
            cover_path = dl["cover_path"]
            db.update_job(
                job_id,
                source_video_path=str(source_video),
                cover_path=str(cover_path) if cover_path else "",
                orig_title=dl["orig_title"],
                orig_uploader=dl["orig_uploader"],
                orig_description=dl["orig_description"],
                duration=dl["duration"],
                width=dl["width"],
                height=dl["height"],
                source_size_bytes=dl["size_bytes"],
                bili_title=job.get("bili_title") or dl["orig_title"][:80],
                bili_source=job.get("bili_source") or job["source_url"],
            )
            log(
                f"视频下载完成: {dl['orig_title']} ({dl['width']}x{dl['height']}, "
                f"{dl['duration']:.1f}s, {dl['size_bytes'] / (1024*1024):.1f} MB)"
            )
        else:
            if not source_video or not source_video.exists():
                raise RuntimeError("找不到源视频文件")
            probe = probe_video(source_video)
            cover_path = Path(job["cover_path"]) if job.get("cover_path") else None
            if not cover_path or not cover_path.exists():
                cover_path = extract_cover_frame(source_video, job_dir / "cover.jpg", probe["duration"])
            # Check if user uploaded an accompanying subtitle file
            for cand in (job_dir / "uploaded_sub.srt", job_dir / "uploaded_sub.vtt"):
                if cand.exists():
                    native_sub_path = cand
                    break
            db.update_job(
                job_id,
                cover_path=str(cover_path) if cover_path else "",
                duration=probe["duration"],
                width=probe["width"],
                height=probe["height"],
                source_size_bytes=probe["size_bytes"],
            )
            log(
                f"已探测本地视频: {job['original_filename']} ({probe['width']}x{probe['height']}, "
                f"{probe['duration']:.1f}s, {probe['size_bytes'] / (1024*1024):.1f} MB)"
            )

        # Reload latest job metadata
        job = db.get_job(job_id, include_subtitles=True) or job

        # Step 2: Obtain raw subtitles (native or faster-whisper)
        subtitles: list[dict[str, Any]] = job.get("subtitles") or []
        if not subtitles:
            db.update_job(job_id, status="transcribing", progress=0.0, stage_label="准备提取/识别字幕...")
            if native_sub_path and native_sub_path.exists():
                log(f"发现可用原生字幕文件 {native_sub_path.name}，跳过本地听译直接解析")
                subtitles = parse_srt_or_vtt(native_sub_path)
                log(f"已解析原生字幕，共 {len(subtitles)} 条")

            if not subtitles:
                model_name = job.get("whisper_model") or str(settings["whisper_model"])
                subtitles, detected_lang = whisper_manager.transcribe(
                    video_path=Path(job["source_video_path"]),
                    model_name=model_name,
                    compute_type=str(settings.get("whisper_compute_type") or "int8"),
                    cpu_threads=int(settings.get("whisper_cpu_threads") or 3),
                    source_lang=job.get("source_lang") or "auto",
                    duration=float(job.get("duration") or 0.0),
                    on_progress=prog,
                    on_log=log,
                )
                db.update_job(job_id, source_lang=detected_lang)
                # Always unload Whisper right after transcription so translation/FFmpeg stays well under 8 GB
                if settings.get("unload_whisper_after_job", True):
                    whisper_manager.unload(on_log=log)

            if not subtitles:
                raise RuntimeError("未能识别到任何有效语音字幕")
            db.update_job(job_id, subtitles=subtitles)

        # Step 3: Translate subtitles & optional metadata
        db.update_job(job_id, status="translating", progress=0.0, stage_label="正在调用翻译 API...")
        provider = job.get("translator_provider") or str(settings["translator_provider"])
        translated = translate_subtitles(
            subtitles=subtitles,
            provider=provider,
            settings=settings,
            on_progress=prog,
            on_log=log,
        )
        db.update_job(job_id, subtitles=translated)
        log(f"双语字幕翻译完成，共 {len(translated)} 条")

        # Auto-translate Bilibili title/desc/tags if enabled and user didn't pre-fill custom Chinese title
        if settings.get("auto_translate_metadata", True) and (
            job.get("orig_title") or job.get("orig_description")
        ):
            try:
                meta = translate_metadata(
                    orig_title=job.get("orig_title") or job.get("original_filename") or "",
                    orig_desc=job.get("orig_description") or "",
                    provider=provider,
                    settings=settings,
                )
                updates: dict[str, Any] = {}
                if meta.get("title") and (
                    not job.get("bili_title") or job.get("bili_title") == job.get("orig_title")
                ):
                    updates["bili_title"] = meta["title"]
                if meta.get("desc") and not job.get("bili_desc"):
                    orig_ref = (
                        f"原视频：{job['source_url']}\n原作者：{job['orig_uploader']}\n\n"
                        if job.get("source_url")
                        else ""
                    )
                    updates["bili_desc"] = (orig_ref + meta["desc"])[:250]
                if meta.get("tags"):
                    updates["bili_tags"] = meta["tags"]
                if updates:
                    db.update_job(job_id, **updates)
                    log(f"已自动生成中文投稿信息：{updates.get('bili_title', '')}")
            except Exception as exc:
                log(f"自动翻译标题简介跳过（不影响字幕）: {exc}", level="WARN")

        # Export previewable SRT & ASS right away
        self._export_subtitles(job_id, job_dir, settings)

        # Step 4: Pause for human review OR auto-continue
        refreshed = db.get_job(job_id, include_subtitles=True)
        assert refreshed is not None
        if not refreshed.get("auto_encode"):
            db.update_job(
                job_id,
                status="review",
                progress=100.0,
                stage_label="双语字幕已就绪，请审校或点击压制",
            )
            log("任务已进入人工审校状态：你可以微调双语字幕和 B 站信息后一键压制/投稿")
            return

        # Auto-encode & optional auto-upload
        self._run_encode(refreshed, settings, job_dir, log, prog)
        refreshed = db.get_job(job_id, include_subtitles=True)
        assert refreshed is not None
        if refreshed.get("auto_upload"):
            self._run_upload(refreshed, settings, log, prog)
        else:
            db.update_job(
                job_id, status="done", progress=100.0, stage_label="压制完成（可下载或一键投稿）"
            )

    def _export_subtitles(
        self, job_id: str, job_dir: Path, settings: dict[str, Any]
    ) -> tuple[Path, Path]:
        job = db.get_job(job_id, include_subtitles=True)
        assert job is not None
        mode = job.get("subtitle_mode") or str(settings["subtitle_mode"])
        subs = job.get("subtitles") or []
        srt_path = export_bilingual_srt(subs, job_dir / "subtitles.srt", mode=mode)
        ass_path = export_bilingual_ass(
            subs,
            job_dir / "subtitles.ass",
            video_width=int(job.get("width") or 1920),
            video_height=int(job.get("height") or 1080),
            mode=mode,
            font_name=str(settings.get("subtitle_font_name") or "Noto Sans CJK SC"),
            zh_size=int(settings.get("subtitle_zh_size") or 52),
            orig_size=int(settings.get("subtitle_orig_size") or 34),
            margin_v=int(settings.get("subtitle_margin_v") or 42),
            bg_box=bool(settings.get("subtitle_bg_box", True)),
        )
        return srt_path, ass_path

    def _run_encode(
        self,
        job: dict[str, Any],
        settings: dict[str, Any],
        job_dir: Path,
        log: Any,
        prog: Any,
    ) -> None:
        job_id = job["id"]
        # Ensure Whisper memory is freed before FFmpeg starts
        whisper_manager.unload(on_log=log)
        db.update_job(job_id, status="encoding", progress=0.0, stage_label="正在生成双语 ASS 并启动 FFmpeg...")
        _, ass_path = self._export_subtitles(job_id, job_dir, settings)

        source_video = Path(job["source_video_path"])
        if not source_video.exists():
            raise RuntimeError("源视频不存在（可能已被清理），无法重新压制")
        output_video = job_dir / "output_bilingual.mp4"

        encode_hardsub_video(
            source_video=source_video,
            ass_path=ass_path,
            output_video=output_video,
            duration=float(job.get("duration") or 0.0),
            max_height=int(job.get("video_max_height") or settings["video_max_height"]),
            crf=int(job.get("video_crf") or settings["video_crf"]),
            preset=str(settings.get("video_preset") or "medium"),
            audio_bitrate=str(settings.get("audio_bitrate") or "192k"),
            threads=int(settings.get("ffmpeg_threads") or 3),
            on_progress=prog,
            on_log=log,
        )
        out_size = output_video.stat().st_size
        src_size = int(job.get("source_size_bytes") or 0)
        ratio = f"（体积变化 {out_size / src_size * 100:.0f}%）" if src_size > 0 else ""
        db.update_job(
            job_id,
            output_video_path=str(output_video),
            output_size_bytes=out_size,
        )
        log(f"双语压制完成: {out_size / (1024*1024):.1f} MB {ratio}")

    def _run_upload(
        self,
        job: dict[str, Any],
        settings: dict[str, Any],
        log: Any,
        prog: Any,
    ) -> None:
        job_id = job["id"]
        output_video = Path(job.get("output_video_path") or "")
        if not output_video.exists():
            raise RuntimeError("尚未生成压制成品视频，请先执行压制")

        db.update_job(job_id, status="uploading", progress=20.0, stage_label="正在投稿上传到 Bilibili...")
        cover_path = Path(job["cover_path"]) if job.get("cover_path") else None
        res = upload_video_to_bilibili(
            video_path=output_video,
            title=job.get("bili_title") or job.get("orig_title") or output_video.stem,
            desc=job.get("bili_desc") or "",
            tags=job.get("bili_tags") or str(settings["bili_default_tags"]),
            tid=int(job.get("bili_tid") or settings["bili_default_tid"]),
            copyright_type=int(job.get("bili_copyright") or settings["bili_default_copyright"]),
            source=job.get("bili_source") or job.get("source_url") or "",
            cover_path=cover_path,
            line=str(settings.get("bili_upload_line") or "txa"),
            limit=int(settings.get("bili_upload_limit") or 3),
            submit=str(settings.get("bili_submit_api") or "client"),
            on_progress=prog,
            on_log=log,
        )
        bvid = res.get("bvid", "")
        db.update_job(
            job_id,
            status="done",
            progress=100.0,
            stage_label=f"已投稿到 B 站 ({bvid})" if bvid else "已成功投稿到 B 站",
            bili_bvid=bvid,
            bili_aid=res.get("aid", ""),
        )
        log(f"B 站投稿成功！BV号: {bvid or '请在创作中心查看'}")

        if settings.get("auto_cleanup_source", False):
            src = Path(job.get("source_video_path") or "")
            if src.exists():
                src.unlink(missing_ok=True)
                log("已按设置自动清理原始下载视频以节省磁盘")


worker = PipelineWorker()
