"""Bilibili TV QR code login (biliup-rs compatible cookies.json) and video upload."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable

import httpx
import psutil
import qrcode

from ..config import BILI_COOKIE_PATH

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

# Standard Bilibili TV client credentials used by biliup-rs
_TV_APPKEY = "4409e2ce8ffd12b8"
_TV_APPSEC = "59b43e04ad6965f34319062b478f83dd"
_TV_AUTH_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/auth_code"
_TV_POLL_URL = "https://passport.bilibili.com/x/passport-tv-login/qrcode/poll"
_NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def _sign_tv_params(params: dict[str, Any]) -> dict[str, Any]:
    signed = {k: str(v) for k, v in params.items()}
    signed["appkey"] = _TV_APPKEY
    signed["ts"] = str(int(time.time()))
    query = urllib.parse.urlencode(sorted(signed.items()))
    signed["sign"] = hashlib.md5((query + _TV_APPSEC).encode("utf-8")).hexdigest()
    return signed


def _qr_to_data_uri(url: str) -> str:
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def start_qr_login() -> dict[str, Any]:
    """Request a Bilibili TV QR code login session."""
    params = _sign_tv_params({"local_id": "0"})
    with httpx.Client(timeout=20.0, headers={"User-Agent": _UA}) as client:
        resp = client.post(_TV_AUTH_URL, data=params)
    data = resp.json()
    if data.get("code") != 0:
        raise RuntimeError(f"获取 B 站登录二维码失败: {data.get('message') or data}")
    payload = data["data"]
    return {
        "auth_code": payload["auth_code"],
        "url": payload["url"],
        "qr_image": _qr_to_data_uri(payload["url"]),
    }


def poll_qr_login(auth_code: str) -> dict[str, Any]:
    """Poll Bilibili TV QR scan status and save biliup-rs native cookies.json on success."""
    params = _sign_tv_params({"auth_code": auth_code, "local_id": "0"})
    with httpx.Client(timeout=20.0, headers={"User-Agent": _UA}) as client:
        resp = client.post(_TV_POLL_URL, data=params)
    data = resp.json()
    code = data.get("code")
    if code == 86039:
        return {"status": "waiting", "message": "等待手机 B 站 App 扫码确认..."}
    if code == 86090:
        return {"status": "scanned", "message": "已扫码，请在手机上点击确认登录..."}
    if code == 86038:
        return {"status": "expired", "message": "二维码已过期，请重新生成"}
    if code != 0:
        return {"status": "error", "message": f"登录失败 (code={code}): {data.get('message', '')}"}

    # Save exact biliup-rs LoginInfo schema
    login_data = data["data"]
    login_data.setdefault("platform", "BiliTV")
    BILI_COOKIE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BILI_COOKIE_PATH.write_text(
        json.dumps(login_data, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    info = get_login_status()
    return {
        "status": "success",
        "message": f"登录成功！欢迎 {info.get('uname') or 'B站用户'}",
        "account": info,
    }


def _extract_web_cookies(raw: dict[str, Any]) -> dict[str, str]:
    cookies: dict[str, str] = {}
    # Native biliup-rs format: cookie_info.cookies = [{name, value}, ...]
    cookie_list = raw.get("cookie_info", {}).get("cookies", [])
    if isinstance(cookie_list, list):
        for item in cookie_list:
            if isinstance(item, dict) and item.get("name") and item.get("value"):
                cookies[str(item["name"])] = str(item["value"])
    # Fallback flat string format
    if not cookies and isinstance(raw.get("cookie"), str):
        for pair in raw["cookie"].split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                cookies[k.strip()] = v.strip()
    return cookies


def get_login_status() -> dict[str, Any]:
    """Verify saved Bilibili cookies and return account info."""
    biliup_bin = shutil.which("biliup")
    if not BILI_COOKIE_PATH.exists():
        return {"logged_in": False, "biliup_installed": bool(biliup_bin)}

    try:
        raw = json.loads(BILI_COOKIE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {"logged_in": False, "biliup_installed": bool(biliup_bin), "error": "cookies.json 损坏"}

    cookies = _extract_web_cookies(raw)
    if not cookies.get("SESSDATA"):
        return {
            "logged_in": False,
            "biliup_installed": bool(biliup_bin),
            "error": "cookies.json 中缺少 SESSDATA",
        }

    try:
        with httpx.Client(timeout=15.0, headers={"User-Agent": _UA}, cookies=cookies) as client:
            resp = client.get(_NAV_URL)
        nav = resp.json()
        if nav.get("code") == 0 and nav.get("data", {}).get("isLogin"):
            d = nav["data"]
            return {
                "logged_in": True,
                "biliup_installed": bool(biliup_bin),
                "mid": d.get("mid"),
                "uname": d.get("uname"),
                "face": d.get("face"),
                "level": d.get("level_info", {}).get("current_level"),
            }
        return {
            "logged_in": False,
            "biliup_installed": bool(biliup_bin),
            "error": "登录凭据已失效，请重新扫码",
        }
    except Exception as exc:
        return {
            "logged_in": True,  # File exists; network check temporarily failed
            "biliup_installed": bool(biliup_bin),
            "uname": f"UID {raw.get('token_info', {}).get('mid', '未知')}",
            "warning": f"无法联网校验状态: {exc}",
        }


def save_uploaded_cookies(content: bytes) -> dict[str, Any]:
    parsed = json.loads(content.decode("utf-8"))
    if not isinstance(parsed, dict):
        raise ValueError("cookies.json 必须是合法的 JSON 对象")
    BILI_COOKIE_PATH.parent.mkdir(parents=True, exist_ok=True)
    BILI_COOKIE_PATH.write_bytes(content)
    return get_login_status()


def logout_bilibili() -> None:
    if BILI_COOKIE_PATH.exists():
        BILI_COOKIE_PATH.unlink()


def upload_video_to_bilibili(
    video_path: Path,
    title: str,
    desc: str,
    tags: str,
    tid: int = 231,
    copyright_type: int = 2,
    source: str = "",
    cover_path: Path | None = None,
    line: str = "txa",
    limit: int = 3,
    submit: str = "client",
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> dict[str, str]:
    """Upload video using biliup-rs CLI with live throughput tracking and clean logs."""
    biliup_bin = shutil.which("biliup")
    if not biliup_bin:
        raise RuntimeError("未检测到 biliup 可执行文件，请检查容器镜像安装")
    if not BILI_COOKIE_PATH.exists():
        raise RuntimeError("尚未登录 B 站，请先在网页「B 站账号」处扫码登录")

    clean_title = (title or video_path.stem).strip()[:80]
    clean_tags = ",".join(
        t.strip()[:20] for t in re.split(r"[,，\s]+", tags or "") if t.strip()
    ) or "中英双语,熟肉"
    clean_desc = (desc or "").strip()[:250]
    clean_source = (source or "").strip()
    if copyright_type == 2 and not clean_source:
        clean_source = "https://www.youtube.com"

    cmd = [
        biliup_bin,
        "-u",
        str(BILI_COOKIE_PATH),
        "upload",
        "--title",
        clean_title,
        "--desc",
        clean_desc,
        "--tag",
        clean_tags,
        "--tid",
        str(tid),
        "--copyright",
        str(copyright_type),
        "--limit",
        str(max(1, min(6, limit))),
        "--submit",
        submit or "client",
    ]
    if line and line.strip() and line.strip().lower() != "auto":
        cmd += ["--line", line.strip()]
    if copyright_type == 2 and clean_source:
        cmd += ["--source", clean_source[:200]]
    if cover_path and cover_path.exists():
        cmd += ["--cover", str(cover_path)]

    cmd.append(str(video_path))
    total_bytes = max(1, video_path.stat().st_size)
    total_mb = total_bytes / (1024 * 1024)

    if on_log:
        on_log(
            f"调用 biliup 开始上传投稿：《{clean_title}》({total_mb:.1f} MB, 分区={tid}, 线路={line or 'auto'})"
        )

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )

    # Track real-time outbound upload bytes so UI progress bar & speed stay live
    stop_mon = threading.Event()
    start_sent = psutil.net_io_counters().bytes_sent

    def _monitor_upload() -> None:
        prev_sent = start_sent
        prev_ts = time.time()
        last_log_ts = prev_ts
        while not stop_mon.wait(timeout=3.0):
            now = time.time()
            cur_sent = psutil.net_io_counters().bytes_sent
            delta = max(0, cur_sent - prev_sent)
            sent_total = max(0, cur_sent - start_sent)
            speed_kb = (delta / max(0.1, now - prev_ts)) / 1024.0
            speed_str = f"{speed_kb / 1024:.2f} MB/s" if speed_kb >= 1024 else f"{speed_kb:.0f} KB/s"
            pct = min(96.0, 5.0 + (sent_total / total_bytes) * 90.0)
            sent_mb = min(total_mb, sent_total / (1024 * 1024))
            msg = f"正在上传 B 站 ({line}): 约 {sent_mb:.1f}/{total_mb:.1f} MB ({pct:.0f}% · {speed_str})"
            if on_progress:
                on_progress(pct, msg)
            if on_log and (now - last_log_ts >= 10.0):
                last_log_ts = now
                on_log(msg)
            prev_sent = cur_sent
            prev_ts = now

    mon_thread = threading.Thread(target=_monitor_upload, daemon=True)
    mon_thread.start()

    lines: list[str] = []
    try:
        assert proc.stdout is not None
        for line_out in proc.stdout:
            text = _ANSI_RE.sub("", line_out).strip()
            if text:
                lines.append(text)
                if on_log and not text.startswith("\r"):
                    on_log(f"[biliup] {text[:240]}")
        ret = proc.wait()
    finally:
        stop_mon.set()
        mon_thread.join(timeout=1.0)

    full_output = "\n".join(lines)
    if ret != 0:
        raise RuntimeError(f"biliup 投稿失败 (code={ret}): {full_output[-400:]}")

    bvid_match = re.search(r"\b(BV[0-9A-Za-z]{10})\b", full_output)
    aid_match = re.search(r'"aid"\s*:\s*(\d+)', full_output)
    return {
        "bvid": bvid_match.group(1) if bvid_match else "",
        "aid": aid_match.group(1) if aid_match else "",
        "raw_output": full_output[-1000:],
    }
