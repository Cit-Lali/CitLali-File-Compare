"""Store already verified same-path matches for a folder pair."""

import hashlib
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QStandardPaths


def cache_key(roots):
    return tuple(os.path.normcase(str(root)) for root in roots)


def cache_filename(key):
    digest = hashlib.sha256("\0".join(key).encode("utf-8")).hexdigest()
    return f"{digest}.json"


def cache_path(roots):
    location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation)
    if not location:
        return None
    return Path(location) / "comparison-cache" / cache_filename(sorted(cache_key(roots)))


def read_matches(path):
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
        return {(Path(left), Path(right)): (tuple(tuple(info) for info in identity), True)
                for left, right, identity in rows}
    except (OSError, ValueError, TypeError):
        return {}


def reverse_matches(cache):
    return {(right, left): (identity[::-1], matches)
            for (left, right), (identity, matches) in cache.items()}


def load_matches(path, roots):
    if path is None:
        return {}
    canonical = sorted(cache_key(roots))
    legacy_reverse = path.with_name(cache_filename(canonical[::-1]))
    cache = reverse_matches(read_matches(legacy_reverse))
    cache.update(read_matches(path))
    return reverse_matches(cache) if list(cache_key(roots)) != canonical else cache


def save_matches(path, cache, roots):
    if path is None or not cache:
        return
    key = cache_key(roots)
    if key[0] > key[1]:
        cache = reverse_matches(cache)
    temporary = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
            temporary = Path(output.name)
            rows = [(str(left), str(right), identity)
                    for (left, right), (identity, matches) in cache.items() if matches]
            json.dump(rows, output, ensure_ascii=False, separators=(",", ":"))
        temporary.replace(path)
    except OSError:
        pass
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
