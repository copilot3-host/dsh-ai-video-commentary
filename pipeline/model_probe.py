"""模型目录与轻量探活命令行入口（供 dsh/index.js 调用）。

用法：
  python pipeline/model_probe.py catalog
  python pipeline/model_probe.py probe --json spec.json
spec.json 支持 {"visionModel":"...","plotModel":"...","copyModel":"..."} 或 {"model":"...","kind":"vision|text"}
输出：单行 JSON（结果写 stdout，诊断写 stderr）。
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import model_provider as mp  # noqa: E402


def gateway_key() -> str:
    return os.environ.get("DSH_AI_VIDEO_GATEWAY_KEY", "")


def gateway_url() -> str:
    return os.environ.get("DSH_AI_VIDEO_GATEWAY", "").rstrip("/")


def main(argv: list[str]) -> int:
    action = (argv[1] if len(argv) > 1 else "catalog").strip().lower()
    key = gateway_key()
    gateway = gateway_url()
    try:
        if action == "catalog":
            spec = {}
            if "--json" in argv:
                spec_path = Path(argv[argv.index("--json") + 1])
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
            if "gatewayIds" in spec:
                payload = mp.build_catalog(gateway=gateway, key=key,
                                           gateway_ids=[str(x) for x in (spec.get("gatewayIds") or [])],
                                           gateway_error=str(spec.get("gatewayError") or ""))
            else:
                payload = mp.build_catalog(gateway=gateway, key=key)
        elif action == "probe":
            spec = {}
            if "--json" in argv:
                spec_path = Path(argv[argv.index("--json") + 1])
                spec = json.loads(spec_path.read_text(encoding="utf-8"))
            timeout = float(spec.get("timeout") or 25.0)
            payload = mp.probe_many(spec, gateway=gateway, key=key, timeout=max(5.0, min(60.0, timeout)))
        else:
            payload = {"ok": False, "error": f"未知操作: {action}"}
    except Exception as error:  # noqa: BLE001
        payload = {"ok": False, "error": f"{type(error).__name__}: {error}"}
    print(json.dumps(payload, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
