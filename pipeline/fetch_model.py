#!/usr/bin/env python3
"""faster-whisper 模型下载助手（hf-mirror 直连 + 断点续传 + sha256 校验 + HF 缓存安装）。

背景：`huggingface_hub` 走 HuggingFace 的 Xet 后端在 hf-mirror 上可能长时间停在
0 字节且不报错；本脚本改用镜像的 REST API 列出文件、用 curl 直连下载，再按
HF 缓存目录结构安装，供 faster-whisper 直接离线加载。

用法：
    python pipeline/fetch_model.py --check                 # 查看各档位缓存状态
    python pipeline/fetch_model.py --model medium          # 下载并安装 medium
    python pipeline/fetch_model.py --model medium --verify # 额外校验 model.bin sha256
    python pipeline/fetch_model.py --model large-v3         # 下载 large-v3
    python pipeline/fetch_model.py --model tiny --mirror https://hf-mirror.com

默认缓存目录：DSH_AI_VIDEO_MODEL_DIR 或 ~/Documents/DSH AI视频解说/.models
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

# faster-whisper 官方 CTranslate2 模型：短名 -> HF 仓库
MODEL_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "tiny.en": "Systran/faster-whisper-tiny.en",
    "base": "Systran/faster-whisper-base",
    "base.en": "Systran/faster-whisper-base.en",
    "small": "Systran/faster-whisper-small",
    "small.en": "Systran/faster-whisper-small.en",
    "medium": "Systran/faster-whisper-medium",
    "medium.en": "Systran/faster-whisper-medium.en",
    "large-v1": "Systran/faster-whisper-large-v1",
    "large-v2": "Systran/faster-whisper-large-v2",
    "large-v3": "Systran/faster-whisper-large-v3",
}
DEFAULT_MIRRORS = ["https://hf-mirror.com", "https://huggingface.co"]
REQUIRED_FILES = ("model.bin", "config.json", "tokenizer.json", "vocabulary.txt")

# 控制台可能是 GBK：统一改成 UTF-8 + 替换不可编码字符，避免 UnicodeEncodeError。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        pass


def log(message: str) -> None:
    print(message, flush=True)


def resolve_repo(model: str) -> str:
    value = str(model or "").strip()
    if "/" in value:
        return value
    repo = MODEL_REPOS.get(value.lower())
    if not repo:
        raise RuntimeError(f"未知模型档位：{model}（可选：{', '.join(MODEL_REPOS)}，或直接给仓库名 org/repo）")
    return repo


def resolve_root(root: str | None) -> Path:
    if root:
        return Path(root).expanduser()
    env = os.environ.get("DSH_AI_VIDEO_MODEL_DIR")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Documents" / "DSH AI视频解说" / ".models"


def repo_cache_dir(root: Path, repo: str) -> Path:
    org, name = repo.split("/", 1)
    return root / f"models--{org}--{name}"


def fetch_json(url: str, timeout: int = 30) -> dict:
    request = urllib.request.Request(url, headers={"user-agent": "dsh-ai-video-model-fetch/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def pick_mirror(mirrors: list[str], repo: str) -> tuple[str, dict]:
    errors = []
    for mirror in mirrors:
        mirror = mirror.rstrip("/")
        try:
            data = fetch_json(f"{mirror}/api/models/{repo}?blobs=true", timeout=20)
            if data.get("siblings"):
                return mirror, data
            errors.append(f"{mirror}: 无 siblings")
        except Exception as error:  # noqa: BLE001
            errors.append(f"{mirror}: {error}")
    raise RuntimeError("所有镜像都不可用：\n  " + "\n  ".join(errors))


def file_entries(api: dict) -> list[dict]:
    rows = []
    for sibling in api.get("siblings") or []:
        name = str(sibling.get("rfilename") or "").strip()
        if not name:
            continue
        lfs = sibling.get("lfs") or {}
        rows.append({
            "name": name,
            "size": int(sibling.get("size") or lfs.get("size") or 0),
            "sha256": str(lfs.get("sha256") or "").strip().lower() or None,
        })
    return rows


def snapshot_dir(cache_dir: Path, revision: str) -> Path:
    return cache_dir / "snapshots" / revision


def existing_size(cache_dir: Path, revision: str, entry: dict) -> int:
    path = snapshot_dir(cache_dir, revision) / entry["name"]
    if not path.is_file():
        return -1
    return path.stat().st_size


def sha256_of(path: Path, chunk: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def find_curl() -> str:
    for candidate in (shutil.which("curl"), r"C:\Windows\System32\curl.exe"):
        if candidate and Path(candidate).exists():
            return candidate
    raise RuntimeError("找不到 curl.exe（Windows 10+ 自带；请确认 PATH）")


def human(mb: float) -> str:
    return f"{mb:.1f} MB"


def download_with_resume(curl: str, url: str, target: Path, expected_size: int, label: str,
                         log_func=None) -> None:
    """curl -C - 断点续传下载到 target，边下边上报进度。"""
    emit = log_func or log
    target.parent.mkdir(parents=True, exist_ok=True)
    start_size = target.stat().st_size if target.exists() else 0
    if expected_size and start_size > expected_size:
        target.unlink()
        start_size = 0
    cmd = [
        curl, "-L", "-sS", "--retry", "10", "--retry-delay", "3",
        "-C", "-", "-o", str(target), url,
    ]
    proc = subprocess.Popen(cmd)
    started = time.time()
    last_print = 0.0
    while proc.poll() is None:
        time.sleep(0.8)
        if not target.exists():
            continue
        size = target.stat().st_size
        now = time.time()
        if now - last_print >= 1.0:
            elapsed = max(0.1, now - started)
            speed = (size - start_size) / elapsed / (1024 * 1024)
            if expected_size:
                pct = min(100.0, size * 100.0 / expected_size)
                emit(f"  {label}: {human(size / 1048576)} / {human(expected_size / 1048576)} "
                     f"({pct:.1f}%) {speed:.1f} MB/s")
            else:
                emit(f"  {label}: {human(size / 1048576)} {speed:.1f} MB/s")
            last_print = now
    code = proc.returncode
    if code != 0:
        raise RuntimeError(f"curl 下载失败（exit={code}）：{url}")
    if expected_size and target.stat().st_size != expected_size:
        raise RuntimeError(f"大小不符：{label} 期望 {expected_size}，实际 {target.stat().st_size}")


def ensure_model(model: str, root: Path | None = None, mirrors: list[str] | None = None,
                 verify: bool = False, log_callback=None) -> Path:
    """确保模型已完整缓存；返回 snapshot 目录。失败抛异常。"""
    notify = log_callback or log
    repo = resolve_repo(model)
    cache_root = root or resolve_root(None)
    cache_dir = repo_cache_dir(cache_root, repo)
    mirror, api = pick_mirror(mirrors or DEFAULT_MIRRORS, repo)
    revision = str(api.get("sha") or "").strip()
    if not revision:
        raise RuntimeError(f"镜像 {mirror} 未返回仓库 revision")
    entries = file_entries(api)
    names = {entry["name"] for entry in entries}
    missing_required = [name for name in REQUIRED_FILES if name not in names]
    if missing_required:
        raise RuntimeError(f"仓库 {repo} 缺少必要文件：{', '.join(missing_required)}")

    snapshot = snapshot_dir(cache_dir, revision)
    snapshot.mkdir(parents=True, exist_ok=True)
    (cache_dir / "refs").mkdir(parents=True, exist_ok=True)
    (cache_dir / "refs" / "main").write_text(revision, "utf-8")
    curl = find_curl()
    downloads = cache_root / ".downloads" / f"{repo.split('/', 1)[0]}--{repo.split('/', 1)[1]}"

    for entry in entries:
        name, size, sha = entry["name"], entry["size"], entry["sha256"]
        current = existing_size(cache_dir, revision, entry)
        if current == size and size > 0:
            if verify and sha:
                actual = sha256_of(snapshot / name)
                if actual != sha:
                    notify(f"  {name}: 已存在但 sha256 不符，重新下载")
                else:
                    notify(f"  {name}: 已缓存（sha256 校验通过）")
                    continue
            else:
                continue
        else:
            notify(f"  {name}: 需要下载（{human((size or 0) / 1048576)}）")

        url = f"{mirror}/{repo}/resolve/{revision}/{name}"
        if sha:
            blob = cache_dir / "blobs" / sha
            partial = downloads / f"{name}.part"
            if blob.is_file() and blob.stat().st_size == size:
                # 已有完整 blob（例如上次下载完成但快照未建好）：直接复用并校验
                actual = sha256_of(blob)
                if actual != sha:
                    blob.unlink()
                    download_with_resume(curl, url, partial, size, name, log_func=notify)
                    if sha256_of(partial) != sha:
                        partial.unlink(missing_ok=True)
                        raise RuntimeError(f"{name} sha256 校验失败：期望 {sha}")
                    blob.parent.mkdir(parents=True, exist_ok=True)
                    partial.replace(blob)
            else:
                download_with_resume(curl, url, partial, size, name, log_func=notify)
                actual = sha256_of(partial)
                if actual != sha:
                    partial.unlink(missing_ok=True)
                    raise RuntimeError(f"{name} sha256 校验失败：期望 {sha}，实际 {actual}")
                blob.parent.mkdir(parents=True, exist_ok=True)
                partial.replace(blob)
            target = snapshot / name
            if target.exists():
                target.unlink()
            try:
                os.link(blob, target)
            except OSError:
                shutil.copy2(blob, target)
        else:
            partial = downloads / f"{name}.part"
            if not (partial.exists() and size and partial.stat().st_size == size):
                download_with_resume(curl, url, partial, size, name, log_func=notify)
            shutil.copy2(partial, snapshot / name)

    notify(f"  [OK] {repo} 已安装到 {snapshot}")
    return snapshot


def model_cached(model: str, root: Path | None = None) -> bool:
    """离线检查缓存是否完整（不联网）。"""
    try:
        repo = resolve_repo(model)
    except Exception:  # noqa: BLE001
        return False
    cache_root = root or resolve_root(None)
    cache_dir = repo_cache_dir(cache_root, repo)
    ref = cache_dir / "refs" / "main"
    if not ref.is_file():
        return False
    revision = ref.read_text("utf-8").strip()
    if not revision:
        return False
    snapshot = snapshot_dir(cache_dir, revision)
    model_bin = snapshot / "model.bin"
    if not model_bin.is_file() or model_bin.stat().st_size < 10 * 1024 * 1024:
        return False
    return all((snapshot / name).is_file() for name in REQUIRED_FILES if name != "model.bin")


def check(model: str | None, root: Path | None = None, verify: bool = False) -> int:
    cache_root = root or resolve_root(None)
    log(f"缓存目录：{cache_root}")
    names = list(MODEL_REPOS) if not model else [model]
    failures = 0
    for name in names:
        try:
            repo = resolve_repo(name)
        except Exception as error:  # noqa: BLE001
            log(f"[MISS] {name:<10} 无法解析仓库：{error}")
            failures += 1
            continue
        cache_dir = repo_cache_dir(cache_root, repo)
        ref = cache_dir / "refs" / "main"
        if not ref.is_file():
            log(f"[ ]    {name:<10} {repo:<42} 未缓存")
            continue
        revision = ref.read_text("utf-8").strip()
        snapshot = snapshot_dir(cache_dir, revision)
        size = (snapshot / "model.bin").stat().st_size if (snapshot / "model.bin").is_file() else 0
        ok_files = all((snapshot / item).is_file() for item in REQUIRED_FILES)
        if ok_files and size > 10 * 1024 * 1024:
            detail = human(size / 1048576)
            if verify:
                try:
                    _, api = pick_mirror(DEFAULT_MIRRORS, repo)
                    entry = next(item for item in file_entries(api) if item["name"] == "model.bin")
                    actual = sha256_of(snapshot / "model.bin")
                    if entry.get("sha256") and actual != entry["sha256"]:
                        log(f"[FAIL] {name:<10} {repo:<42} sha256 不符（{actual}）")
                        failures += 1
                        continue
                    detail += "，sha256 校验通过"
                except Exception as error:  # noqa: BLE001
                    log(f"[WARN] {name:<10} {repo:<42} 校验失败：{error}")
                    failures += 1
                    continue
            log(f"[OK]   {name:<10} {repo:<42} 已缓存 {detail}  rev={revision[:8]}")
        else:
            log(f"[MISS] {name:<10} {repo:<42} 缓存不完整（缺文件或 model.bin 过小）")
            failures += 1
    return 0 if failures == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="faster-whisper 模型下载助手（hf-mirror 直连 + 断点续传 + sha256 校验）")
    parser.add_argument("--model", "-m", default=None,
                        help="档位(tiny/base/small/medium/large-v3)、all 或 org/repo；下载时默认 medium")
    parser.add_argument("--root", default=None,
                        help="模型缓存根目录（默认 DSH_AI_VIDEO_MODEL_DIR 或 ~/Documents/DSH AI视频解说/.models）")
    parser.add_argument("--mirror", action="append", default=None,
                        help="镜像地址，可多次指定（默认 hf-mirror.com 然后 huggingface.co）")
    parser.add_argument("--check", action="store_true", help="只检查缓存状态，不下载（不给 --model 时检查全部档位）")
    parser.add_argument("--verify", action="store_true", help="额外校验 model.bin 的 sha256")
    parser.add_argument("--list", action="store_true", help="列出支持的档位")
    args = parser.parse_args()

    if args.list:
        for name, repo in MODEL_REPOS.items():
            log(f"{name:<10} {repo}")
        return 0

    root = resolve_root(args.root)
    target = args.model or "medium"
    if args.check:
        return check(None if args.model is None or args.model in ("all", "ALL") else args.model, root, args.verify)

    try:
        repo = resolve_repo(target)
    except Exception as error:  # noqa: BLE001
        log(f"[ERROR] {error}")
        return 2
    log(f"仓库：{repo}")
    log(f"缓存：{root}")
    try:
        ensure_model(target, root, args.mirror, args.verify)
    except Exception as error:  # noqa: BLE001
        log(f"[ERROR] {error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
