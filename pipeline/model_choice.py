"""模型由用户显式指定，无内置付费模型或账户。"""
import os


def model_choice(kind: str, fallback: str = "") -> str:
    slot = {"vision": "VISION", "plot": "PLOT"}.get(kind, "TEXT")
    value = os.getenv(f"DSH_AI_VIDEO_{slot}_MODEL")
    if not value and slot == "TEXT":
        value = os.getenv("DSH_AI_VIDEO_COPY_MODEL")
    return str(value or fallback or "").strip()


def default_model(kind: str) -> str:
    return model_choice(kind)
