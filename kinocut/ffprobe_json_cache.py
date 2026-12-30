"""Process-local LRU cache for ffprobe JSON payloads keyed by file identity."""

from __future__ import annotations

import copy
import os
import stat as _stat
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from .errors import MCPVideoError

_FFPROBE_JSON_CACHE_MAX_ENTRIES = 256
_FFPROBE_JSON_CACHE_LOCK = threading.Lock()
_FFPROBE_JSON_CACHE: OrderedDict[tuple[Any, ...], dict[str, Any]] = OrderedDict()


def clear_ffprobe_json_cache() -> None:
    """Clear the process-local ffprobe JSON cache."""
    with _FFPROBE_JSON_CACHE_LOCK:
        _FFPROBE_JSON_CACHE.clear()


def ffprobe_json_cache_key(
    path: str,
    count_frames: bool,
    *,
    cache_allowed: Callable[[], bool],
) -> tuple[Any, ...] | None:
    if not path or "\x00" in path or not cache_allowed():
        return None
    from . import engine_runtime_utils as _eru

    try:
        ffprobe_bin = _eru._ffprobe()
        resolved = os.path.realpath(path)
        st = os.stat(resolved)
    except (MCPVideoError, OSError):
        return None
    if not _stat.S_ISREG(st.st_mode):
        return None
    return (
        ffprobe_bin,
        os.path.normcase(resolved),
        st.st_dev,
        st.st_ino,
        st.st_size,
        st.st_mtime_ns,
        st.st_ctime_ns,
        count_frames,
    )


def cache_get(key: tuple[Any, ...]) -> dict[str, Any] | None:
    """Return a deep copy of the cached payload for *key*, refreshing its LRU slot."""
    with _FFPROBE_JSON_CACHE_LOCK:
        cached = _FFPROBE_JSON_CACHE.get(key)
        if cached is not None:
            _FFPROBE_JSON_CACHE.move_to_end(key)
            return copy.deepcopy(cached)
    return None


def cache_put(key: tuple[Any, ...], data: dict[str, Any]) -> None:
    """Store a deep copy of *data* under *key*, evicting the least-recently-used entry."""
    with _FFPROBE_JSON_CACHE_LOCK:
        _FFPROBE_JSON_CACHE[key] = copy.deepcopy(data)
        _FFPROBE_JSON_CACHE.move_to_end(key)
        while len(_FFPROBE_JSON_CACHE) > _FFPROBE_JSON_CACHE_MAX_ENTRIES:
            _FFPROBE_JSON_CACHE.popitem(last=False)
