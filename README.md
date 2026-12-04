# you2bili · SubForge Studio

**私有化部署的 YouTube / 本地视频双语 AI 字幕听译、压制瘦身与 B 站自动投稿 Web 工作台。**

轻量高效的纯 CPU 方案，**2 核 4G 及以上的 Linux 服务器即可流畅运行**：日常待机仅占用约 **50–100 MB 内存**，工作时按所选 Whisper 模型动态占用约 **1.2–4.5 GB**；通过单队列串行调度与听译后自动卸载模型机制避免内存叠加，并内置独立登录页与 **RFC 6238 TOTP 双重身份认证（2FA）**。

---

## 界面预览

### 工作台与新建任务（实时资源遥测 · 双源导入 · 2FA 状态）

![SubForge Studio 工作台与新建任务](./docs/screenshots/studio-workspace.png)

### 10 大主流与自定义翻译 API · 内存控制与双语字幕样式设置

![SubForge Studio 翻译 API 与系统设置](./docs/screenshots/api-settings.jpg)

---

## 核心流水线

```text
[YouTube 链接 (yt-dlp) 或 网页拖拽上传本地视频]
                     │
                     ▼
  ① 字幕获取：优先复用创作者人工字幕，否则调用本地 faster-whisper (INT8 + VAD)
     └─ 6 线程 × 16 MB 分片并行拉取模型，永久缓存；听译完自动卸载权重释放内存
                     │
                     ▼
  ② 语境双语翻译（10 大主流引擎 + 完全自定义 API 自由切换）
     ├─ 分批携带前文语境与自定义术语表润色中文字幕
     └─ LLM 引擎自动生成 B 站中文标题、简介与推荐 Tags
                     │
                     ▼
  ③ 人工审校 / 全自动直出（任务级自由选择）
     └─ Web 双列字幕编辑器逐行微调 + B 站分区/封面/转载来源编辑 + 实时日志监控
                     │
                     ▼
  ④ FFmpeg 双语 ASS 硬字幕压制与瘦身
     └─ 内置 Noto Sans CJK SC 字体，支持中上英下/英上中下/仅中文 + CRF 压缩
                     │
                     ▼
  ⑤ biliup-rs 自动投稿到 Bilibili
     └─ 网页内直接生成 B 站 App 扫码二维码；支持 txa/alia 海外专线满速投稿与自动清盘
```

---

## 支持的翻译 API（10 大引擎 + 自定义）

可在 Web 面板 **「API 与系统设置」** 中同时配置多个引擎并一键测试连通性；任务翻译完成后也能随时切换任意引擎一键重译：

| 引擎 ID | 平台名称 | 接口类型 | 默认推荐模型 |
| :--- | :--- | :--- | :--- |
| `siliconflow` | **SiliconFlow（硅基流动）** | OpenAI 兼容 | `Qwen/Qwen2.5-72B-Instruct` / `deepseek-ai/DeepSeek-V3` |
| `deepl` | **DeepL API（Free / Pro）** | 原生 `/v2/translate` | 自动识别 `:fx` 免费版与 Pro 端点 |
| `openai` | **OpenAI** | OpenAI 兼容 | `gpt-4o-mini` / `gpt-4.1-mini` / `gpt-4o` |
| `deepseek` | **DeepSeek（官方）** | OpenAI 兼容 | `deepseek-chat` / `deepseek-reasoner` |
| `gemini` | **Google Gemini** | 原生 REST API | `gemini-2.5-flash` / `gemini-2.5-pro` |
| `claude` | **Anthropic Claude** | 原生 Messages API | `claude-3-5-haiku-latest` / `claude-sonnet-4-5` |
| `openrouter` | **OpenRouter** | OpenAI 兼容 | `google/gemini-2.5-flash` / `openai/gpt-4o-mini` |
| `dashscope` | **阿里云百炼（通义千问）** | OpenAI 兼容 | `qwen-plus` / `qwen-turbo` / `qwen-max` |
| `zhipu` | **智谱清言（GLM）** | OpenAI 兼容 | `glm-4-flash` / `glm-4-plus` |
| `custom` | **自定义 API** | OpenAI 兼容 | 任意 **OneAPI / NewAPI / 中转站 / 本地 Ollama / vLLM**，支持附加请求头 JSON 与 Temperature |

---

## 功能特性

- **双源导入**：支持 YouTube 链接直拉（支持上传 `cookies.txt` 与 HTTP/SOCKS5 代理），也支持网页流式拖拽上传大体积本地视频、自定义封面与已有 `.srt/.vtt` 字幕。
- **轻量可控的资源占用**：日常待机仅 ~50–100 MB；后台单任务串行执行，Whisper 听译完成后自动卸载权重释放内存，避免与 FFmpeg 压制峰值叠加；可在 `docker-compose.yml` 和设置页自由调整内存上限与 CPU 线程数，顶部遥测栏实时显示占用并支持一键手动释放模型内存。
- **高颜值双语字幕**：容器内置 `Noto Sans CJK SC` 字体，自动按视频分辨率等比缩放字号，支持半透明深色底框、网页在线播放预览与 SRT / ASS 下载。
- **可视化实时日志**：任务详情内置每 2 秒自动刷新的常驻实时运行日志窗口（支持展开/收起），涵盖模型并行下载速度、Whisper 逐段听译片段、翻译批次、FFmpeg 百分比与 B 站上传吞吐速率。
- **账号会话与 TOTP 2FA 安全防护**：
  - 独立登录页（`/login`）+ HMAC-SHA256 签名 `HttpOnly` Session Cookie + 防爆破限流。
  - 工作台内置 **「安全与 2FA」** 管理页：扫码绑定 Google Authenticator / 1Password / Bitwarden / Authy，自动生成 **8 组加盐哈希一次性恢复备用码**（支持复制与导出 TXT）。
- **B 站扫码登录与海外专线**：网页内直接调用 B 站 TV 端接口生成扫码二维码（产出原生 `biliup-rs` 凭据），默认支持 `txa`（腾讯海外）、`alia`（阿里海外）、`auto`（自动测速）等线路。

---

## 快速部署（Docker Compose）

### 1. 克隆仓库并配置环境变量

```bash
git clone https://github.com/facl/you2bili.git
cd you2bili
cp .env.example .env
chmod 600 .env
```

编辑 `.env`，设置你的端口、管理员用户名与强密码：

```env
SUBFORGE_PORT=8866
SUBFORGE_AUTH_USER=admin
SUBFORGE_AUTH_PASS=请替换为高强度随机密码
```

### 2. 构建并启动容器

```bash
docker compose up -d --build
```

启动完成后：
- 官网介绍页：`http://<服务器IP>:8866/`
- 管理员登录页：`http://<服务器IP>:8866/login`
- 工作台入口：`http://<服务器IP>:8866/studio`

### 3. 首次使用步骤

1. 打开 `/login` 输入 `.env` 中配置的账号密码登录进入工作台。
2. 前往 **「安全与 2FA」** 扫码绑定身份验证器并保存 8 组恢复备用码。
3. 前往 **「API 与系统设置」** 填入任意翻译 API Key（或配置自定义 API），点击 **测试当前引擎连通性** 后保存。
4. 前往 **「B 站账号与投稿」** 生成扫码二维码登录 B 站（海外服务器推荐线路选 `txa` 或 `alia`）。
5. 前往 **「+ 新建任务」** 粘贴 YouTube 链接或拖拽上传本地视频即可开始。

---

## 实测资源占用参考

不需要高配 GPU 或大内存主机，普通纯 CPU VPS 即可按需选模型运行：

| 运行阶段 / 模型 | 实际内存占用 | 推荐服务器配置 |
| :--- | :--- | :--- |
| **日常待机（Web + 队列空闲）** | ~50 – 100 MB | 任意 1C 1G+ |
| **Whisper `small` (INT8)** | ~1.2 – 1.8 GB | 2C 2G–4G |
| **Whisper `medium` (INT8，默认)** | ~2.5 – 3.5 GB | 2C–4C 4G–8G |
| **Whisper `large-v3-turbo` (INT8)** | ~4.0 – 5.0 GB | 4C 8G+ |
| **FFmpeg 1080p 双语硬压** | ~0.5 – 1.2 GB | 2C 及以上（线程数可在设置页调整） |

> `docker-compose.yml` 中的 `mem_limit`、`cpus` 与 `SUBFORGE_CPU_THREADS` 仅作可选安全上限，你可以根据自己服务器的实际配置自由调大或调小。

---

## 运维与反代建议

### 小内存机器补充 Swap（可选）

如果服务器物理内存较小（如 2G / 4G）且未开启 Swap，可按需添加 4 GB Swap 防止突发峰值 OOM：

```bash
fallocate -l 4G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
sysctl -w vm.swappiness=20
```

### Caddy HTTPS 反向代理示例

```caddyfile
your-domain.example.com {
    encode zstd gzip
    request_body {
        max_size 10GB
    }
    reverse_proxy 127.0.0.1:8866 {
        flush_interval -1
    }
}
```

> 若使用 Cloudflare 解析且需要通过网页上传大于 100 MB 的本地视频，建议将对应二级域名设为 **仅 DNS（灰云）** 以绕开 Cloudflare 免费版的 100 MB 单次上传请求限制。

---

## 目录结构

```text
.
├── Dockerfile                 # Python 3.11 + FFmpeg + Noto CJK + Node.js + biliup-rs
├── docker-compose.yml         # Docker 编排（可自定义内存/CPU 限额与 /data 持久化挂载）
├── requirements.txt           # FastAPI / yt-dlp / faster-whisper / pyotp / httpx
├── .env.example               # 环境变量模板
└── app/
    ├── main.py                # FastAPI 路由、Session/2FA 中间件与 REST API
    ├── config.py              # 默认配置、B 站分区表与 10 大翻译引擎注册表
    ├── db.py                  # SQLite WAL 任务、字幕与日志持久化
    ├── worker.py              # 单队列串行流水线调度器
    ├── services/
    │   ├── auth.py            # HMAC 会话 Cookie、防爆破限流与 RFC 6238 TOTP 2FA
    │   ├── downloader.py      # yt-dlp 下载与 FFprobe 媒体探测
    │   ├── transcriber.py     # 6 线程分片模型下载 + faster-whisper 内存管理
    │   ├── translator.py      # 10 大主流引擎 + 自定义 API 批量翻译与元数据生成
    │   ├── subtitle_fmt.py    # SRT/VTT 解析与双语 ASS 样式渲染
    │   ├── encoder.py         # FFmpeg 双语硬字幕烧录与进度解析
    │   ├── bilibili.py        # B 站 TV 扫码登录与 biliup-rs 投稿监控
    │   └── monitor.py         # 容器 cgroup 内存 / 宿主机 CPU 与磁盘遥测
    └── static/
        ├── theme.css          # 全局视觉规范（#1b3a2e / #fde68a / 0px 直角体系）
        ├── landing.html       # 10 区块官网首页 (/)
        ├── login.html         # 登录与 6 格 TOTP 2FA 页面 (/login)
        ├── index.html         # 工作台主页面 (/studio)
        ├── styles.css         # 工作台专用样式
        └── app.js             # 工作台交互逻辑、实时日志、字幕编辑器与 2FA 管理
```

## License

[MIT](./LICENSE)
