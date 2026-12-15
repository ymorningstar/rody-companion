"""One atomic JSON writer for every state file Rody persists.

Crash-safety is the same everywhere: write a sibling `.tmp`, fsync-close it,
then `os.replace`. Readers never see a half-written twin, config, schedule
list or checkpoint.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


def atomic_write_json(path: str | os.PathLike[str], data: Any, *, indent: int = 1) -> Path:
    """Serialise `data` to `path` atomically. Returns the written path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=indent)
    with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(payload)
        handle.flush()
        try:
            os.fsync(handle.fileno())
        except OSError:  # pragma: no cover - some filesystems refuse fsync
            log.debug("fsync unavailable for %s", tmp)
    os.replace(tmp, target)
    return target


def read_json(path: str | os.PathLike[str], default: Any = None) -> Any:
    """Load JSON, returning `default` for missing/corrupt files."""
    target = Path(path)
    if not target.exists():
        return default
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.debug("could not read %s: %s", target, exc)
        return default


__all__ = ["atomic_write_json", "read_json"]
