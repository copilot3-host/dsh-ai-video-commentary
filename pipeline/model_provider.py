"""三槽位大模型路由：统一模型 ID 归一化、OpenAI 兼容接口（含多模型独立网关）与本机 CLI 桥接。

只使用 Python 标准库，可被 review_flow.py / runner.py / model_probe.py 直接导入。
不记录、不输出任何网关密钥。
"""
from __future__ import annotations

import base64
import glob
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import zlib
from pathlib import Path

# ── 默认值与槽位 ────────────────────────────────────────────────────────────

DEFAULT_VISION_MODEL = os.environ.get("DSH_AI_VIDEO_VISION_MODEL", "")
DEFAULT_PLOT_MODEL = os.environ.get("DSH_AI_VIDEO_PLOT_MODEL", "")
DEFAULT_COPY_MODEL = os.environ.get("DSH_AI_VIDEO_TEXT_MODEL") or os.environ.get("DSH_AI_VIDEO_COPY_MODEL", "")
SLOT_FALLBACK = {"vision": DEFAULT_VISION_MODEL, "plot": DEFAULT_PLOT_MODEL,
                 "copy": DEFAULT_COPY_MODEL, "text": DEFAULT_COPY_MODEL}

CLI_PROVIDERS_META = (
    {
        "id": "codex",
        "name": "Codex CLI",
        "desc": "通过本机已登录的 OpenAI Codex CLI 调用（剧情/写稿）",
        "presets": ["gpt-6.3-astra", "gpt-5.4", "gpt-5.3-codex", "o3"],
    },
    {
        "id": "agy",
        "name": "Antigravity CLI",
        "desc": "通过本机已登录的 Antigravity (agy) CLI 调用（剧情/写稿）",
        "presets": ["gemini-4-neon-high", "gemini-4-neon-medium", "gemini-3.1-pro-high", "gemini-3.1-flash"],
    },
    {
        "id": "workbuddy",
        "name": "WorkBuddy 模型（CodeBuddy CLI）",
        "desc": "通过本机 WorkBuddy 内置 CodeBuddy CLI 调用（剧情/写稿）",
        "presets": ["deepseek-v4.1-flash", "hy4.1-flash", "qwen4-max", "minimax-m4", "kimi-k3.2-flash", "glm-5.4", "deepseek-v4-pro"],
    },
    {
        "id": "mcode",
        "name": "MiniMax CLI",
        "desc": "通过本机已登录的 MiniMax Code (mcode) CLI 调用（剧情/写稿）",
        "presets": ["MiniMax-M4", "MiniMax-M4-highspeed"],
    },
)


def normalize_model_id(raw: object) -> str:
    return str(raw or "").strip()


def _config_file_path() -> Path:
    explicit = os.environ.get("DSH_AI_VIDEO_CONFIG_FILE", "").strip()
    if explicit:
        return Path(explicit)
    return Path(__file__).resolve().parent.parent / "config.local.json"


def load_custom_models() -> list[dict]:
    """从本机配置文件读取用户通过界面添加的 customModels（绝不打印 apiKey）。"""
    path = _config_file_path()
    try:
        raw = path.read_text(encoding="utf-8-sig")
        data = json.loads(raw)
    except Exception:  # noqa: BLE001
        return []
    rows = data.get("customModels") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        mid = normalize_model_id(row.get("id"))
        if not mid or mid in seen:
            continue
        seen.add(mid)
        source = str(row.get("source") or ("api" if not mid.startswith("cli:") else cli_provider(mid)[0])).strip().lower()
        if source == "codebuddy":
            source = "workbuddy"
        slots = [str(s) for s in (row.get("slots") or []) if s in ("vision", "plot", "copy")]
        if not slots:
            slots = ["plot", "copy"] if mid.startswith("cli:") else ["vision", "plot", "copy"]
        out.append({
            "id": mid,
            "label": str(row.get("label") or mid).strip() or mid,
            "source": source,
            "model": normalize_model_id(row.get("model")) or (cli_provider(mid)[1] if mid.startswith("cli:") else mid),
            "gateway": str(row.get("gateway") or "").strip().rstrip("/"),
            "apiKey": str(row.get("apiKey") or "").strip(),
            "slots": slots,
        })
    return out


def resolve_gateway_route(model: str, default_gateway: str = "", default_key: str = "") -> tuple[str, str, str]:
    """按 customModels 解析单个 API 模型的 (gateway, api_key, upstream_model_id)。"""
    mid = normalize_model_id(model)
    gw = (default_gateway or os.environ.get("DSH_AI_VIDEO_GATEWAY") or "").strip().rstrip("/")
    key = default_key if default_key else (os.environ.get("DSH_AI_VIDEO_GATEWAY_KEY") or "")
    for row in load_custom_models():
        if row["id"] == mid and row["source"] == "api":
            route_gw = row["gateway"] or gw
            route_key = row["apiKey"] or (key if (not row["gateway"] or row["gateway"] == gw) else "")
            upstream = row["model"] or mid
            return route_gw, route_key, upstream
    return gw, key, mid


def model_info(model: str) -> dict:
    model = normalize_model_id(model)
    custom_map = {row["id"]: row for row in load_custom_models()}
    custom = custom_map.get(model)
    if model.startswith("cli:"):
        prov, sub = cli_provider(model)
        channel_map = {
            "codex": "Codex CLI",
            "agy": "Antigravity CLI",
            "workbuddy": "WorkBuddy CLI",
            "codebuddy": "WorkBuddy CLI",
            "mcode": "MiniMax CLI",
        }
        channel = channel_map.get(prov, "本机 CLI")
        base_label = (custom.get("label") if custom else "") or sub or model
        label = f"{base_label} ({channel})" if channel not in base_label else base_label
        return {
            "label": label, "channel": channel, "costTag": "本机 CLI",
            "supportsVision": False, "group": "cli",
        }
    if custom:
        label = custom.get("label") or model
        if custom.get("model") and custom["model"] != label:
            label = f"{label} ({custom['model']})"
        return {
            "label": label, "channel": "自定义 API", "costTag": "自定义",
            "supportsVision": "vision" in (custom.get("slots") or []), "group": "custom",
        }
    return {
        "label": model, "channel": "自有 API", "costTag": "自定义",
        "supportsVision": True, "group": "other",
    }


def is_cli_model(model: str) -> bool:
    return normalize_model_id(model).startswith("cli:")


def cli_provider(model: str) -> tuple[str, str]:
    """拆出 (provider, 子模型名)，例如 cli:agy/gemini-4-neon-high → (agy, gemini-4-neon-high)。"""
    value = normalize_model_id(model)
    if not value.startswith("cli:"):
        return "", ""
    provider, _, sub = value[4:].partition("/")
    prov = provider.lower()
    if prov == "codebuddy":
        prov = "workbuddy"
    return prov, sub.strip()


def is_gateway_model(model: str) -> bool:
    return bool(normalize_model_id(model)) and not is_cli_model(model)


# ── 推理开关兼容策略 ────────────────────────────────────────────────────────

_DISABLE_REASONING_PREFIXES = ("deepseek-account/",)
_DISABLE_REASONING_EXACT = {"workbuddy/deepseek-v4.1-flash"}


def supports_disable_reasoning(model: str) -> bool:
    """仅对实测支持 reasoning_effort="none" 的模型返回 True；minimax/* 绝不传。"""
    value = normalize_model_id(model).lower()
    if "minimax" in value:
        return False
    return value.startswith(_DISABLE_REASONING_PREFIXES) or value in _DISABLE_REASONING_EXACT


def apply_reasoning_policy(payload: dict, model: str, effort: str = "none") -> dict:
    """按模型兼容矩阵写入/移除 reasoning_effort。"""
    value = str(effort or "").strip().lower()
    normalized = normalize_model_id(model).lower()
    if "minimax" in normalized or not supports_disable_reasoning(model) \
            or value in ("", "default", "auto"):
        payload.pop("reasoning_effort", None)
        return payload
    payload["reasoning_effort"] = value
    return payload


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def open_gateway(request, timeout):
    # Never forward authentication to a redirect destination.
    return urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout)


def completion_url(gateway: str, model: str) -> str:
    if not gateway or not model:
        raise ValueError("请先在「＋ 增加 / 管理模型」或配置文件中填写 gateway 和模型 ID")
    return gateway.rstrip("/") + "/chat/completions"


def gateway_headers(key: str = "") -> dict:
    headers = {"content-type": "application/json"}
    if key:
        headers["authorization"] = f"Bearer {key}"
    return headers


# ── 错误归类 ────────────────────────────────────────────────────────────────

def _snippet(text: str, limit: int = 180) -> str:
    clean = str(text or "")
    secrets = []
    key = os.environ.get("DSH_AI_VIDEO_GATEWAY_KEY")
    if key:
        secrets.append(key)
    for row in load_custom_models():
        if row.get("apiKey"):
            secrets.append(row["apiKey"])
    for sec in secrets:
        if sec and len(sec) >= 4:
            clean = clean.replace(sec, "[redacted]")
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean[:limit]


def classify_gateway_error(model: str, status: int | None = None, body: str = "",
                           *, url: str = "") -> dict:
    """把网关 HTTP/连接错误归类成可行动的说明；code 为内部状态枚举。"""
    model = normalize_model_id(model)
    info = model_info(model)
    channel = info.get("channel") or "自有 API"
    raw = _snippet(body, 400)
    low = raw.lower()
    if "model must use provider/model format" in low or "provider/model" in low:
        return {
            "code": "invalid_model_id",
            "message": f"模型 ID 格式无效：{model}（{channel}）需要使用 provider/model 形式，例如 minimax/MiniMax-M4",
        }
    if "2056" in low or "quota" in low or "insufficient" in low or "balance" in low \
            or "额度" in raw or "余额" in raw or "usage limit" in low or "exceeded" in low:
        return {
            "code": "quota_exhausted",
            "message": f"模型额度/余额不足：{model}（{channel}）当前不可调用，请改选目录中其他可用模型或到对应渠道补充额度。详情：{raw or f'HTTP {status}'}",
        }
    if any(token in low for token in ("image", "vision", "multimodal", "图片")) and \
            any(token in low for token in ("unsupported", "not support", "不支持", "invalid", "not allowed")):
        return {
            "code": "unsupported_vision",
            "message": f"模型 {model}（{channel}）不支持图片输入，请改选支持视觉的模型。详情：{raw}",
        }
    if status == 404 or "not_found" in low or "not found" in low or "does not exist" in low \
            or "no such model" in low or "model_not_found" in low or "已下线" in raw or "offline" in low:
        return {
            "code": "offline",
            "message": f"模型 {model}（{channel}）不存在、已下线或当前渠道未提供。详情：{raw or f'HTTP {status}'}",
        }
    if "not support" in low or "unsupported" in low or "account" in low and "support" in low \
            or "当前账号不支持" in raw or "no access" in low or "permission" in low or status in (401, 403):
        return {
            "code": "unsupported",
            "message": f"当前账号不支持或无权使用模型 {model}（{channel}）。详情：{raw or f'HTTP {status}'}",
        }
    if status in (500, 502, 503, 504):
        return {
            "code": "gateway_error",
            "message": f"模型接口临时错误（HTTP {status}）：{model}（{channel}）。详情：{raw}",
        }
    return {
        "code": "error",
        "message": f"模型调用失败：{model}（{channel}）HTTP {status or '?'} {raw}",
    }


def gateway_unreachable_message(model: str = "", gateway: str = "") -> str:
    info = model_info(model) if model else {}
    channel = info.get("channel") or "自有 API"
    suffix = f"（当前模型 {normalize_model_id(model)} · {channel}）" if model else ""
    return f"无法连接模型接口{suffix}，请检查接口地址、网络和服务状态。"


class CliBridgeError(RuntimeError):
    status = "error"


class CliNotInstalled(CliBridgeError):
    status = "not_installed"


class CliQuotaError(CliBridgeError):
    status = "quota_exhausted"


class CliUnsupportedError(CliBridgeError):
    status = "unsupported"


class CliOfflineError(CliBridgeError):
    status = "offline"


def _windows_no_window() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0


def _candidate_cli_paths(provider: str) -> list[str]:
    if provider == "codebuddy":
        provider = "workbuddy"
    env_names = {
        "agy": ("DSH_AI_VIDEO_AGY_PATH",),
        "codex": ("DSH_AI_VIDEO_CODEX_PATH", "MULTICA_CODEX_PATH"),
        "workbuddy": ("DSH_AI_VIDEO_WORKBUDDY_PATH", "DSH_AI_VIDEO_CODEBUDDY_PATH", "MULTICA_CODEBUDDY_PATH"),
        "mcode": ("DSH_AI_VIDEO_MCODE_PATH",),
    }.get(provider, ())
    candidates: list[str] = []
    for env_name in env_names:
        val = os.environ.get(env_name, "").strip()
        if val:
            candidates.append(val)
    which_name = "codebuddy" if provider == "workbuddy" else provider
    which = shutil.which(which_name)
    if which:
        candidates.append(which)
    local = os.environ.get("LOCALAPPDATA", "")
    appdata = os.environ.get("APPDATA", "")
    home = os.environ.get("USERPROFILE") or str(Path.home())
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    if provider == "agy":
        candidates += [
            os.path.join(local, "agy", "bin", "agy.exe"),
            os.path.join(local, "agy", "bin", "agy.cmd"),
            os.path.join(home, ".local", "bin", "agy"),
            os.path.join(home, ".local", "bin", "agy.exe"),
            "/usr/local/bin/agy",
        ]
    elif provider == "codex":
        candidates += [
            os.path.join(appdata, "npm", "codex.cmd"),
            os.path.join(appdata, "npm", "codex.exe"),
            os.path.join(local, "Programs", "codex", "codex.exe"),
            os.path.join(home, ".codex", "bin", "codex.exe"),
            os.path.join(home, ".codex", "bin", "codex"),
            os.path.join(home, ".bun", "bin", "codex.exe"),
            os.path.join(local, "Microsoft", "WindowsApps", "codex.exe"),
        ]
        # 优先取最新安装的 Windows Store Codex 桌面版内置 CLI
        winapps = os.path.join(program_files, "WindowsApps")
        win_found = []
        try:
            for name in os.listdir(winapps):
                if name.lower().startswith("openai.codex_"):
                    exe = os.path.join(winapps, name, "app", "resources", "codex.exe")
                    if os.path.isfile(exe):
                        win_found.append((os.path.getmtime(exe), exe))
        except Exception:  # noqa: BLE001
            pass
        candidates += [exe for _mtime, exe in sorted(win_found, reverse=True)]
        candidates += glob.glob(os.path.join(winapps, "OpenAI.Codex_*", "app", "resources", "codex.exe"))
        # 兜底：本机 Codex 本地缓存 %LOCALAPPDATA%\OpenAI\Codex\bin\<hash>\codex.exe（取最新）
        codex_bin = os.path.join(local, "OpenAI", "Codex", "bin")
        try:
            found = []
            for name in os.listdir(codex_bin):
                exe = os.path.join(codex_bin, name, "codex.exe")
                if os.path.isfile(exe):
                    found.append((os.path.getmtime(exe), exe))
            candidates += [exe for _mtime, exe in sorted(found, reverse=True)]
        except Exception:  # noqa: BLE001
            pass
    elif provider == "workbuddy":
        wb_versions = os.path.join(home, ".workbuddy", "binaries", "node", "versions")
        candidates += [
            os.path.join(wb_versions, "current", "codebuddy.cmd"),
            os.path.join(wb_versions, "current", "codebuddy.exe"),
        ]
        try:
            wb_found = []
            for name in os.listdir(wb_versions):
                if name == "current":
                    continue
                for fn in ("codebuddy.cmd", "codebuddy.exe"):
                    exe = os.path.join(wb_versions, name, fn)
                    if os.path.isfile(exe):
                        wb_found.append((os.path.getmtime(exe), exe))
            candidates += [exe for _mtime, exe in sorted(wb_found, reverse=True)]
        except Exception:  # noqa: BLE001
            pass
        candidates += [
            os.path.join(appdata, "npm", "codebuddy.cmd"),
            os.path.join(appdata, "npm", "codebuddy.exe"),
            os.path.join(home, ".local", "bin", "codebuddy"),
        ]
    elif provider == "mcode":
        candidates += [
            os.path.join(appdata, "npm", "mcode.cmd"),
            os.path.join(appdata, "npm", "mcode.exe"),
            os.path.join(local, "Programs", "mcode", "mcode.exe"),
            os.path.join(local, "Programs", "MiniMax Code", "mcode.exe"),
            os.path.join(home, ".local", "bin", "mcode"),
        ]
    return candidates


def locate_cli(model_or_provider: str) -> str:
    value = normalize_model_id(model_or_provider)
    provider = cli_provider(value)[0] if value.startswith("cli:") else str(value or "").strip().lower()
    for candidate in _candidate_cli_paths(provider):
        if candidate and os.path.isfile(candidate):
            return candidate
    return ""


def detect_cli_providers() -> list[dict]:
    """返回四大本机 CLI 渠道的检测结果与推荐预设（不泄露本机用户名路径）。"""
    rows = []
    for meta in CLI_PROVIDERS_META:
        exe = locate_cli(meta["id"])
        rows.append({
            "id": meta["id"],
            "name": meta["name"],
            "desc": meta["desc"],
            "installed": bool(exe),
            "presets": list(meta["presets"]),
        })
    return rows


def _exec_argv(path: str, args: list[str]) -> list[str]:
    if os.name == "nt" and os.path.splitext(path)[1].lower() in (".cmd", ".bat"):
        cmdline = subprocess.list2cmdline([path] + list(args))
        return ["cmd.exe", "/d", "/s", "/c", cmdline]
    return [path] + list(args)


def _combine_prompt(prompt: str, system: str = "", json_mode: bool = False) -> str:
    parts = []
    if system:
        parts.append("【系统要求】\n" + system.strip())
    if json_mode:
        parts.append("【输出格式要求】只输出一个合法 JSON 对象，不要 Markdown 代码块或任何解释文字。")
    parts.append(str(prompt or ""))
    return "\n\n".join(parts)


def _classify_cli_failure(provider: str, model: str, text: str, code: int | None = None) -> CliBridgeError:
    raw = _snippet(text, 500)
    low = raw.lower()
    display = normalize_model_id(model)
    if any(token in low for token in (
        "usage limit", "quota", "rate limit", "too many requests", "exceeded your", "credits",
        "额度", "余额", "limit reached", "try again at", "429",
    )):
        return CliQuotaError(
            f"本机 {provider} CLI（{display}）额度/配额已用尽：{raw}（请切换到其他可用模型，或等额度恢复后重试）"
        )
    if any(token in low for token in ("not logged in", "login", "log in", "unauthenticated", "unauthorized", "401", "auth")):
        return CliOfflineError(
            f"本机 {provider} CLI（{display}）未登录或登录已失效：请先在终端或桌面客户端完成登录。详情：{raw}"
        )
    if any(token in low for token in ("unknown model", "invalid model", "model not found", "not supported", "unsupported model", "does not support")):
        return CliUnsupportedError(f"本机 {provider} CLI 不支持模型 {display}：{raw}")
    if code == 124 or "timed out" in low or "timeout" in low:
        return CliOfflineError(f"本机 {provider} CLI（{display}）调用超时：{raw or '请检查网络或稍后重试'}")
    if any(token in low for token in ("loadcodeassist", "fetchavailablemodels", "eof", "network", "connection", "getaddrinfo", "unreachable", "fetch failed")):
        return CliOfflineError(f"本机 {provider} CLI（{display}）网络/服务暂时不可用：{raw}")
    return CliBridgeError(f"本机 {provider} CLI（{display}）调用失败（exit {code}）：{raw or '无输出'}")


def _extract_cli_text(provider: str, stdout: str, stderr: str, outfile: str = "") -> str:
    if provider == "agy":
        result = None
        for line in str(stdout or "").splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                item = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(item, dict) and item.get("event") == "result":
                result = item.get("result") or {}
        if isinstance(result, dict):
            response = str(result.get("response") or "")
            if result.get("status") == "SUCCESS" and response.strip():
                return response.strip()
            detail = response or str(result.get("error") or result.get("status") or "")
            raise _classify_cli_failure(provider, "cli:agy", detail or stderr or stdout, 1)
        if str(stdout or "").strip() and not str(stderr or "").strip():
            return str(stdout).strip()
        raise _classify_cli_failure(provider, "cli:agy", stderr or stdout, 1)
    if outfile:
        try:
            content = Path(outfile).read_text(encoding="utf-8", errors="replace").strip()
            if content:
                return content
        except Exception:  # noqa: BLE001
            pass
    text = str(stdout or "").strip()
    if text:
        return text
    raise _classify_cli_failure(provider, f"cli:{provider}", stderr or stdout, 1)


def _cli_model_arg(provider: str, submodel: str) -> str:
    """mcode CLI 要求 --model 使用 provider/model（或 provider/model#variant）。"""
    value = str(submodel or "").strip()
    if provider == "mcode" and value and "/" not in value:
        return f"minimax/{value}"
    return value


def cli_chat(model: str, prompt: str, *, system: str = "", json_mode: bool = False,
             timeout: int = 240) -> str:
    """通过本机 CLI 非交互调用强模型（长 prompt 全部走 stdin）。"""
    model = normalize_model_id(model)
    provider, submodel = cli_provider(model)
    if provider not in ("agy", "codex", "workbuddy", "mcode") or not submodel:
        raise CliUnsupportedError(
            f"不支持的本机 CLI 模型：{model}（可用格式 cli:codex/<model>、cli:agy/<model>、cli:workbuddy/<model>、cli:mcode/<model>）"
        )
    if os.environ.get("DSH_AI_VIDEO_ALLOW_CLI") != "1":
        raise CliUnsupportedError("本机 CLI 默认关闭，请在「＋ 增加 / 管理模型」中开启本机 CLI 通道")
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.:/-]*", submodel):
        raise CliUnsupportedError("无效的 CLI 模型名")
    exe = locate_cli(model)
    if not exe:
        raise CliNotInstalled(
            f"未安装本机 {provider} CLI，无法使用模型 {model}；请安装并登录对应客户端/CLI，或改选 API 模型"
        )
    combined = _combine_prompt(prompt, system, json_mode)
    env = dict(os.environ)
    env.pop("DSH_AI_VIDEO_GATEWAY_KEY", None)
    env.setdefault("NO_COLOR", "1")
    started = time.time()
    last_error: CliBridgeError | None = None
    for attempt in range(2):
        with tempfile.TemporaryDirectory(prefix="aiv-cli-") as tmp:
            outfile = os.path.join(tmp, "last-message.txt")
            if provider == "agy":
                argv = [exe, "-p=", "--model", submodel, "--input-format", "stream-json",
                        "--output-format", "stream-json", "--disable-slash-commands"]
                stdin_text = json.dumps({"event": "user", "message": {"role": "user", "content": combined}},
                                        ensure_ascii=False) + "\n"
            elif provider == "codex":
                argv = [exe, "exec", "--model", submodel, "--skip-git-repo-check",
                        "--sandbox", "read-only", "--color", "never",
                        "--output-last-message", outfile, "-"]
                stdin_text = combined
            elif provider == "workbuddy":
                argv = [exe, "-p", "--output-format", "text", "--tools", "", "--model", submodel]
                stdin_text = combined
            else:  # mcode
                argv = [exe, "exec", "--model", _cli_model_arg(provider, submodel), "--output-format", "text",
                        "--prompt-mode", "tui", "--permission", "off", "--input", "-"]
                stdin_text = combined
            cmd = _exec_argv(exe, argv[1:]) if argv[0] == exe else argv
            try:
                proc = subprocess.run(
                    cmd, input=stdin_text.encode("utf-8", "replace"),
                    capture_output=True, timeout=max(10, int(timeout)),
                    cwd=tmp, env=env, creationflags=_windows_no_window(),
                )
            except subprocess.TimeoutExpired as error:
                last_error = CliOfflineError(
                    f"本机 {provider} CLI（{model}）调用超时（{max(10, int(timeout))}s），已中止；请稍后重试或切换模型"
                )
                raise last_error from error
            except FileNotFoundError as error:
                raise CliNotInstalled(f"未找到本机 {provider} CLI 可执行文件（模型 {model}）") from error
            except OSError as error:
                raise CliBridgeError(f"无法启动本机 {provider} CLI（{model}）：{error}") from error
            stdout = (proc.stdout or b"").decode("utf-8", "replace")
            stderr = (proc.stderr or b"").decode("utf-8", "replace")
            if proc.returncode != 0:
                last_error = _classify_cli_failure(provider, model, stderr or stdout, proc.returncode)
            else:
                try:
                    text = _extract_cli_text(provider, stdout, stderr, outfile if provider == "codex" else "")
                except CliBridgeError as error:
                    last_error = error
                else:
                    elapsed = time.time() - started
                    if text.strip():
                        return text
                    last_error = CliBridgeError(
                        f"本机 {provider} CLI（{model}）返回空正文（用时 {elapsed:.1f}s）；"
                        "若为 JSON 模式请检查输出约束，或切换模型重试"
                    )
        if attempt == 0 and isinstance(last_error, CliOfflineError) and "超时" not in str(last_error):
            time.sleep(2.0)
            continue
        break
    raise last_error or CliBridgeError(f"本机 {provider} CLI（{model}）调用失败")


def cli_bridge_chat(model: str, prompt: str, **kwargs) -> str:
    return cli_chat(model, prompt, **kwargs)


# ── 网关通道（供探活/目录使用；review_flow 自己保留重试循环）─────────────────

def _red_png_data_uri() -> str:
    """生成 16x16 纯红 PNG（视觉探活用），不依赖第三方库/外部文件。"""
    width = height = 16
    raw = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n"
           + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(raw, 9))
           + chunk(b"IEND", b""))
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")


_RED_PNG_URI = ""


def gateway_probe(model: str, kind: str = "text", *, gateway: str = "", key: str = "",
                  timeout: float = 20.0) -> dict:
    model = normalize_model_id(model)
    route_gw, route_key, upstream = resolve_gateway_route(model, default_gateway=gateway, default_key=key)
    started = time.time()
    result = {"model": model, "kind": kind, "ok": False, "status": "error",
              "latencyMs": 0, "message": "", "channel": model_info(model).get("channel") or ""}
    if is_cli_model(model):
        if kind == "vision":
            result.update(status="unsupported",
                          message=f"画面识别模型 {model} 是本机文本 CLI 模型，不支持图片输入，请改选支持视觉的 API 模型")
        else:
            result.update(status="unsupported", message="CLI 模型请使用 /models/probe 的 CLI 探活通道")
        return result
    if not route_gw:
        result.update(message="请先在「＋ 增加 / 管理模型」或配置文件中设置 API 接口地址（gateway）")
        return result
    global _RED_PNG_URI
    if kind == "vision":
        if not _RED_PNG_URI:
            _RED_PNG_URI = _red_png_data_uri()
        payload = {
            "model": upstream,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": "这张图是什么颜色？只回复两个字颜色名。"},
                {"type": "image_url", "image_url": {"url": _RED_PNG_URI}},
            ]}],
            "temperature": 0.1,
            "max_tokens": 1024,
        }
    else:
        payload = {
            "model": upstream,
            "messages": [{"role": "user", "content": "只回复：OK"}],
            "temperature": 0.1,
            "max_tokens": 64,
        }
        apply_reasoning_policy(payload, upstream, "none")
    request = urllib.request.Request(
        f"{route_gw}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=gateway_headers(route_key),
        method="POST",
    )
    try:
        with open_gateway(request, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        result["latencyMs"] = int((time.time() - started) * 1000)
        if isinstance(data, dict) and data.get("error"):
            info = classify_gateway_error(model, None, json.dumps(data.get("error"), ensure_ascii=False))
            result.update(status=info["code"] if info["code"] in ("quota_exhausted", "unsupported", "offline") else "error",
                          message=info["message"])
            return result
        choices = data.get("choices") if isinstance(data, dict) else None
        item = (choices or [{}])[0] if isinstance(choices, list) and choices else {}
        msg = item.get("message") or {}
        content = msg.get("content")
        if isinstance(content, list):
            content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
        text = str(content or "").strip()
        if text:
            result.update(ok=True, status="ok", message=f"探活成功：{text[:40]}")
        else:
            finish = str(item.get("finish_reason") or "unknown")
            reasoning_tokens = int(((data.get("usage") or {}).get("completion_tokens_details") or {}).get("reasoning_tokens") or 0)
            result.update(status="error",
                          message=f"模型返回空正文（finish_reason={finish}，reasoning_tokens={reasoning_tokens}）")
        return result
    except urllib.error.HTTPError as error:
        body = ""
        try:
            body = error.read().decode("utf-8", "replace")
        except Exception:  # noqa: BLE001
            pass
        info = classify_gateway_error(model, error.code, body)
        status_map = {"quota_exhausted": "quota_exhausted", "unsupported_vision": "unsupported",
                      "offline": "offline", "unsupported": "unsupported"}
        result.update(status=status_map.get(info["code"], "error"),
                      latencyMs=int((time.time() - started) * 1000), message=info["message"])
        return result
    except Exception as error:  # noqa: BLE001
        reason = str(error)
        offline = any(token in reason.lower() for token in ("10061", "refused", "timed out", "timeout", "getaddrinfo", "reset", "unreachable"))
        result.update(status="offline" if offline else "error",
                      latencyMs=int((time.time() - started) * 1000),
                      message=gateway_unreachable_message(model, route_gw) if offline else f"模型探活失败：{reason}")
        return result


def probe_model(model: str, kind: str = "text", *, gateway: str = "", key: str = "",
                timeout: float = 25.0) -> dict:
    model = normalize_model_id(model)
    if not model:
        return {"model": "", "kind": kind, "ok": False, "status": "error", "latencyMs": 0,
                "message": "未选择模型"}
    if kind == "vision" and is_cli_model(model):
        return {"model": model, "kind": kind, "ok": False, "status": "unsupported", "latencyMs": 0,
                "message": f"画面识别模型 {model} 是本机文本 CLI 模型，不支持图片输入，请改选支持视觉的 API 模型"}
    if is_cli_model(model):
        started = time.time()
        try:
            cli_chat(model, "只回复两个字：可用", timeout=min(30.0, float(timeout)))
            return {"model": model, "kind": kind, "ok": True, "status": "ok",
                    "latencyMs": int((time.time() - started) * 1000),
                    "channel": model_info(model).get("channel") or "本机 CLI",
                    "message": "本机 CLI 探活成功"}
        except CliBridgeError as error:
            return {"model": model, "kind": kind, "ok": False, "status": error.status,
                    "latencyMs": int((time.time() - started) * 1000),
                    "channel": model_info(model).get("channel") or "本机 CLI",
                    "message": str(error)}
        except Exception as error:  # noqa: BLE001
            return {"model": model, "kind": kind, "ok": False, "status": "error",
                    "latencyMs": int((time.time() - started) * 1000),
                    "channel": model_info(model).get("channel") or "本机 CLI",
                    "message": f"本机 CLI 探活失败：{type(error).__name__}: {error}"}
    return gateway_probe(model, "vision" if kind == "vision" else "text",
                         gateway=gateway, key=key, timeout=timeout)


# ── 目录（供 /models 使用）──────────────────────────────────────────────────

def fetch_gateway_models(gateway: str = "", key: str = "", timeout: float = 5.0) -> tuple[list[str], str]:
    gateway = (gateway or os.environ.get("DSH_AI_VIDEO_GATEWAY") or "").rstrip("/")
    if not gateway:
        return [], "未设置 gateway"
    try:
        req = urllib.request.Request(f"{gateway}/models", headers={"authorization": f"Bearer {key}"} if key else {})
        with open_gateway(req, timeout=timeout) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        return [str(item.get("id") or "") for item in (data.get("data") or []) if isinstance(item, dict) and item.get("id")], ""
    except Exception as error:  # noqa: BLE001
        return [], str(error)


def build_catalog(*, gateway: str = "", key: str = "", gateway_ids: list[str] | None = None,
                  gateway_error: str = "") -> dict:
    """合并：默认槽位模型 + 用户添加的 customModels（API/CLI）+ 远端 /models。"""
    if gateway_ids is None:
        gateway_ids, gateway_error = fetch_gateway_models(gateway, key)
    remote = [m for m in gateway_ids if m and not is_cli_model(m)]
    allow_cli = os.getenv("DSH_AI_VIDEO_ALLOW_CLI") == "1"
    customs = load_custom_models()
    defaults = {
        "vision": os.environ.get("DSH_AI_VIDEO_VISION_MODEL", ""),
        "plot": os.environ.get("DSH_AI_VIDEO_PLOT_MODEL", ""),
        "copy": os.environ.get("DSH_AI_VIDEO_TEXT_MODEL") or os.environ.get("DSH_AI_VIDEO_COPY_MODEL", ""),
    }
    catalog = {}
    for slot, default in defaults.items():
        slot_customs = [
            row["id"] for row in customs
            if slot in row["slots"] and (not is_cli_model(row["id"]) or (allow_cli and slot != "vision"))
        ]
        entries = []
        for model in dict.fromkeys([default, *slot_customs, *remote]):
            if not model:
                continue
            if is_cli_model(model) and (slot == "vision" or not allow_cli):
                continue
            entries.append({"id": model, **model_info(model), "available": True,
                            "recommended": model == default, "statusNote": ""})
        catalog[slot] = entries
    return {
        "catalog": catalog,
        "defaults": defaults,
        "allowLocalCli": allow_cli,
        "cliProviders": detect_cli_providers(),
        "gateway": {"ok": not gateway_error, "count": len(remote), "error": gateway_error},
    }


def probe_many(spec: dict, *, gateway: str = "", key: str = "", timeout: float = 25.0) -> dict:
    """对 { visionModel, plotModel, copyModel } 或单个 { model, kind } 做轻量探活。"""
    jobs: list[tuple[str, str]] = []
    if spec.get("model"):
        jobs.append((str(spec.get("kind") or "text").strip().lower() or "text", str(spec.get("model"))))
    else:
        mapping = (("vision", spec.get("visionModel")), ("plot", spec.get("plotModel")), ("copy", spec.get("copyModel")))
        for slot, value in mapping:
            if value is not None and str(value).strip():
                jobs.append((slot, str(value)))
    if not jobs:
        return {"ok": True, "allOk": False, "results": {}, "message": "未提供要探活的模型"}
    from concurrent.futures import ThreadPoolExecutor  # noqa: PLC0415
    results: dict[str, dict] = {}

    def run(job: tuple[str, str]) -> tuple[str, dict]:
        slot, model = job
        kind = "vision" if slot == "vision" else ("text" if slot in ("plot", "copy") else slot)
        return slot, probe_model(normalize_model_id(model), kind, gateway=gateway, key=key, timeout=timeout)

    with ThreadPoolExecutor(max_workers=min(3, len(jobs))) as pool:
        for slot, item in pool.map(run, jobs):
            results[slot] = item
    return {"ok": True, "allOk": all(item.get("ok") for item in results.values()), "results": results}
