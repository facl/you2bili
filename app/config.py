"""SubForge configuration, filesystem paths, and default settings."""
from __future__ import annotations

import os
from pathlib import Path

DATA_DIR = Path(os.environ.get("SUBFORGE_DATA_DIR", "/data")).resolve()
JOBS_DIR = DATA_DIR / "jobs"
MODELS_DIR = DATA_DIR / "models"
COOKIES_DIR = DATA_DIR / "cookies"
DB_PATH = DATA_DIR / "subforge.db"
BILI_COOKIE_PATH = COOKIES_DIR / "bili_cookies.json"
YT_COOKIE_PATH = COOKIES_DIR / "youtube_cookies.txt"

CONTAINER_MEM_LIMIT_GB = float(os.environ.get("SUBFORGE_MEM_LIMIT_GB", "8.0"))
DEFAULT_CPU_THREADS = int(os.environ.get("SUBFORGE_CPU_THREADS", "3"))
APP_PORT = int(os.environ.get("SUBFORGE_PORT", "8866"))
AUTH_USER = os.environ.get("SUBFORGE_AUTH_USER", "admin")
AUTH_PASS = os.environ.get("SUBFORGE_AUTH_PASS", "")

# Popular Bilibili partitions (tid) for quick selection in the Web UI
BILIBILI_TIDS = [
    {"tid": 17, "name": "单机游戏"},
    {"tid": 21, "name": "日常 / 生活"},
    {"tid": 27, "name": "综合 / 动画"},
    {"tid": 36, "name": "知识 / 科学科普"},
    {"tid": 95, "name": "数码 / 科技"},
    {"tid": 122, "name": "野生技术协会"},
    {"tid": 124, "name": "社科·法律·心理"},
    {"tid": 138, "name": "搞笑"},
    {"tid": 160, "name": "生活记录"},
    {"tid": 171, "name": "电子竞技"},
    {"tid": 181, "name": "影视杂谈"},
    {"tid": 182, "name": "影视剪辑"},
    {"tid": 188, "name": "科技 / 计算机技术"},
    {"tid": 201, "name": "科学科普"},
    {"tid": 207, "name": "财经商业"},
    {"tid": 208, "name": "校园学习"},
    {"tid": 209, "name": "职业职场"},
    {"tid": 228, "name": "人文历史"},
    {"tid": 230, "name": "软件应用"},
    {"tid": 231, "name": "计算机技术"},
    {"tid": 232, "name": "极客DIY"},
    {"tid": 233, "name": "科工机械"},
]

# All supported translation providers (mainstream LLM/MT + fully custom OpenAI-compatible API)
TRANSLATOR_PROVIDERS: list[dict[str, object]] = [
    {
        "id": "siliconflow",
        "name": "SiliconFlow（硅基流动）",
        "kind": "openai",
        "key_field": "siliconflow_api_key",
        "base_field": "siliconflow_base_url",
        "model_field": "siliconflow_model",
        "default_base": "https://api.siliconflow.cn/v1",
        "default_model": "Qwen/Qwen2.5-72B-Instruct",
        "presets": [
            "Qwen/Qwen2.5-72B-Instruct",
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen3-32B",
            "Qwen/Qwen2.5-32B-Instruct",
        ],
        "key_placeholder": "sk-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "deepl",
        "name": "DeepL API（Free / Pro）",
        "kind": "deepl",
        "key_field": "deepl_api_key",
        "base_field": "deepl_endpoint",
        "model_field": "",
        "default_base": "",
        "default_model": "",
        "presets": [],
        "key_placeholder": "xxxxxxxx-xxxx-...:fx（留空端点自动识别 Free/Pro）",
        "requires_key": True,
        "supports_glossary": False,
    },
    {
        "id": "openai",
        "name": "OpenAI（GPT 系列）",
        "kind": "openai",
        "key_field": "openai_api_key",
        "base_field": "openai_base_url",
        "model_field": "openai_model",
        "default_base": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "presets": ["gpt-4o-mini", "gpt-4.1-mini", "gpt-4o", "gpt-4.1"],
        "key_placeholder": "sk-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "deepseek",
        "name": "DeepSeek（官方 API）",
        "kind": "openai",
        "key_field": "deepseek_api_key",
        "base_field": "deepseek_base_url",
        "model_field": "deepseek_model",
        "default_base": "https://api.deepseek.com/v1",
        "default_model": "deepseek-chat",
        "presets": ["deepseek-chat", "deepseek-reasoner"],
        "key_placeholder": "sk-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "gemini",
        "name": "Google Gemini（原生 API）",
        "kind": "gemini",
        "key_field": "gemini_api_key",
        "base_field": "gemini_base_url",
        "model_field": "gemini_model",
        "default_base": "https://generativelanguage.googleapis.com/v1beta",
        "default_model": "gemini-2.5-flash",
        "presets": ["gemini-2.5-flash", "gemini-2.0-flash", "gemini-2.5-pro"],
        "key_placeholder": "AIza...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "claude",
        "name": "Anthropic Claude（原生 API）",
        "kind": "claude",
        "key_field": "claude_api_key",
        "base_field": "claude_base_url",
        "model_field": "claude_model",
        "default_base": "https://api.anthropic.com",
        "default_model": "claude-3-5-haiku-latest",
        "presets": [
            "claude-3-5-haiku-latest",
            "claude-sonnet-4-5",
            "claude-3-7-sonnet-latest",
        ],
        "key_placeholder": "sk-ant-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "openrouter",
        "name": "OpenRouter（多模型聚合）",
        "kind": "openai",
        "key_field": "openrouter_api_key",
        "base_field": "openrouter_base_url",
        "model_field": "openrouter_model",
        "default_base": "https://openrouter.ai/api/v1",
        "default_model": "google/gemini-2.5-flash",
        "presets": [
            "google/gemini-2.5-flash",
            "openai/gpt-4o-mini",
            "deepseek/deepseek-chat",
            "anthropic/claude-3.5-haiku",
        ],
        "key_placeholder": "sk-or-v1-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼（通义千问）",
        "kind": "openai",
        "key_field": "dashscope_api_key",
        "base_field": "dashscope_base_url",
        "model_field": "dashscope_model",
        "default_base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "presets": ["qwen-plus", "qwen-turbo", "qwen-max", "qwen-mt-turbo"],
        "key_placeholder": "sk-...",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "zhipu",
        "name": "智谱清言（GLM 大模型）",
        "kind": "openai",
        "key_field": "zhipu_api_key",
        "base_field": "zhipu_base_url",
        "model_field": "zhipu_model",
        "default_base": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "presets": ["glm-4-flash", "glm-4-plus", "glm-4-air"],
        "key_placeholder": "xxxxxxxx.xxxxxxxx",
        "requires_key": True,
        "supports_glossary": True,
    },
    {
        "id": "custom",
        "name": "自定义 API（OpenAI 兼容 / OneAPI / Ollama）",
        "kind": "custom",
        "key_field": "custom_api_key",
        "base_field": "custom_base_url",
        "model_field": "custom_model",
        "default_base": "http://host.docker.internal:11434/v1",
        "default_model": "qwen2.5:14b",
        "presets": ["qwen2.5:14b", "llama3.1:8b", "gpt-4o-mini"],
        "key_placeholder": "可留空（如本地 Ollama）或填中转站 Key",
        "requires_key": False,
        "supports_glossary": True,
    },
]

DEFAULT_SETTINGS: dict[str, object] = {
    # Active default translator provider
    "translator_provider": "siliconflow",
    # SiliconFlow
    "siliconflow_api_key": "",
    "siliconflow_base_url": "https://api.siliconflow.cn/v1",
    "siliconflow_model": "Qwen/Qwen2.5-72B-Instruct",
    # DeepL
    "deepl_api_key": "",
    "deepl_endpoint": "",
    # OpenAI
    "openai_api_key": "",
    "openai_base_url": "https://api.openai.com/v1",
    "openai_model": "gpt-4o-mini",
    # DeepSeek
    "deepseek_api_key": "",
    "deepseek_base_url": "https://api.deepseek.com/v1",
    "deepseek_model": "deepseek-chat",
    # Google Gemini (native REST)
    "gemini_api_key": "",
    "gemini_base_url": "https://generativelanguage.googleapis.com/v1beta",
    "gemini_model": "gemini-2.5-flash",
    # Anthropic Claude (native Messages API)
    "claude_api_key": "",
    "claude_base_url": "https://api.anthropic.com",
    "claude_model": "claude-3-5-haiku-latest",
    # OpenRouter
    "openrouter_api_key": "",
    "openrouter_base_url": "https://openrouter.ai/api/v1",
    "openrouter_model": "google/gemini-2.5-flash",
    # Alibaba DashScope (Qwen)
    "dashscope_api_key": "",
    "dashscope_base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
    "dashscope_model": "qwen-plus",
    # Zhipu GLM
    "zhipu_api_key": "",
    "zhipu_base_url": "https://open.bigmodel.cn/api/paas/v4",
    "zhipu_model": "glm-4-flash",
    # Custom OpenAI-compatible API (OneAPI / NewAPI / Ollama / vLLM / Relay)
    "custom_api_key": "",
    "custom_base_url": "",
    "custom_model": "",
    "custom_headers_json": "",
    "custom_temperature": 0.2,
    # Shared translation options
    "target_lang": "ZH",
    "translation_glossary": "",
    "translation_batch_size": 25,
    "auto_translate_metadata": True,
    # Whisper ASR options
    "whisper_model": "medium",
    "whisper_compute_type": "int8",
    "whisper_cpu_threads": DEFAULT_CPU_THREADS,
    "prefer_native_subtitles": True,
    "unload_whisper_after_job": True,
    # Video encoding / compression options
    "video_max_height": 1080,
    "video_crf": 23,
    "video_preset": "medium",
    "audio_bitrate": "192k",
    "ffmpeg_threads": DEFAULT_CPU_THREADS,
    # Subtitle visual styling (dual-language ASS)
    "subtitle_mode": "bilingual_zh_top",
    "subtitle_font_name": "Noto Sans CJK SC",
    "subtitle_zh_size": 52,
    "subtitle_orig_size": 34,
    "subtitle_margin_v": 42,
    "subtitle_bg_box": True,
    # Download & proxy options
    "yt_proxy": "",
    "yt_max_height": 1080,
    # Bilibili upload defaults
    "bili_default_tid": 231,
    "bili_default_copyright": 2,
    "bili_default_tags": "中英双语,熟肉,科技",
    "bili_upload_line": "txa",
    "bili_upload_limit": 3,
    "bili_submit_api": "client",
    "auto_cleanup_source": False,
}


def ensure_dirs() -> None:
    for d in (DATA_DIR, JOBS_DIR, MODELS_DIR, COOKIES_DIR):
        d.mkdir(parents=True, exist_ok=True)
