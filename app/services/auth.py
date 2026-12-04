"""Session cookie authentication, login rate-limiting, and RFC 6238 TOTP 2FA."""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import os
import secrets
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import pyotp
import qrcode

from ..config import AUTH_PASS, AUTH_USER, COOKIES_DIR, DATA_DIR

SESSION_COOKIE_NAME = "subforge_session"
SESSION_TTL_SECONDS = 7 * 24 * 3600  # 7 days
PENDING_2FA_TTL_SECONDS = 300  # 5 minutes
TOTP_ISSUER = "SubForge Studio"

_SECRET_FILE = COOKIES_DIR / "session_secret.key"
_TOTP_FILE = COOKIES_DIR / "auth_2fa.json"
_LOCK = threading.RLock()

# In-memory sliding-window brute-force limiter: ip -> list[timestamp]
_FAILED_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_MAX_FAILS = 10
_FAIL_WINDOW_SEC = 300


def _get_signing_key() -> bytes:
    with _LOCK:
        COOKIES_DIR.mkdir(parents=True, exist_ok=True)
        if _SECRET_FILE.exists():
            raw = _SECRET_FILE.read_text(encoding="utf-8").strip()
            if len(raw) >= 32:
                return raw.encode("utf-8")
        key = secrets.token_hex(32)
        _SECRET_FILE.write_text(key, encoding="utf-8")
        try:
            os.chmod(_SECRET_FILE, 0o600)
        except Exception:
            pass
        return key.encode("utf-8")


def _sign_token(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii")
    sig = hmac.new(_get_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{b64}.{sig}"


def _verify_token(token: str) -> dict[str, Any] | None:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    expected = hmac.new(_get_signing_key(), b64.encode("ascii"), hashlib.sha256).hexdigest()
    if not secrets.compare_digest(sig, expected):
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(b64.encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if float(payload.get("exp", 0)) < time.time():
        return None
    return payload


def _load_2fa_state() -> dict[str, Any]:
    with _LOCK:
        if not _TOTP_FILE.exists():
            return {"enabled": False, "secret": "", "pending_secret": "", "backup_hashes": []}
        try:
            data = json.loads(_TOTP_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("enabled", False)
                data.setdefault("secret", "")
                data.setdefault("pending_secret", "")
                data.setdefault("backup_hashes", [])
                return data
        except Exception:
            pass
        return {"enabled": False, "secret": "", "pending_secret": "", "backup_hashes": []}


def _save_2fa_state(state: dict[str, Any]) -> None:
    with _LOCK:
        COOKIES_DIR.mkdir(parents=True, exist_ok=True)
        _TOTP_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        try:
            os.chmod(_TOTP_FILE, 0o600)
        except Exception:
            pass


def _hash_backup_code(code: str, salt: str) -> str:
    norm = code.upper().replace("-", "").replace(" ", "").strip()
    return hashlib.sha256(f"{salt}:{norm}".encode("utf-8")).hexdigest()


def _generate_backup_codes() -> tuple[list[str], list[dict[str, str]]]:
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    plain_codes: list[str] = []
    hashed_entries: list[dict[str, str]] = []
    for _ in range(8):
        p1 = "".join(secrets.choice(alphabet) for _ in range(4))
        p2 = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"{p1}-{p2}"
        salt = secrets.token_hex(8)
        plain_codes.append(code)
        hashed_entries.append({"salt": salt, "hash": _hash_backup_code(code, salt)})
    return plain_codes, hashed_entries


def _qr_data_uri(uri: str) -> str:
    img = qrcode.make(uri)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ── Rate Limiting ────────────────────────────────────────────────────────────

def check_rate_limit(client_ip: str) -> bool:
    """Return True if request is allowed, False if locked out."""
    now = time.time()
    with _LOCK:
        recent = [t for t in _FAILED_ATTEMPTS[client_ip] if now - t < _FAIL_WINDOW_SEC]
        _FAILED_ATTEMPTS[client_ip] = recent
        return len(recent) < _MAX_FAILS


def record_login_failure(client_ip: str) -> None:
    with _LOCK:
        _FAILED_ATTEMPTS[client_ip].append(time.time())


def clear_login_failures(client_ip: str) -> None:
    with _LOCK:
        _FAILED_ATTEMPTS.pop(client_ip, None)


# ── Password & Session Management ────────────────────────────────────────────

def auth_required() -> bool:
    return bool(AUTH_PASS)


def verify_password(username: str, password: str) -> bool:
    if not AUTH_PASS:
        return True
    return secrets.compare_digest(username.strip(), AUTH_USER) and secrets.compare_digest(
        password, AUTH_PASS
    )


def create_session_token(username: str) -> str:
    return _sign_token(
        {
            "typ": "session",
            "sub": username,
            "iat": int(time.time()),
            "exp": int(time.time()) + SESSION_TTL_SECONDS,
            "jti": secrets.token_hex(8),
        }
    )


def verify_session_token(token: str | None) -> str | None:
    if not token:
        return None
    payload = _verify_token(token)
    if not payload or payload.get("typ") != "session":
        return None
    return str(payload.get("sub") or "")


def create_pending_2fa_token(username: str) -> str:
    return _sign_token(
        {
            "typ": "pending_2fa",
            "sub": username,
            "iat": int(time.time()),
            "exp": int(time.time()) + PENDING_2FA_TTL_SECONDS,
            "jti": secrets.token_hex(8),
        }
    )


def verify_pending_2fa_token(token: str | None) -> str | None:
    if not token:
        return None
    payload = _verify_token(token)
    if not payload or payload.get("typ") != "pending_2fa":
        return None
    return str(payload.get("sub") or "")


# ── TOTP 2FA Lifecycle ───────────────────────────────────────────────────────

def get_2fa_status() -> dict[str, Any]:
    st = _load_2fa_state()
    return {
        "enabled": bool(st.get("enabled") and st.get("secret")),
        "backup_codes_remaining": len(st.get("backup_hashes") or []),
    }


def is_2fa_enabled() -> bool:
    st = _load_2fa_state()
    return bool(st.get("enabled") and st.get("secret"))


def start_2fa_setup(username: str = AUTH_USER) -> dict[str, Any]:
    secret = pyotp.random_base32()
    st = _load_2fa_state()
    st["pending_secret"] = secret
    _save_2fa_state(st)

    totp = pyotp.TOTP(secret)
    uri = totp.provisioning_uri(name=username, issuer_name=TOTP_ISSUER)
    # Format secret in 4-char groups for easy manual entry
    formatted = " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))
    return {
        "secret": secret,
        "secret_formatted": formatted,
        "otpauth_uri": uri,
        "qr_image": _qr_data_uri(uri),
        "issuer": TOTP_ISSUER,
        "account": username,
    }


def verify_2fa_code(code: str, consume_backup: bool = True) -> tuple[bool, str]:
    """Verify either a 6-digit TOTP code or an 8-char recovery backup code."""
    clean = (code or "").strip().replace(" ", "")
    if not clean:
        return False, "请输入验证码"

    st = _load_2fa_state()
    if not st.get("enabled") or not st.get("secret"):
        return False, "当前未启用 2FA"

    # 1. Check 6-digit TOTP code (allowing ±30s clock drift via valid_window=1)
    digits = clean.replace("-", "")
    if digits.isdigit() and len(digits) == 6:
        totp = pyotp.TOTP(st["secret"])
        if totp.verify(digits, valid_window=1):
            return True, "totp"

    # 2. Check one-time recovery backup codes
    hashes = list(st.get("backup_hashes") or [])
    for idx, entry in enumerate(hashes):
        salt = entry.get("salt", "")
        expected_hash = entry.get("hash", "")
        if salt and expected_hash and secrets.compare_digest(
            _hash_backup_code(clean, salt), expected_hash
        ):
            if consume_backup:
                hashes.pop(idx)
                st["backup_hashes"] = hashes
                _save_2fa_state(st)
            return True, "backup"

    return False, "动态验证码或恢复备用码无效，请核对设备时间后重试"


def enable_2fa(code: str) -> dict[str, Any]:
    digits = (code or "").strip().replace(" ", "").replace("-", "")
    st = _load_2fa_state()
    pending = st.get("pending_secret") or ""
    if not pending:
        raise ValueError("请先点击「生成绑定二维码」初始化 2FA 密钥")

    totp = pyotp.TOTP(pending)
    if not (digits.isdigit() and len(digits) == 6 and totp.verify(digits, valid_window=1)):
        raise ValueError("6 位验证码校验失败，请确认身份验证器时间同步并重新输入")

    plain_codes, hashed_entries = _generate_backup_codes()
    st["enabled"] = True
    st["secret"] = pending
    st["pending_secret"] = ""
    st["backup_hashes"] = hashed_entries
    _save_2fa_state(st)
    return {
        "enabled": True,
        "backup_codes": plain_codes,
        "backup_codes_remaining": len(plain_codes),
    }


def disable_2fa(password: str, code: str) -> dict[str, Any]:
    if not verify_password(AUTH_USER, password):
        raise ValueError("管理员密码错误")
    ok, msg = verify_2fa_code(code, consume_backup=True)
    if not ok:
        raise ValueError(msg)
    _save_2fa_state({"enabled": False, "secret": "", "pending_secret": "", "backup_hashes": []})
    return {"enabled": False, "backup_codes_remaining": 0}


def regenerate_backup_codes(code: str) -> dict[str, Any]:
    ok, msg = verify_2fa_code(code, consume_backup=False)
    if not ok:
        raise ValueError(msg)
    st = _load_2fa_state()
    plain_codes, hashed_entries = _generate_backup_codes()
    st["backup_hashes"] = hashed_entries
    _save_2fa_state(st)
    return {
        "backup_codes": plain_codes,
        "backup_codes_remaining": len(plain_codes),
    }
