"""Multi-provider translation service: SiliconFlow, DeepL, OpenAI, DeepSeek, Gemini, Claude, OpenRouter, DashScope, Zhipu, and Custom API."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

import httpx

from ..config import TRANSLATOR_PROVIDERS

_PROVIDER_MAP: dict[str, dict[str, Any]] = {str(p["id"]): p for p in TRANSLATOR_PROVIDERS}


def list_providers() -> list[dict[str, Any]]:
    return TRANSLATOR_PROVIDERS


def _resolve_deepl_url(api_key: str, custom_endpoint: str = "") -> str:
    if custom_endpoint and custom_endpoint.strip():
        return custom_endpoint.strip()
    if api_key.strip().endswith(":fx"):
        return "https://api-free.deepl.com/v2/translate"
    return "https://api.deepl.com/v2/translate"


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        obj = json.loads(text)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if m:
        obj = json.loads(m.group(0))
        if isinstance(obj, dict):
            return obj
    raise ValueError("模型返回内容无法解析为合法 JSON 对象")


def _parse_custom_headers(raw_json: str) -> dict[str, str]:
    if not raw_json or not raw_json.strip():
        return {}
    try:
        obj = json.loads(raw_json)
        if not isinstance(obj, dict):
            raise ValueError("自定义请求头必须是 JSON 对象")
        return {str(k): str(v) for k, v in obj.items() if str(k).strip()}
    except Exception as exc:
        raise RuntimeError(f"自定义请求头 JSON 格式无效: {exc}")


# ── Transport Implementations ────────────────────────────────────────────────

def _translate_batch_deepl(
    texts: list[str],
    api_key: str,
    endpoint: str = "",
    target_lang: str = "ZH",
) -> list[str]:
    url = _resolve_deepl_url(api_key, endpoint)
    headers = {
        "Authorization": f"DeepL-Auth-Key {api_key.strip()}",
        "Content-Type": "application/json",
    }
    payload = {
        "text": texts,
        "target_lang": (target_lang or "ZH").upper(),
    }
    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=60.0) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 429:
                time.sleep(2.5 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"DeepL HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            translations = [t.get("text", "").strip() for t in data.get("translations", [])]
            if len(translations) != len(texts):
                raise RuntimeError(
                    f"DeepL 返回条数不匹配: 期望 {len(texts)}，实际 {len(translations)}"
                )
            return translations
        except Exception as exc:
            last_err = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"DeepL 翻译失败: {last_err}")


def _openai_compatible_chat(
    messages: list[dict[str, str]],
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = False,
    extra_headers: dict[str, str] | None = None,
    temperature: float = 0.2,
    provider_label: str = "OpenAI-Compatible",
) -> str:
    clean_base = base_url.strip().rstrip("/")
    if not clean_base:
        raise RuntimeError(f"{provider_label} 尚未配置 Base URL")
    url = clean_base if clean_base.endswith("/chat/completions") else f"{clean_base}/chat/completions"

    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    if extra_headers:
        headers.update(extra_headers)

    payload: dict[str, Any] = {
        "model": model.strip(),
        "messages": messages,
        "temperature": temperature,
    }
    if expect_json:
        payload["response_format"] = {"type": "json_object"}

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 429:
                time.sleep(3.0 * (attempt + 1))
                continue
            # Graceful fallback for models/relays that reject response_format or temperature
            if resp.status_code == 400 and expect_json and "response_format" in payload:
                payload.pop("response_format", None)
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"{provider_label} HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            return data["choices"][0]["message"]["content"]
        except Exception as exc:
            last_err = exc
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"{provider_label} 请求失败: {last_err}")


def _gemini_native_chat(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    base_url: str,
    model: str,
    expect_json: bool = False,
) -> str:
    clean_base = (base_url or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
    clean_model = model.strip()
    if clean_model.startswith("models/"):
        clean_model = clean_model[7:]
    url = f"{clean_base}/models/{clean_model}:generateContent"
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": api_key.strip(),
    }
    gen_cfg: dict[str, Any] = {"temperature": 0.2}
    if expect_json:
        gen_cfg["responseMimeType"] = "application/json"

    payload: dict[str, Any] = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": gen_cfg,
    }

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 429:
                time.sleep(3.0 * (attempt + 1))
                continue
            if resp.status_code == 400 and "responseMimeType" in gen_cfg:
                gen_cfg.pop("responseMimeType", None)
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(str(p.get("text", "")) for p in parts)
        except Exception as exc:
            last_err = exc
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Google Gemini 请求失败: {last_err}")


def _claude_native_chat(
    system_prompt: str,
    user_prompt: str,
    api_key: str,
    base_url: str,
    model: str,
) -> str:
    clean_base = (base_url or "https://api.anthropic.com").strip().rstrip("/")
    url = clean_base if clean_base.endswith("/messages") else f"{clean_base}/v1/messages"
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key.strip(),
        "anthropic-version": "2023-06-01",
    }
    payload: dict[str, Any] = {
        "model": model.strip(),
        "max_tokens": 4096,
        "temperature": 0.2,
        "system": system_prompt,
        "messages": [{"role": "user", "content": user_prompt}],
    }

    last_err: Exception | None = None
    for attempt in range(3):
        try:
            with httpx.Client(timeout=120.0) as client:
                resp = client.post(url, headers=headers, json=payload)
            if resp.status_code == 429:
                time.sleep(3.0 * (attempt + 1))
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Claude HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            blocks = data.get("content", [])
            return "".join(
                str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text"
            )
        except Exception as exc:
            last_err = exc
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Anthropic Claude 请求失败: {last_err}")


def _resolve_llm_config(provider: str, settings: dict[str, Any]) -> dict[str, Any]:
    meta = _PROVIDER_MAP.get(provider)
    if not meta:
        raise RuntimeError(f"不支持的翻译引擎: {provider}")

    kind = str(meta["kind"])
    key_field = str(meta["key_field"])
    base_field = str(meta["base_field"])
    model_field = str(meta["model_field"])

    api_key = str(settings.get(key_field) or "").strip()
    base_url = str(settings.get(base_field) or meta["default_base"] or "").strip()
    model = str(settings.get(model_field) or meta["default_model"] or "").strip()

    if meta.get("requires_key") and not api_key:
        raise RuntimeError(f"尚未配置 {meta['name']} 的 API Key，请先在「API 与系统设置」中填写")
    if kind != "deepl" and not base_url:
        raise RuntimeError(f"尚未配置 {meta['name']} 的 Base URL")
    if kind != "deepl" and not model:
        raise RuntimeError(f"尚未配置 {meta['name']} 的模型名称")

    extra_headers: dict[str, str] = {}
    temperature = 0.2
    if provider == "openrouter":
        extra_headers["HTTP-Referer"] = "https://github.com/facl/you2bili"
        extra_headers["X-Title"] = "SubForge Studio"
    elif provider == "custom":
        extra_headers = _parse_custom_headers(str(settings.get("custom_headers_json") or ""))
        try:
            temperature = float(settings.get("custom_temperature") or 0.2)
        except Exception:
            temperature = 0.2

    return {
        "id": provider,
        "name": str(meta["name"]),
        "kind": kind,
        "api_key": api_key,
        "base_url": base_url,
        "model": model,
        "extra_headers": extra_headers,
        "temperature": temperature,
    }


def _llm_chat(
    cfg: dict[str, Any],
    system_prompt: str,
    user_prompt: str,
    expect_json: bool = False,
) -> str:
    kind = cfg["kind"]
    if kind == "gemini":
        return _gemini_native_chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            api_key=cfg["api_key"],
            base_url=cfg["base_url"],
            model=cfg["model"],
            expect_json=expect_json,
        )
    if kind == "claude":
        return _claude_native_chat(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            api_key=cfg["api_key"],
            base_url=cfg["base_url"],
            model=cfg["model"],
        )
    return _openai_compatible_chat(
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        api_key=cfg["api_key"],
        base_url=cfg["base_url"],
        model=cfg["model"],
        expect_json=expect_json,
        extra_headers=cfg["extra_headers"],
        temperature=cfg["temperature"],
        provider_label=cfg["name"],
    )


def _translate_batch_llm(
    texts: list[str],
    cfg: dict[str, Any],
    glossary: str = "",
    prev_context: list[str] | None = None,
) -> list[str]:
    numbered = {str(i + 1): t for i, t in enumerate(texts)}
    glossary_block = f"\n术语对照参考（请严格遵循）：\n{glossary.strip()}\n" if glossary.strip() else ""
    context_block = ""
    if prev_context:
        ctx_lines = "\n".join(f"- {c}" for c in prev_context[-3:])
        context_block = f"\n前文语境（仅供理解上下文，不需要输出）：\n{ctx_lines}\n"

    system_prompt = (
        "你是一名专业影视与科技视频中文字幕译者。请将给定的外文字幕逐条翻译为自然、流畅、口语化且准确的简体中文。\n"
        "要求：\n"
        '1. 严格保持 JSON 键名（字符串编号 "1".."N"）一一对应，不能合并或遗漏任何一条；\n'
        "2. 字幕简洁易读，去掉多余的语气填充词，不加解释性括号；\n"
        "3. 仅返回一个合法的 JSON 对象，不要包含额外说明。"
        f"{glossary_block}"
    )
    user_prompt = (
        f"{context_block}请翻译以下字幕 JSON（保留完全相同的数字键名）：\n"
        f"{json.dumps(numbered, ensure_ascii=False)}"
    )

    content = _llm_chat(cfg, system_prompt, user_prompt, expect_json=True)
    parsed = _extract_json_object(content)
    out: list[str] = []
    missing_indices: list[int] = []
    for i in range(len(texts)):
        val = parsed.get(str(i + 1))
        if isinstance(val, str) and val.strip():
            out.append(val.strip())
        else:
            out.append("")
            missing_indices.append(i)

    if missing_indices and len(texts) > 1:
        for idx in missing_indices:
            try:
                single = _llm_chat(
                    cfg,
                    "请将这句话直接翻译为自然简洁的简体中文，只输出译文。",
                    texts[idx],
                    expect_json=False,
                ).strip()
                out[idx] = single or texts[idx]
            except Exception:
                out[idx] = texts[idx]
    return out


# ── Public Pipeline APIs ─────────────────────────────────────────────────────

def translate_subtitles(
    subtitles: list[dict[str, Any]],
    provider: str,
    settings: dict[str, Any],
    on_progress: Callable[[float, str], None] | None = None,
    on_log: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Translate all subtitle entries using the selected mainstream or custom API."""
    if not subtitles:
        return subtitles

    provider = (provider or settings.get("translator_provider") or "siliconflow").lower()
    cfg = _resolve_llm_config(provider, settings)
    batch_size = max(5, min(60, int(settings.get("translation_batch_size") or 25)))
    total = len(subtitles)
    target_lang = str(settings.get("target_lang") or "ZH")
    glossary = str(settings.get("translation_glossary") or "")

    if on_log:
        model_info = f" ({cfg['model']})" if cfg["model"] else ""
        on_log(f"使用 {cfg['name']}{model_info} 翻译 {total} 条字幕（每批 {batch_size} 条）...")

    result = [dict(item) for item in subtitles]
    prev_context: list[str] = []

    for start_idx in range(0, total, batch_size):
        chunk = result[start_idx : start_idx + batch_size]
        orig_texts = [c["orig"] for c in chunk]

        if cfg["kind"] == "deepl":
            zh_texts = _translate_batch_deepl(
                orig_texts,
                api_key=cfg["api_key"],
                endpoint=cfg["base_url"],
                target_lang=target_lang,
            )
        else:
            zh_texts = _translate_batch_llm(
                orig_texts,
                cfg=cfg,
                glossary=glossary,
                prev_context=prev_context,
            )

        for item, zh in zip(chunk, zh_texts):
            item["zh"] = zh
        prev_context = orig_texts[-3:]

        done = min(total, start_idx + len(chunk))
        if on_progress:
            pct = (done / total) * 100.0
            on_progress(pct, f"翻译中 ({done}/{total} 条)")
        if on_log:
            batch_no = (start_idx // batch_size) + 1
            total_batches = (total + batch_size - 1) // batch_size
            on_log(f"[翻译批次 {batch_no}/{total_batches}] 已完成 {done}/{total} 条")

    return result


def translate_metadata(
    orig_title: str,
    orig_desc: str,
    provider: str,
    settings: dict[str, Any],
) -> dict[str, str]:
    """Auto-generate Chinese Bilibili title, description, and suggested tags."""
    if not orig_title and not orig_desc:
        return {}

    provider = (provider or settings.get("translator_provider") or "siliconflow").lower()
    cfg = _resolve_llm_config(provider, settings)

    if cfg["kind"] == "deepl":
        target_lang = str(settings.get("target_lang") or "ZH")
        inputs = [orig_title or "", (orig_desc or "")[:600]]
        translated = _translate_batch_deepl(
            inputs, api_key=cfg["api_key"], endpoint=cfg["base_url"], target_lang=target_lang
        )
        return {
            "title": f"【双语字幕】{translated[0]}"[:80] if translated[0] else orig_title[:80],
            "desc": translated[1][:250] if len(translated) > 1 else "",
            "tags": "",
        }

    prompt = (
        "请根据以下原视频标题和简介，为 Bilibili 搬运熟肉视频生成自然吸引人的中文信息。\n"
        "返回 JSON 对象，包含三个字段：\n"
        '- "title": 中文标题（控制在 65 字以内，可适当保留核心英文专有名词，前缀可加【双语字幕】或直接自然翻译）\n'
        '- "desc": 简洁准确的中文简介（不超过 220 字）\n'
        '- "tags": 4~6 个中文/英文标签，用英文逗号分隔\n\n'
        f"原标题：{orig_title}\n"
        f"原简介：{orig_desc[:800]}"
    )
    content = _llm_chat(
        cfg,
        "你是资深 B 站熟肉区 UP 主助手，只返回合法 JSON。",
        prompt,
        expect_json=True,
    )
    data = _extract_json_object(content)
    return {
        "title": str(data.get("title") or orig_title).strip()[:80],
        "desc": str(data.get("desc") or "").strip()[:250],
        "tags": str(data.get("tags") or "").strip(),
    }


def test_translator(provider: str, settings: dict[str, Any]) -> dict[str, Any]:
    """Quick connectivity test for any supported or custom translation provider."""
    cfg = _resolve_llm_config(provider.lower(), settings)
    sample = ["Hello world! This is a bilingual subtitle test."]
    t0 = time.time()
    if cfg["kind"] == "deepl":
        out = _translate_batch_deepl(
            sample,
            api_key=cfg["api_key"],
            endpoint=cfg["base_url"],
            target_lang=str(settings.get("target_lang") or "ZH"),
        )
    else:
        out = _translate_batch_llm(sample, cfg=cfg)

    return {
        "ok": True,
        "provider": cfg["id"],
        "provider_name": cfg["name"],
        "model": cfg["model"],
        "latency_ms": int((time.time() - t0) * 1000),
        "sample_output": out[0] if out else "",
    }
