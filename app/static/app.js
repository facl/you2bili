const state = {
  sourceMode: "youtube",
  settings: {},
  settingsDraft: {},
  providers: [],
  activeProviderId: "siliconflow",
  tids: [],
  jobs: [],
  selectedJobId: null,
  selectedJob: null,
  editingSubtitles: [],
  lastSyncedSubSig: "",
  subDirty: false,
  metaDirty: false,
  qrPollTimer: null,
  latestBackupCodes: [],
};

const STATUS_LABELS = {
  queued: "排队中",
  downloading: "下载中",
  transcribing: "AI 听译中",
  translating: "翻译中",
  review: "待人工审校",
  queued_encode: "等待压制",
  encoding: "双语压制中",
  queued_upload: "等待投稿",
  uploading: "投稿 B 站中",
  done: "已完成",
  failed: "失败",
};

function toast(msg, type = "info") {
  const box = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${type}`;
  el.textContent = msg;
  box.appendChild(el);
  setTimeout(() => el.remove(), 3600);
}

async function api(url, opts = {}) {
  const res = await fetch(url, opts);
  if (res.status === 401) {
    window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname + window.location.hash);
    throw new Error("登录状态已失效，正在跳转登录页...");
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const detail = (data && data.detail) ? data.detail : (typeof data === "string" ? data : res.statusText);
    throw new Error(detail);
  }
  return data;
}

function fmtSize(bytes) {
  if (!bytes || bytes <= 0) return "0 MB";
  const mb = bytes / (1024 * 1024);
  return mb >= 1024 ? `${(mb / 1024).toFixed(2)} GB` : `${mb.toFixed(1)} MB`;
}

function fmtDuration(sec) {
  if (!sec || sec <= 0) return "--";
  const s = Math.round(sec);
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

function fmtTime(sec) {
  const v = Number(sec || 0);
  const m = Math.floor(v / 60);
  const s = (v % 60).toFixed(2).padStart(5, "0");
  return `${String(m).padStart(2, "0")}:${s}`;
}

function switchTab(name) {
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === `tab-${name}`));
  if (name === "jobs") refreshJobs();
  if (name === "bilibili") refreshBiliStatus();
  if (name === "settings") loadSettings();
  if (name === "security") refresh2FAStatus();
}

function switchSubTab(name) {
  document.querySelectorAll(".subtab-btn").forEach(b => b.classList.toggle("active", b.dataset.subtab === name));
  document.querySelectorAll(".subtab-pane").forEach(p => p.classList.toggle("active", p.id === `subtab-${name}`));
}

function setSourceMode(mode) {
  state.sourceMode = mode;
  document.getElementById("src-mode-yt").classList.toggle("active", mode === "youtube");
  document.getElementById("src-mode-upload").classList.toggle("active", mode === "upload");
  document.getElementById("pane-youtube").classList.toggle("hidden", mode !== "youtube");
  document.getElementById("pane-upload").classList.toggle("hidden", mode !== "upload");
}

function setSFModel(model) {
  document.getElementById("s-sf-model").value = model;
}

async function handleLogout() {
  try {
    await fetch("/api/auth/logout", { method: "POST" });
  } catch { /* ignore */ }
  window.location.href = "/login";
}

// ── System Telemetry ─────────────────────────────────────────────────────────

async function refreshStats() {
  try {
    const s = await api("/api/system/stats");
    document.getElementById("stat-cmem").textContent = `${s.container_mem_used_gb} / ${s.container_mem_limit_gb} GB`;
    const cBar = document.getElementById("stat-cmem-bar");
    cBar.style.width = `${s.container_mem_percent}%`;
    cBar.className = "meter-fill " + (s.container_mem_percent > 85 ? "danger" : s.container_mem_percent > 65 ? "warn" : "");

    document.getElementById("stat-host").textContent = `${s.cpu_percent}% · ${s.host_mem_used_gb}/${s.host_mem_total_gb} GB`;
    document.getElementById("stat-cpu-bar").style.width = `${Math.min(100, s.cpu_percent)}%`;
    document.getElementById("stat-disk").textContent = `${s.disk_free_gb} GB`;
  } catch { /* ignore polling errors */ }
}

document.getElementById("btn-unload-whisper").addEventListener("click", async () => {
  try {
    await api("/api/system/unload-whisper", { method: "POST" });
    toast("已释放 Whisper 模型内存", "success");
    refreshStats();
  } catch (e) { toast(e.message, "error"); }
});

// ── Security & TOTP 2FA ──────────────────────────────────────────────────────

async function refresh2FAStatus() {
  try {
    const st = await api("/api/auth/2fa/status");
    const dot = document.getElementById("header-2fa-dot");
    const txt = document.getElementById("header-2fa-text");
    const box = document.getElementById("twofa-status-box");

    if (st.enabled) {
      dot.className = "dot online";
      txt.textContent = "2FA 已启用";
      box.innerHTML = `<div style="font-family:var(--font-display);font-size:15px;color:var(--accent);">已启用 TOTP 双重身份验证</div>
        <div class="hint" style="margin-bottom:0;">剩余可用一次性恢复备用码：<strong>${st.backup_codes_remaining}</strong> 组 · 登录时需验证 6 位动态码</div>`;
      document.getElementById("twofa-disabled-pane").classList.add("hidden");
      document.getElementById("twofa-enabled-pane").classList.remove("hidden");
    } else {
      dot.className = "dot offline";
      txt.textContent = "开启 2FA";
      box.innerHTML = `<div style="font-family:var(--font-display);font-size:15px;">当前尚未启用 2FA（仅使用账号密码保护）</div>
        <div class="hint" style="margin-bottom:0;">建议点击下方按钮扫码绑定身份验证器，防止公网密码泄露风险。</div>`;
      document.getElementById("twofa-disabled-pane").classList.remove("hidden");
      document.getElementById("twofa-enabled-pane").classList.add("hidden");
    }
  } catch { /* ignore */ }
}

async function start2FASetup() {
  try {
    const res = await api("/api/auth/2fa/setup", { method: "POST" });
    document.getElementById("twofa-qr-img").src = res.qr_image;
    document.getElementById("twofa-secret-text").textContent = res.secret_formatted;
    document.getElementById("twofa-setup-box").classList.remove("hidden");
    document.getElementById("twofa-enable-code").value = "";
    document.getElementById("twofa-enable-code").focus();
    toast("已生成 TOTP 绑定二维码，请扫码后输入 6 位验证码", "success");
  } catch (e) { toast(e.message, "error"); }
}

function showBackupCodes(codes) {
  state.latestBackupCodes = codes || [];
  const grid = document.getElementById("backup-codes-grid");
  grid.innerHTML = state.latestBackupCodes.map(c => `<div class="backup-code-item">${escapeHtml(c)}</div>`).join("");
  document.getElementById("backup-codes-panel").classList.remove("hidden");
  document.getElementById("backup-codes-placeholder").classList.add("hidden");
}

async function confirmEnable2FA() {
  const code = document.getElementById("twofa-enable-code").value.trim();
  if (!code) return toast("请输入验证器 App 中的 6 位数字验证码", "error");
  try {
    const res = await api("/api/auth/2fa/enable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    });
    document.getElementById("twofa-setup-box").classList.add("hidden");
    showBackupCodes(res.backup_codes);
    toast("TOTP 2FA 已启用！请务必保存右侧 8 组恢复备用码", "success");
    await refresh2FAStatus();
  } catch (e) { toast(e.message, "error"); }
}

async function regenBackupCodes() {
  const code = document.getElementById("twofa-regen-code").value.trim();
  if (!code) return toast("请先输入当前 6 位动态验证码", "error");
  try {
    const res = await api("/api/auth/2fa/regenerate-backup", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    });
    document.getElementById("twofa-regen-code").value = "";
    showBackupCodes(res.backup_codes);
    toast("已重置 8 组新恢复备用码（旧备用码已失效）", "success");
    await refresh2FAStatus();
  } catch (e) { toast(e.message, "error"); }
}

async function confirmDisable2FA() {
  const password = document.getElementById("twofa-disable-pass").value;
  const code = document.getElementById("twofa-disable-code").value.trim();
  if (!password || !code) return toast("请填写管理员密码和当前 2FA 验证码", "error");
  if (!confirm("确定关闭双重身份验证（2FA）吗？")) return;
  try {
    await api("/api/auth/2fa/disable", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ password, code }),
    });
    document.getElementById("twofa-disable-pass").value = "";
    document.getElementById("twofa-disable-code").value = "";
    document.getElementById("backup-codes-panel").classList.add("hidden");
    document.getElementById("backup-codes-placeholder").classList.remove("hidden");
    toast("已关闭 2FA 双重身份验证");
    await refresh2FAStatus();
  } catch (e) { toast(e.message, "error"); }
}

async function copyBackupCodes() {
  if (!state.latestBackupCodes.length) return;
  await navigator.clipboard.writeText(state.latestBackupCodes.join("\n"));
  toast("已复制全部 8 组恢复备用码到剪贴板", "success");
}

function downloadBackupCodes() {
  if (!state.latestBackupCodes.length) return;
  const text = "SubForge Studio 2FA 一次性恢复备用码（请妥善保管）\n\n" + state.latestBackupCodes.join("\n") + "\n";
  const blob = new Blob([text], { type: "text/plain;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "subforge-2fa-backup-codes.txt";
  a.click();
  URL.revokeObjectURL(a.href);
}

// ── Meta & Settings (10+ Mainstream & Custom Translators) ────────────────────

async function loadTids() {
  state.tids = await api("/api/meta/tids");
  const html = state.tids.map(t => `<option value="${t.tid}">${t.name} (${t.tid})</option>`).join("");
  ["job-bili-tid", "m-tid", "s-bili-tid"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.innerHTML = html;
  });
}

async function loadProviders() {
  state.providers = await api("/api/meta/translators");
  const optsHtml = state.providers.map(p => `<option value="${p.id}">${escapeHtml(p.name)}</option>`).join("");
  ["job-translator", "s-provider", "retranslate-provider"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.innerHTML = optsHtml;
  });
}

function getProviderMeta(id) {
  return state.providers.find(p => p.id === id) || state.providers[0];
}

function renderProviderTabs() {
  const box = document.getElementById("provider-tabs");
  if (!box) return;
  box.innerHTML = state.providers.map(p => {
    const active = p.id === state.activeProviderId;
    const hasKey = !!(state.settingsDraft[p.key_field] || "").trim();
    const hasCustomUrl = p.id === "custom" && !!(state.settingsDraft[p.base_field] || "").trim();
    const mark = (hasKey || hasCustomUrl) ? " · 已配" : "";
    const style = active
      ? "background:var(--accent);color:var(--accent-ink);border-color:var(--accent);font-weight:600;"
      : "";
    return `<button type="button" class="chip" style="${style}" onclick="selectProviderTab('${p.id}')">${escapeHtml(p.name.split("（")[0])}${mark}</button>`;
  }).join("");
}

function selectProviderTab(id) {
  syncActiveProviderDraft();
  state.activeProviderId = id;
  renderProviderTabs();
  renderActiveProviderCard();
}

function renderActiveProviderCard() {
  const p = getProviderMeta(state.activeProviderId);
  if (!p) return;
  document.getElementById("pc-title").textContent = p.name;
  const keyEl = document.getElementById("pc-key");
  const baseEl = document.getElementById("pc-base");
  const modelEl = document.getElementById("pc-model");

  keyEl.value = state.settingsDraft[p.key_field] || "";
  keyEl.placeholder = p.key_placeholder || "输入 API Key";

  baseEl.value = state.settingsDraft[p.base_field] || p.default_base || "";
  baseEl.placeholder = p.kind === "deepl" ? "留空自动识别 Free (:fx) 或 Pro 官方端点" : (p.default_base || "https://.../v1");
  document.getElementById("pc-base-label").textContent = p.kind === "deepl" ? "自定义 Endpoint（可选）" : "Base URL";

  const modelWrap = document.getElementById("pc-model-wrap");
  if (p.model_field) {
    modelWrap.classList.remove("hidden");
    modelEl.value = state.settingsDraft[p.model_field] || p.default_model || "";
    modelEl.placeholder = p.default_model || "模型名称";
  } else {
    modelWrap.classList.add("hidden");
  }

  const presetsEl = document.getElementById("pc-presets");
  if (p.presets && p.presets.length) {
    presetsEl.classList.remove("hidden");
    presetsEl.innerHTML = `<span>快捷模型：</span>` + p.presets.map(m =>
      `<button type="button" class="chip" onclick="applyProviderPreset('${escapeHtml(m)}')">${escapeHtml(m)}</button>`
    ).join("");
  } else {
    presetsEl.classList.add("hidden");
  }

  const customExtras = document.getElementById("pc-custom-extras");
  if (p.id === "custom") {
    customExtras.classList.remove("hidden");
    document.getElementById("s-custom-temp").value = state.settingsDraft.custom_temperature ?? 0.2;
    document.getElementById("s-custom-headers").value = state.settingsDraft.custom_headers_json || "";
  } else {
    customExtras.classList.add("hidden");
  }
}

function applyProviderPreset(modelName) {
  document.getElementById("pc-model").value = modelName;
  syncActiveProviderDraft();
}

function syncActiveProviderDraft() {
  const p = getProviderMeta(state.activeProviderId);
  if (!p) return;
  const keyEl = document.getElementById("pc-key");
  const baseEl = document.getElementById("pc-base");
  const modelEl = document.getElementById("pc-model");
  if (keyEl) state.settingsDraft[p.key_field] = keyEl.value.trim();
  if (baseEl) state.settingsDraft[p.base_field] = baseEl.value.trim();
  if (p.model_field && modelEl) state.settingsDraft[p.model_field] = modelEl.value.trim();
  if (p.id === "custom") {
    const tEl = document.getElementById("s-custom-temp");
    const hEl = document.getElementById("s-custom-headers");
    if (tEl) state.settingsDraft.custom_temperature = Number(tEl.value);
    if (hEl) state.settingsDraft.custom_headers_json = hEl.value.trim();
  }
}

async function loadSettings() {
  const s = await api("/api/settings");
  state.settings = s;
  state.settingsDraft = { ...s };
  state.activeProviderId = s.translator_provider || "siliconflow";

  document.getElementById("s-provider").value = s.translator_provider || "siliconflow";
  renderProviderTabs();
  renderActiveProviderCard();

  document.getElementById("s-batch-size").value = s.translation_batch_size || 25;
  document.getElementById("s-auto-meta").checked = !!s.auto_translate_metadata;
  document.getElementById("s-glossary").value = s.translation_glossary || "";

  document.getElementById("s-whisper-model").value = s.whisper_model || "medium";
  document.getElementById("s-whisper-threads").value = s.whisper_cpu_threads || 3;
  document.getElementById("s-ffmpeg-threads").value = s.ffmpeg_threads || 3;
  document.getElementById("s-prefer-native").checked = !!s.prefer_native_subtitles;
  document.getElementById("s-unload-whisper").checked = !!s.unload_whisper_after_job;

  document.getElementById("s-zh-size").value = s.subtitle_zh_size || 52;
  document.getElementById("s-orig-size").value = s.subtitle_orig_size || 34;
  document.getElementById("s-margin-v").value = s.subtitle_margin_v || 42;
  document.getElementById("s-sub-mode").value = s.subtitle_mode || "bilingual_zh_top";
  document.getElementById("s-crf").value = s.video_crf || 23;
  document.getElementById("s-preset").value = s.video_preset || "medium";
  document.getElementById("s-bg-box").checked = !!s.subtitle_bg_box;
  document.getElementById("s-yt-proxy").value = s.yt_proxy || "";
  document.getElementById("yt-cookie-status").textContent = s.yt_cookies_present
    ? "已上传 YouTube cookies.txt"
    : "未上传 cookies.txt（直连受限时可上传）";

  document.getElementById("s-bili-tid").value = String(s.bili_default_tid || 231);
  document.getElementById("s-bili-copyright").value = String(s.bili_default_copyright || 2);
  document.getElementById("s-bili-tags").value = s.bili_default_tags || "";
  document.getElementById("s-bili-line").value = s.bili_upload_line || "txa";
  document.getElementById("s-bili-limit").value = s.bili_upload_limit || 3;
  document.getElementById("s-bili-submit").value = s.bili_submit_api || "client";
  document.getElementById("s-auto-cleanup").checked = !!s.auto_cleanup_source;

  document.getElementById("job-translator").value = s.translator_provider || "siliconflow";
  document.getElementById("retranslate-provider").value = s.translator_provider || "siliconflow";
  document.getElementById("job-whisper-model").value = s.whisper_model || "medium";
  document.getElementById("job-subtitle-mode").value = s.subtitle_mode || "bilingual_zh_top";
  document.getElementById("job-bili-tid").value = String(s.bili_default_tid || 231);
}

async function saveSettings() {
  syncActiveProviderDraft();
  const payload = {
    ...state.settingsDraft,
    translator_provider: document.getElementById("s-provider").value,
    translation_batch_size: Number(document.getElementById("s-batch-size").value) || 25,
    auto_translate_metadata: document.getElementById("s-auto-meta").checked,
    translation_glossary: document.getElementById("s-glossary").value,
    whisper_model: document.getElementById("s-whisper-model").value,
    whisper_cpu_threads: Number(document.getElementById("s-whisper-threads").value) || 3,
    ffmpeg_threads: Number(document.getElementById("s-ffmpeg-threads").value) || 3,
    prefer_native_subtitles: document.getElementById("s-prefer-native").checked,
    unload_whisper_after_job: document.getElementById("s-unload-whisper").checked,
    subtitle_zh_size: Number(document.getElementById("s-zh-size").value) || 52,
    subtitle_orig_size: Number(document.getElementById("s-orig-size").value) || 34,
    subtitle_margin_v: Number(document.getElementById("s-margin-v").value) || 42,
    subtitle_mode: document.getElementById("s-sub-mode").value,
    video_crf: Number(document.getElementById("s-crf").value) || 23,
    video_preset: document.getElementById("s-preset").value,
    subtitle_bg_box: document.getElementById("s-bg-box").checked,
    yt_proxy: document.getElementById("s-yt-proxy").value.trim(),
    bili_default_tid: Number(document.getElementById("s-bili-tid").value) || 231,
    bili_default_copyright: Number(document.getElementById("s-bili-copyright").value) || 2,
    bili_default_tags: document.getElementById("s-bili-tags").value.trim(),
    bili_upload_line: document.getElementById("s-bili-line").value,
    bili_upload_limit: Number(document.getElementById("s-bili-limit").value) || 3,
    bili_submit_api: document.getElementById("s-bili-submit").value,
    auto_cleanup_source: document.getElementById("s-auto-cleanup").checked,
  };
  try {
    await api("/api/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    toast("系统设置与全部翻译 API 配置已保存", "success");
    await loadSettings();
  } catch (e) { toast(e.message, "error"); }
}

async function testActiveProvider() {
  syncActiveProviderDraft();
  const provider = state.activeProviderId;
  const p = getProviderMeta(provider);
  const box = document.getElementById("api-test-result");
  box.className = "alert";
  box.textContent = `正在测试 ${p.name} 连通性...`;
  box.classList.remove("hidden");
  try {
    const res = await api("/api/settings/test-translator", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        provider,
        overrides: state.settingsDraft,
      }),
    });
    box.className = "alert alert-success";
    box.textContent = `${res.provider_name || provider} 连接正常 (${res.latency_ms} ms) · 示例译文：${res.sample_output}`;
  } catch (e) {
    box.className = "alert alert-error";
    box.textContent = `测试失败：${e.message}`;
  }
}

async function uploadYTCookies(input) {
  const file = input.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api("/api/settings/youtube-cookies", { method: "POST", body: fd });
    toast("YouTube cookies.txt 上传成功", "success");
    loadSettings();
  } catch (e) { toast(e.message, "error"); }
  input.value = "";
}

async function deleteYTCookies() {
  await api("/api/settings/youtube-cookies", { method: "DELETE" });
  toast("已移除 YouTube cookies.txt");
  loadSettings();
}

// ── Bilibili Auth ────────────────────────────────────────────────────────────

async function refreshBiliStatus() {
  try {
    const info = await api("/api/bilibili/status");
    const dot = document.getElementById("header-bili-dot");
    const txt = document.getElementById("header-bili-text");
    const box = document.getElementById("bili-status-card");

    if (info.logged_in) {
      dot.className = "dot online";
      txt.textContent = `B站: ${info.uname || "已登录"}`;
      box.innerHTML = `
        <div style="display:flex;align-items:center;gap:14px;">
          ${info.face ? `<img src="${info.face}" referrerpolicy="no-referrer" style="width:46px;height:46px;border:1px solid var(--accent);">` : ""}
          <div>
            <div style="font-family:var(--font-display);font-weight:500;font-size:15px;color:var(--accent);">已登录：${escapeHtml(info.uname || "B站用户")} ${info.level ? `<span class="badge">LV${info.level}</span>` : ""}</div>
            <div class="hint mono" style="margin-bottom:0;">UID: ${info.mid || "--"} · biliup: ${info.biliup_installed ? "就绪" : "未检测到"}</div>
          </div>
        </div>`;
    } else {
      dot.className = "dot offline";
      txt.textContent = "B站: 未登录";
      box.innerHTML = `<div style="font-family:var(--font-display);">尚未登录 B 站（${escapeHtml(info.error || "请点击下方按钮扫码登录或上传 cookies.json")}）</div>
        <div class="hint mono" style="margin-bottom:0;">biliup 组件状态: ${info.biliup_installed ? "已安装就绪" : "未安装"}</div>`;
    }
  } catch { /* ignore */ }
}

async function startBiliQR() {
  if (state.qrPollTimer) clearInterval(state.qrPollTimer);
  try {
    const res = await api("/api/bilibili/qr/start", { method: "POST" });
    document.getElementById("bili-qr-img").src = res.qr_image;
    document.getElementById("bili-qr-msg").textContent = "请使用手机 B 站 App 扫码登录...";
    document.getElementById("bili-qr-box").classList.remove("hidden");

    state.qrPollTimer = setInterval(async () => {
      try {
        const poll = await api(`/api/bilibili/qr/poll/${encodeURIComponent(res.auth_code)}`);
        document.getElementById("bili-qr-msg").textContent = poll.message;
        if (poll.status === "success") {
          clearInterval(state.qrPollTimer);
          toast(poll.message, "success");
          refreshBiliStatus();
          setTimeout(() => document.getElementById("bili-qr-box").classList.add("hidden"), 2500);
        } else if (poll.status === "expired" || poll.status === "error") {
          clearInterval(state.qrPollTimer);
        }
      } catch {
        clearInterval(state.qrPollTimer);
      }
    }, 2500);
  } catch (e) { toast(e.message, "error"); }
}

async function uploadBiliCookies(input) {
  const file = input.files[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    await api("/api/bilibili/cookies/upload", { method: "POST", body: fd });
    toast("cookies.json 上传成功", "success");
    refreshBiliStatus();
  } catch (e) { toast(e.message, "error"); }
  input.value = "";
}

async function logoutBili() {
  await api("/api/bilibili/logout", { method: "DELETE" });
  toast("已清除 B 站登录凭据");
  refreshBiliStatus();
}

// ── Create Job (YouTube or Local Upload) ─────────────────────────────────────

const dz = document.getElementById("video-dropzone");
const fileInput = document.getElementById("upload-video-file");
fileInput.addEventListener("change", () => {
  const f = fileInput.files[0];
  document.getElementById("upload-video-label").textContent = f
    ? `已选择：${f.name} (${fmtSize(f.size)})`
    : "点击选择或拖拽视频文件到此处（MP4 / MKV / WEBM / MOV）";
});
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("dragover"); });
dz.addEventListener("dragleave", () => dz.classList.remove("dragover"));
dz.addEventListener("drop", e => {
  e.preventDefault();
  dz.classList.remove("dragover");
  if (e.dataTransfer.files.length) {
    fileInput.files = e.dataTransfer.files;
    fileInput.dispatchEvent(new Event("change"));
  }
});

async function submitNewJob() {
  const btn = document.getElementById("btn-submit-job");
  const flowMode = document.getElementById("job-flow-mode").value;
  const autoEncode = flowMode === "encode" || flowMode === "full";
  const autoUpload = flowMode === "full";

  const translator = document.getElementById("job-translator").value;
  const whisperModel = document.getElementById("job-whisper-model").value;
  const sourceLang = document.getElementById("job-source-lang").value;
  const subtitleMode = document.getElementById("job-subtitle-mode").value;
  const crf = Number(document.getElementById("job-crf").value);
  const maxHeight = Number(document.getElementById("job-max-height").value);
  const tid = Number(document.getElementById("job-bili-tid").value);

  btn.disabled = true;
  try {
    let created;
    if (state.sourceMode === "youtube") {
      const url = document.getElementById("yt-url").value.trim();
      if (!url) throw new Error("请先粘贴 YouTube 视频链接");
      created = await api("/api/jobs/youtube", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url,
          auto_encode: autoEncode,
          auto_upload: autoUpload,
          translator_provider: translator,
          whisper_model: whisperModel,
          source_lang: sourceLang,
          subtitle_mode: subtitleMode,
          video_crf: crf,
          video_max_height: maxHeight,
          bili_tid: tid,
        }),
      });
      document.getElementById("yt-url").value = "";
    } else {
      const videoFile = fileInput.files[0];
      if (!videoFile) throw new Error("请先选择要上传的视频文件");
      const fd = new FormData();
      fd.append("video", videoFile);
      const coverFile = document.getElementById("upload-cover-file").files[0];
      const subFile = document.getElementById("upload-sub-file").files[0];
      if (coverFile) fd.append("cover", coverFile);
      if (subFile) fd.append("subtitle", subFile);
      fd.append("title", document.getElementById("upload-title").value.trim());
      fd.append("source_url", document.getElementById("upload-source-url").value.trim());
      fd.append("auto_encode", String(autoEncode));
      fd.append("auto_upload", String(autoUpload));
      fd.append("translator_provider", translator);
      fd.append("whisper_model", whisperModel);
      fd.append("source_lang", sourceLang);
      fd.append("subtitle_mode", subtitleMode);
      fd.append("video_crf", String(crf));
      fd.append("video_max_height", String(maxHeight));
      fd.append("bili_tid", String(tid));

      const pWrap = document.getElementById("upload-progress-wrap");
      const pBar = document.getElementById("upload-progress-bar");
      const pTxt = document.getElementById("upload-progress-text");
      pWrap.classList.remove("hidden");

      created = await new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/jobs/upload");
        xhr.upload.onprogress = ev => {
          if (ev.lengthComputable) {
            const pct = Math.round((ev.loaded / ev.total) * 100);
            pBar.style.width = `${pct}%`;
            pTxt.textContent = `${pct}%`;
          }
        };
        xhr.onload = () => {
          pWrap.classList.add("hidden");
          if (xhr.status === 401) {
            window.location.href = "/login?next=/studio";
            return;
          }
          if (xhr.status >= 200 && xhr.status < 300) {
            resolve(JSON.parse(xhr.responseText));
          } else {
            try { reject(new Error(JSON.parse(xhr.responseText).detail || xhr.statusText)); }
            catch { reject(new Error(xhr.statusText)); }
          }
        };
        xhr.onerror = () => { pWrap.classList.add("hidden"); reject(new Error("上传网络中断")); };
        xhr.send(fd);
      });

      fileInput.value = "";
      document.getElementById("upload-video-label").textContent = "点击选择或拖拽视频文件到此处（MP4 / MKV / WEBM / MOV）";
      document.getElementById("upload-title").value = "";
      document.getElementById("upload-source-url").value = "";
    }

    toast("任务已加入自动化流水线队列", "success");
    state.selectedJobId = created.id;
    switchTab("jobs");
    await refreshJobs();
    await selectJob(created.id);
  } catch (e) {
    toast(e.message, "error");
  } finally {
    btn.disabled = false;
  }
}

// ── Jobs Queue & Detail Workspace ────────────────────────────────────────────

async function refreshJobs() {
  try {
    state.jobs = await api("/api/jobs");
    document.getElementById("jobs-count-badge").textContent = String(state.jobs.length);
    renderJobList();
    if (state.selectedJobId) {
      const exists = state.jobs.some(j => j.id === state.selectedJobId);
      if (exists) await loadSelectedJobDetail(true);
    } else if (state.jobs.length > 0 && document.getElementById("tab-jobs").classList.contains("active")) {
      await selectJob(state.jobs[0].id);
    }
  } catch { /* ignore */ }
}

function renderJobList() {
  const listEl = document.getElementById("job-list");
  if (!state.jobs.length) {
    listEl.innerHTML = `<div class="empty-state">暂无任务，请先在「新建任务」中添加视频</div>`;
    return;
  }
  listEl.innerHTML = state.jobs.map(j => {
    const title = j.bili_title || j.orig_title || j.original_filename || j.source_url || j.id;
    const active = j.id === state.selectedJobId ? "active" : "";
    const statusText = STATUS_LABELS[j.status] || j.status;
    return `
      <div class="job-item ${active}" onclick="selectJob('${j.id}')">
        <div class="job-item-title" title="${escapeHtml(title)}">${escapeHtml(title)}</div>
        <div class="job-item-sub">
          <span class="status-badge status-${j.status}">${statusText}</span>
          <span>${j.source_type === "youtube" ? "YouTube" : "本地上传"} · ${j.translator_provider}</span>
        </div>
        <div class="meter"><div class="meter-fill" style="width:${j.progress || 0}%"></div></div>
      </div>`;
  }).join("");
}

async function selectJob(jobId) {
  state.selectedJobId = jobId;
  state.subDirty = false;
  state.metaDirty = false;
  state.lastSyncedSubSig = "";
  renderJobList();
  await loadSelectedJobDetail(false);
}

async function loadSelectedJobDetail(isPoll) {
  if (!state.selectedJobId) return;
  const j = await api(`/api/jobs/${state.selectedJobId}`);
  const prev = state.selectedJob;
  state.selectedJob = j;

  document.getElementById("job-detail-empty").classList.add("hidden");
  document.getElementById("job-detail-content").classList.remove("hidden");

  const badge = document.getElementById("d-status-badge");
  badge.className = `status-badge status-${j.status}`;
  badge.textContent = STATUS_LABELS[j.status] || j.status;

  document.getElementById("d-title").textContent = j.bili_title || j.orig_title || j.original_filename || j.source_url;
  document.getElementById("d-meta").textContent =
    `ID: ${j.id} · 时长 ${fmtDuration(j.duration)} · ${j.width}×${j.height} · 原体积 ${fmtSize(j.source_size_bytes)}` +
    (j.output_size_bytes ? ` → 成品 ${fmtSize(j.output_size_bytes)}` : "") +
    ` · 引擎: ${j.translator_provider} · 模型: ${j.whisper_model}`;

  document.getElementById("d-stage-label").textContent = j.stage_label || "";
  document.getElementById("d-progress-pct").textContent = `${Math.round(j.progress || 0)}%`;
  document.getElementById("d-progress-bar").style.width = `${j.progress || 0}%`;

  const errBox = document.getElementById("d-error-box");
  if (j.error_message) {
    errBox.textContent = `错误详情：${j.error_message}`;
    errBox.classList.remove("hidden");
  } else {
    errBox.classList.add("hidden");
  }

  const bvidBox = document.getElementById("d-bvid-box");
  if (j.bili_bvid) {
    bvidBox.innerHTML = `已投稿到 Bilibili：<a href="https://www.bilibili.com/video/${j.bili_bvid}" target="_blank" rel="noopener" style="color:var(--accent);font-weight:600;">${j.bili_bvid}</a>`;
    bvidBox.classList.remove("hidden");
  } else {
    bvidBox.classList.add("hidden");
  }

  const running = ["downloading", "transcribing", "translating", "encoding", "uploading", "queued", "queued_encode", "queued_upload"].includes(j.status);
  document.getElementById("btn-d-encode").disabled = running || !j.has_source || (j.subtitles || []).length === 0;
  document.getElementById("btn-d-encode-upload").disabled = running || !j.has_source || (j.subtitles || []).length === 0;
  document.getElementById("btn-d-upload-only").disabled = running || !j.has_output;
  document.getElementById("btn-d-retry").disabled = running;
  document.getElementById("btn-d-delete").disabled = running;

  const dlOut = document.getElementById("dl-output");
  const dlSrt = document.getElementById("dl-srt");
  const dlAss = document.getElementById("dl-ass");
  const cleanBtn = document.getElementById("btn-cleanup-src");
  dlOut.classList.toggle("hidden", !j.has_output);
  dlOut.href = `/api/jobs/${j.id}/media/output`;
  dlSrt.classList.toggle("hidden", (j.subtitles || []).length === 0);
  dlSrt.href = `/api/jobs/${j.id}/media/srt`;
  dlAss.classList.toggle("hidden", (j.subtitles || []).length === 0);
  dlAss.href = `/api/jobs/${j.id}/media/ass`;
  cleanBtn.classList.toggle("hidden", !(j.has_source && j.has_output));

  const vCard = document.getElementById("d-video-card");
  const vPlayer = document.getElementById("d-video-player");
  if (j.has_output) {
    vCard.classList.remove("hidden");
    const srcUrl = `/api/jobs/${j.id}/media/output?v=${j.output_size_bytes}`;
    if (vPlayer.dataset.loadedSrc !== srcUrl) {
      vPlayer.src = srcUrl;
      vPlayer.dataset.loadedSrc = srcUrl;
    }
    document.getElementById("d-size-compare").textContent =
      j.source_size_bytes > 0
        ? `原文件 ${fmtSize(j.source_size_bytes)} → 成品 ${fmtSize(j.output_size_bytes)} (${Math.round((j.output_size_bytes / j.source_size_bytes) * 100)}%)`
        : `成品体积 ${fmtSize(j.output_size_bytes)}`;
  } else {
    vCard.classList.add("hidden");
  }

  // Live & Full Logs
  const logsPre = document.getElementById("d-logs-pre");
  const liveLogsPre = document.getElementById("d-live-logs-pre");
  const liveDot = document.getElementById("d-live-dot");
  const logLines = (j.logs || []).map(l => {
    const dt = new Date(l.ts * 1000).toLocaleTimeString();
    return `[${dt}] [${l.level}] ${l.message}`;
  });
  const logText = logLines.length ? logLines.join("\n") : "等待日志输出...";
  logsPre.textContent = logText;
  logsPre.scrollTop = logsPre.scrollHeight;
  if (liveLogsPre) {
    liveLogsPre.textContent = logText;
    liveLogsPre.scrollTop = liveLogsPre.scrollHeight;
  }
  if (liveDot) {
    liveDot.className = "dot " + (running ? "online" : j.status === "failed" ? "offline" : "");
  }

  // Subtitles & Metadata sync
  const isNewJob = !prev || prev.id !== j.id;
  const serverSubSig = JSON.stringify(j.subtitles || []);
  const subsChanged = serverSubSig !== state.lastSyncedSubSig;
  if (!isPoll || isNewJob || (!state.subDirty && subsChanged)) {
    state.editingSubtitles = (j.subtitles || []).map(s => ({ ...s }));
    state.lastSyncedSubSig = serverSubSig;
    document.getElementById("d-sub-count").textContent = String(state.editingSubtitles.length);
    document.getElementById("d-subtitle-mode-select").value = j.subtitle_mode || "bilingual_zh_top";
    renderSubtitleTable();
  }

  const metaChanged =
    !prev ||
    prev.bili_title !== j.bili_title ||
    prev.bili_desc !== j.bili_desc ||
    prev.bili_tags !== j.bili_tags ||
    prev.has_cover !== j.has_cover ||
    prev.status !== j.status;
  if (!isPoll || isNewJob || (!state.metaDirty && metaChanged)) {
    document.getElementById("m-title").value = j.bili_title || j.orig_title || "";
    document.getElementById("m-tid").value = String(j.bili_tid || 231);
    document.getElementById("m-copyright").value = String(j.bili_copyright || 2);
    document.getElementById("m-source").value = j.bili_source || j.source_url || "";
    document.getElementById("m-tags").value = j.bili_tags || "";
    document.getElementById("m-desc").value = j.bili_desc || "";
    document.getElementById("m-crf").value = j.video_crf || 23;
    document.getElementById("m-max-height").value = j.video_max_height || 1080;

    const img = document.getElementById("m-cover-img");
    const empty = document.getElementById("m-cover-empty");
    if (j.has_cover) {
      img.src = `/api/jobs/${j.id}/media/cover?t=${Math.floor(j.updated_at)}`;
      img.classList.remove("hidden");
      empty.classList.add("hidden");
    } else {
      img.classList.add("hidden");
      empty.classList.remove("hidden");
    }
  }
}

function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, m => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m]));
}

function renderSubtitleTable() {
  const q = (document.getElementById("sub-search").value || "").trim().toLowerCase();
  const tbody = document.getElementById("sub-tbody");
  if (!state.editingSubtitles.length) {
    tbody.innerHTML = `<tr><td colspan="5" class="empty-state">尚未生成字幕，等待听译与翻译完成后即可在此编辑</td></tr>`;
    return;
  }

  const rows = [];
  state.editingSubtitles.forEach((s, idx) => {
    if (q && !(s.orig || "").toLowerCase().includes(q) && !(s.zh || "").toLowerCase().includes(q)) {
      return;
    }
    rows.push(`
      <tr>
        <td class="ts-cell">${idx + 1}</td>
        <td class="ts-cell">${fmtTime(s.start)}<br/>→ ${fmtTime(s.end)}</td>
        <td><textarea onchange="onSubEdit(${idx}, 'orig', this.value)">${escapeHtml(s.orig)}</textarea></td>
        <td><textarea onchange="onSubEdit(${idx}, 'zh', this.value)">${escapeHtml(s.zh)}</textarea></td>
        <td><button class="btn btn-danger-ghost btn-sm" onclick="removeSubRow(${idx})" title="删除此条">×</button></td>
      </tr>`);
  });
  tbody.innerHTML = rows.join("") || `<tr><td colspan="5" class="empty-state">未匹配到包含「${escapeHtml(q)}」的字幕</td></tr>`;
}

function onSubEdit(idx, field, val) {
  if (state.editingSubtitles[idx]) {
    state.editingSubtitles[idx][field] = val;
    state.subDirty = true;
  }
}

function removeSubRow(idx) {
  state.editingSubtitles.splice(idx, 1);
  state.subDirty = true;
  document.getElementById("d-sub-count").textContent = String(state.editingSubtitles.length);
  renderSubtitleTable();
}

async function saveSubtitles() {
  if (!state.selectedJobId) return;
  try {
    const mode = document.getElementById("d-subtitle-mode-select").value;
    await api(`/api/jobs/${state.selectedJobId}/subtitles`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subtitles: state.editingSubtitles, subtitle_mode: mode }),
    });
    state.subDirty = false;
    state.lastSyncedSubSig = JSON.stringify(state.editingSubtitles);
    toast("双语字幕已保存，已更新 SRT 与 ASS 文件", "success");
    await loadSelectedJobDetail(true);
  } catch (e) { toast(e.message, "error"); }
}

async function saveMetadata() {
  if (!state.selectedJobId) return;
  try {
    await api(`/api/jobs/${state.selectedJobId}/metadata`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        bili_title: document.getElementById("m-title").value.trim(),
        bili_tid: Number(document.getElementById("m-tid").value),
        bili_copyright: Number(document.getElementById("m-copyright").value),
        bili_source: document.getElementById("m-source").value.trim(),
        bili_tags: document.getElementById("m-tags").value.trim(),
        bili_desc: document.getElementById("m-desc").value.trim(),
        video_crf: Number(document.getElementById("m-crf").value) || 23,
        video_max_height: Number(document.getElementById("m-max-height").value) || 1080,
      }),
    });
    toast("B 站投稿信息与压制参数已保存", "success");
    state.metaDirty = false;
    await refreshJobs();
  } catch (e) { toast(e.message, "error"); }
}

async function uploadCustomCover() {
  const input = document.getElementById("m-cover-upload");
  const f = input.files[0];
  if (!f || !state.selectedJobId) return;
  const fd = new FormData();
  fd.append("file", f);
  try {
    await api(`/api/jobs/${state.selectedJobId}/cover`, { method: "POST", body: fd });
    toast("封面更换成功", "success");
    await loadSelectedJobDetail(false);
  } catch (e) { toast(e.message, "error"); }
  input.value = "";
}

async function triggerEncode(autoUpload) {
  if (!state.selectedJobId) return;
  if (state.subDirty) await saveSubtitles();
  try {
    await api(`/api/jobs/${state.selectedJobId}/encode`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ auto_upload: autoUpload }),
    });
    toast(autoUpload ? "已加入双语压制 + B 站自动投稿队列" : "已加入双语压制队列", "success");
    await refreshJobs();
  } catch (e) { toast(e.message, "error"); }
}

async function triggerUploadOnly() {
  if (!state.selectedJobId) return;
  try {
    await api(`/api/jobs/${state.selectedJobId}/upload-bili`, { method: "POST" });
    toast("已加入 B 站投稿队列", "success");
    await refreshJobs();
  } catch (e) { toast(e.message, "error"); }
}

async function retranslateSelected() {
  const provider = document.getElementById("retranslate-provider").value;
  return retranslateJob(provider);
}

async function retranslateJob(provider) {
  if (!state.selectedJobId) return;
  try {
    await api(`/api/jobs/${state.selectedJobId}/retranslate`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ translator_provider: provider }),
    });
    state.subDirty = false;
    toast(`已触发使用 ${provider} 重新翻译`, "success");
    await refreshJobs();
  } catch (e) { toast(e.message, "error"); }
}

async function triggerRetry() {
  if (!state.selectedJobId) return;
  try {
    await api(`/api/jobs/${state.selectedJobId}/retry`, { method: "POST" });
    toast("任务已重新排队", "success");
    await refreshJobs();
  } catch (e) { toast(e.message, "error"); }
}

async function cleanupSource() {
  if (!state.selectedJobId) return;
  try {
    const res = await api(`/api/jobs/${state.selectedJobId}/cleanup-source`, { method: "POST" });
    toast(`已清理原视频，释放 ${res.freed_mb} MB`, "success");
    await loadSelectedJobDetail(true);
    refreshStats();
  } catch (e) { toast(e.message, "error"); }
}

async function deleteSelectedJob() {
  if (!state.selectedJobId) return;
  if (!confirm("确定删除该任务及其所有视频和字幕文件吗？")) return;
  try {
    await api(`/api/jobs/${state.selectedJobId}`, { method: "DELETE" });
    toast("任务已删除");
    state.selectedJobId = null;
    state.selectedJob = null;
    document.getElementById("job-detail-content").classList.add("hidden");
    document.getElementById("job-detail-empty").classList.remove("hidden");
    await refreshJobs();
    refreshStats();
  } catch (e) { toast(e.message, "error"); }
}

function toggleLiveLogExpand() {
  const pre = document.getElementById("d-live-logs-pre");
  const btn = document.getElementById("btn-toggle-live-log");
  const expanded = pre.classList.toggle("expanded");
  btn.textContent = expanded ? "收起" : "展开";
  pre.scrollTop = pre.scrollHeight;
}

// ── Init & Polling ───────────────────────────────────────────────────────────

async function init() {
  ["m-title", "m-tid", "m-copyright", "m-source", "m-tags", "m-desc", "m-crf", "m-max-height"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { state.metaDirty = true; });
  });
  await loadTids();
  await loadProviders();
  await loadSettings();
  await refreshBiliStatus();
  await refresh2FAStatus();
  await refreshStats();
  await refreshJobs();

  // Support deep links like /studio#jobs, /studio#security, /studio#bilibili
  const hashTab = (window.location.hash || "").replace("#", "");
  if (["create", "jobs", "bilibili", "settings", "security"].includes(hashTab)) {
    switchTab(hashTab);
  }

  setInterval(refreshStats, 3000);
  setInterval(() => {
    if (document.getElementById("tab-jobs").classList.contains("active")) {
      refreshJobs();
    }
  }, 2000);
}

init();
