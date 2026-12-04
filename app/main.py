"""FastAPI backend for SubForge Studio (Landing, Session+2FA Auth, and Media Studio)."""
from __future__ import annotations

import base64
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db
from .config import (
    AUTH_USER,
    BILIBILI_TIDS,
    JOBS_DIR,
    TRANSLATOR_PROVIDERS,
    YT_COOKIE_PATH,
    ensure_dirs,
)
from .services.auth import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    auth_required,
    check_rate_limit,
    clear_login_failures,
    create_pending_2fa_token,
    create_session_token,
    disable_2fa,
    enable_2fa,
    get_2fa_status,
    is_2fa_enabled,
    record_login_failure,
    regenerate_backup_codes,
    start_2fa_setup,
    verify_2fa_code,
    verify_password,
    verify_pending_2fa_token,
    verify_session_token,
)
from .services.bilibili import (
    get_login_status,
    logout_bilibili,
    poll_qr_login,
    save_uploaded_cookies,
    start_qr_login,
)
from .services.monitor import get_system_stats
from .services.subtitle_fmt import export_bilingual_ass, export_bilingual_srt
from .services.transcriber import whisper_manager
from .services.translator import test_translator
from .worker import worker

STATIC_DIR = Path(__file__).parent / "static"

_PUBLIC_PATHS = {
    "/",
    "/login",
    "/api/auth/me",
    "/api/auth/login",
    "/api/auth/verify-2fa",
    "/api/auth/logout",
}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    ensure_dirs()
    db.init_db()
    worker.start()
    yield
    worker.stop()
    whisper_manager.unload()


app = FastAPI(title="SubForge Studio — 双语字幕压制与 B 站投稿工作台", lifespan=lifespan)


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_https(request: Request) -> bool:
    proto = request.headers.get("x-forwarded-proto", "")
    return proto.lower() == "https" or request.url.scheme == "https"


def _authenticated_user(request: Request) -> str | None:
    if not auth_required():
        return AUTH_USER
    return verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))


@app.middleware("http")
async def session_auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in _PUBLIC_PATHS or path.startswith("/static/"):
        return await call_next(request)

    user = _authenticated_user(request)
    if not user:
        if path.startswith("/api/"):
            return JSONResponse(status_code=401, content={"detail": "请先登录 SubForge Studio"})
        return RedirectResponse(url=f"/login?next={path}", status_code=302)

    request.state.user = user
    return await call_next(request)


# ── Pydantic Request Models ──────────────────────────────────────────────────

class LoginRequest(BaseModel):
    username: str
    password: str


class Verify2FARequest(BaseModel):
    pending_token: str
    code: str


class Enable2FARequest(BaseModel):
    code: str


class Disable2FARequest(BaseModel):
    password: str
    code: str


class RegenBackupRequest(BaseModel):
    code: str


class YouTubeJobCreate(BaseModel):
    url: str
    auto_encode: bool = False
    auto_upload: bool = False
    translator_provider: str | None = None
    whisper_model: str | None = None
    source_lang: str = "auto"
    subtitle_mode: str | None = None
    video_crf: int | None = None
    video_max_height: int | None = None
    bili_tid: int | None = None
    bili_copyright: int | None = None
    bili_tags: str | None = None


class SubtitlesUpdate(BaseModel):
    subtitles: list[dict[str, Any]]
    subtitle_mode: str | None = None


class MetadataUpdate(BaseModel):
    bili_title: str | None = None
    bili_desc: str | None = None
    bili_tags: str | None = None
    bili_tid: int | None = None
    bili_copyright: int | None = None
    bili_source: str | None = None
    subtitle_mode: str | None = None
    video_crf: int | None = None
    video_max_height: int | None = None


class EncodeAction(BaseModel):
    auto_upload: bool = False


class RetranslateAction(BaseModel):
    translator_provider: str | None = None


class TestTranslatorReq(BaseModel):
    provider: str
    overrides: dict[str, Any] = {}


# ── Auth & TOTP 2FA Endpoints ────────────────────────────────────────────────

def _set_session_cookie(response: Response, request: Request, username: str) -> None:
    token = create_session_token(username)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
        path="/",
    )


@app.get("/api/auth/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    user = _authenticated_user(request)
    st = get_2fa_status()
    return {
        "authenticated": bool(user),
        "username": user or "",
        "totp_enabled": st["enabled"],
        "backup_codes_remaining": st["backup_codes_remaining"] if user else 0,
    }


@app.post("/api/auth/login")
def api_auth_login(req: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
    ip = _client_ip(request)
    if not check_rate_limit(ip):
        raise HTTPException(status_code=429, detail="失败次数过多，请 5 分钟后再试")

    if not verify_password(req.username, req.password):
        record_login_failure(ip)
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    if is_2fa_enabled():
        pending = create_pending_2fa_token(req.username.strip() or AUTH_USER)
        return {"status": "2fa_required", "pending_token": pending}

    clear_login_failures(ip)
    _set_session_cookie(response, request, req.username.strip() or AUTH_USER)
    return {"status": "ok", "redirect": "/studio"}


@app.post("/api/auth/verify-2fa")
def api_auth_verify_2fa(
    req: Verify2FARequest, request: Request, response: Response
) -> dict[str, Any]:
    ip = _client_ip(request)
    if not check_rate_limit(ip):
        raise HTTPException(status_code=429, detail="验证失败次数过多，请 5 分钟后再试")

    user = verify_pending_2fa_token(req.pending_token)
    if not user:
        raise HTTPException(status_code=401, detail="登录会话已过期，请返回重新输入账号密码")

    ok, method_or_err = verify_2fa_code(req.code, consume_backup=True)
    if not ok:
        record_login_failure(ip)
        raise HTTPException(status_code=401, detail=method_or_err)

    clear_login_failures(ip)
    _set_session_cookie(response, request, user)
    return {"status": "ok", "method": method_or_err, "redirect": "/studio"}


@app.post("/api/auth/logout")
def api_auth_logout(request: Request, response: Response) -> dict[str, Any]:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return {"ok": True}


@app.get("/api/auth/2fa/status")
def api_2fa_status() -> dict[str, Any]:
    return get_2fa_status()


@app.post("/api/auth/2fa/setup")
def api_2fa_setup(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "user", AUTH_USER)
    return start_2fa_setup(user)


@app.post("/api/auth/2fa/enable")
def api_2fa_enable(req: Enable2FARequest) -> dict[str, Any]:
    try:
        return enable_2fa(req.code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/auth/2fa/disable")
def api_2fa_disable(req: Disable2FARequest) -> dict[str, Any]:
    try:
        return disable_2fa(req.password, req.code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/auth/2fa/regenerate-backup")
def api_2fa_regenerate_backup(req: RegenBackupRequest) -> dict[str, Any]:
    try:
        return regenerate_backup_codes(req.code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ── System & Settings ────────────────────────────────────────────────────────

@app.get("/api/system/stats")
def api_system_stats() -> dict[str, Any]:
    stats = get_system_stats()
    stats["active_job_id"] = worker.active_job_id
    stats["yt_cookies_present"] = YT_COOKIE_PATH.exists() and YT_COOKIE_PATH.stat().st_size > 10
    stats["totp_enabled"] = is_2fa_enabled()
    return stats


@app.get("/api/meta/tids")
def api_meta_tids() -> list[dict[str, Any]]:
    return BILIBILI_TIDS


@app.get("/api/meta/translators")
def api_meta_translators() -> list[dict[str, Any]]:
    return TRANSLATOR_PROVIDERS


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    settings = db.get_settings()
    settings["yt_cookies_present"] = YT_COOKIE_PATH.exists() and YT_COOKIE_PATH.stat().st_size > 10
    return settings


@app.put("/api/settings")
def api_update_settings(payload: dict[str, Any]) -> dict[str, Any]:
    updated = db.update_settings(payload)
    updated["yt_cookies_present"] = YT_COOKIE_PATH.exists() and YT_COOKIE_PATH.stat().st_size > 10
    return updated


@app.post("/api/settings/test-translator")
def api_test_translator(req: TestTranslatorReq) -> dict[str, Any]:
    merged = db.get_settings()
    merged.update({k: v for k, v in req.overrides.items() if v is not None})
    try:
        return test_translator(req.provider, merged)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/settings/youtube-cookies")
async def api_upload_yt_cookies(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    if len(content) < 10:
        raise HTTPException(status_code=400, detail="cookies.txt 文件内容为空")
    YT_COOKIE_PATH.parent.mkdir(parents=True, exist_ok=True)
    YT_COOKIE_PATH.write_bytes(content)
    return {"ok": True, "size": len(content)}


@app.delete("/api/settings/youtube-cookies")
def api_delete_yt_cookies() -> dict[str, Any]:
    YT_COOKIE_PATH.unlink(missing_ok=True)
    return {"ok": True}


@app.post("/api/system/unload-whisper")
def api_unload_whisper() -> dict[str, Any]:
    whisper_manager.unload()
    return {"ok": True}


# ── Bilibili Auth ────────────────────────────────────────────────────────────

@app.get("/api/bilibili/status")
def api_bili_status() -> dict[str, Any]:
    return get_login_status()


@app.post("/api/bilibili/qr/start")
def api_bili_qr_start() -> dict[str, Any]:
    try:
        return start_qr_login()
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/bilibili/qr/poll/{auth_code}")
def api_bili_qr_poll(auth_code: str) -> dict[str, Any]:
    try:
        return poll_qr_login(auth_code)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/bilibili/cookies/upload")
async def api_bili_cookies_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    content = await file.read()
    try:
        return save_uploaded_cookies(content)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"无效的 cookies.json: {exc}")


@app.delete("/api/bilibili/logout")
def api_bili_logout() -> dict[str, Any]:
    logout_bilibili()
    return {"ok": True}


# ── Jobs CRUD & Actions ──────────────────────────────────────────────────────

@app.get("/api/jobs")
def api_list_jobs() -> list[dict[str, Any]]:
    return db.list_jobs()


@app.post("/api/jobs/youtube")
def api_create_youtube_job(req: YouTubeJobCreate) -> dict[str, Any]:
    url = req.url.strip()
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="请输入合法的 YouTube / 视频链接")
    job = db.create_job(
        {
            "source_type": "youtube",
            "source_url": url,
            "auto_encode": req.auto_encode or req.auto_upload,
            "auto_upload": req.auto_upload,
            "translator_provider": req.translator_provider,
            "whisper_model": req.whisper_model,
            "source_lang": req.source_lang,
            "subtitle_mode": req.subtitle_mode,
            "video_crf": req.video_crf,
            "video_max_height": req.video_max_height,
            "bili_tid": req.bili_tid,
            "bili_copyright": req.bili_copyright,
            "bili_tags": req.bili_tags,
            "bili_source": url,
        }
    )
    db.add_log(job["id"], f"创建 YouTube 任务: {url}")
    worker.notify()
    return job


@app.post("/api/jobs/upload")
async def api_create_upload_job(
    video: UploadFile = File(...),
    cover: UploadFile | None = File(None),
    subtitle: UploadFile | None = File(None),
    title: str = Form(""),
    source_url: str = Form(""),
    auto_encode: bool = Form(False),
    auto_upload: bool = Form(False),
    translator_provider: str = Form(""),
    whisper_model: str = Form(""),
    source_lang: str = Form("auto"),
    subtitle_mode: str = Form(""),
    video_crf: int = Form(23),
    video_max_height: int = Form(1080),
    bili_tid: int = Form(231),
    bili_copyright: int = Form(2),
    bili_tags: str = Form(""),
) -> dict[str, Any]:
    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    orig_name = Path(video.filename or "upload.mp4").name
    ext = Path(orig_name).suffix.lower()
    if ext not in {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".avi", ".flv"}:
        ext = ".mp4"
    video_dest = job_dir / f"source{ext}"

    total_bytes = 0
    with video_dest.open("wb") as f:
        while True:
            chunk = await video.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
            total_bytes += len(chunk)

    cover_path = ""
    if cover and cover.filename:
        c_ext = Path(cover.filename).suffix.lower()
        if c_ext not in {".jpg", ".jpeg", ".png", ".webp"}:
            c_ext = ".jpg"
        c_dest = job_dir / f"cover{c_ext}"
        c_dest.write_bytes(await cover.read())
        cover_path = str(c_dest)

    if subtitle and subtitle.filename:
        s_ext = Path(subtitle.filename).suffix.lower()
        if s_ext not in {".srt", ".vtt"}:
            s_ext = ".srt"
        (job_dir / f"uploaded_sub{s_ext}").write_bytes(await subtitle.read())

    base_title = title.strip() or Path(orig_name).stem
    job = db.create_job(
        {
            "id": job_id,
            "source_type": "upload",
            "source_url": source_url.strip(),
            "original_filename": orig_name,
            "orig_title": base_title,
            "bili_title": title.strip()[:80] if title.strip() else "",
            "bili_source": source_url.strip(),
            "source_video_path": str(video_dest),
            "cover_path": cover_path,
            "source_size_bytes": total_bytes,
            "auto_encode": auto_encode or auto_upload,
            "auto_upload": auto_upload,
            "translator_provider": translator_provider or None,
            "whisper_model": whisper_model or None,
            "source_lang": source_lang,
            "subtitle_mode": subtitle_mode or None,
            "video_crf": video_crf,
            "video_max_height": video_max_height,
            "bili_tid": bili_tid,
            "bili_copyright": bili_copyright,
            "bili_tags": bili_tags or None,
        }
    )
    db.add_log(job_id, f"收到本地上传视频: {orig_name} ({total_bytes / (1024*1024):.1f} MB)")
    worker.notify()
    return job


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=True)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    job["logs"] = db.get_logs(job_id, limit=200)
    job["has_output"] = bool(job.get("output_video_path") and Path(job["output_video_path"]).exists())
    job["has_source"] = bool(job.get("source_video_path") and Path(job["source_video_path"]).exists())
    job["has_cover"] = bool(job.get("cover_path") and Path(job["cover_path"]).exists())
    return job


@app.put("/api/jobs/{job_id}/subtitles")
def api_update_subtitles(job_id: str, req: SubtitlesUpdate) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    cleaned = []
    for i, item in enumerate(req.subtitles, start=1):
        cleaned.append(
            {
                "index": i,
                "start": round(float(item.get("start", 0.0)), 3),
                "end": round(float(item.get("end", 0.0)), 3),
                "orig": str(item.get("orig") or "").strip(),
                "zh": str(item.get("zh") or "").strip(),
            }
        )
    updates: dict[str, Any] = {"subtitles": cleaned}
    if req.subtitle_mode:
        updates["subtitle_mode"] = req.subtitle_mode
    db.update_job(job_id, **updates)

    settings = db.get_settings()
    job_dir = JOBS_DIR / job_id
    mode = req.subtitle_mode or job.get("subtitle_mode") or str(settings["subtitle_mode"])
    export_bilingual_srt(cleaned, job_dir / "subtitles.srt", mode=mode)
    export_bilingual_ass(
        cleaned,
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
    db.add_log(job_id, f"已保存人工编辑的字幕（共 {len(cleaned)} 条）")
    return {"ok": True, "count": len(cleaned)}


@app.put("/api/jobs/{job_id}/metadata")
def api_update_metadata(job_id: str, req: MetadataUpdate) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    if updates:
        db.update_job(job_id, **updates)
        db.add_log(job_id, "已更新 B 站投稿元数据与压制参数")
    return db.get_job(job_id, include_subtitles=False) or {}


@app.post("/api/jobs/{job_id}/cover")
async def api_update_cover(job_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    ext = Path(file.filename or "cover.jpg").suffix.lower()
    if ext not in {".jpg", ".jpeg", ".png", ".webp"}:
        ext = ".jpg"
    dest = job_dir / f"custom_cover{ext}"
    dest.write_bytes(await file.read())
    db.update_job(job_id, cover_path=str(dest))
    db.add_log(job_id, f"已更换自定义封面: {dest.name}")
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retranslate")
def api_retranslate(job_id: str, req: RetranslateAction) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=True)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if worker.active_job_id == job_id:
        raise HTTPException(status_code=409, detail="任务正在运行中，请稍候")
    updates: dict[str, Any] = {
        "status": "queued",
        "auto_encode": 0,
        "auto_upload": 0,
        "error_message": "",
        "progress": 0.0,
        "stage_label": "排队重新翻译中...",
    }
    if req.translator_provider:
        updates["translator_provider"] = req.translator_provider
    db.update_job(job_id, **updates)
    db.add_log(job_id, f"已触发重新翻译 (引擎: {req.translator_provider or job['translator_provider']})")
    worker.notify()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/encode")
def api_trigger_encode(job_id: str, req: EncodeAction) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if worker.active_job_id == job_id:
        raise HTTPException(status_code=409, detail="任务正在运行中，请稍候")
    db.update_job(
        job_id,
        status="queued_encode",
        auto_upload=int(req.auto_upload),
        error_message="",
        progress=0.0,
        stage_label="排队等待双语压制...",
    )
    db.add_log(job_id, "已加入压制队列" + ("（压制完成后自动投稿 B 站）" if req.auto_upload else ""))
    worker.notify()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/upload-bili")
def api_trigger_bili_upload(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if worker.active_job_id == job_id:
        raise HTTPException(status_code=409, detail="任务正在运行中，请稍候")
    if not job.get("output_video_path") or not Path(job["output_video_path"]).exists():
        raise HTTPException(status_code=400, detail="请先压制生成成品视频后再投稿")
    db.update_job(
        job_id,
        status="queued_upload",
        error_message="",
        progress=0.0,
        stage_label="排队等待投稿 B 站...",
    )
    db.add_log(job_id, "已加入 B 站投稿队列")
    worker.notify()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/retry")
def api_retry_job(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    if worker.active_job_id == job_id:
        raise HTTPException(status_code=409, detail="任务正在运行中")
    db.update_job(
        job_id,
        status="queued",
        error_message="",
        progress=0.0,
        stage_label="已重新排队...",
    )
    db.add_log(job_id, "用户触发任务重试")
    worker.notify()
    return {"ok": True}


@app.post("/api/jobs/{job_id}/cleanup-source")
def api_cleanup_source(job_id: str) -> dict[str, Any]:
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    src = Path(job.get("source_video_path") or "")
    freed = 0
    if src.exists():
        freed = src.stat().st_size
        src.unlink(missing_ok=True)
    db.update_job(job_id, source_size_bytes=0)
    db.add_log(job_id, f"已清理原视频文件，释放 {freed / (1024*1024):.1f} MB")
    return {"ok": True, "freed_mb": round(freed / (1024 * 1024), 1)}


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: str) -> dict[str, Any]:
    if worker.active_job_id == job_id:
        raise HTTPException(status_code=409, detail="任务正在运行中，无法删除")
    db.delete_job(job_id)
    job_dir = JOBS_DIR / job_id
    if job_dir.exists():
        shutil.rmtree(job_dir, ignore_errors=True)
    return {"ok": True}


@app.get("/api/jobs/{job_id}/media/{kind}")
def api_job_media(job_id: str, kind: str):
    job = db.get_job(job_id, include_subtitles=False)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    job_dir = JOBS_DIR / job_id
    if kind == "cover":
        p = Path(job.get("cover_path") or "")
        if not p.exists():
            raise HTTPException(status_code=404, detail="无封面文件")
        return FileResponse(p)
    if kind == "output":
        p = Path(job.get("output_video_path") or "")
        if not p.exists():
            raise HTTPException(status_code=404, detail="尚无压制成品")
        return FileResponse(p, filename=f"{job_id}_bilingual.mp4", media_type="video/mp4")
    if kind == "source":
        p = Path(job.get("source_video_path") or "")
        if not p.exists():
            raise HTTPException(status_code=404, detail="原视频不存在")
        return FileResponse(p, filename=p.name)
    if kind == "srt":
        p = job_dir / "subtitles.srt"
        if not p.exists():
            raise HTTPException(status_code=404, detail="尚无 SRT 字幕")
        return FileResponse(p, filename=f"{job_id}_bilingual.srt", media_type="text/plain; charset=utf-8")
    if kind == "ass":
        p = job_dir / "subtitles.ass"
        if not p.exists():
            raise HTTPException(status_code=404, detail="尚无 ASS 字幕")
        return FileResponse(p, filename=f"{job_id}_bilingual.ass", media_type="text/plain; charset=utf-8")
    raise HTTPException(status_code=400, detail="未知媒体类型")


# ── Static Frontend & Page Routes ────────────────────────────────────────────

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_landing():
    return FileResponse(STATIC_DIR / "landing.html")


@app.get("/login")
def serve_login(request: Request):
    if _authenticated_user(request):
        return RedirectResponse(url="/studio", status_code=302)
    return FileResponse(STATIC_DIR / "login.html")


@app.get("/studio")
def serve_studio():
    return FileResponse(STATIC_DIR / "index.html")
