"""Local record of what we uploaded to each DIY slot, so re-runs can skip re-uploading.

The mask can't report its slot contents, so this is our best guess. It goes stale if the
phone app changes slots; pass --reupload (REUPLOAD=1) to ignore it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from . import config

STATE_NAME = "mask-state.json"


def _path() -> Path:
    return config.ROOT / STATE_NAME


def _load() -> dict:
    try:
        return json.loads(_path().read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save(state: dict) -> None:
    _path().write_text(json.dumps(state, indent=2, sort_keys=True) + "\n")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:16]


def has(address: str, slot: int, data: bytes) -> bool:
    return _load().get(address, {}).get(str(slot)) == digest(data)


def record(address: str, slot: int, data: bytes) -> None:
    state = _load()
    state.setdefault(address, {})[str(slot)] = digest(data)
    _save(state)


def forget(address: str, slots: list[int]) -> None:
    state = _load()
    mask = state.get(address, {})
    for s in slots:
        mask.pop(str(s), None)
    _save(state)
