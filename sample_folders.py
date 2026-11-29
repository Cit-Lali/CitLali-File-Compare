"""Restore the bundled comparison fixtures."""

import filecmp
import os
import shutil
from pathlib import Path
from uuid import uuid4


SAMPLE_ROOT = Path(__file__).resolve().parent / "sample_compare"
SAMPLE_IMAGES = {
    "A/shared/images/same.jpg": "same.jpg",
    "B/shared/images/same.jpg": "same.jpg",
    "A/archive/2026/images/moved.jpg": "moved.jpg",
    "B/old/images/renamed.jpg": "moved.jpg",
    "A/shared/images/version.jpg": "version-a.jpg",
    "B/shared/images/version.jpg": "same.jpg",
    "A/photos/2026/november/images/only-a.png": "only-a.png",
    "B/phone-only/images/only-b.jpg": "only-b.jpg",
}
SAMPLE_FILES = {
    "A/shared/notes.txt": "Same file in the same place.\n",
    "B/shared/notes.txt": "Same file in the same place.\n",
    "A/archive/2026/report.txt": "Same content, relocated and renamed.\n",
    "B/old/report-original.txt": "Same content, relocated and renamed.\n",
    "A/photos/2026/november/new.txt": "This file only exists in A.\n",
    "A/shared/version.txt": "version A\n",
    "B/shared/version.txt": "version B\n",
    "B/phone-only/local.txt": "This file only exists in B.\n",
}


def restore_in_place(source, target):
    target.mkdir(exist_ok=True)
    expected = {entry.name: entry for entry in source.iterdir()}
    for entry in target.iterdir():
        original = expected.get(entry.name)
        redirected = entry.is_symlink() or entry.is_junction()
        if original is not None and not redirected and entry.is_dir() == original.is_dir():
            continue
        if entry.is_junction():
            entry.rmdir()
        elif entry.is_symlink() or not entry.is_dir():
            entry.unlink()
        elif entry.resolve() == entry:
            shutil.rmtree(entry)
        else:
            raise OSError(f"測試資料夾路徑已重新導向：{entry}")
    for name, original in expected.items():
        entry = target / name
        if original.is_dir():
            restore_in_place(original, entry)
        elif not entry.exists() or not filecmp.cmp(original, entry, shallow=False):
            os.replace(original, entry)


def reset_sample_folders():
    targets = [SAMPLE_ROOT, SAMPLE_ROOT / "A", SAMPLE_ROOT / "B"]
    for path in targets:
        if path.resolve() != path or path.is_symlink() or path.is_junction():
            raise OSError(f"測試資料夾路徑已重新導向：{path}")
        if os.path.lexists(path) and not path.is_dir():
            raise NotADirectoryError(path)

    SAMPLE_ROOT.mkdir(exist_ok=True)
    staging = SAMPLE_ROOT / f".sample-reset-{uuid4().hex}"
    staging.mkdir()
    try:
        for relative, content in SAMPLE_FILES.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        for relative, image in SAMPLE_IMAGES.items():
            path = staging / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(SAMPLE_ROOT / "_original_images" / image, path)
        backups = staging / "original"
        backups.mkdir()
    except OSError:
        shutil.rmtree(staging)
        raise

    installed = []
    try:
        for target in targets[1:]:
            if target.exists():
                target.rename(backups / target.name)
            (staging / target.name).rename(target)
            installed.append(target)
    except OSError as swap_error:
        try:
            for target in reversed(installed):
                target.rename(staging / target.name)
            for backup in backups.iterdir():
                backup.rename(SAMPLE_ROOT / backup.name)
        except OSError as error:
            raise OSError(f"無法還原重設前的測試資料，備份位於 {backups}。") from error
        if not isinstance(swap_error, PermissionError):
            shutil.rmtree(staging)
            raise
        try:
            for target in targets[1:]:
                restore_in_place(staging / target.name, target)
        finally:
            shutil.rmtree(staging)
        return
    shutil.rmtree(staging)
