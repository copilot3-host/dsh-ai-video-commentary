"""Language codes and cache identity shared by the two ASR entry points."""
import hashlib
import json
import os
from pathlib import Path


LANG_MAP = {
    "zh": "zh", "yue": "yue", "en": "en", "jp": "ja", "kor": "ko", "fra": "fr",
    "de": "de", "spa": "es", "ru": "ru", "it": "it", "th": "th", "vie": "vi",
    "fil": "tl", "hi": "hi", "nl": "nl", "ukr": "uk", "tur": "tr", "id": "id",
    "ar": "ar", "sr": "sr", "ms": "ms", "pt": "pt", "uk": "uk", "tr": "tr",
}


def cache_key(path: Path, *settings: str) -> str:
    info = path.stat()
    identity = [os.path.normcase(str(path.resolve())), info.st_size, info.st_mtime_ns, *settings]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()
