"""Local folder tree, selection, and filesystem actions."""

import hashlib
import os
import re
import shutil
from collections import Counter, defaultdict
from concurrent.futures import Future
from dataclasses import dataclass
from difflib import SequenceMatcher
from html import escape
from itertools import count, islice
from math import ceil, cos, tau
from pathlib import Path
from stat import S_ISDIR
from tempfile import NamedTemporaryFile
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QDir, QEvent, QFile, QFileSystemWatcher, QMimeData, QPoint, QRect, QSignalBlocker, QTimer, Qt, QUrl, Signal
from PySide6.QtGui import (
    QBrush, QColor, QDesktopServices, QDrag, QFontMetrics, QIcon, QImage, QImageReader, QKeySequence,
    QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QShortcut,
    QTextOption, QWheelEvent,
)
from PySide6.QtWidgets import (
    QAbstractButton, QAbstractItemView, QAbstractSlider, QApplication, QCheckBox, QFileDialog, QFrame, QGraphicsOpacityEffect,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QScrollBar, QSizePolicy,
    QSplitter, QSplitterHandle, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTabBar, QTabWidget,
    QTextEdit, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)
from shiboken6 import delete as delete_qt_object

from app_info import APP_NAME
from comparison_cache import cache_path, load_matches, save_matches
from folder_update import (
    backup_empty_folders, matched_paths, mirror_child, require_separate_folders, restore_backup, rollback_child,
    safe_target, unused_child_files, withdraw_imports,
)
from media_preview import FOLDER_ITEM_ROLE, IMAGE_EXTENSIONS, MediaPreview, label
from sample_folders import SAMPLE_ROOT, reset_sample_folders

CUT_CLIPBOARD_FORMAT = "application/x-my-filecompare-cut"
STATUS_COLUMN = 1
REMOVED_TAB_TITLE = "更新後移出的檔案"
NEW_ITEM_COLOR = "#ffb4c7"
EXTERNAL_ITEM_COLOR = "#f5ca52"
RESTORED_ITEM_COLOR = "#9fd6ff"
TAB_BREATH_STEPS = 24
TAB_BREATH_INTERVAL = 25
STATUS_DETAIL_ROLE = Qt.ItemDataRole.UserRole + 5
BACKUP_GROUP_ROLE = Qt.ItemDataRole.UserRole + 6
FOLDER_SUMMARY_COLOR = "#cbb3eb"
FILE_COLOR_MARKS = ("new_files", "new_folders", "external_files", "updated_paths", "restored_paths")
STATUS_DESCRIPTIONS = {
    "New": "另一邊缺少對應檔案",
    "Changed": "同名不同檔",
    "Moved": "同一檔案，位置不同",
    "Renamed": "同一檔案，檔名不同",
    "Different file": "同名不同檔",
    "有多個候選": "有多份檔案的內容相同",
    "相同內容已配對": "同內容的檔案已和另一個位置配對",
    "內容不同": "同名不同檔",
    "新增空資料夾": "B 會建立這個空資料夾",
    "移除空資料夾": "B 會移除這個空資料夾",
}


def button(text, action):
    widget = QPushButton(text)
    widget.clicked.connect(action)
    return widget


def show_notice(anchor, text):
    QToolTip.showText(anchor.mapToGlobal(anchor.rect().bottomLeft()), text, anchor)


def tab_breath_color(color, step, selected):
    pulse = step / TAB_BREATH_STEPS
    intensity = 0.28 + 0.72 * (1 - cos(tau * pulse)) / 2
    background = QColor("#39333d" if selected else "#272729")
    peak = QColor(color)
    return QColor.fromRgbF(
        background.redF() + (peak.redF() - background.redF()) * intensity,
        background.greenF() + (peak.greenF() - background.greenF()) * intensity,
        background.blueF() + (peak.blueF() - background.blueF()) * intensity,
    )


class LoadingIndicator(QWidget):
    def __init__(self):
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        layout.addSpacing(18)
        self.caption = label("", "hint")
        layout.addWidget(self.caption)
        self.started = monotonic()
        self.animation = QTimer(self, interval=16)
        self.animation.timeout.connect(self.update)

    def setText(self, text):
        if self.caption.text() != text:
            self.caption.setText(text)

    def showEvent(self, event):
        super().showEvent(event)
        self.started = monotonic()
        self.animation.start()

    def hideEvent(self, event):
        self.animation.stop()
        super().hideEvent(event)

    def paintEvent(self, event):
        elapsed = monotonic() - self.started
        angle = -int(elapsed * 360 * 16)
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            ring = QRect(3, (self.height() - 12) // 2, 12, 12)
            painter.setPen(QPen(QColor("#66616d"), 2))
            painter.drawEllipse(ring)
            painter.setPen(QPen(QColor("#cbb3eb"), 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring, angle % (360 * 16), -105 * 16)


def primary_tab_icon():
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.GlobalColor.transparent)
    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        purple = QLinearGradient(0, 2, 0, 14)
        purple.setColorAt(0, QColor("#e7d7ff"))
        purple.setColorAt(1, QColor("#ae82e5"))
        painter.setBrush(QBrush(purple))
        crown = QPainterPath()
        crown.moveTo(2, 6)
        crown.lineTo(5, 8)
        crown.lineTo(8, 3)
        crown.lineTo(11, 8)
        crown.lineTo(14, 6)
        crown.lineTo(12.7, 11)
        crown.quadTo(12.5, 11.7, 11.7, 11.7)
        crown.lineTo(4.3, 11.7)
        crown.quadTo(3.5, 11.7, 3.3, 11)
        crown.closeSubpath()
        painter.drawPath(crown)
        for tip in (QPoint(2, 5), QPoint(8, 3), QPoint(14, 5)):
            painter.drawEllipse(tip, 1, 1)
        painter.drawRoundedRect(QRect(3, 13, 10, 2), 1, 1)
    return QIcon(pixmap)


def stitch_images(left, right):
    images = []
    for source in (left, right):
        reader = QImageReader(str(source))
        reader.setAutoTransform(True)
        image = reader.read()
        if image.isNull():
            raise ValueError(f"無法讀取「{source.name}」。")
        image.setDevicePixelRatio(1.0)
        images.append(image)
    first, second = images
    merged = QImage(first.width() + second.width(), max(first.height(), second.height()),
                    QImage.Format.Format_ARGB32_Premultiplied)
    if merged.isNull():
        raise ValueError("圖片尺寸太大，無法建立拼接圖。")
    merged.fill(Qt.GlobalColor.transparent)
    with QPainter(merged) as painter:
        painter.drawImage(0, 0, first)
        painter.drawImage(first.width(), 0, second)

    with NamedTemporaryFile(dir=left.parent, prefix=".stitch-", suffix=".png", delete=False) as file:
        staged = Path(file.name)
    try:
        if not merged.save(str(staged), "PNG"):
            raise OSError("無法儲存拼接圖片。")
        stem = re.sub(r" - [0-9]+$", "", left.stem)
        stitched_stem = f"{stem} 拼接"
        number = 1
        while True:
            name = f"{stitched_stem}.png" if number == 1 else f"{stitched_stem} - {number}.png"
            output = left.with_name(name)
            if QFile.rename(str(staged), str(output)):
                return output
            if not output.exists():
                raise OSError(f"無法儲存「{output.name}」。")
            number += 1
    finally:
        staged.unlink(missing_ok=True)


def scan_file_tree(root, cancelled, result, *, strict=False, measure_size=False):
    directories, files = [], []
    sizes = defaultdict(int)
    pending = [root] if root is not None else []
    while pending and not cancelled.is_set():
        directory = pending.pop()
        try:
            with os.scandir(directory) as entries:
                for entry in entries:
                    if cancelled.is_set():
                        return
                    try:
                        if entry.is_symlink() or entry.is_junction():
                            if strict:
                                raise OSError(f"更新不支援連結或重新導向的路徑：{entry.path}")
                            continue
                        if entry.is_dir(follow_symlinks=False):
                            path = Path(entry.path)
                            directories.append(path)
                            pending.append(path)
                        elif entry.is_file(follow_symlinks=False):
                            files.append(Path(entry.path))
                            if measure_size and sizes[directory] is not None:
                                sizes[directory] += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        if strict:
                            raise
                        if measure_size:
                            sizes[directory] = None
        except OSError:
            if strict:
                raise
            if measure_size:
                sizes[directory] = None
    if not cancelled.is_set():
        result.set_result((directories, files, sum_folder_sizes(root, directories, sizes))
                          if measure_size else (directories, files))


def sum_folder_sizes(root, directories, sizes):
    for directory in reversed(directories):
        amount = sizes[directory]
        parent = directory.parent
        if amount is None or sizes[parent] is None:
            sizes[parent] = None
        else:
            sizes[parent] += amount
    if root is not None:
        sizes.setdefault(root, 0)
    return sizes


def formatted_capacity(total_bytes):
    size = float(total_bytes)
    for unit in ("B", "K", "M", "G", "T", "P"):
        if size < 1024 or unit == "P":
            break
        size /= 1024
    return f"{size:,.2f} {unit}"


def folder_summary(count, total_bytes):
    if total_bytes is None:
        return f"{count:,} files · 大小無法完整取得"
    file_unit = "file" if count == 1 else "files"
    byte_unit = "byte" if total_bytes == 1 else "bytes"
    return f"{formatted_capacity(total_bytes)} · {count:,} {file_unit} · {total_bytes:,} {byte_unit}"


def format_change(amount, value):
    prefix = "↑ +" if amount > 0 else "↓ −" if amount < 0 else ""
    return prefix + value


def take_relocated_origins(origins, source, target):
    affected = [path for path in origins if path.is_relative_to(source)]
    return {target / path.relative_to(source): origins.pop(path) for path in affected}


def identical_files(left, right, cancelled, report_bytes=None):
    with left.open("rb") as source, right.open("rb") as candidate:
        checked = 0
        while not cancelled.is_set():
            chunk = source.read(1024 * 1024)
            if chunk != candidate.read(1024 * 1024):
                return False
            if not chunk:
                return True
            if report_bytes is not None:
                checked += len(chunk)
                report_bytes(checked)
    return False


def copy_clipboard_item(source, target):
    temporary = target.parent / f".filecompare-paste-{uuid4().hex}"
    try:
        if source.is_dir():
            result = Future()
            scan_file_tree(source, Event(), result, strict=True)
            folders, files = result.result()
            temporary.mkdir()
            for folder in sorted(folders, key=lambda path: len(path.parts)):
                (temporary / folder.relative_to(source)).mkdir()
            for path in files:
                if path.resolve(strict=True) != path or path.is_symlink():
                    raise OSError(f"來源檔案已變更：{path}")
                shutil.copy2(path, temporary / path.relative_to(source))
            if not QDir().rename(str(temporary), str(target)):
                raise OSError("無法建立目的資料夾，請檢查是否已存在。")
        else:
            shutil.copy2(source, temporary)
            file = QFile(str(temporary))
            if not file.rename(str(target)):
                raise OSError(file.errorString())
    finally:
        if temporary.is_dir() and temporary.resolve() == temporary:
            shutil.rmtree(temporary)
        elif temporary.is_file():
            temporary.unlink()


def transfer_clipboard_items(sources, destination, cut_root):
    if destination.resolve(strict=True) != destination or not destination.is_dir():
        raise OSError("目的資料夾已變更。")
    transferred, errors, undo = [], {}, []
    for source in sources:
        target = destination / source.name
        try:
            if source.resolve(strict=True) != source or source.is_symlink() or source.is_junction():
                raise OSError("來源檔案已變更或是連結。")
            if cut_root is not None and (source == cut_root or not source.is_relative_to(cut_root)):
                raise OSError("來源不在原本選取的資料夾內。")
            if source.is_dir() and destination.is_relative_to(source):
                raise OSError("不能放進資料夾本身或它的子資料夾。")
            if os.path.lexists(target):
                raise FileExistsError("目的地已有同名項目。")
            if cut_root is None:
                copy_clipboard_item(source, target)
            elif source.is_dir():
                if not QDir().rename(str(source), str(target)):
                    raise OSError("無法移動資料夾，請檢查權限或是否跨磁碟。")
            else:
                file = QFile(str(source))
                if not file.rename(str(target)):
                    raise OSError(file.errorString())
        except (OSError, RuntimeError) as error:
            errors[source] = str(error)
        else:
            transferred.append(source)
            record = undo_record(source if cut_root is not None else None, target)
            if record is not None:
                undo.append(record)
    return transferred, errors, undo


def item_snapshot(path):
    if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
        raise OSError("項目已變更或是連結。")
    paths = [path]
    if path.is_dir():
        scan = Future()
        scan_file_tree(path, Event(), scan, strict=True)
        folders, files = scan.result()
        paths.extend(folders)
        paths.extend(files)
    result = {}
    for item in paths:
        info = item.stat()
        identity = (info.st_dev, info.st_ino, info.st_mode)
        result[item.relative_to(path).parts] = identity if item.is_dir() else (*identity, info.st_size, info.st_mtime_ns)
    return result


def undo_record(original, target):
    try:
        return original, target, item_snapshot(target)
    except (OSError, RuntimeError):
        return None


def undo_file_actions(records):
    remaining, affected, errors = [], [], []
    for original, target, expected in reversed(records):
        try:
            if item_snapshot(target) != expected:
                raise OSError("項目在操作後已變更。")
            if original is not None:
                if ((original != target and os.path.lexists(original)) or original.parent.resolve(strict=True) != original.parent
                        or not original.parent.is_dir()):
                    raise OSError("原位置無法使用或已有同名項目。")
                if original == target and original.parts != target.parts:
                    target.rename(original)
                elif target.is_dir():
                    if not QDir().rename(str(target), str(original)):
                        raise OSError("無法將資料夾移回原位置。")
                else:
                    file = QFile(str(target))
                    if not file.rename(str(original)):
                        raise OSError(file.errorString())
                affected.append(original.parent)
            elif target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
            affected.append(target.parent)
        except (OSError, RuntimeError) as error:
            remaining.append((original, target, expected))
            errors.append(f"{target.name}：{error}")
    return list(reversed(remaining)), affected, errors


def file_identity(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def compare_content(parent_root, child_root, cancelled, report=None, cache=None, identities=None):
    parent_scan, child_scan = Future(), Future()
    scan_file_tree(parent_root, cancelled, parent_scan, strict=True)
    scan_file_tree(child_root, cancelled, child_scan, strict=True)
    if cancelled.is_set():
        return None
    parent_dirs, parent_files = parent_scan.result()
    child_dirs, child_files = child_scan.result()
    parent_stats = {path.relative_to(parent_root): path.stat() for path in parent_files}
    child_stats = {path.relative_to(child_root): path.stat() for path in child_files}
    if identities is not None:
        identities.extend({path.parts: file_identity(info) for path, info in stats.items()}
                          for stats in (parent_stats, child_stats))
    parent_sizes = {path: info.st_size for path, info in parent_stats.items()}
    child_sizes = {path: info.st_size for path, info in child_stats.items()}
    child_spellings = {path: path for path in child_sizes}
    same_size = [(path, child_spellings[path]) for path, size in parent_sizes.items()
                 if child_sizes.get(path) == size]
    same_matches = {}
    verified_pairs = {}
    checked_bytes = 0
    total_bytes = sum(parent_sizes[parent] for parent, _ in same_size)
    total_files = len(parent_sizes)

    def matches(parent, child, report_bytes=None):
        key = parent, child
        if key not in verified_pairs:
            verified_pairs[key] = identical_files(parent_root / parent, child_root / child, cancelled, report_bytes)
        return verified_pairs[key]

    if report is not None:
        report(0, total_files, 0, total_bytes)
    for parent, child in same_size:
        if cancelled.is_set():
            return None
        report_bytes = None
        if report is not None:
            report_bytes = lambda amount: report(len(same_matches), total_files, checked_bytes + amount, total_bytes)
        if cache is None:
            equal = matches(parent, child, report_bytes)
        else:
            key = parent, child
            identity = tuple(map(file_identity, (parent_stats[parent], child_stats[child])))
            cached = cache.get(key)
            if cached is not None and cached[0] == identity:
                equal = cached[1]
                verified_pairs[key] = equal
            else:
                equal = matches(parent, child, report_bytes)
                if not cancelled.is_set():
                    cache[key] = identity, equal
        if equal:
            same_matches[parent] = child
        checked_bytes += parent_sizes[parent]
        if report is not None:
            report(len(same_matches), total_files, checked_bytes, total_bytes)

    same_children = set(same_matches.values())
    parent_remaining = {size for path, size in parent_sizes.items() if path not in same_matches}
    child_remaining = {size for path, size in child_sizes.items() if path not in same_children}
    candidate_sizes = ((parent_remaining & set(child_sizes.values()))
                       | (child_remaining & set(parent_sizes.values())))
    parent_counts, child_counts = Counter(parent_sizes.values()), Counter(child_sizes.values())
    single_sizes = {size for size in candidate_sizes if parent_counts[size] == child_counts[size] == 1}
    candidate_sizes -= single_sizes
    single_children = {size: path for path, size in child_sizes.items() if size in single_sizes}
    single_matches = {}
    for parent, size in parent_sizes.items():
        if cancelled.is_set():
            return None
        child = single_children.get(size)
        if child is not None and matches(parent, child):
            single_matches[parent] = child

    def index_content(root, sizes):
        hashes = {}
        by_digest = defaultdict(list)
        for relative, size in sorted(sizes.items()):
            if cancelled.is_set():
                break
            if size in candidate_sizes:
                with (root / relative).open("rb") as stream:
                    hasher = hashlib.sha256()
                    while not cancelled.is_set() and (chunk := stream.read(1024 * 1024)):
                        hasher.update(chunk)
                    if cancelled.is_set():
                        break
                    digest = hasher.digest()
                hashes[relative] = digest
                by_digest[digest].append(relative)
        return hashes, by_digest

    def preferred_candidates(relative, digest, by_digest):
        return sorted(by_digest.get(digest, ()),
                      key=lambda candidate: (candidate != relative, candidate.name != relative.name))

    parent_hashes, parent_by_digest = index_content(parent_root, parent_sizes)
    child_hashes, child_by_digest = index_content(child_root, child_sizes)

    rows = []
    checked_files = len(same_matches)
    for relative in sorted(parent_sizes):
        if cancelled.is_set():
            return None
        match = same_matches.get(relative, single_matches.get(relative))
        if match is None:
            candidates = preferred_candidates(relative, parent_hashes.get(relative), child_by_digest)
            match = next((candidate for candidate in candidates if matches(relative, candidate)), None)
        if match == relative:
            action = "same"
        elif relative in child_sizes or not available_destination(child_root, relative):
            action = "conflict"
        elif match is not None:
            action = "elsewhere"
        else:
            action = "copy"
        rows.append((relative, action, match))
        if relative not in same_matches:
            checked_files += 1
            if report is not None:
                report(checked_files, total_files, checked_bytes, total_bytes)

    reverse_matches = {child_root / child: parent_root / parent
                       for parent, child in (same_matches | single_matches).items()}
    for relative, digest in child_hashes.items():
        if cancelled.is_set():
            return None
        if relative in same_children:
            continue
        candidates = preferred_candidates(relative, digest, parent_by_digest)
        for candidate in candidates:
            if matches(candidate, relative):
                reverse_matches[child_root / relative] = parent_root / candidate
                break
    same_paths = {path for path, action, _ in rows if action == "same"}
    linked_moves = {child: parent for parent, child in single_matches.items() if parent != child}
    ambiguous = set()
    for digest in parent_by_digest.keys() & child_by_digest.keys():
        parents = [path for path in parent_by_digest[digest] if path not in same_paths]
        children = [path for path in child_by_digest[digest] if path not in same_paths]
        if len(parents) == len(children) == 1:
            parent, child = parents[0], children[0]
            if matches(parent, child):
                linked_moves[child] = parent
        elif parents and children:
            parent_names = defaultdict(list)
            child_names = defaultdict(list)
            for path in parents:
                parent_names[os.path.normcase(path.name)].append(path)
            for path in children:
                child_names[os.path.normcase(path.name)].append(path)
            paired_parents, paired_children = set(), set()
            for name in parent_names.keys() & child_names.keys():
                if len(parent_names[name]) == len(child_names[name]) == 1:
                    parent, child = parent_names[name][0], child_names[name][0]
                    if matches(parent, child):
                        linked_moves[child] = parent
                        paired_parents.add(parent)
                        paired_children.add(child)
            parents = [path for path in parents if path not in paired_parents]
            children = [path for path in children if path not in paired_children]
            if not parents or not children:
                continue
            ambiguous.update(parents)
            ambiguous.update(children)
    inventories = (
        ({path.relative_to(parent_root) for path in parent_dirs}, set(parent_sizes)),
        ({path.relative_to(child_root) for path in child_dirs}, set(child_sizes)),
    )
    return None if cancelled.is_set() else (rows, reverse_matches, linked_moves, ambiguous, inventories)


def inspect_update(parent, child, cancelled=None, report=None, cache=None):
    require_separate_folders(parent, child)
    cancelled = cancelled if cancelled is not None else Event()
    identities = []
    result = compare_content(parent, child, cancelled, report, cache, identities)
    if result is None:
        return None
    rows, _, links, _, inventories = result
    extras = unused_child_files(rows, links, inventories[1][1])
    return result, extras, identities


def highlighted_change(text):
    return f'<span style="color:{NEW_ITEM_COLOR}">{escape(text)}</span>'


def selected_folder_path(root, relative):
    name = root.name or root.anchor.rstrip(os.sep)
    return f"{name}{os.sep}{relative}" if relative.parts else name


def highlighted_preview_paths(parent_path, child_path, *, highlight_filename=True):
    parent_parts, child_parts = parent_path.parts, child_path.parts
    marked_parent, marked_child = set(), set()
    folders = SequenceMatcher(None, parent_parts[:-1], child_parts[:-1], autojunk=False)
    for operation, first, last, child_first, child_last in folders.get_opcodes():
        if operation != "equal":
            marked_parent.update(range(first, last))
            marked_child.update(range(child_first, child_last))
    if highlight_filename and parent_parts[-1] != child_parts[-1]:
        marked_parent.add(len(parent_parts) - 1)
        marked_child.add(len(child_parts) - 1)

    def format_path(parts, marked):
        return os.sep.join(highlighted_change(part)
                           if index in marked else escape(part)
                           for index, part in enumerate(parts))

    return format_path(parent_parts, marked_parent), format_path(child_parts, marked_child)


def usable_destination_parent(root, relative):
    path = root
    if not path.is_dir() or path.is_symlink() or path.is_junction():
        return False
    for part in relative.parts[:-1]:
        path /= part
        if os.path.lexists(path) and (not path.is_dir() or path.is_symlink() or path.is_junction()):
            return False
    return True


def available_destination(root, relative):
    return usable_destination_parent(root, relative) and not os.path.lexists(root / relative)


class FolderDifferencePopup(QLabel):
    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor("#5a4968"))
            painter.setBrush(QColor("#2d2733"))
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 9, 9)
        super().paintEvent(event)


class FolderSummaryLabel(QLabel):
    def __init__(self):
        super().__init__()
        self.setObjectName("hint")
        self.setStyleSheet(f"color: {FOLDER_SUMMARY_COLOR};")
        self.popup = FolderDifferencePopup(self, Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.popup.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.popup.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.popup.setStyleSheet(f"background: transparent; color: {NEW_ITEM_COLOR}; padding: 8px 12px;")

    def set_changes(self, changes):
        self.popup.setText(changes or "")
        if not changes:
            self.popup.hide()
        elif self.underMouse():
            self.show_changes()

    def show_changes(self):
        if self.popup.text():
            self.popup.adjustSize()
            self.popup.move(self.mapToGlobal(self.rect().bottomRight()) - QPoint(self.popup.width(), -4))
            self.popup.show()

    def enterEvent(self, event):
        super().enterEvent(event)
        self.show_changes()

    def leaveEvent(self, event):
        self.popup.hide()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self.popup.hide()
        super().hideEvent(event)


class CheckedRowDelegate(QStyledItemDelegate):
    @staticmethod
    def name_width(metrics, text):
        return max(metrics.horizontalAdvance(text), metrics.boundingRect(text).width())

    def helpEvent(self, event, view, option, index):
        if index.column() == 0:
            value = index.data(Qt.ItemDataRole.UserRole)
            if value:
                path = Path(value)
                if index.data(FOLDER_ITEM_ROLE):
                    total_bytes = view.folder_sizes.get(path)
                else:
                    try:
                        total_bytes = path.stat().st_size
                    except OSError:
                        total_bytes = None
                text = formatted_capacity(total_bytes) if total_bytes is not None else "無法取得大小"
                offset = QFontMetrics(QToolTip.font()).height() + 24
                QToolTip.showText(event.globalPos() - QPoint(0, offset), text, view.viewport(), option.rect)
                return True
        return super().helpEvent(event, view, option, index)

    def paint(self, painter, option, index):
        if index.column() == 0:
            self.paint_item_name(painter, option, index)
            return
        if index.column() == STATUS_COLUMN and index.data(Qt.ItemDataRole.DisplayRole):
            self.paint_status_tag(painter, option, index)
            return
        super().paint(painter, option, index)

    def paint_item_name(self, painter, option, index):
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        rect = cell.rect.adjusted(8, 0, -8, 0)
        rtl = cell.direction == Qt.LayoutDirection.RightToLeft
        if cell.features & QStyleOptionViewItem.ViewItemFeature.HasCheckIndicator:
            style = cell.widget.style()
            check_rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, cell, cell.widget)
            check = QStyleOptionViewItem(cell)
            check.rect = check_rect
            check.state &= ~(QStyle.StateFlag.State_On | QStyle.StateFlag.State_Off | QStyle.StateFlag.State_NoChange)
            check.state |= (QStyle.StateFlag.State_On if cell.checkState == Qt.CheckState.Checked else
                            QStyle.StateFlag.State_NoChange if cell.checkState == Qt.CheckState.PartiallyChecked else
                            QStyle.StateFlag.State_Off)
            style.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorItemViewItemCheck, check, painter, cell.widget)
            if rtl:
                rect.setRight(check_rect.left() - 7)
            else:
                rect.setLeft(check_rect.right() + 7)
        if rect.width() <= 0:
            return
        horizontal = Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        painter.save()
        painter.setFont(cell.font)
        metrics = painter.fontMetrics()
        text = cell.text
        width = max(rect.width(), self.name_width(metrics, text))
        offset = min(cell.widget.name_scrollbar.value(), max(0, width - rect.width()))
        text_rect = QRect(rect)
        if rtl:
            text_rect.setLeft(rect.right() - width + 1)
            text_rect.translate(offset, 0)
        else:
            text_rect.setWidth(width)
            text_rect.translate(-offset, 0)
        clip = rect.adjusted(-7, 0, 7, 0).intersected(cell.rect)
        painter.setClipRect(clip, Qt.ClipOperation.IntersectClip)
        alignment = horizontal | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextSingleLine
        folder = bool(index.data(FOLDER_ITEM_ROLE))
        selected = cell.widget.selectionModel().isSelected(index)
        if folder or selected:
            bounds = painter.boundingRect(text_rect, alignment, text)
            badge = bounds.adjusted(-5, -3, 5, 3)
            badge.setTop(max(badge.top(), cell.rect.top() + 1))
            badge.setBottom(min(badge.bottom(), cell.rect.bottom() - 1))
            expanded = index.model().rowCount(index) > 0 and cell.widget.isExpanded(index)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setPen(QColor("#dfcaef") if selected else Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#4a474e" if expanded else "#303036") if folder else Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(badge, 6, 6)
        painter.setPen(cell.palette.text().color())
        if index.data(Qt.ItemDataRole.UserRole) in cell.widget.cut_dimmed_paths:
            painter.setOpacity(0.42)
        painter.drawText(text_rect, alignment, text)
        painter.restore()

    def paint_status_tag(self, painter, option, index):
        cell = QStyleOptionViewItem(option)
        self.initStyleOption(cell, index)
        cell.state &= ~(QStyle.StateFlag.State_HasFocus | QStyle.StateFlag.State_Sunken)
        text, cell.text = cell.text, ""
        cell.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, cell, painter, cell.widget)

        painter.save()
        painter.setClipRect(cell.rect, Qt.ClipOperation.IntersectClip)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = cell.font
        font.setPixelSize(13)
        painter.setFont(font)
        metrics = QFontMetrics(font, cell.widget)
        for tag, badge in self.status_tag_layout(text, cell.rect, metrics, cell.widget.status_offset):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#4b333f"))
            painter.drawRoundedRect(badge, 6, 6)
            painter.setPen(QColor(NEW_ITEM_COLOR))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter,
                             metrics.elidedText(tag, Qt.TextElideMode.ElideRight, badge.width() - 12))
        painter.restore()

    @staticmethod
    def status_tags(text):
        return [tag.strip() for tag in re.split(r"[+＋、]", text) if tag.strip()]

    def status_tag_layout(self, text, rect, metrics, offset=0):
        height = min(metrics.height() + 6, rect.height() - 4)
        x = rect.left() + 5 - offset
        y = rect.top() + (rect.height() - height) // 2
        for tag in self.status_tags(text):
            width = metrics.horizontalAdvance(tag) + 16
            yield tag, QRect(x, y, width, height)
            x += width + 4

    def status_width(self, text, metrics):
        return sum(metrics.horizontalAdvance(tag) + 20 for tag in self.status_tags(text)) + 7

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if index.column() == STATUS_COLUMN and text:
            font = option.font
            font.setPixelSize(13)
            metrics = QFontMetrics(font)
            size.setWidth(self.status_width(text, metrics))
        return size

    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        option.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)


class FileTreeItem(QTreeWidgetItem):
    def __init__(self, name, *, folder=False):
        super().__init__([name])
        self.setData(0, FOLDER_ITEM_ROLE, folder)

    def __lt__(self, other):
        name, other_name = self.text(0), other.text(0)
        return (not self.data(0, FOLDER_ITEM_ROLE), name.casefold(), name) < (
            not other.data(0, FOLDER_ITEM_ROLE), other_name.casefold(), other_name)


def operation_paths(items):
    paths = {Path(value): bool(item.data(0, FOLDER_ITEM_ROLE)) for item in items
             if item.parent() is not None and (value := item.data(0, Qt.ItemDataRole.UserRole))}
    return [(path, folder) for path, folder in paths.items()
            if not any(paths.get(parent) for parent in path.parents)]


class FileTree(QTreeWidget):
    status_tag_clicked = Signal(QTreeWidgetItem, str, QRect)
    items_dropped = Signal(object, object)
    viewport_resized = Signal()
    rename_requested = Signal(object, str, bool, bool)

    def __init__(self):
        super().__init__()
        self.setItemDelegate(CheckedRowDelegate(self))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.cut_dimmed_paths = set()
        self.folder_sizes = {}
        self.rename_enabled = True
        self.rename_click = None
        self.rename_press = None
        self.rename_editor = None
        self.rename_target = None
        self.pending_folder_rename = None
        self.folder_rename_timer = QTimer(self, singleShot=True)
        self.folder_rename_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.folder_rename_timer.timeout.connect(self.start_pending_folder_rename)
        self.status_offset = 0
        self.name_scrollbar = QScrollBar(Qt.Orientation.Horizontal, self)
        self.name_scrollbar.setAccessibleName("水平捲動檔案與資料夾名稱")
        self.name_scrollbar.setSingleStep(24)
        self.name_scrollbar.valueChanged.connect(lambda: self.viewport().update())
        self.name_scrollbar.hide()
        self.name_scroll_timer = QTimer(self, interval=0, singleShot=True)
        self.name_scroll_timer.timeout.connect(self.sync_name_scrollbar)
        self.itemExpanded.connect(lambda: self.name_scroll_timer.start())
        self.itemCollapsed.connect(lambda: self.name_scroll_timer.start())
        self.model().rowsInserted.connect(lambda: self.name_scroll_timer.start())
        self.model().rowsRemoved.connect(lambda: self.name_scroll_timer.start())
        self.header().sectionResized.connect(lambda: self.name_scroll_timer.start())
        self.viewport().setMouseTracking(True)
        self.drag_scroll_point = None
        self.drag_scroll_timer = QTimer(self, interval=45)
        self.drag_scroll_timer.timeout.connect(self.scroll_during_drag)
        self.setHeaderHidden(True)
        self.setUniformRowHeights(True)
        self.setIndentation(20)
        self.setRootIsDecorated(False)
        self.setExpandsOnDoubleClick(False)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.drag_paths = []
        self.pressed_drag_items = []
        self.pressed_drag_item = None
        self.drag_origin = QPoint()
        self.drop_target = None

    def startDrag(self, _supported_actions):
        self.cancel_pending_folder_rename()
        self.rename_press = None
        self.rename_click = None
        item = self.pressed_drag_item or self.currentItem()
        if item is None or item.parent() is None or not item.data(0, Qt.ItemDataRole.UserRole):
            return
        candidates = self.pressed_drag_items or (self.selectedItems() if item.isSelected() else [item])
        self.drag_paths = operation_paths(candidates)
        if not self.drag_paths:
            return
        self.pressed_status_tag = None
        mime = QMimeData()
        mime.setData("application/x-my-filecompare-item", b"1")
        drag = QDrag(self)
        drag.setMimeData(mime)
        row = self.visualItemRect(item).intersected(self.viewport().rect())
        row.setWidth(min(row.width(), self.fontMetrics().horizontalAdvance(item.text(0)) + 44))
        if not row.isEmpty():
            snapshot = self.viewport().grab(row)
            count = f"×{len(self.drag_paths)}" if len(self.drag_paths) > 1 else ""
            count_width = self.fontMetrics().horizontalAdvance(count) + 16 if count else 0
            ghost = QPixmap(snapshot.width() + round(count_width * snapshot.devicePixelRatio()), snapshot.height())
            ghost.setDevicePixelRatio(snapshot.devicePixelRatio())
            ghost.fill(Qt.GlobalColor.transparent)
            with QPainter(ghost) as painter:
                painter.setOpacity(0.75)
                painter.drawPixmap(QPoint(), snapshot)
                if count:
                    label_rect = QRect(row.width(), 0, count_width, row.height())
                    painter.fillRect(label_rect, QColor("#524459"))
                    painter.setPen(QColor("#f5f3f5"))
                    painter.setFont(self.font())
                    painter.drawText(label_rect, Qt.AlignmentFlag.AlignCenter, count)
            drag.setPixmap(ghost)
            offset = self.drag_origin - row.topLeft()
            drag.setHotSpot(QPoint(max(0, min(offset.x(), row.width() - 1)),
                                   max(0, min(offset.y(), row.height() - 1))))
        drag.exec(Qt.DropAction.MoveAction)
        self.drag_paths = []
        self.track_drag_scroll(None)
        self.set_drop_target(None)

    def dragEnterEvent(self, event):
        if event.source() is self and self.drag_paths:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            event.ignore()

    def drop_folder_at(self, point):
        item = self.itemAt(point)
        if item is not None and not item.data(0, FOLDER_ITEM_ROLE):
            item = item.parent()
        if item is not None and item.data(0, FOLDER_ITEM_ROLE):
            value = item.data(0, Qt.ItemDataRole.UserRole)
            if value and self.drag_paths:
                destination = Path(value)
                if (any(destination != source.parent for source, _ in self.drag_paths)
                        and not any(folder and destination.is_relative_to(source) for source, folder in self.drag_paths)):
                    return item
        return None

    def set_drop_target(self, item):
        if item is not self.drop_target:
            self.drop_target = item
            self.viewport().update()

    def drag_scroll_direction(self, point):
        rect = self.viewport().rect()
        if point is None or not rect.contains(point):
            return 0
        margin = min(28, rect.height() // 3)
        if point.y() < margin:
            return -1
        if point.y() > rect.bottom() - margin:
            return 1
        return 0

    def track_drag_scroll(self, point):
        self.drag_scroll_point = point
        direction = self.drag_scroll_direction(point)
        if not direction:
            self.drag_scroll_timer.stop()
        elif not self.drag_scroll_timer.isActive():
            self.drag_scroll_timer.start()
        return direction

    def scroll_during_drag(self):
        point = self.drag_scroll_point
        direction = self.drag_scroll_direction(point)
        if not direction:
            self.drag_scroll_timer.stop()
            return
        scroll = self.verticalScrollBar()
        previous = scroll.value()
        scroll.setValue(previous + direction * max(1, scroll.singleStep()))
        if scroll.value() == previous:
            self.drag_scroll_timer.stop()
        self.set_drop_target(self.drop_folder_at(point))

    def dragMoveEvent(self, event):
        point = event.position().toPoint() if event.source() is self and self.drag_paths else None
        direction = self.track_drag_scroll(point)
        item = self.drop_folder_at(point) if point is not None else None
        self.set_drop_target(item)
        if item is None and not direction:
            event.ignore()
        else:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()

    def dragLeaveEvent(self, event):
        self.track_drag_scroll(None)
        self.set_drop_target(None)
        event.accept()

    def dropEvent(self, event):
        self.track_drag_scroll(None)
        item = self.drop_folder_at(event.position().toPoint()) if event.source() is self else None
        self.set_drop_target(None)
        if item is None:
            event.ignore()
            return
        destination = Path(item.data(0, Qt.ItemDataRole.UserRole))
        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()
        self.items_dropped.emit(self.drag_paths, destination)

    def drawBranches(self, _painter, _rect, _index):
        pass

    def drawRow(self, painter, option, index):
        row_option = QStyleOptionViewItem(option)
        row_option.state &= ~(QStyle.StateFlag.State_Selected | QStyle.StateFlag.State_MouseOver)
        super().drawRow(painter, row_option, index)
        if self.drop_target is not None and self.itemFromIndex(index) is self.drop_target:
            painter.save()
            painter.setPen(QColor(NEW_ITEM_COLOR))
            painter.drawRect(QRect(1, option.rect.y(), self.viewport().width() - 3, option.rect.height() - 1))
            painter.restore()

    def mousePressEvent(self, event):
        self.cancel_pending_folder_rename()
        self.finish_name_edit(commit=True)
        point = event.position().toPoint()
        self.drag_origin = point
        item = self.itemAt(point)
        self.rename_press = self.rename_path_at(point, item, event)
        if (item is not None and event.button() == Qt.MouseButton.LeftButton
                and self.columnAt(point.x()) == 0 and item.data(0, FOLDER_ITEM_ROLE)
                and not self.visualItemRect(item).contains(point)):
            event.accept()
            return
        self.pressed_drag_item = item
        self.pressed_drag_items = self.selectedItems() if item is not None and item.isSelected() else ([item] if item else [])
        self.pressed_status_tag = self.status_tag_at(self.indexAt(point), point)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.cancel_pending_folder_rename()
        self.rename_click = None
        self.rename_press = None
        point = event.position().toPoint()
        index = self.indexAt(point)
        if (event.button() == Qt.MouseButton.LeftButton and index.column() == 0 and index.data(FOLDER_ITEM_ROLE)
                and self.visualRect(index).contains(point) and self.model().rowCount(index) > 0):
            self.setExpanded(index, not self.isExpanded(index))
            event.accept()
            return
        super().mouseDoubleClickEvent(event)

    def keyPressEvent(self, event):
        item = self.currentItem()
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
                and item is not None and item.isSelected() and item.data(0, FOLDER_ITEM_ROLE)):
            item.setExpanded(True)
            event.accept()
            return
        super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        point = event.position().toPoint()
        index = self.indexAt(point)
        item = self.itemAt(point)
        self.pressed_drag_item = None
        self.pressed_drag_items = []
        pressed_tag = getattr(self, "pressed_status_tag", None)
        self.pressed_status_tag = None
        rename_path, self.rename_press = self.rename_press, None
        super().mouseReleaseEvent(event)
        if (rename_path is not None and self.rename_path_at(point, item, event) == rename_path
                and item.isSelected() and len(self.selectedItems()) == 1
                and (point - self.drag_origin).manhattanLength() < QApplication.startDragDistance()):
            previous = self.rename_click
            now = monotonic()
            self.rename_click = rename_path, now
            if previous and previous[0] == rename_path and now - previous[1] >= QApplication.doubleClickInterval() / 1000:
                self.rename_click = None
                if item.data(0, FOLDER_ITEM_ROLE):
                    self.pending_folder_rename = rename_path
                    self.folder_rename_timer.start(QApplication.doubleClickInterval() + 15)
                else:
                    self.edit_item_name(item, rename_path)
        else:
            self.rename_click = None
        if item and event.button() == Qt.MouseButton.LeftButton and pressed_tag is not None:
            hit = self.status_tag_at(index, point)
            if hit == pressed_tag:
                tag, badge = hit
                self.status_tag_clicked.emit(item, tag, badge)

    def rename_path_at(self, point, item, event):
        if (not self.rename_enabled or item is None or item.parent() is None
                or event.button() != Qt.MouseButton.LeftButton or event.modifiers() != Qt.KeyboardModifier.NoModifier
                or self.columnAt(point.x()) != 0):
            return None
        rect = self.visualItemRect(item).adjusted(8, 0, -8, 0)
        if not rect.contains(point) or point.x() >= rect.left() + QFontMetrics(self.font()).horizontalAdvance(item.text(0)):
            return None
        value = item.data(0, Qt.ItemDataRole.UserRole)
        return Path(value) if value else None

    def rename_selected_item(self):
        self.cancel_pending_folder_rename()
        items = self.selectedItems()
        if len(items) == 1 and items[0].parent() is not None:
            item = items[0]
            value = item.data(0, Qt.ItemDataRole.UserRole)
            if value:
                self.edit_item_name(item, Path(value))

    def cancel_pending_folder_rename(self):
        self.folder_rename_timer.stop()
        self.pending_folder_rename = None

    def start_pending_folder_rename(self):
        path, self.pending_folder_rename = self.pending_folder_rename, None
        items = self.selectedItems()
        if path is not None and self.isVisible() and self.hasFocus() and len(items) == 1:
            item = items[0]
            if item.data(0, Qt.ItemDataRole.UserRole) == str(path):
                self.edit_item_name(item, path)

    def edit_item_name(self, item, path):
        self.finish_name_edit()
        self.scrollToItem(item)
        folder = bool(item.data(0, FOLDER_ITEM_ROLE))
        editor = QLineEdit(item.text(0), self.viewport())
        self.rename_editor = editor
        self.rename_target = path, folder
        editor.setFont(self.font())
        editor.setAccessibleName("檔案名稱")
        editor.setGeometry(self.visualItemRect(item).adjusted(2, 0, -2, 0))
        editor.returnPressed.connect(lambda: self.finish_name_edit(commit=True, restore_focus=True))
        editor.installEventFilter(self)
        escape_key = QShortcut(QKeySequence(Qt.Key.Key_Escape), editor)
        escape_key.setContext(Qt.ShortcutContext.WidgetShortcut)
        escape_key.activated.connect(lambda: self.finish_name_edit(restore_focus=True))
        editor.show()
        editor.setFocus()
        if folder:
            editor.selectAll()
        else:
            editor.setSelection(0, len(path.stem.encode("utf-16-le")) // 2)

    def eventFilter(self, watched, event):
        if watched is self.rename_editor and event.type() == QEvent.Type.FocusOut:
            if event.reason() in (Qt.FocusReason.MouseFocusReason, Qt.FocusReason.TabFocusReason,
                                  Qt.FocusReason.BacktabFocusReason):
                self.finish_name_edit(commit=True)
        return super().eventFilter(watched, event)

    def finish_name_edit(self, *, commit=False, restore_focus=False):
        editor, self.rename_editor = self.rename_editor, None
        target, self.rename_target = self.rename_target, None
        if editor is not None:
            text = editor.text()
            editor.hide()
            editor.deleteLater()
            if restore_focus:
                self.setFocus()
            if commit and target is not None:
                path, folder = target
                self.rename_requested.emit(path, text, folder, restore_focus)

    def status_tag_at(self, index, point):
        text = index.data(Qt.ItemDataRole.DisplayRole)
        if index.column() != STATUS_COLUMN or not text:
            return None
        font = self.font()
        font.setPixelSize(13)
        metrics = QFontMetrics(font, self)
        rect = self.visualRect(index)
        return next(((tag, badge.intersected(rect)) for tag, badge in
                     self.itemDelegate().status_tag_layout(text, rect, metrics, self.status_offset)
                     if badge.intersected(rect).contains(point)), None)

    def viewportEvent(self, event):
        handled = super().viewportEvent(event)
        if event.type() == QEvent.Type.Resize:
            self.viewport_resized.emit()
            if hasattr(self, "name_scroll_timer"):
                self.name_scroll_timer.start()
        return handled

    def sync_name_scrollbar(self):
        metrics = QFontMetrics(self.font(), self)
        name_width = self.itemDelegate().name_width
        overflow = 0
        item = self.topLevelItem(0)
        while item is not None:
            rect = self.visualRect(self.indexFromItem(item)).adjusted(8, 0, -8, 0)
            if rect.width() > 0:
                name = item.text(0)
                if item.data(0, Qt.ItemDataRole.CheckStateRole) is not None:
                    rect.adjust(24, 0, 0, 0)
                overflow = max(overflow, name_width(metrics, name) - rect.width())
            item = self.itemBelow(item)
        width = self.columnWidth(0)
        self.name_scrollbar.setPageStep(width)
        self.name_scrollbar.setRange(0, overflow)
        self.name_scrollbar.setVisible(overflow > 0)


class RemovedFilesTree(FileTree):
    def __init__(self):
        super().__init__()
        self.rename_enabled = False
        self.setDragDropMode(QAbstractItemView.DragDropMode.NoDragDrop)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)

    def drawRow(self, painter, option, index):
        super().drawRow(painter, option, index)
        group = index.data(BACKUP_GROUP_ROLE)
        if group is None:
            return
        rect = option.rect
        left, right = 5, self.viewport().width() - 6
        painter.save()
        painter.setPen(QColor("#795b6d"))
        painter.drawLine(left, rect.top(), left, rect.bottom() + 1)
        painter.drawLine(right, rect.top(), right, rect.bottom() + 1)
        if self.indexAbove(index).data(BACKUP_GROUP_ROLE) != group:
            painter.drawLine(left, rect.top(), right, rect.top())
        if self.indexBelow(index).data(BACKUP_GROUP_ROLE) != group:
            painter.drawLine(left, rect.bottom(), right, rect.bottom())
        painter.restore()


class StatusDetailsPopup(QWidget):
    def __init__(self, tree):
        super().__init__(tree, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint)
        self.tree = tree
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

    def showEvent(self, event):
        QCoreApplication.instance().installEventFilter(self)
        super().showEvent(event)

    def hideEvent(self, event):
        QCoreApplication.instance().removeEventFilter(self)
        super().hideEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.MouseButtonPress:
            if not self.geometry().contains(event.globalPosition().toPoint()):
                self.close()
        elif event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close()
            return True
        if event.type() != QEvent.Type.Wheel:
            return super().eventFilter(watched, event)
        viewport = self.tree.viewport()
        position = event.globalPosition()
        forwarded = QWheelEvent(viewport.mapFromGlobal(position), position, event.pixelDelta(),
                                event.angleDelta(), event.buttons(), event.modifiers(),
                                event.phase(), event.inverted(), event.source(), event.pointingDevice())
        self.close()
        QCoreApplication.sendEvent(viewport, forwarded)
        return True


@dataclass
class AddedBackBatch:
    files: set[Path]
    folders: set[Path]
    destinations: dict[Path, Path]
    imports: list
    signatures: dict
    roots: tuple[Path, ...]


class FolderTabBar(QTabBar):
    drag_ended = Signal(object)

    def __init__(self, tabs):
        super().__init__(tabs)
        self.tabs = tabs
        self.dragged_page = None
        self.order_before_drag = ()
        self.press_position = QPoint()
        self.previous_x = 0
        self.dragging = False
        self.drag_preview = QLabel(self)
        self.drag_preview.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        opacity = QGraphicsOpacityEffect(self.drag_preview)
        opacity.setOpacity(0.8)
        self.drag_preview.setGraphicsEffect(opacity)
        self.drag_preview.hide()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            position = event.position().toPoint()
            self.dragged_page = self.tabs.widget(self.tabAt(position))
            if self.dragged_page is not None:
                self.order_before_drag = tuple(self.tabs.widget(index) for index in range(self.count()))
            self.press_position = position
            self.previous_x = position.x()
            self.dragging = False
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        source = self.tabs.indexOf(self.dragged_page) if self.dragged_page is not None else -1
        if source < 0 or not event.buttons() & Qt.MouseButton.LeftButton:
            return super().mouseMoveEvent(event)
        position = event.position().toPoint()
        if not self.dragging:
            if (position - self.press_position).manhattanLength() < QApplication.startDragDistance():
                return
            self.dragging = True
            captured = self.tabRect(source).intersected(self.rect())
            if not captured.isEmpty():
                self.drag_preview.setPixmap(self.grab(captured))
                self.drag_preview.resize(captured.size())
                self.drag_preview_offset = self.press_position.x() - captured.left()
                self.drag_preview.show()
        x, previous_x = position.x(), self.previous_x
        self.previous_x = x
        visible = [index for index in range(self.count()) if self.isTabVisible(index)]
        row = self.tabRect(source)
        target = self.tabAt(QPoint(x, row.center().y()))
        if x < previous_x:
            if x <= 8:
                target = visible[0]
            if 0 <= target < source:
                self.moveTab(source, target)
        elif x > previous_x:
            if target < 0 and x > row.right():
                target = visible[-1]
            if target > source:
                self.moveTab(source, target)
        if not self.drag_preview.isHidden():
            left = max(0, min(x - self.drag_preview_offset, self.width() - self.drag_preview.width()))
            self.drag_preview.move(left, 0)
            self.drag_preview.raise_()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.finish_drag()

    def event(self, event):
        if event.type() == QEvent.Type.UngrabMouse:
            self.finish_drag()
        return super().event(event)

    def finish_drag(self):
        if self.dragged_page is None:
            return
        self.dragged_page = None
        self.dragging = False
        self.drag_preview.hide()
        self.drag_preview.clear()
        previous, self.order_before_drag = self.order_before_drag, ()
        self.drag_ended.emit(previous)


class PreviewPath(QTextEdit):
    def __init__(self):
        super().__init__()
        self.setObjectName("previewPath")
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.ensurePolished()
        self.document().setDocumentMargin(0)
        self.setFixedHeight(self.fontMetrics().height() + 5)
        self.horizontalScrollBar().rangeChanged.connect(self.show_filename)

    def set_path(self, path, html=""):
        self.setToolTip(str(path) if path else "")
        self.setHtml(f'<span style="white-space: pre">{html or escape(str(path))}</span>' if path else "")
        self.show_filename()

    def show_filename(self):
        bar = self.horizontalScrollBar()
        bar.setValue(bar.maximum())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.show_filename()


class FolderTabs(QWidget):
    def __init__(self, *, test_mode=False):
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 14, 18, 14)
        layout.setSpacing(10)
        heading = QHBoxLayout()
        heading.addWidget(label(APP_NAME, "title"), 1)
        self.rollback_button = button("回溯", self.choose_rollback)
        self.rollback_button.hide()
        heading.addWidget(self.rollback_button)
        self.update_button = button("更新", self.start_update)
        self.update_button.setEnabled(False)
        self.update_button.hide()
        heading.addWidget(self.update_button)
        self.compare_spinner = LoadingIndicator()
        self.compare_spinner.setAccessibleName("正在比對")
        self.compare_spinner.hide()
        heading.addWidget(self.compare_spinner)
        self.compare_button = QPushButton("比對")
        self.compare_button.setObjectName("compareButton")
        self.compare_button.setEnabled(False)
        self.compare_button.clicked.connect(self.queue_comparison)
        heading.addWidget(self.compare_button)
        self.reset_button = None
        if test_mode:
            self.reset_button = button("重設測試資料…", self.reset_samples)
            heading.addWidget(self.reset_button)
        self.comparison = None
        self.rollback_state = None
        self.restore_history = []
        self.pending_update = None
        self.compare_pair = ()
        self.has_compared_pair = False
        self.changing_folder_order = False
        self.compare_cache = {}
        self.compare_pending = False
        self.compare_cancel = None
        self.compare_progress = None
        self.compare_timer = QTimer(self, singleShot=True, interval=80)
        self.compare_timer.timeout.connect(self.compare_current_pair)
        self.removed_files = None
        self.session_backups = {}
        self.resolved_backups = set()
        self.backup_close_confirmed = False
        self.update_progress = None
        self.restore_spinner = None
        self.removed_page = None
        self.removed_attention = False
        self.removed_breath_step = 0
        self.removed_breath_timer = QTimer(self, interval=TAB_BREATH_INTERVAL)
        self.removed_breath_timer.timeout.connect(self.advance_removed_breath)
        layout.addLayout(heading)
        self.update_timer = QTimer(self, interval=50)
        self.update_timer.timeout.connect(self.finish_update_job)
        self.update_job = None
        self.folder_rename_retry = False
        self.cut_clipboard = None
        self.dimmed_cut_tree = None
        self.dimmed_cut_token = None
        QApplication.clipboard().dataChanged.connect(self.on_clipboard_changed)
        self.removed_cut = None
        self.removed_exports = {}
        self.undo_history = []

        self.tabs = QTabWidget()
        self.tabs.setTabBar(FolderTabBar(self.tabs))
        self.tab_flashes = {}
        self.tab_flash_timer = QTimer(self, interval=TAB_BREATH_INTERVAL)
        self.tab_flash_timer.timeout.connect(self.advance_tab_flashes)
        self.primary_tab_icon = primary_tab_icon()
        self.tabs.currentChanged.connect(self.acknowledge_removed_tab)
        self.tabs.currentChanged.connect(self.preview_current_tab)
        self.tabs.currentChanged.connect(self.update_tab_text_colors)
        self.tabs.currentChanged.connect(self.clear_cut_dimming)
        self.tabs.tabBarClicked.connect(self.acknowledge_folder_tab)
        for key, callback in ((QKeySequence.StandardKey.Paste, self.paste_into_current_tab),
                              (QKeySequence.StandardKey.Undo, self.undo_in_current_tab)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(callback)
        self.tabs.setUsesScrollButtons(True)
        self.tabs.tabBar().setExpanding(False)
        self.add_button = button("+", self.add_tab)
        self.add_button.setParent(self.tabs)
        self.add_button.setObjectName("newTab")
        self.add_button.setAccessibleName("新增分頁")
        self.add_button.setToolTip("新增分頁")
        self.add_button.ensurePolished()
        self.add_button.adjustSize()
        self.add_button_space = QWidget()
        self.add_button_space.setObjectName("addTabSpace")
        self.add_button_space.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.corner_layout = QHBoxLayout(self.add_button_space)
        self.corner_layout.setContentsMargins(0, 0, 0, 0)
        self.corner_layout.setSpacing(0)
        self.corner_layout.addSpacing(self.add_button.width())
        self.removed_tab_button = button(REMOVED_TAB_TITLE, self.select_removed_tab)
        self.removed_tab_button.setObjectName("removedFilesTab")
        self.removed_tab_button.setCheckable(True)
        self.removed_tab_button.hide()
        self.removed_tab_button.setParent(self.tabs)
        self.removed_button_row = None
        self.add_button_space.setMinimumHeight(self.add_button.height())
        self.add_button_space.setFixedWidth(self.add_button.width())
        self.tabs.setCornerWidget(self.add_button_space, Qt.Corner.TopRightCorner)
        self.position_timer = QTimer(self, singleShot=True)
        self.position_timer.timeout.connect(self.position_add_button)
        self.preview_page = None
        self.preview_item = None
        self.preview_pair = ()
        self.preview_paths = (None, None)
        self.preview_matches = {}
        self.preview_reverse_matches = {}
        self.content_conflicts = set()
        self.preview = MediaPreview()
        self.child_preview = MediaPreview()
        self.compare_preview_checkbox = QCheckBox("比對預覽")
        self.compare_preview_checkbox.setObjectName("comparePreview")
        self.compare_preview_checkbox.setChecked(True)
        self.compare_preview_checkbox.hide()
        self.compare_preview_checkbox.toggled.connect(self.preview_current_tab)
        self.preview_splitter = QSplitter(Qt.Orientation.Vertical)
        self.preview_splitter.setChildrenCollapsible(False)
        self.parent_preview_label = PreviewPath()
        self.child_preview_label = PreviewPath()
        self.parent_preview_header = QWidget()
        header_layout = QHBoxLayout(self.parent_preview_header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        self.preview_crown = QLabel()
        self.preview_crown.setPixmap(self.primary_tab_icon.pixmap(16, 16))
        self.preview_crown.setAccessibleName("主資料夾")
        self.preview_crown.setToolTip("主資料夾")
        header_layout.addWidget(self.preview_crown)
        header_layout.addWidget(self.parent_preview_label, 1)
        header_layout.addWidget(self.compare_preview_checkbox, alignment=Qt.AlignmentFlag.AlignRight)
        child_header = QWidget()
        child_layout = QHBoxLayout(child_header)
        child_layout.setContentsMargins(0, 0, 0, 0)
        child_layout.addWidget(label("子資料夾", "hint"))
        child_layout.addWidget(self.child_preview_label, 1)
        for header, preview in ((self.parent_preview_header, self.preview), (child_header, self.child_preview)):
            pane = QWidget()
            pane_layout = QVBoxLayout(pane)
            pane_layout.setContentsMargins(0, 0, 0, 0)
            pane_layout.addWidget(header)
            pane_layout.addWidget(preview, 1)
            self.preview_splitter.addWidget(pane)
        self.parent_preview_header.hide()
        self.parent_preview_pane = self.preview_splitter.widget(0)
        self.child_preview_pane = self.preview_splitter.widget(1)
        self.child_preview_pane.hide()
        self.tabs.tabBar().tabMoved.connect(self.folder_tab_moved)
        self.tabs.tabBar().drag_ended.connect(self.folder_order_changed)

        self.workspace = workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.setChildrenCollapsible(False)
        workspace.setHandleWidth(7)
        workspace.addWidget(self.tabs)
        workspace.addWidget(self.preview_splitter)
        workspace.setSizes([550, 450])
        layout.addWidget(workspace, 1)
        self.add_tab()
        if test_mode:
            for name in ("A", "B"):
                root = SAMPLE_ROOT / name
                if not root.is_dir():
                    continue
                if self.tabs.currentWidget().tree_root is not None:
                    self.add_tab()
                self.tabs.currentWidget().select_folder(str(root))
            self.tabs.setCurrentIndex(0)
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, watched, event):
        if (watched is self.tabs.tabBar() or watched is self.add_button_space) and event.type() in (
            QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show
        ):
            self.position_timer.start(0)
        if (event.type() == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton
                and isinstance(watched, QWidget) and (watched is self or self.isAncestorOf(watched))):
            self.clear_selection_on_blank_click(watched)
        return super().eventFilter(watched, event)

    def clear_selection_on_blank_click(self, widget):
        controls = (QAbstractButton, QAbstractItemView, QAbstractSlider, QLineEdit, QMenu, QSplitterHandle, QTabBar, QTextEdit)
        while widget is not None and widget is not self:
            if isinstance(widget, controls) or widget.isWindow():
                return
            widget = widget.parentWidget()
        page = self.tabs.currentWidget()
        tree = page.files if isinstance(page, FileBrowser) else page.findChild(RemovedFilesTree) if page else None
        if tree is not None:
            tree.finish_name_edit(commit=True)
            with QSignalBlocker(tree):
                tree.clearSelection()
                tree.setCurrentItem(None)
            if isinstance(page, FileBrowser):
                page.sync_selected_folder()
                page.update_file_actions()

    def position_add_button(self):
        bar = self.tabs.tabBar()
        visible = [index for index in range(bar.count()) if self.tabs.isTabVisible(index)]
        if not visible:
            return
        last_tab = bar.tabRect(visible[-1])
        next_to_tab = bar.mapTo(self.tabs, QPoint(last_tab.right() + 5, last_tab.center().y()))
        space = self.add_button_space.geometry()
        tabs_width = last_tab.right() - bar.tabRect(visible[0]).left() + 1
        x = space.left() if tabs_width > bar.width() else min(next_to_tab.x(), space.left())
        self.add_button.move(x, next_to_tab.y() - self.add_button.height() // 2)
        self.add_button.raise_()

    def add_tab(self):
        page = FileBrowser()
        page.folder_selected.connect(lambda root: self.open_folder(page, root))
        page.preview_requested.connect(lambda item: self.show_file_preview(page, item))
        page.preview_release_requested.connect(self.release_previews)
        page.clipboard_requested.connect(lambda paths, cut: self.set_file_clipboard(page, paths, cut))
        page.undo_recorded.connect(self.record_undo)
        page.undo_history_invalidated.connect(self.undo_history.clear)
        page.folder_totals_changed.connect(self.update_folder_differences)
        page.pink_highlights_ready.connect(lambda: self.flash_folder_tabs((page,), NEW_ITEM_COLOR))
        page.disk_change.timeout.connect(lambda: self.refresh_external_change(page))
        page.files_changed.connect(lambda: self.folders_changed((page,)))
        page.files.rename_requested.connect(
            lambda source, name, folder, reveal: self.rename_page_item(page, source, name, folder, reveal),
            Qt.ConnectionType.QueuedConnection,
        )
        page.files.itemClicked.connect(lambda item, column: self.play_file_preview(page, item, column))
        index = self.tabs.addTab(page, "檔案")
        close_button = button("×", lambda: self.close_folder(page))
        close_button.setObjectName("closeTab")
        close_button.setFixedSize(24, 24)
        close_button.setAccessibleName("關閉分頁")
        close_button.setToolTip("關閉分頁")
        self.tabs.tabBar().setTabButton(index, QTabBar.ButtonPosition.RightSide, close_button)
        self.tabs.setCurrentIndex(index)
        page.path.setFocus()
        self.position_timer.start(0)

    def set_file_clipboard(self, page, paths, cut):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path, _ in paths])
        self.cut_clipboard = None
        if cut:
            token = uuid4().hex.encode("ascii")
            mime.setData(CUT_CLIPBOARD_FORMAT, token)
            self.cut_clipboard = token, page.tree_root
        QApplication.clipboard().setMimeData(mime)
        if cut:
            self.dim_cut_items(page.files, (path for path, _ in paths), token)

    def dim_cut_items(self, tree, paths, token):
        self.clear_cut_dimming()
        self.dimmed_cut_tree = tree
        self.dimmed_cut_token = token
        tree.cut_dimmed_paths = {str(path) for path in paths}
        tree.viewport().update()

    def on_clipboard_changed(self):
        if self.dimmed_cut_token is not None:
            mime = QApplication.clipboard().mimeData()
            if mime is None or bytes(mime.data(CUT_CLIPBOARD_FORMAT)) != self.dimmed_cut_token:
                self.clear_cut_dimming()

    def clear_cut_dimming(self):
        tree, self.dimmed_cut_tree = self.dimmed_cut_tree, None
        self.dimmed_cut_token = None
        if tree is not None:
            tree.cut_dimmed_paths.clear()
            tree.viewport().update()

    def copy_removed_selection(self, tree, backup, *, cut):
        paths = [Path(value) for item in tree.selectedItems()
                 if (value := item.data(0, Qt.ItemDataRole.UserRole))]
        if not paths:
            return
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        mime.setData('application/x-qt-windows-mime;value="Preferred DropEffect"', (1).to_bytes(4, "little"))
        if cut:
            token = uuid4().hex.encode("ascii")
            mime.setData(CUT_CLIPBOARD_FORMAT, token)
            self.removed_cut = token, backup
        QApplication.clipboard().setMimeData(mime)
        if cut:
            self.dim_cut_items(tree, paths, token)

    def paste_into_current_tab(self):
        page = self.tabs.currentWidget()
        if isinstance(page, FileBrowser):
            self.paste_file_clipboard(page)

    def paste_file_clipboard(self, page):
        if self.update_job is not None or page.tree_root is None:
            return
        destination = page.destination_folder()
        if destination is None or not destination.is_relative_to(page.tree_root):
            show_notice(page.browse_button, "請先選取本地資料夾。")
            return
        clipboard = QApplication.clipboard()
        mime = clipboard.mimeData()
        sources = list(dict.fromkeys(Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile())) if mime else []
        if not sources:
            show_notice(page.browse_button, "剪貼簿沒有檔案可貼上。")
            return
        token = bytes(mime.data(CUT_CLIPBOARD_FORMAT))
        cut_root = self.cut_clipboard[1] if self.cut_clipboard and token == self.cut_clipboard[0] else None
        removed_cut = self.removed_cut is not None and token == self.removed_cut[0]
        if removed_cut:
            if self.removed_files is None or self.removed_cut[1] != self.removed_files[1]:
                show_notice(page.browse_button, "剪下的備份項目已無法使用。")
                return
            roots, backup, files, _, existing_folders = self.removed_files
            if any(not source.is_relative_to(backup) or source.relative_to(backup) not in files for source in sources):
                show_notice(page.browse_button, "剪下的備份項目已變更。")
                return
        returned = {source for source in sources if cut_root is not None and source.parent == destination}
        pending = [source for source in sources if source not in returned]
        if cut_root is not None:
            self.release_previews([(source, source.is_dir()) for source in pending])

        def completed(outcome):
            transferred, errors, undo = outcome
            if transferred:
                self.record_undo(undo)
                if (self.rollback_state is not None
                        and any(destination.is_relative_to(root) for root in self.rollback_state[0])
                        and any(source.is_relative_to(backup_path)
                                for source in transferred for backup_path in self.session_backups)):
                    self.rollback_state = None
                    self.restore_history.clear()
                    self.refresh_update_button()
                page.reveal_paths = tuple(destination / source.name for source in transferred)
                if cut_root is None:
                    page.yellow_move_targets.update(page.reveal_paths)
                affected = [destination]
                if cut_root is not None:
                    self.remap_moved_colors((source, destination / source.name) for source in transferred)
                    affected.extend(source.parent for source in transferred)
                if removed_cut:
                    undo_signatures = {target: signature for _, target, signature in undo}
                    for source in transferred:
                        relative = source.relative_to(backup)
                        target = destination / source.name
                        if target in undo_signatures:
                            self.removed_exports[target] = roots, backup, relative, existing_folders, undo_signatures[target]
                        files.discard(relative)
                    if not files and not self.removed_files[3]:
                        self.resolved_backups.add(backup)
                        self.removed_files = None
                    self.refresh_removed_tab()
                self.refresh_changed_folders(affected)
            completed_cut = returned.union(transferred) if cut_root is not None or removed_cut else set()
            if completed_cut:
                current = clipboard.mimeData()
                if current is not None and bytes(current.data(CUT_CLIPBOARD_FORMAT)) == token:
                    remaining = [source for source in sources if source not in completed_cut]
                    if remaining:
                        if self.dimmed_cut_tree is not None and self.dimmed_cut_token == token:
                            self.dim_cut_items(self.dimmed_cut_tree, remaining, token)
                        self.set_file_clipboard_for_retry(remaining, token)
                    else:
                        clipboard.clear()
                        self.cut_clipboard = None
                        self.removed_cut = None
            if errors:
                source, reason = next(iter(errors.items()))
                show_notice(page.browse_button, f"{len(errors)} 個未貼上，{source.name}：{reason}")

        if not pending:
            completed(([], {}, []))
            return
        self.run_update_job("正在貼上檔案…", lambda: transfer_clipboard_items(pending, destination, cut_root),
                            completed, lambda error: show_notice(page.browse_button, f"無法貼上：{error}"))

    def set_file_clipboard_for_retry(self, paths, token):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        mime.setData(CUT_CLIPBOARD_FORMAT, token)
        QApplication.clipboard().setMimeData(mime)

    def refresh_changed_folders(self, affected):
        pages = [page for page in self.folder_pages() if page.tree_root is not None
                 and any(path.is_relative_to(page.tree_root) or page.tree_root.is_relative_to(path)
                         for path in affected)]
        self.folders_changed(pages)
        for page in pages:
            page.refresh_file_tree()

    def remap_moved_colors(self, moves):
        self.keep_comparison_colors()
        pages = [page for page in self.folder_pages() if page.tree_root is not None]
        for source, target in moves:
            destinations = [page for page in pages if target.is_relative_to(page.tree_root)]
            renamed = source.parent == target.parent and source.name != target.name
            rename_marks = {}
            move_marks = {}
            for page in pages:
                rename_marks.update(take_relocated_origins(page.rename_origins, source, target))
                move_marks.update(take_relocated_origins(page.move_origins, source, target))
            for page in destinations:
                page.rename_origins.update(rename_marks)
                page.move_origins.update(move_marks)
                if renamed:
                    page.mark_renamed_item(source, target)
                else:
                    page.mark_moved_item(source, target)
                page.update_item_spelling(source, target)
            for attribute in FILE_COLOR_MARKS:
                relocated = set()
                for page in pages:
                    marks = getattr(page, attribute)
                    affected = {path for path in marks if path.is_relative_to(source)}
                    marks.difference_update(affected)
                    relocated.update(target / path.relative_to(source) for path in affected)
                for page in destinations:
                    getattr(page, attribute).update(relocated)

    def record_undo(self, records):
        if records:
            self.undo_history.append(records)

    def undo_in_current_tab(self):
        page = self.tabs.currentWidget()
        if isinstance(page, FileBrowser):
            self.undo_last_action(page)

    def undo_last_action(self, page):
        if self.update_job is not None:
            return
        if not self.undo_history:
            show_notice(page.browse_button, "沒有可以撤銷的操作。")
            return
        records = self.undo_history[-1]
        self.release_previews([(target, target.is_dir()) for _, target, _ in records])
        paused = self.pause_update_watches(*(target for _, target, _ in records if target.is_dir()))

        def completed(outcome):
            remaining, affected, errors = outcome
            self.undo_history.pop()
            self.record_undo(remaining)
            failed_targets = {target for _, target, _ in remaining}
            for original, target, signature in records:
                if original is not None or target in failed_targets:
                    continue
                exported = self.removed_exports.get(target)
                if exported is None or exported[-1] != signature:
                    continue
                self.removed_exports.pop(target)
                roots, backup, relative, existing_folders, _ = exported
                if backup not in self.session_backups:
                    continue
                if self.removed_files is None:
                    self.removed_files = roots, backup, set(), set(), existing_folders
                if self.removed_files[1] == backup:
                    self.removed_files[2].add(relative)
                    self.resolved_backups.discard(backup)
                    self.refresh_removed_tab(notify=True)
            self.remap_moved_colors((target, original) for original, target, _ in reversed(records)
                                    if original is not None and target not in failed_targets)
            self.resume_update_watches(paused, paused)
            self.refresh_changed_folders([*affected, *(page.tree_root for page in paused)])
            if errors:
                show_notice(page.browse_button, f"{len(errors)} 個未撤銷，{errors[0]}")

        def failed(error):
            self.resume_update_watches(paused, ())
            show_notice(page.browse_button, f"無法撤銷：{error}")

        self.run_update_job("正在撤銷上一個操作…", lambda: undo_file_actions(records), completed, failed)

    def open_folder(self, page, root):
        for index in range(self.tabs.count()):
            existing = self.tabs.widget(index)
            if isinstance(existing, FileBrowser) and existing is not page and existing.tree_root == root:
                if page.tree_root is None:
                    self.close_folder(page)
                self.tabs.setCurrentWidget(existing)
                return

        if root != page.tree_root:
            if self.comparison and page in self.comparison[:2]:
                self.clear_comparison()
            if self.preview_page is page:
                self.show_file_preview(page, None, force=True)
        page.load_folder(root)
        index = self.tabs.indexOf(page)
        self.tabs.setTabText(index, (root.name or str(root)).replace("&", "&&"))
        self.tabs.setTabToolTip(index, str(root))
        self.position_timer.start(0)
        self.update_compare_button()

    def close_folder(self, page):
        pending = {backup for backup, roots in self.session_backups.items()
                   if page.tree_root in roots and backup not in self.resolved_backups}
        if self.confirm_backup_close(pending, set(), lambda: self.remove_folder_tab(page)):
            self.remove_folder_tab(page)

    def remove_folder_tab(self, page):
        self.tab_flashes.pop(page, None)
        if self.comparison and page in self.comparison[:2]:
            self.clear_comparison()
        if self.preview_page is page:
            self.show_file_preview(page, None, force=True)
            self.preview_page = None
        page.scan_cancel.set()
        page.tree_loading.stop()
        page.disk_change.stop()
        self.tabs.removeTab(self.tabs.indexOf(page))
        page.deleteLater()
        if not self.folder_pages():
            self.add_tab()
        self.position_timer.start(0)
        self.update_compare_button()

    def update_compare_button(self):
        self.update_tab_text_colors()
        pages = self.update_pages()
        primary = pages[0] if pages else None
        self.update_folder_differences()
        for page in self.folder_pages():
            index = self.tabs.indexOf(page)
            icon = self.primary_tab_icon if page is primary else QIcon()
            if self.tabs.tabIcon(index).cacheKey() != icon.cacheKey():
                self.tabs.setTabIcon(index, icon)
        ready = len(pages) == 2
        self.compare_button.setEnabled(ready and self.update_job is None and not self.compare_pending)
        pair = tuple((page, page.tree_root) for page in pages)
        if pair != self.compare_pair:
            self.compare_pair = pair
            self.has_compared_pair = False
            self.compare_cache = {}
            had_split = bool(self.preview_pair)
            self.preview_pair = ()
            with QSignalBlocker(self.compare_preview_checkbox):
                self.compare_preview_checkbox.setChecked(True)
            self.invalidate_comparison()
            if had_split:
                self.preview_current_tab()
        self.refresh_update_button()
        visible = self.removed_page is not None and self.removed_files[0] == tuple(page.tree_root for page in pages)
        if not visible and self.removed_page is not None and self.tabs.currentWidget() is self.removed_page and pages:
            self.tabs.setCurrentWidget(pages[0])
        self.position_removed_tab_button()
        self.position_timer.start(0)
        if visible and self.removed_attention:
            if not self.removed_breath_timer.isActive():
                self.removed_breath_timer.start()
        else:
            self.removed_breath_timer.stop()
        if len(pages) == 2:
            self.compare_button.setToolTip(f"A · {pages[0].tree_root}\nB · {pages[1].tree_root}")
        else:
            self.compare_button.setToolTip("")

    def update_pages(self):
        return tuple(page for page in self.folder_pages() if page.tree_root is not None)[:2]

    def folder_pages(self):
        return [page for index in range(self.tabs.count()) if isinstance(page := self.tabs.widget(index), FileBrowser)]

    def flash_folder_tabs(self, pages, color):
        for page in pages:
            current = self.tab_flashes.get(page)
            if current is None or current[0] != color:
                self.tab_flashes[page] = color, 0
        if not self.tab_flash_timer.isActive():
            self.tab_flash_timer.start()
        self.update_tab_text_colors()

    def advance_tab_flashes(self):
        for page, (color, step) in tuple(self.tab_flashes.items()):
            self.tab_flashes[page] = color, (step + 1) % TAB_BREATH_STEPS
        self.update_tab_text_colors()

    def acknowledge_folder_tab(self, index):
        page = self.tabs.widget(index)
        if self.tab_flashes.pop(page, None) is not None:
            self.update_tab_text_colors()

    def update_tab_text_colors(self):
        bar = self.tabs.tabBar()
        for page in self.folder_pages():
            index = self.tabs.indexOf(page)
            selected = index == self.tabs.currentIndex()
            color = QColor(NEW_ITEM_COLOR) if selected else QColor()
            if page in self.tab_flashes:
                flash_color, step = self.tab_flashes[page]
                color = tab_breath_color(flash_color, step, selected)
            if bar.tabTextColor(index) != color:
                bar.setTabTextColor(index, color)
        if not self.tab_flashes:
            self.tab_flash_timer.stop()

    def update_folder_differences(self):
        pages = self.folder_pages()
        primary = next((page for page in pages if page.tree_root is not None), None)
        for page in pages:
            changes = None
            if primary is not None and page is not primary and primary.folder_totals and page.folder_totals:
                primary_count, primary_bytes = primary.folder_totals
                count, total_bytes = page.folder_totals
                file_delta = count - primary_count
                file_change = format_change(file_delta, f"{abs(file_delta):,} files")
                if primary_bytes is None or total_bytes is None:
                    changes = f"{file_change}\n大小無法完整取得"
                else:
                    byte_delta = total_bytes - primary_bytes
                    changes = "\n".join((
                        format_change(byte_delta, formatted_capacity(abs(byte_delta))),
                        file_change,
                        format_change(byte_delta, f"{abs(byte_delta):,} bytes"),
                    ))
            page.folder_summary_label.set_changes(changes)

    def clear_comparison(self):
        self.clear_pending_update()
        was_comparing = self.comparison is not None
        self.comparison = None
        self.preview_matches.clear()
        self.preview_reverse_matches.clear()
        self.content_conflicts.clear()
        for page in self.folder_pages():
            page.clear_comparison_view()
        if was_comparing:
            self.preview_current_tab()

    def refresh_external_change(self, page):
        if (self.update_job is not None and self.compare_cancel is None) or page.scan_result is not None:
            page.disk_change.start()
            return
        comparing = page in self.preview_pair
        missing_preview = any(path and not path.is_file() for path in self.preview_paths)
        if page in self.update_pages() and (self.compare_pending or self.compare_cancel is not None):
            if self.compare_cancel is not None:
                self.compare_cancel.set()
            self.compare_pending = True
            self.compare_timer.start()
        else:
            self.folders_changed((page,))
        page.refresh_file_tree(expand_new=True)
        if comparing or missing_preview:
            self.preview_current_tab()

    def preview_current_tab(self):
        page = self.tabs.currentWidget()
        item = page.files.currentItem() if isinstance(page, FileBrowser) else None
        self.show_file_preview(page, item, force=True)

    def invalidate_comparison(self):
        if self.compare_cancel is not None:
            self.compare_cancel.set()
        self.compare_timer.stop()
        self.compare_pending = False
        self.clear_comparison()

    def folders_changed(self, pages):
        if any(page in self.update_pages() for page in pages):
            self.keep_comparison_colors()
            self.invalidate_comparison()

    def keep_comparison_colors(self):
        if self.comparison is not None:
            for page in self.comparison[:2]:
                page.new_files.update(page.comparison_missing)
                page.new_folders.update(page.comparison_folders)

    def queue_comparison(self):
        pages = self.update_pages()
        if self.update_job is not None or len(pages) != 2:
            return
        if self.has_compared_pair and any(page.colored_files or page.colored_folders or page.pending_pink_paths
                                          for page in pages):
            answer = QMessageBox.question(
                self, "重新比對",
                "重新比對會更新目前的顏色標記。要繼續嗎？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
        self.keep_comparison_colors()
        self.compare_pending = True
        self.clear_comparison()
        self.compare_timer.start()

    def folder_tab_moved(self, source, target):
        if self.changing_folder_order or self.tabs.tabBar().dragged_page is not None:
            return
        previous = [self.tabs.widget(index) for index in range(self.tabs.count())]
        previous.insert(source, previous.pop(target))
        self.folder_order_changed(previous)

    def folder_order_changed(self, previous_order):
        if self.changing_folder_order:
            return
        pages = self.update_pages()
        if len(pages) == len(self.compare_pair) == 2 and pages[0] is not self.compare_pair[0][0]:
            previous_pages = {page for page, _ in self.compare_pair}
            affected = previous_pages.union(pages)
            if any(page.colored_files or page.colored_folders or page.pending_pink_paths
                   or page.updated_paths or page.restored_paths for page in affected):
                self.changing_folder_order = True
                try:
                    answer = QMessageBox.question(
                        self, "清除比對標記",
                        "交換主、子資料夾會清除目前的顏色標記。要繼續嗎？",
                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                        QMessageBox.StandardButton.Cancel,
                    )
                    if answer != QMessageBox.StandardButton.Yes:
                        bar = self.tabs.tabBar()
                        for index, page in enumerate(previous_order):
                            current = self.tabs.indexOf(page)
                            if current >= 0 and current != index:
                                bar.moveTab(current, index)
                        if self.compare_pending:
                            self.compare_timer.start()
                        return
                finally:
                    self.changing_folder_order = False
            for page in affected:
                page.updated_paths.clear()
                page.restored_paths.clear()
                page.new_files.clear()
                page.new_folders.clear()
                page.external_files.clear()
                page.rename_origins.clear()
                page.move_origins.clear()
                page.pending_pink_paths.clear()
                self.tab_flashes.pop(page, None)
            self.invalidate_comparison()
            for page in affected:
                page.update_tree_colors()
        self.order_preview_panes()
        self.update_compare_button()
        if self.compare_pending:
            self.compare_timer.start()

    def order_preview_panes(self):
        if not self.preview_pair:
            return
        parent, child = self.preview_pair
        top = (self.parent_preview_pane if self.tabs.indexOf(parent) < self.tabs.indexOf(child)
               else self.child_preview_pane)
        if self.preview_splitter.indexOf(top) != 0:
            sizes = self.preview_splitter.sizes()
            self.preview_splitter.insertWidget(0, top)
            if all(sizes):
                self.preview_splitter.setSizes(sizes)

    def show_file_preview(self, page, item, *, force=False):
        if not force and (page is not self.tabs.currentWidget()
                          or (page is self.preview_page and item is self.preview_item)):
            return
        self.preview_page, self.preview_item = page, item
        value = item.data(0, Qt.ItemDataRole.UserRole) if item and not item.data(0, FOLDER_ITEM_ROLE) else None
        path = Path(value) if value else None
        if path is not None and not path.is_file():
            value = path = None
        preview_available = page in self.preview_pair
        self.compare_preview_checkbox.setVisible(preview_available)
        is_comparison_page = preview_available and self.compare_preview_checkbox.isChecked()
        split_pane = self.child_preview_pane
        was_split = not split_pane.isHidden()
        self.parent_preview_header.setVisible(preview_available or path is not None)
        self.preview_crown.setVisible(is_comparison_page)
        split_pane.setVisible(is_comparison_page)
        if not is_comparison_page:
            if was_split:
                self.child_preview.show_path(None)
            self.preview_paths = (path, None)
            self.parent_preview_label.set_path(path)
            self.preview.show_path(value)
            return
        if not was_split:
            self.preview_splitter.setSizes([1, 1])

        parent, child = self.preview_pair
        if page is child:
            parent_path, child_path = self.preview_reverse_matches.get(path), path
        else:
            parent_path, child_path = path, self.preview_matches.get(path)
        if path is not None and self.comparison is None:
            relative = path.relative_to(page.tree_root)
            if page is child:
                candidate = parent.tree_root / relative
                parent_path = candidate if candidate.is_file() else None
            else:
                candidate = child.tree_root / relative
                child_path = candidate if candidate.is_file() else None
        if value is not None and path.relative_to(page.tree_root) in self.content_conflicts:
            relative = path.relative_to(page.tree_root)
            parent_path, child_path = parent.tree_root / relative, child.tree_root / relative
        self.preview_paths = parent_path, child_path
        parent_location = parent_path.relative_to(parent.tree_root) if parent_path else None
        child_location = child_path.relative_to(child.tree_root) if child_path else None
        if parent_location is not None and child_location is not None:
            parent_text, child_text = highlighted_preview_paths(parent_location, child_location)
            parent_text = escape(str(parent.tree_root).rstrip("\\/") + os.sep) + parent_text
            child_text = escape(str(child.tree_root).rstrip("\\/") + os.sep) + child_text
        else:
            parent_text = child_text = ""
        for caption, preview, file_path, location in (
            (self.parent_preview_label, self.preview, parent_path, parent_text),
            (self.child_preview_label, self.child_preview, child_path, child_text),
        ):
            exists = file_path is not None and file_path.is_file()
            caption.set_path(file_path if exists else None, location)
            preview.show_path(str(file_path) if exists else None)
            if path is not None and not exists:
                preview.image_preview.setText("沒有" if self.comparison is not None else "請重新比對")

    def play_file_preview(self, page, item, column):
        self.show_file_preview(page, item)
        split_child = (self.compare_preview_checkbox.isChecked()
                       and len(self.preview_pair) == 2 and page is self.preview_pair[1])
        preview = self.child_preview if split_child else self.preview
        preview.play_clicked_item(item, column)

    def release_previews(self, paths):
        for index, (preview, selected) in enumerate(zip((self.preview, self.child_preview), self.preview_paths)):
            if selected is not None and any(selected == path or (folder and selected.is_relative_to(path))
                                            for path, folder in paths):
                preview.show_path(None)
                paths_remaining = list(self.preview_paths)
                paths_remaining[index] = None
                self.preview_paths = tuple(paths_remaining)
                self.preview_item = None

    def display_comparison(self, parent, child, result, *, file_actions=None, folder_actions=None, details=None):
        roots = parent.tree_root, child.tree_root
        rows, reverse_matches, linked_moves, ambiguous, inventories = result
        self.clear_comparison()
        self.comparison = parent, child, rows
        self.preview_pair = parent, child
        self.order_preview_panes()
        (_, parent_files), (_, child_files) = inventories
        self.content_conflicts = {path for path, action, _ in rows if action != "same" and path in child_files}
        self.preview_matches = {roots[0] / relative: roots[1] / match
                                for relative, action, match in rows if action == "same"}
        self.preview_reverse_matches = {target: source for source, target in self.preview_matches.items()}
        statuses = {path: "有多個候選" for path in ambiguous}
        for source, target in linked_moves.items():
            change = "Renamed" if source.parent == target.parent else "Moved"
            statuses[source] = statuses[target] = change
            self.preview_matches[roots[0] / target] = roots[1] / source
            self.preview_reverse_matches[roots[1] / source] = roots[0] / target
        for relative, action, match in rows:
            if action != "same" and match is not None:
                statuses.setdefault(relative, "相同內容已配對")
        for path in reverse_matches:
            if path not in self.preview_reverse_matches:
                statuses.setdefault(path.relative_to(roots[1]), "相同內容已配對")
        statuses.update(dict.fromkeys(self.content_conflicts, "內容不同"))
        for index, page in enumerate((parent, child)):
            own, other = inventories[index], inventories[1 - index]
            files = file_actions[index] if file_actions is not None else {}
            folders = folder_actions[index] if folder_actions is not None else {}
            reveal = set(files) | set(folders)
            explanations = details[index] if details is not None else {}
            page.comparison_view = statuses | files, folders, reveal, explanations
            page.comparison_missing = {page.tree_root / path for path in (own[1] - other[1]) | files.keys()}
            page.comparison_folders = {page.tree_root / path for path in (own[0] - other[0]) | folders.keys()}
            page.refresh_file_tree(inventory=own)
        current = self.tabs.currentWidget()
        if current in (parent, child):
            self.show_file_preview(current, current.files.currentItem(), force=True)

    def clear_pending_update(self):
        self.pending_update = None
        self.refresh_update_button()

    def refresh_update_button(self):
        roots = tuple(page.tree_root for page in self.update_pages())
        already_updated = self.rollback_state is not None and self.rollback_state[0] == roots
        has_changes = self.pending_update is not None
        self.compare_button.setEnabled(len(roots) == 2 and self.update_job is None and not self.compare_pending)
        self.update_button.setVisible(has_changes)
        self.update_button.setEnabled(has_changes and self.update_job is None)
        awaiting_update = has_changes or self.compare_pending or self.compare_cancel is not None
        self.rollback_button.setVisible(already_updated and not awaiting_update)
        self.rollback_button.setEnabled(self.update_job is None)

    def run_update_job(self, message, action, completed, failed):
        result = Future()

        def run():
            try:
                result.set_result(action())
            except Exception as error:
                result.set_exception(error)

        self.update_job = result, completed, failed
        self.compare_button.setEnabled(False)
        self.update_button.setEnabled(False)
        self.rollback_button.setEnabled(False)
        self.workspace.setEnabled(False)
        if self.reset_button is not None:
            self.reset_button.setEnabled(False)
        if self.update_progress is None:
            self.update_button.setText("處理中…")
        self.update_button.setToolTip(message)
        self.update_timer.start()
        Thread(target=run).start()

    def finish_update_job(self):
        result, completed, failed = self.update_job
        if not result.done():
            if self.update_progress is not None:
                phase, processed, total = self.update_progress
                spinner = self.restore_spinner or self.compare_spinner
                spinner.setText(f"{phase} {processed:,} / {total:,}" if total is not None
                                else f"{phase} {processed:,} / …")
            elif self.compare_spinner.isVisible() and self.compare_progress is not None:
                checked, total, checked_bytes, total_bytes = self.compare_progress
                self.compare_spinner.setText(f"{checked:,} / {total:,}")
                self.compare_spinner.setToolTip(f"已確認 {checked_bytes / 1e9:.2f} / {total_bytes / 1e9:.2f} GB")
            return
        self.update_timer.stop()
        self.update_job = None
        self.compare_cancel = None
        self.update_progress = None
        if self.restore_spinner is not None:
            self.restore_spinner.hide()
            self.restore_spinner = None
        self.compare_spinner.hide()
        self.workspace.setEnabled(True)
        if self.reset_button is not None:
            self.reset_button.setEnabled(True)
        self.update_button.setText("更新")
        self.update_compare_button()
        try:
            outcome = result.result()
        except Exception as error:
            failed(error)
        else:
            completed(outcome)
        if self.compare_pending:
            self.compare_timer.start()

    def start_update(self):
        if self.update_job is not None:
            return
        if self.pending_update is not None:
            parent, child, result, extras, identities = self.pending_update
            self.apply_update(parent, child, result, extras, identities)

    def compare_current_pair(self):
        if not self.compare_pending or self.update_job is not None:
            return
        if self.changing_folder_order or self.tabs.tabBar().dragged_page is not None:
            return
        pages = self.update_pages()
        if any(page.scan_result is not None or page.disk_change.isActive() for page in pages):
            self.compare_timer.start()
            return
        self.compare_pending = False
        if len(pages) != 2:
            self.refresh_update_button()
            return
        parent, child = pages
        roots = parent.tree_root, child.tree_root
        cancelled = Event()
        cache = self.compare_cache
        location = cache_path(roots)
        self.compare_cancel = cancelled
        self.compare_progress = None
        self.compare_spinner.setText("掃描資料夾 0 / …")
        self.compare_spinner.setToolTip("")
        self.compare_spinner.show()

        def compare():
            if not cache:
                cache.update(load_matches(location, roots))
            last_saved = monotonic()

            def report(checked, total, checked_bytes, total_bytes):
                nonlocal last_saved
                self.compare_progress = checked, total, checked_bytes, total_bytes
                if checked and monotonic() - last_saved >= 15:
                    save_matches(location, cache, roots)
                    last_saved = monotonic()

            try:
                return inspect_update(*roots, cancelled, report, cache)
            finally:
                save_matches(location, cache, roots)

        def prepared(outcome):
            if outcome is not None and not cancelled.is_set() and self.update_pages() == (parent, child):
                result, extras, identities = outcome
                self.show_update_plan(parent, child, result, extras, identities)

        self.run_update_job("正在比對 A 和 B…",
                            compare, prepared,
                            lambda error: show_notice(self.compare_button, f"無法比對：{error}"))

    def show_update_plan(self, parent, child, result, extras, identities):
        rows, _, links, _, inventories = result
        unchanged, reuse = matched_paths(rows, links)
        (parent_dirs, parent_files), (child_dirs, child_files) = inventories
        file_actions = ({}, {})
        folder_actions = ({}, {})
        details = ({}, {})
        a_root, b_root = parent.tree_root, child.tree_root
        for target in sorted(parent_files - unchanged):
            if target in reuse:
                source = reuse[target]
                moved = source.parent.parts != target.parent.parts
                renamed = source.name != target.name
                kind = "Moved＋Renamed" if moved and renamed else ("Moved" if moved else "Renamed")
                file_actions[0][target] = kind
                file_actions[1][source] = kind
                explanation = {}
                if moved:
                    original, updated = highlighted_preview_paths(source, target, highlight_filename=False)
                    b_prefix = escape(selected_folder_path(b_root, Path()) + os.sep)
                    a_prefix = escape(selected_folder_path(a_root, Path()) + os.sep)
                    explanation["Moved"] = f"從：{b_prefix}{original}\n到：{a_prefix}{updated}"
                if renamed:
                    original, updated = highlighted_change(source.name), highlighted_change(target.name)
                    explanation["Renamed"] = f"原檔名：{original}\n新檔名：{updated}"
                details[0][target, False] = details[1][source, False] = explanation
            else:
                kind = "Changed" if target in child_files else "New"
                file_actions[0][target] = kind
                source_path = selected_folder_path(a_root, target)
                target_path = selected_folder_path(b_root, target)
                details[0][target, False] = {kind: escape(f"複製來源：{source_path}\n複製目的：{target_path}")}
        for path in extras:
            kind = "Different file" if path in parent_files else "New"
            file_actions[1][path] = kind
            details[1][path, False] = {kind: escape(f"B 的檔案：{selected_folder_path(b_root, path)}\n"
                                                   "更新後會移出 B 並保留備份，可選擇加回的位置。")}

        for side, own, other, files, kind in (
            (0, parent_dirs, child_dirs, parent_files, "新增空資料夾"),
            (1, child_dirs, parent_dirs, child_files, "移除空資料夾"),
        ):
            existing = {path.parts for path in other}
            nonempty = {path.parent for path in own | files}
            for path in sorted(own - nonempty):
                if path.parts not in existing:
                    folder_actions[side][path] = kind
                    operation = "將建立" if side == 0 else "將移除"
                    details[side][path, True] = {kind: escape(f"{operation}空資料夾：{selected_folder_path(b_root, path)}")}
        for page in (parent, child):
            page.new_files.clear()
            page.new_folders.clear()
            page.external_files.clear()
            page.rename_origins.clear()
            page.move_origins.clear()
            page.updated_paths.clear()
            page.restored_paths.clear()
            self.tab_flashes.pop(page, None)
        self.has_compared_pair = True
        self.update_tab_text_colors()
        self.display_comparison(parent, child, result, file_actions=file_actions,
                                folder_actions=folder_actions, details=details)
        for page in (parent, child):
            if self.tab_flashes.get(page, (None,))[0] != RESTORED_ITEM_COLOR:
                page.pending_pink_paths = page.comparison_missing | page.comparison_folders
        count = len(file_actions[0]) + len(extras) + sum(map(len, folder_actions))
        if not count:
            return

        self.pending_update = parent, child, result, extras, identities
        self.update_button.setText("更新")
        self.refresh_update_button()

    def apply_update(self, parent, child, result, extras, identities):
        roots = parent.tree_root, child.tree_root
        self.release_previews([(root, True) for root in roots])
        self.update_progress = "檢查更新前差異", 0, None
        self.compare_spinner.setText("檢查更新前差異 0 / …")
        self.compare_spinner.setToolTip("")
        self.compare_spinner.show()
        paused_pages = self.pause_update_watches(child.tree_root)

        def report(phase, processed, total):
            self.update_progress = phase, processed, total

        def apply():
            rows, _, links, _, inventories = result
            unchanged, reuse = matched_paths(rows, links)
            (parent_dirs, parent_files), (child_dirs, _) = inventories
            updated = (parent_files - unchanged) | (parent_dirs - child_dirs)
            added = sorted(parent_files - unchanged - reuse.keys())
            total = sum(map(len, identities))
            checked = 0
            report("檢查路徑與檔案資訊", 0, total)
            for root, (expected_dirs, _), expected in zip(roots, inventories, identities):
                scan = Future()
                scan_file_tree(root, Event(), scan, strict=True)
                directories, files = scan.result()
                if ({path.relative_to(root).parts for path in directories} != {path.parts for path in expected_dirs}
                        or len(files) != len(expected)):
                    raise OSError("資料夾在比對後已變更，請重新比對。")
                for path in files:
                    if expected.get(path.relative_to(root).parts) != file_identity(path.stat()):
                        raise OSError("資料夾在比對後已變更，請重新比對。")
                    checked += 1
                    report("檢查路徑與檔案資訊", checked, total)

            def verify():
                cancelled = Event()
                report("驗證新複製的檔案", 0, len(added))
                for checked, relative in enumerate(added, 1):
                    if not identical_files(roots[0] / relative, roots[1] / relative, cancelled):
                        raise OSError(f"複製後內容不一致：{relative}")
                    report("驗證新複製的檔案", checked, len(added))
                report("整理回溯資料", 0, 2)
                snapshot = item_snapshot(roots[1])
                expected = {path.parts: True for path in parent_dirs}
                expected.update({path.parts: False for path in parent_files})
                expected[()] = True
                if {path: S_ISDIR(info[2]) for path, info in snapshot.items()} != expected:
                    raise OSError("更新後 B 的檔案結構與比對結果不一致。")
                matched = [(path, "same", path) for path in sorted(parent_files)]
                verified = matched, {}, {}, set(), (inventories[0], inventories[0])
                return verified, snapshot

            archive, (verified, snapshot), journal = mirror_child(
                *roots, rows, links, inventories, verify,
                report=lambda processed, total: report("更新檔案", processed, total),
            )
            report("整理回溯資料", 1, 2)
            backup_snapshot = item_snapshot(archive) if archive is not None else None
            report("整理回溯資料", 2, 2)
            return archive, verified, extras, backup_empty_folders(inventories), updated, journal, snapshot, backup_snapshot

        def completed(outcome):
            archive, result, extras, empty_folders, updated, journal, snapshot, backup_snapshot = outcome
            self.resume_update_watches(paused_pages, (parent, child))
            if archive is not None:
                self.session_backups[archive] = roots
            self.undo_history.clear()
            for page in (parent, child):
                paths = {page.tree_root / path for path in updated}
                page.updated_paths.update(paths)
                page.restored_paths.difference_update(paths)
            self.clear_comparison()
            for page, inventory in zip((parent, child), result[-1]):
                page.refresh_file_tree(inventory=inventory)
            updated_child_paths = {child.tree_root / path for path in updated}
            child.expand_paths += tuple(updated_child_paths)
            child.pending_pink_paths = updated_child_paths
            self.rollback_state = roots, journal, snapshot, backup_snapshot, updated
            self.restore_history.clear()
            self.removed_files = (roots, archive, extras, empty_folders, result[-1][0][0]) if archive else None
            self.refresh_removed_tab(notify=archive is not None)

        def failed(error):
            self.resume_update_watches(paused_pages, (parent, child))
            self.clear_comparison()
            for page in (parent, child):
                page.refresh_file_tree()
            QMessageBox.warning(self, "無法完成更新", str(error))

        self.run_update_job("正在更新 B，完成後會再次驗證…", apply, completed, failed)

    def pause_update_watches(self, *roots):
        paused = []
        for page in self.folder_pages():
            watched = page.folder_watcher.directories()
            affected = [path for path in watched if any(Path(path).is_relative_to(root) for root in roots)]
            overlapping = page.tree_root is not None and any(
                page.tree_root.is_relative_to(root) or root.is_relative_to(page.tree_root) for root in roots
            )
            if overlapping or affected:
                page.mirroring = True
                page.disk_change.stop()
                if os.name == "nt":
                    page.reset_folder_watcher()
                elif affected:
                    page.folder_watcher.removePaths(affected)
                paused.append(page)
        return paused

    def resume_update_watches(self, paused, refreshing):
        for page in paused:
            page.mirroring = False
            if page not in refreshing:
                page.refresh_file_tree()

    def rename_page_item(self, page, source, name, folder, reveal):
        if not folder or os.name != "nt":
            page.rename_item(source, name, folder, reveal=reveal)
            return
        if self.folder_rename_retry:
            show_notice(page.browse_button, "正在等待 Windows 釋放上一個資料夾。")
            return
        paused = self.pause_update_watches(source)
        root = page.tree_root

        def finish():
            self.folder_rename_retry = False
            refreshing = [page] if page.scan_result is not None else []
            self.resume_update_watches([tab for tab in paused if self.tabs.indexOf(tab) >= 0], refreshing)

        def attempt(retries):
            if self.tabs.indexOf(page) < 0 or page.tree_root != root:
                finish()
                return
            if self.update_job is not None:
                finish()
                show_notice(page.browse_button, "其他檔案操作正在執行，請完成後再改名。")
                return
            try:
                page.rename_item(source, name, folder, reveal=reveal, retry_lock=bool(retries))
            except OSError:
                self.folder_rename_retry = True
                QTimer.singleShot(150, self, lambda: attempt(retries - 1))
            else:
                finish()

        attempt(3)

    def choose_rollback(self):
        if not self.restore_history:
            self.rollback_update()
            return
        menu = QMenu(self.rollback_button)
        menu.addAction("全部回溯", self.rollback_update)
        menu.addAction("取消加回", self.cancel_restore)
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.rollback_button.mapToGlobal(self.rollback_button.rect().bottomLeft()))

    def rollback_update(self):
        if self.rollback_state is None or self.update_job is not None:
            return
        roots, journal, snapshot, backup_snapshot, updated = self.rollback_state
        pages = self.update_pages()
        if tuple(page.tree_root for page in pages) != roots:
            return
        parent, child = pages
        a_root, b_root = roots
        inventories, unchanged, reuse, archive = journal
        batches = tuple(self.restore_history)
        imports = [entry for batch in batches for entry in batch.imports]
        signatures = {path: signature for batch in batches for path, signature in batch.signatures.items()}
        self.release_previews([(b_root, True), *((path, path.is_dir()) for path in signatures)])
        paused_pages = self.pause_update_watches(b_root)
        for page in pages:
            page.disk_change.stop()
            page.mirroring = True
        self.update_progress = "檢查回溯資料", 0, 2
        self.compare_spinner.setText("檢查回溯資料 0 / 2")
        self.compare_spinner.setToolTip("")
        self.compare_spinner.show()

        def verify():
            scan = Future()
            scan_file_tree(b_root, Event(), scan, strict=True)
            directories, files = scan.result()
            original_dirs, original_files = inventories[1]
            if ({path.relative_to(b_root).parts for path in directories} != {path.parts for path in original_dirs}
                    or {path.relative_to(b_root).parts for path in files} != {path.parts for path in original_files}):
                raise OSError("回溯後的 B 資料夾結構與更新前不一致。")
            restored = sorted(original_files - unchanged - set(reuse.values()))
            cancelled = Event()
            self.update_progress = "驗證回溯的檔案", 0, len(restored)
            for checked, relative in enumerate(restored, 1):
                if not identical_files(archive / relative, b_root / relative, cancelled):
                    raise OSError(f"回溯後內容不一致：{relative}")
                self.update_progress = "驗證回溯的檔案", checked, len(restored)

        def rollback():
            ignored = {path.relative_to(b_root).parts for path in signatures if path.is_relative_to(b_root)}
            current = {path: state for path, state in item_snapshot(b_root).items() if path not in ignored}
            if current != snapshot:
                raise OSError("B 在更新後已變更，無法安全回溯。")
            self.update_progress = "檢查回溯資料", 1, 2
            if archive is not None and item_snapshot(archive) != backup_snapshot:
                raise OSError("原始備份已變更，無法安全回溯。")
            self.update_progress = "回溯檔案", 0, None
            if batches:
                withdraw_imports(archive, imports, signatures, lambda: rollback_child(a_root, b_root, journal, verify))
            else:
                rollback_child(a_root, b_root, journal, verify)

        def completed(_):
            self.resume_update_watches(paused_pages, pages)
            self.rollback_state = None
            self.restore_history.clear()
            self.removed_files = None
            self.refresh_removed_tab()
            for page in (parent, child):
                page.mirroring = False
                page.updated_paths.difference_update(page.tree_root / path for path in updated)
                for batch in batches:
                    if page.tree_root in batch.roots:
                        page.restored_paths.difference_update(page.tree_root / path for path in batch.destinations.values())
            self.invalidate_comparison()
            parent.refresh_file_tree()
            child.refresh_file_tree()
            show_notice(self.compare_button, "已回溯這次更新。")
            if archive is not None:
                self.resolved_backups.add(archive)
                self.delete_backups((archive,))

        def failed(error):
            self.resume_update_watches(paused_pages, pages)
            for page in pages:
                page.mirroring = False
                page.refresh_file_tree()
            show_notice(self.compare_button, f"無法回溯：{error}")

        self.run_update_job("正在回溯更新…", rollback, completed, failed)

    def cancel_restore(self):
        if self.rollback_state is None or not self.restore_history or self.update_job is not None:
            return
        roots, journal, *_ = self.rollback_state
        pages = self.update_pages()
        if tuple(page.tree_root for page in pages) != roots:
            return
        parent, child = pages
        backup = journal[-1]
        batch = self.restore_history[-1]
        self.release_previews([(path, path.is_dir()) for path in batch.signatures])
        for page in pages:
            page.disk_change.stop()
            page.mirroring = True

        def verify_removed():
            for path in batch.signatures:
                if os.path.lexists(path):
                    raise OSError(f"取消加回後項目仍存在：{path}")

        def completed(_):
            self.restore_history.pop()
            existing_folders = {path.relative_to(parent.tree_root) for path in parent.folder_items
                                if path not in batch.signatures}
            for page in pages:
                page.mirroring = False
                if page.tree_root in batch.roots:
                    page.restored_paths.difference_update(page.tree_root / path for path in batch.destinations.values())
                page.refresh_file_tree()
            for source in batch.files:
                relative = batch.destinations[source]
                self.preview_matches.pop(roots[0] / relative, None)
                self.preview_reverse_matches.pop(roots[1] / relative, None)
            files, folders = self.removed_files[2:4] if self.removed_files is not None else (set(), set())
            self.removed_files = (roots, backup, files | batch.files, folders | batch.folders, existing_folders)
            self.resolved_backups.discard(backup)
            self.refresh_removed_tab(notify=True)
            if self.pending_update is not None or len(batch.roots) == 1:
                self.folders_changed(pages)

        def failed(error):
            for page in pages:
                page.mirroring = False
                page.refresh_file_tree()
            show_notice(self.compare_button, f"無法取消加回：{error}")

        self.run_update_job("正在取消加回…",
                            lambda: withdraw_imports(backup, batch.imports, batch.signatures, verify_removed),
                            completed, failed)

    def refresh_removed_tab(self, *, notify=False, select=False):
        self.removed_breath_timer.stop()
        self.removed_breath_step = 0
        old_page = self.removed_page
        self.removed_page = None
        self.removed_button_row = None
        self.removed_attention = notify
        if old_page is not None:
            if self.preview_page is old_page:
                self.show_file_preview(old_page, None, force=True)
                self.preview_page = None
            self.tabs.removeTab(self.tabs.indexOf(old_page))
            old_page.deleteLater()
        if self.removed_files is None:
            self.update_compare_button()
            self.position_timer.start(0)
            return
        roots, backup, files, empty_folders, existing_folders = self.removed_files
        groups = defaultdict(set)
        for path in files | empty_folders:
            first_missing = next((folder for folder in reversed(path.parents)
                                  if folder.parts and folder not in existing_folders), path)
            groups[first_missing].add(path)

        panel = QWidget()
        panel.setObjectName("folderPage")
        self.removed_page = panel
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)
        source = label(f"移出來源 · {roots[1]}", "hint")
        source.setTextFormat(Qt.TextFormat.PlainText)
        source.setWordWrap(True)
        source.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(source)
        self.removed_button_row = QHBoxLayout()
        self.removed_button_row.addWidget(label("勾選要加回的項目，再選擇加回的位置。", "hint"))
        self.removed_button_row.addStretch()
        layout.addLayout(self.removed_button_row)
        tree = RemovedFilesTree()
        source_page = next((page for page in self.folder_pages() if page.tree_root == roots[1]), None)
        tree.setFont(source_page.files.font() if source_page is not None else self.font())
        layout.addWidget(tree, 1)
        layout.addWidget(tree.name_scrollbar)
        for key, cut in ((QKeySequence.StandardKey.Copy, False), (QKeySequence.StandardKey.Cut, True)):
            shortcut = QShortcut(QKeySequence(key), tree)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(lambda cut=cut: self.copy_removed_selection(tree, backup, cut=cut))
        root = FileTreeItem(selected_folder_path(roots[1], Path()), folder=True)
        tree.addTopLevelItem(root)
        items = {Path(): root}
        selectable = []

        def add_path(path, group_id):
            if path not in items:
                items[path] = FileTreeItem(path.name, folder=path not in files)
                if path in files:
                    items[path].setData(0, Qt.ItemDataRole.UserRole, str(backup / path))
                add_path(path.parent, None).addChild(items[path])
            if group_id is not None:
                items[path].setData(0, BACKUP_GROUP_ROLE, group_id)
            return items[path]

        for group_id, (group, paths) in enumerate(sorted(groups.items())):
            item = add_path(group, group_id)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            selectable.append((item, paths))
            item.setForeground(0, QBrush(QColor(NEW_ITEM_COLOR)))
            for path in sorted(paths):
                add_path(path, group_id)
                for ancestor in path.parents:
                    if ancestor.is_relative_to(group):
                        add_path(ancestor, group_id)

        tree.sortItems(0, Qt.SortOrder.AscendingOrder)
        tree.expandAll()
        restore = button("加回", lambda: apply_selected())
        restore.setEnabled(False)
        actions = QHBoxLayout()
        check_all = QPushButton("全選")
        check_all.setCheckable(True)
        actions.addWidget(check_all)
        actions.addWidget(restore)
        progress = LoadingIndicator()
        progress.hide()
        actions.addWidget(progress)
        actions.addStretch()
        actions.addWidget(button("刪除備份…", lambda: self.confirm_delete_backup(backup)))
        layout.addLayout(actions)

        def selected_paths():
            return set().union(*(paths for item, paths in selectable if item.checkState(0) == Qt.CheckState.Checked))

        def apply_selected():
            selected = selected_paths()
            if selected:
                menu = QMenu(restore)
                menu.addAction("只加回原資料夾", lambda: self.restore_removed_files(selected, progress, include_primary=False))
                menu.addAction(self.primary_tab_icon, "加回原資料夾及主資料夾",
                               lambda: self.restore_removed_files(selected, progress, include_primary=True))
                menu.aboutToHide.connect(menu.deleteLater)
                menu.popup(restore.mapToGlobal(restore.rect().bottomLeft()))

        def update_selection():
            states = [item.checkState(0) == Qt.CheckState.Checked for item, _ in selectable]
            restore.setEnabled(any(states))
            check_all.setChecked(all(states))
            check_all.setText("取消全選" if check_all.isChecked() else "全選")

        def select_all(checked):
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            with QSignalBlocker(tree):
                for item, _ in selectable:
                    item.setCheckState(0, state)
            update_selection()

        check_all.clicked.connect(select_all)
        tree.itemChanged.connect(update_selection)
        tree.currentItemChanged.connect(lambda item, _: self.show_file_preview(panel, item))
        tree.itemClicked.connect(self.preview.play_clicked_item)
        index = self.tabs.addTab(panel, REMOVED_TAB_TITLE)
        self.tabs.setTabVisible(index, False)
        self.removed_tab_button.setToolTip(str(backup))
        self.removed_tab_button.setStyleSheet("")
        if notify:
            self.update_removed_breath()
        self.update_compare_button()
        if select:
            self.tabs.setCurrentWidget(panel)
        self.position_timer.start(0)

    def advance_removed_breath(self):
        self.removed_breath_step = (self.removed_breath_step + 1) % TAB_BREATH_STEPS
        self.update_removed_breath()

    def update_removed_breath(self):
        color = tab_breath_color(NEW_ITEM_COLOR, self.removed_breath_step, self.removed_tab_button.isChecked())
        self.removed_tab_button.setStyleSheet(f"color: {color.name()};")

    def select_removed_tab(self):
        if self.removed_page is not None:
            self.removed_attention = False
            self.removed_breath_timer.stop()
            self.removed_tab_button.setStyleSheet("")
            self.tabs.setCurrentWidget(self.removed_page)
            self.acknowledge_removed_tab(self.tabs.currentIndex())

    def acknowledge_removed_tab(self, index):
        selected = self.removed_page is not None and self.tabs.widget(index) is self.removed_page
        self.removed_tab_button.setChecked(selected)
        self.position_removed_tab_button()

    def position_removed_tab_button(self):
        current = self.tabs.currentWidget()
        row = current.summary_row if isinstance(current, FileBrowser) else self.removed_button_row
        if row is not None and row.indexOf(self.removed_tab_button) < 0:
            row.addWidget(self.removed_tab_button)
        visible = (row is not None and self.removed_page is not None
                   and self.removed_files[0] == tuple(page.tree_root for page in self.update_pages()))
        self.removed_tab_button.setVisible(visible)

    def restore_removed_files(self, selected, progress, *, include_primary):
        if self.removed_files is None or self.update_job is not None:
            return
        roots, backup, files, empty_folders, existing_folders = self.removed_files
        pages = self.update_pages()
        if tuple(page.tree_root for page in pages) != roots:
            return
        parent, child = pages
        target_pages = (parent, child) if include_primary else (child,)
        target_roots = tuple(page.tree_root for page in target_pages)
        self.release_previews([(root, True) for root in target_roots])
        self.restore_spinner = progress
        progress.setText(f"掃描目的路徑 0 / {len(target_roots)}")
        progress.show()
        self.update_progress = "掃描目的路徑", 0, len(target_roots)
        for page in target_pages:
            page.disk_change.stop()
            page.mirroring = True
        selected_files, selected_folders = files & selected, empty_folders & selected

        def apply():
            require_separate_folders(*roots)
            inventories = []
            for index, root in enumerate(target_roots, 1):
                scan = Future()
                scan_file_tree(root, Event(), scan, strict=True)
                directories, found = scan.result()
                inventories.append(({path.relative_to(root) for path in directories},
                                    {path.relative_to(root) for path in found}))
                self.update_progress = "掃描目的路徑", index, len(target_roots)
            occupied = tuple(set().union(*items) for items in zip(*inventories))

            def verify(destinations):
                checked, total = 0, len(selected_files) * len(target_roots)
                self.update_progress = "驗證加回的檔案", checked, total
                cancelled = Event()
                for root in target_roots:
                    for source in sorted(selected_files):
                        relative = destinations[source]
                        if not identical_files(backup / source, root / relative, cancelled):
                            raise OSError(f"加回後內容不一致：{relative}")
                        checked += 1
                        self.update_progress = "驗證加回的檔案", checked, total

            def report(checked, total):
                self.update_progress = "加回檔案", checked, total

            return restore_backup(target_roots, backup, selected_files, selected_folders, occupied, verify, report)

        def completed(outcome):
            destinations, imports, signatures = outcome
            self.undo_history.clear()
            self.restore_history.append(AddedBackBatch(files & selected, empty_folders & selected,
                                                       destinations, imports, signatures, target_roots))
            was_selected = self.tabs.currentWidget() is self.removed_page
            for page in target_pages:
                page.mirroring = False
                restored = tuple(page.tree_root / path for path in destinations.values())
                page.restored_paths.update(restored)
                page.expand_paths = restored
                page.refresh_file_tree()
            if include_primary:
                for source in selected_files:
                    relative = destinations[source]
                    self.preview_matches[roots[0] / relative] = roots[1] / relative
                    self.preview_reverse_matches[roots[1] / relative] = roots[0] / relative
            if self.pending_update is not None or not include_primary:
                self.folders_changed(target_pages)
            files.difference_update(selected)
            empty_folders.difference_update(selected)
            self.removed_files = (roots, backup, files, empty_folders, existing_folders) if files or empty_folders else None
            if self.removed_files is None:
                self.resolved_backups.add(backup)
            self.refresh_removed_tab(select=was_selected)
            if destinations:
                self.flash_folder_tabs(target_pages, RESTORED_ITEM_COLOR)

        def failed(error):
            for page in target_pages:
                page.mirroring = False
                page.refresh_file_tree()
            show_notice(self.removed_tab_button, f"無法加回：{error}")

        self.run_update_job("正在加回選取的資料…", apply, completed, failed)

    def confirm_delete_backup(self, backup):
        answer = QMessageBox.question(
            self, "刪除備份",
            f"永久刪除整份備份？刪除後，這次更新將無法回溯。\n\n{backup}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_backups((backup,))

    def delete_backups(self, backups, *, after_delete=None):
        self.release_previews([(backup, True) for backup in backups])

        def remove():
            deleted, errors = set(), []
            for backup in backups:
                try:
                    if backup.resolve() != backup or backup.is_symlink() or backup.is_junction():
                        raise OSError("備份路徑已變更。")
                    if backup.exists():
                        shutil.rmtree(backup)
                    deleted.add(backup)
                    try:
                        backup.parent.rmdir()
                    except OSError:
                        pass
                except (OSError, RuntimeError) as error:
                    errors.append(f"{backup}\n{error}")
            return deleted, errors

        def completed(outcome):
            deleted, errors = outcome
            for backup in deleted:
                self.session_backups.pop(backup, None)
            self.removed_exports = {target: export for target, export in self.removed_exports.items()
                                    if export[1] not in deleted}
            self.resolved_backups.difference_update(deleted)
            if self.rollback_state is not None and self.rollback_state[1][-1] in deleted:
                self.rollback_state = None
                self.restore_history.clear()
            if self.removed_files is not None and self.removed_files[1] in deleted:
                self.removed_files = None
                self.refresh_removed_tab()
            self.update_compare_button()
            if errors:
                QMessageBox.warning(self, "無法刪除備份", "\n\n".join(errors))
            elif after_delete is not None:
                QTimer.singleShot(0, after_delete)

        self.run_update_job("正在刪除備份…", remove, completed,
                            lambda error: QMessageBox.warning(self, "無法刪除備份", str(error)))

    def may_close(self, close_window):
        if self.update_job is not None:
            show_notice(self.compare_button, "請等目前的操作完成。")
            return False
        if self.backup_close_confirmed or not self.session_backups:
            return True
        resolved = self.session_backups.keys() & self.resolved_backups
        pending = self.session_backups.keys() - resolved

        def close_after_cleanup():
            self.backup_close_confirmed = True
            close_window()

        return self.confirm_backup_close(pending, resolved, close_after_cleanup)

    def confirm_backup_close(self, pending, resolved, close_after_cleanup):
        if not pending:
            if resolved:
                self.delete_backups(tuple(sorted(resolved)), after_delete=close_after_cleanup)
                return False
            return True
        dialog = QMessageBox(QMessageBox.Icon.Question, "保留或刪除備份",
                             "還有尚未加回的檔案。要刪除這些備份嗎？", parent=self)
        dialog.setDetailedText("\n".join(map(str, sorted(pending))))
        delete = dialog.addButton("刪除備份並關閉", QMessageBox.ButtonRole.DestructiveRole)
        keep = dialog.addButton("保留備份並關閉", QMessageBox.ButtonRole.AcceptRole)
        cancel = dialog.addButton(QMessageBox.StandardButton.Cancel)
        dialog.setDefaultButton(cancel)
        dialog.exec()
        if dialog.clickedButton() is delete:
            self.delete_backups(tuple(sorted(pending | resolved)), after_delete=close_after_cleanup)
        elif dialog.clickedButton() is keep:
            if not resolved:
                return True
            self.delete_backups(tuple(sorted(resolved)), after_delete=close_after_cleanup)
        return False

    def reset_samples(self):
        if self.reset_button is None or self.update_job is not None:
            return
        answer = QMessageBox.question(
            self, "重設測試資料",
            "要還原測試用的 A、B 資料夾嗎？這會移除測試期間新增的項目。\n\n" + str(SAMPLE_ROOT),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        samples = (SAMPLE_ROOT / "A", SAMPLE_ROOT / "B")

        def affects(path):
            return any(path.is_relative_to(sample) or sample.is_relative_to(path) for sample in samples)

        pages = [page for page in self.folder_pages() if page.tree_root is not None and affects(page.tree_root)]
        self.release_previews([(path, True) for path in samples])

        def completed(_):
            self.undo_history[:] = [records for records in self.undo_history
                                    if not any(affects(target) or (source is not None and affects(source))
                                               for source, target, _ in records)]
            if self.rollback_state is not None and any(affects(root) for root in self.rollback_state[0]):
                self.rollback_state = None
                self.restore_history.clear()
            if self.removed_files is not None and any(affects(root) for root in self.removed_files[0]):
                self.removed_files = None
                self.refresh_removed_tab()
            if self.comparison and any(page in self.comparison[:2] for page in pages):
                self.clear_comparison()
            for page in pages:
                page.new_files.clear()
                page.external_files.clear()
                page.rename_origins.clear()
                page.move_origins.clear()
                page.new_folders.clear()
                page.updated_paths.clear()
                page.restored_paths.clear()
                page.refresh_file_tree()
            self.update_compare_button()
            self.folders_changed(pages)

        self.run_update_job("正在重設測試資料…", reset_sample_folders, completed,
                            lambda error: show_notice(self.reset_button, f"無法重設測試資料：{error}"))


class FileBrowser(QWidget):
    folder_totals_changed = Signal()
    pink_highlights_ready = Signal()
    folder_selected = Signal(object)
    preview_requested = Signal(object)
    preview_release_requested = Signal(object)
    files_changed = Signal()
    clipboard_requested = Signal(object, bool)
    undo_recorded = Signal(object)
    undo_history_invalidated = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("folderPage")
        self.tree_root = None
        self.root_item = None
        self.active_folder = None
        self.selection_order = []
        self.reveal_paths = ()
        self.expand_paths = ()
        self.expand_new_on_scan = False
        self.yellow_move_targets = set()
        self.folder_items = {}
        self.file_items = {}
        self.new_files = set()
        self.external_files = set()
        self.rename_origins = {}
        self.move_origins = {}
        self.comparison_missing = set()
        self.comparison_folders = set()
        self.comparison_view = None
        self.pending_pink_paths = set()
        self.new_folders = set()
        self.updated_paths = set()
        self.restored_paths = set()
        self.colored_files = {}
        self.colored_folders = {}
        self.scan_cancel = Event()
        self.scan_result = None
        self.tree_changes = None
        self.restore_tree_focus = False
        self.folder_totals = None
        self.folder_watcher = QFileSystemWatcher(self)
        self.mirroring = False
        self.folder_watcher.directoryChanged.connect(self.directory_changed)
        self.disk_change = QTimer(self, interval=250, singleShot=True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(10)

        path_row = QHBoxLayout()
        self.path = QLineEdit()
        self.path.setPlaceholderText("輸入資料夾路徑後按 Enter，或按「瀏覽」")
        self.path.returnPressed.connect(lambda: self.select_folder(self.path.text()))
        path_row.addWidget(self.path, 1)
        self.location = label("", "hint")
        self.location.setTextFormat(Qt.TextFormat.PlainText)
        self.location.setWordWrap(True)
        self.location.hide()
        path_row.addWidget(self.location, 1)
        self.browse_button = button("瀏覽…", self.choose_folder)
        path_row.addWidget(self.browse_button)
        layout.addLayout(path_row)

        actions = QHBoxLayout()
        self.open_button = button("在檔案總管開啟", self.open_folder)
        self.open_button.setEnabled(False)
        actions.addWidget(self.open_button)
        self.create_folder_button = button("新增資料夾", self.create_folder)
        self.create_folder_button.setEnabled(False)
        actions.addWidget(self.create_folder_button)
        actions.addStretch()
        self.stitch_button = button("拼接", self.stitch_selected_images)
        self.move_button = button("移動", self.move_selected_items)
        for action in (self.stitch_button, self.move_button):
            action.setObjectName("fileAction")
            actions.addWidget(action)
        self.stitch_button.setToolTip("依選取順序，把兩張圖片左右拼接。")
        layout.addLayout(actions)
        self.folder_summary_label = FolderSummaryLabel()
        self.folder_summary_label.hide()
        self.summary_row = QHBoxLayout()
        self.summary_row.addWidget(self.folder_summary_label)
        self.summary_row.addStretch()
        layout.addLayout(self.summary_row)

        self.tree_spinner = LoadingIndicator()
        self.tree_spinner.hide()
        layout.addWidget(self.tree_spinner, alignment=Qt.AlignmentFlag.AlignHCenter)
        self.files = FileTree()
        self.files.setColumnCount(2)
        self.files.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.files.setSortingEnabled(True)
        header = self.files.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(STATUS_COLUMN, QHeaderView.ResizeMode.Fixed)
        self.files.setColumnHidden(STATUS_COLUMN, True)
        self.files.setAccessibleName("資料夾與檔案")
        self.files.currentItemChanged.connect(self.current_item_changed)
        self.files.status_tag_clicked.connect(self.show_status_details)
        self.files.items_dropped.connect(self.move_dropped_items, Qt.ConnectionType.QueuedConnection)
        self.files.itemSelectionChanged.connect(self.update_file_actions)
        for key, callback in (
            (QKeySequence.StandardKey.Copy, lambda: self.request_clipboard(False)),
            (QKeySequence.StandardKey.Cut, lambda: self.request_clipboard(True)),
            (QKeySequence.StandardKey.SelectAll, self.select_all_items),
            (QKeySequence.StandardKey.Delete, self.delete_selected_items),
            (Qt.Key.Key_F2, self.files.rename_selected_item),
        ):
            shortcut = QShortcut(QKeySequence(key), self.files)
            shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
            if key == QKeySequence.StandardKey.Delete:
                shortcut.setAutoRepeat(False)
            shortcut.activated.connect(callback)
        tree_layout = QVBoxLayout()
        tree_layout.setSpacing(2)
        tree_layout.addWidget(self.files, 1)
        self.status_content_width = 0
        self.status_scrollbar = QScrollBar(Qt.Orientation.Horizontal)
        self.status_scrollbar.setAccessibleName("水平捲動比對標籤")
        self.status_scrollbar.setSingleStep(24)
        self.status_scrollbar.valueChanged.connect(self.scroll_status_tags)
        self.status_scrollbar.hide()
        self.scroll_footer = QWidget()
        scrollbars = QHBoxLayout(self.scroll_footer)
        scrollbars.setContentsMargins(0, 0, 0, 0)
        scrollbars.setSpacing(0)
        name_footer = QWidget()
        name_layout = QHBoxLayout(name_footer)
        name_layout.setContentsMargins(0, 0, 0, 0)
        name_layout.addWidget(self.files.name_scrollbar)
        self.status_footer = QWidget()
        status_layout = QHBoxLayout(self.status_footer)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.addWidget(self.status_scrollbar)
        scrollbars.addWidget(name_footer, 1)
        scrollbars.addWidget(self.status_footer)
        self.scroll_footer.hide()
        self.files.name_scrollbar.rangeChanged.connect(self.sync_scroll_footer)
        tree_layout.addWidget(self.scroll_footer)
        self.files.viewport_resized.connect(self.sync_status_scrollbar)
        layout.addLayout(tree_layout, 1)
        self.update_file_actions()

        self.tree_loading = QTimer(self, interval=24)
        self.tree_loading.timeout.connect(self.update_file_tree_loading)

    def choose_folder(self):
        initial = self.tree_root or Path.home()
        selection = QFileDialog.getExistingDirectory(self, "選擇資料夾", str(initial))
        if selection:
            self.select_folder(selection)

    def select_folder(self, value):
        value = value.strip()
        if not value:
            show_notice(self.path, "請輸入要開啟的資料夾路徑。")
            return
        try:
            root = Path(value).expanduser().resolve(strict=True)
            if not root.is_dir():
                raise NotADirectoryError(value)
        except (OSError, RuntimeError, ValueError):
            show_notice(self.path, "找不到這個資料夾。")
            return
        self.folder_selected.emit(root)

    def load_folder(self, root):
        if root == self.tree_root:
            return
        self.set_tree_root(root)
        self.location.setText(str(root))
        self.location.setToolTip(str(root))
        self.location.show()
        self.path.hide()
        self.refresh_file_tree()

    def open_folder(self):
        if self.active_folder is not None and self.active_folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.active_folder)))

    def create_folder(self):
        if self.tree_root is None:
            return
        item = self.files.currentItem()
        value = item.data(0, Qt.ItemDataRole.UserRole) if item is not None else None
        parent = self.active_folder or self.tree_root
        if value:
            path = Path(value)
            parent = path if item.data(0, FOLDER_ITEM_ROLE) else path.parent
        name, accepted = QInputDialog.getText(self, "新增資料夾", f"在 {parent} 建立資料夾，請輸入名稱。")
        if not accepted:
            return
        name = name.strip()
        if (not name or name.endswith(".") or Path(name).is_reserved()
                or any(ord(char) < 32 or char in '<>:"/\\|?*' for char in name)):
            QMessageBox.warning(self, "無法新增資料夾", "請輸入有效的資料夾名稱。")
            return
        target = parent / name
        try:
            if (not parent.is_relative_to(self.tree_root) or parent.resolve(strict=True) != parent
                    or not parent.is_dir() or parent.is_symlink() or parent.is_junction()):
                raise OSError("選取的資料夾已變更。")
            target.mkdir()
        except OSError as error:
            QMessageBox.warning(self, "無法新增資料夾", str(error))
            return
        self.record_created_item(target)
        self.files_changed.emit()
        self.reveal_paths = (target,)
        self.refresh_file_tree(mark_new=True)

    def record_created_item(self, path):
        record = undo_record(None, path)
        if record is not None:
            self.undo_recorded.emit([record])

    def move_dropped_items(self, paths, destination):
        if (self.tree_root is None or not destination.is_relative_to(self.tree_root)
                or any(folder and destination.is_relative_to(source) for source, folder in paths)):
            return
        try:
            if (destination.resolve(strict=True) != destination or not destination.is_dir()
                    or destination.is_symlink() or destination.is_junction()):
                raise OSError("目的資料夾已變更。")
        except OSError as error:
            QMessageBox.warning(self, "無法移動", str(error))
            return
        self.move_items(paths, destination, reveal=True)

    def sync_selected_folder(self):
        folder = self.destination_folder()
        self.active_folder = folder
        self.open_button.setEnabled(folder is not None and folder.is_dir())

    def destination_folder(self):
        item = self.files.currentItem()
        if item is None:
            return self.tree_root
        value = item.data(0, Qt.ItemDataRole.UserRole)
        if not value:
            return None
        path = Path(value)
        return path if item.data(0, FOLDER_ITEM_ROLE) else path.parent

    def current_item_changed(self, current, _previous):
        self.sync_selected_folder()
        self.preview_requested.emit(current)

    def selected_items(self):
        items = {Path(value): item for item in self.files.selectedItems() if item is not self.root_item
                 and (value := item.data(0, Qt.ItemDataRole.UserRole))}
        self.selection_order = [path for path in self.selection_order if path in items]
        existing = set(self.selection_order)
        self.selection_order.extend(path for path in items if path not in existing)
        return [items[path] for path in self.selection_order]

    def select_all_items(self):
        with QSignalBlocker(self.files):
            self.files.clearSelection()
            for item in (*self.folder_items.values(), *self.file_items.values()):
                item.setSelected(True)
        self.update_file_actions()

    def request_clipboard(self, cut):
        paths = operation_paths(self.selected_items())
        if paths:
            self.clipboard_requested.emit(paths, cut)

    def set_tree_root(self, root):
        if root == self.tree_root:
            return
        self.tree_root = root
        self.folder_totals = None
        self.files.folder_sizes.clear()
        self.folder_summary_label.hide()
        self.disk_change.stop()
        self.watch_directories(())
        self.reveal_paths = ()
        self.expand_paths = ()
        self.expand_new_on_scan = False
        self.yellow_move_targets.clear()
        self.files.clear()
        self.selection_order.clear()
        self.folder_items.clear()
        self.file_items.clear()
        self.new_files.clear()
        self.external_files.clear()
        self.rename_origins.clear()
        self.move_origins.clear()
        self.new_folders.clear()
        self.updated_paths.clear()
        self.restored_paths.clear()
        self.colored_files.clear()
        self.colored_folders.clear()
        self.root_item = None
        if root is not None:
            self.root_item = FileTreeItem(root.name or str(root), folder=True)
            self.files.addTopLevelItem(self.root_item)
            self.root_item.setFirstColumnSpanned(True)
            self.root_item.setData(0, Qt.ItemDataRole.UserRole, str(root))
            self.root_item.setFlags(self.root_item.flags()
                                    & ~(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsDragEnabled))
            self.root_item.setToolTip(0, str(root))
            self.root_item.setExpanded(True)
        self.sync_selected_folder()

    def watch_directories(self, directories):
        if self.mirroring:
            return
        root = self.tree_root
        paths = {str(path) for path in directories}
        self.watched_root_exists = root is not None and root.is_dir()
        if root is not None:
            paths.add(str(root.parent))
            if self.watched_root_exists:
                paths.add(str(root))
        watched = set(self.folder_watcher.directories())
        if watched - paths:
            self.folder_watcher.removePaths(sorted(watched - paths))
        if paths - watched:
            self.folder_watcher.addPaths(sorted(paths - watched))

    def reset_folder_watcher(self):
        # The Windows watcher can hold directory handles after removePaths().
        delete_qt_object(self.folder_watcher)
        self.folder_watcher = QFileSystemWatcher(self)
        self.folder_watcher.directoryChanged.connect(self.directory_changed)

    def update_folder_summary(self):
        if self.root_item is not None and self.folder_totals is not None:
            self.folder_summary_label.setText(folder_summary(*self.folder_totals))
            self.folder_summary_label.show()
        self.folder_totals_changed.emit()

    def directory_changed(self, path):
        root = self.tree_root
        if not self.mirroring and root is not None and (Path(path) != root.parent or root == root.parent
                                 or root.is_dir() != self.watched_root_exists):
            self.disk_change.start()

    def refresh_file_tree(self, *, mark_new=False, inventory=None, expand_new=False):
        self.restore_tree_focus |= self.files.hasFocus() or self.files.viewport().hasFocus()
        self.scan_cancel.set()
        self.scan_cancel = Event()
        self.scan_result = Future()
        self.tree_changes = None
        self.scan_marks_new = mark_new
        self.expand_new_on_scan |= expand_new
        root, cancelled, result = self.tree_root, self.scan_cancel, self.scan_result

        def run_scan():
            try:
                if inventory is None:
                    scan_file_tree(root, cancelled, result, measure_size=True)
                    return
                folders, files = inventory
                directories = [root / path for path in sorted(folders)]
                paths = [root / path for path in sorted(files)]
                sizes = defaultdict(int)
                for path in paths:
                    if cancelled.is_set():
                        return
                    if sizes[path.parent] is not None:
                        try:
                            sizes[path.parent] += path.stat().st_size
                        except OSError:
                            sizes[path.parent] = None
                result.set_result((directories, paths, sum_folder_sizes(root, directories, sizes)))
            except Exception as error:
                result.set_exception(error)

        self.tree_spinner.setText("掃描資料夾 0 / …")
        self.tree_spinner.show()
        self.files.setEnabled(False)
        self.move_button.setEnabled(False)
        self.stitch_button.setEnabled(False)
        self.create_folder_button.setEnabled(False)
        self.tree_loading.start()
        Thread(target=run_scan, daemon=True).start()

    def update_file_tree_loading(self):
        if self.tree_changes is None:
            if not self.scan_result.done():
                return
            try:
                directories, files, folder_sizes = self.scan_result.result()
            except Exception:
                show_notice(self.browse_button, "無法載入資料夾。")
                self.finish_file_tree_loading()
                return
            self.watch_directories(directories)
            self.files.folder_sizes = folder_sizes
            self.folder_totals = len(files), folder_sizes.get(self.tree_root)
            self.update_folder_summary()
            if self.expand_new_on_scan:
                added = {path for path in files if path not in self.file_items}
                self.external_files.update(added)
                self.expand_paths += tuple(added)
                self.expand_new_on_scan = False
            if self.yellow_move_targets:
                targets, self.yellow_move_targets = self.yellow_move_targets, set()
                self.external_files.update(path for path in files
                                           if path in targets or any(parent in targets for parent in path.parents))
            self.tree_processed = 0
            self.tree_total = (len(set(directories).symmetric_difference(self.folder_items))
                               + len(set(files).symmetric_difference(self.file_items)))
            self.tree_changes = self.apply_file_tree(directories, files, self.scan_marks_new)
        self.files.setUpdatesEnabled(False)
        try:
            processed = sum(1 for _ in islice(self.tree_changes, 240))
        finally:
            self.files.setUpdatesEnabled(True)
        self.tree_processed += processed
        self.tree_spinner.setText(f"{self.tree_processed:,} / {self.tree_total:,}")
        if processed < 240:
            self.finish_file_tree_loading()

    def finish_file_tree_loading(self):
        self.tree_loading.stop()
        self.scan_result = self.tree_changes = None
        self.tree_spinner.hide()
        self.files.setEnabled(True)
        self.move_button.setEnabled(True)
        self.stitch_button.setEnabled(True)
        self.create_folder_button.setEnabled(self.tree_root is not None)
        if self.comparison_view is not None:
            self.apply_comparison_view()
        self.sync_selected_folder()
        self.update_file_actions()
        paths, self.expand_paths = self.expand_paths, ()
        self.expand_parent_folders(paths)
        paths, self.reveal_paths = self.reveal_paths, ()
        items = [item for path in paths
                 if (item := self.file_items.get(path) or self.folder_items.get(path)) is not None]
        if items:
            for item in items:
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    parent = parent.parent()
            first = items[0]
            with QSignalBlocker(self.files):
                self.files.clearSelection()
                self.files.setCurrentItem(first)
                for item in items:
                    item.setSelected(True)
            self.current_item_changed(first, None)
            self.update_file_actions()
            self.files.scrollToItem(first)
        restore_focus, self.restore_tree_focus = self.restore_tree_focus, False
        if (items or restore_focus) and self.isVisible():
            self.files.setFocus()
        paths, self.pending_pink_paths = self.pending_pink_paths, set()
        if paths & self.file_items.keys() or paths & self.folder_items.keys():
            self.pink_highlights_ready.emit()

    def clear_comparison_view(self):
        self.pending_pink_paths.clear()
        if self.comparison_view is None:
            return
        self.comparison_view = None
        self.comparison_missing.clear()
        self.comparison_folders.clear()
        with QSignalBlocker(self.files):
            for item in self.file_items.values():
                item.setText(STATUS_COLUMN, "")
                item.setData(STATUS_COLUMN, STATUS_DETAIL_ROLE, None)
            for item in self.folder_items.values():
                item.setText(STATUS_COLUMN, "")
                item.setData(STATUS_COLUMN, STATUS_DETAIL_ROLE, None)
            self.files.setColumnHidden(STATUS_COLUMN, True)
        self.status_content_width = 0
        self.sync_status_scrollbar()
        self.update_tree_colors()

    def apply_comparison_view(self):
        statuses, folder_statuses, reveal, details = self.comparison_view
        visible_statuses = set()
        with QSignalBlocker(self.files):
            for path, item in self.file_items.items():
                relative = path.relative_to(self.tree_root)
                status = statuses.get(relative, "")
                visible_statuses.add(status)
                item.setText(STATUS_COLUMN, status)
                item.setData(STATUS_COLUMN, STATUS_DETAIL_ROLE, details.get((relative, False)))
            for path, item in self.folder_items.items():
                relative = path.relative_to(self.tree_root)
                status = folder_statuses.get(relative, "")
                visible_statuses.add(status)
                item.setText(STATUS_COLUMN, status)
                item.setData(STATUS_COLUMN, STATUS_DETAIL_ROLE, details.get((relative, True)))
            self.expand_parent_folders(self.tree_root / path for path in reveal)
        visible_statuses.discard("")
        font = self.files.font()
        font.setPixelSize(13)
        metrics = QFontMetrics(font, self.files)
        delegate = self.files.itemDelegate()
        self.status_content_width = max((delegate.status_width(status, metrics) for status in visible_statuses), default=0)
        self.sync_status_scrollbar()

    def sync_status_scrollbar(self):
        viewport_width = self.files.viewport().width()
        font = self.files.font()
        font.setPixelSize(13)
        metrics = QFontMetrics(font, self.files)
        limit = self.files.itemDelegate().status_width("New+New", metrics)
        width = min(self.status_content_width, limit, viewport_width)
        self.files.setColumnHidden(STATUS_COLUMN, not width)
        if width and self.files.columnWidth(STATUS_COLUMN) != width:
            self.files.setColumnWidth(STATUS_COLUMN, width)
        self.status_scrollbar.setPageStep(width)
        overflow = max(0, self.status_content_width - width)
        self.status_scrollbar.setRange(0, overflow)
        self.status_scrollbar.setVisible(bool(width and overflow))
        self.status_footer.setFixedWidth(width)
        self.status_footer.setVisible(bool(width))
        self.sync_scroll_footer()
        self.files.name_scroll_timer.start()

    def sync_scroll_footer(self):
        viewport = self.files.viewport().geometry()
        self.scroll_footer.layout().setContentsMargins(
            viewport.left(), 0, max(0, self.files.width() - viewport.right() - 1), 0,
        )
        self.scroll_footer.setVisible(bool(self.files.name_scrollbar.maximum() or self.status_scrollbar.maximum()))

    def scroll_status_tags(self, offset):
        self.files.status_offset = offset
        self.files.viewport().update()

    def expand_parent_folders(self, paths):
        for ancestor in {ancestor for path in paths for ancestor in path.parents}:
            item = self.root_item if ancestor == self.tree_root else self.folder_items.get(ancestor)
            if item is not None:
                item.setExpanded(True)

    def show_status_details(self, item, tag, badge):
        details = StatusDetailsPopup(self.files)
        details.setFixedWidth(min(465, self.width() - 12))
        layout = QVBoxLayout(details)
        layout.setContentsMargins(9, 9, 9, 9)
        layout.setSpacing(6)
        header = QWidget(details)
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(8)
        header_layout.addWidget(label(tag, ""))
        description = STATUS_DESCRIPTIONS.get(tag)
        if description:
            note = label(description, "hint")
            note.setStyleSheet("color: #aaa4af;")
            note.setWordWrap(True)
            header_layout.addWidget(note)
        header_layout.addStretch()
        layout.addWidget(header)
        explanations = item.data(STATUS_COLUMN, STATUS_DETAIL_ROLE) or {}
        text = explanations.get(tag)
        if text is None:
            value = item.data(0, Qt.ItemDataRole.UserRole)
            root = self.tree_root
            path = Path(value) if value else None
            text = ""
            if path is not None:
                text = escape(selected_folder_path(root, path.relative_to(root))
                              if root is not None and path.is_relative_to(root) else path.name)
        body = QTextEdit(details)
        body.setObjectName("hint")
        body.setReadOnly(True)
        body.setFrameShape(QFrame.Shape.NoFrame)
        body.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        body.ensurePolished()
        body.document().setDefaultFont(body.font())
        body.document().setDocumentMargin(0)
        body.setHtml(text.replace("\n", "<br>"))
        margins = layout.contentsMargins()
        width = details.width() - margins.left() - margins.right()
        document = body.document().clone(body)
        document.setTextWidth(width)
        body.setFixedSize(width, ceil(document.size().height()))
        layout.addWidget(body)
        header.ensurePolished()
        header_height = header.heightForWidth(width) if header.hasHeightForWidth() else header.sizeHint().height()
        details.setFixedHeight(margins.top() + header_height + layout.spacing()
                               + body.height() + margins.bottom())
        anchor = self.files.viewport().mapToGlobal(badge.bottomLeft())
        left = self.mapToGlobal(QPoint()).x()
        x = max(left, min(anchor.x(), left + self.width() - details.width()))
        screen = self.screen().availableGeometry()
        y = max(screen.top(), min(anchor.y(), screen.bottom() - details.height() + 1))
        details.move(x, y)
        details.show()

    def apply_file_tree(self, directories, files, mark_new):
        directory_set, file_set = set(directories), set(files)
        if mark_new:
            self.new_files.update(file_set - self.file_items.keys())
            self.new_folders.update(directory_set - self.folder_items.keys())
        for path in self.file_items.keys() - file_set:
            self.remove_file_from_tree(path)
            yield
        for path in reversed(tuple(self.folder_items)):
            if path not in directory_set:
                item = self.folder_items.pop(path)
                self.colored_folders.pop(path, None)
                (item.parent() or self.files.invisibleRootItem()).removeChild(item)
                yield
        for path in directories:
            if path not in self.folder_items:
                self.add_folder_item(path)
                yield
        for path in files:
            if path not in self.file_items:
                self.add_file_item(path)
                yield
        self.new_files.intersection_update(file_set)
        self.external_files.intersection_update(file_set)
        self.new_folders.intersection_update(directory_set)
        self.comparison_missing.intersection_update(file_set)
        existing = directory_set | file_set
        self.rename_origins = {path: name for path, name in self.rename_origins.items() if path in existing}
        self.move_origins = {path: parent for path, parent in self.move_origins.items() if path in existing}
        self.updated_paths.intersection_update(existing)
        self.restored_paths.intersection_update(existing)
        self.update_tree_colors()

    def update_tree_colors(self):
        comparing = self.comparison_view is not None
        highlighted_files = (self.comparison_missing if comparing else self.new_files) | self.updated_paths
        highlighted_folders = (self.comparison_folders if comparing else self.new_folders) | self.updated_paths
        highlighted_files = highlighted_files & self.file_items.keys()
        highlighted_folders = highlighted_folders & self.folder_items.keys()
        affected_folders = highlighted_folders.copy()
        for path in highlighted_files | highlighted_folders:
            for parent in path.parents:
                if parent == self.tree_root:
                    break
                affected_folders.add(parent)
        folder_colors = dict.fromkeys(affected_folders, NEW_ITEM_COLOR)
        folder_colors.update(dict.fromkeys(self.restored_paths & self.folder_items.keys(), RESTORED_ITEM_COLOR))
        folder_colors.update(dict.fromkeys(self.rename_origins.keys() & self.folder_items.keys(), EXTERNAL_ITEM_COLOR))
        file_colors = dict.fromkeys(highlighted_files, NEW_ITEM_COLOR)
        file_colors.update(dict.fromkeys(self.restored_paths & self.file_items.keys(), RESTORED_ITEM_COLOR))
        file_colors.update(dict.fromkeys(self.external_files & self.file_items.keys(), EXTERNAL_ITEM_COLOR))
        file_colors.update(dict.fromkeys(self.rename_origins.keys() & self.file_items.keys(), EXTERNAL_ITEM_COLOR))
        if self.move_origins:
            file_colors.update(dict.fromkeys(
                (path for path in self.file_items
                 if path in self.move_origins or any(parent in self.move_origins for parent in path.parents)),
                EXTERNAL_ITEM_COLOR,
            ))
        brushes = {color: QBrush(QColor(color)) for color in (NEW_ITEM_COLOR, RESTORED_ITEM_COLOR, EXTERNAL_ITEM_COLOR)}
        with QSignalBlocker(self.files):
            if self.root_item is not None:
                self.root_item.setData(0, Qt.ItemDataRole.ForegroundRole,
                                       brushes[NEW_ITEM_COLOR] if highlighted_files or highlighted_folders else None)
            for items, previous, current in ((self.folder_items, self.colored_folders, folder_colors),
                                             (self.file_items, self.colored_files, file_colors)):
                for path in previous.keys() | current.keys():
                    if previous.get(path) != current.get(path) and (item := items.get(path)) is not None:
                        item.setData(0, Qt.ItemDataRole.ForegroundRole, brushes.get(current.get(path)))
        self.colored_folders = folder_colors
        self.colored_files = file_colors

    def add_folder_item(self, path):
        if path == self.tree_root:
            return self.root_item
        item = self.folder_items.get(path)
        if item is None:
            item = FileTreeItem(path.name, folder=True)
            self.set_local_item_path(item, path)
            self.folder_items[path] = item
            self.add_folder_item(path.parent).addChild(item)
        return item

    def add_file_item(self, path):
        item = FileTreeItem(path.name)
        self.set_local_item_path(item, path)
        self.add_folder_item(path.parent).addChild(item)
        self.file_items[path] = item
        return item

    def set_local_item_path(self, item, path):
        item.setFlags((item.flags() | Qt.ItemFlag.ItemIsDragEnabled) & ~Qt.ItemFlag.ItemIsUserCheckable)
        item.setData(0, Qt.ItemDataRole.UserRole, str(path))
        item.setToolTip(0, str(path))

    def remove_file_from_tree(self, path):
        item = self.file_items.pop(path)
        self.new_files.discard(path)
        self.comparison_missing.discard(path)
        self.colored_files.pop(path, None)
        (item.parent() or self.files.invisibleRootItem()).removeChild(item)

    def update_file_actions(self):
        selected = self.selected_items()
        self.move_button.setVisible(bool(selected))
        self.stitch_button.setVisible(len(selected) == 2 and all(
            not item.data(0, FOLDER_ITEM_ROLE)
            and Path(item.data(0, Qt.ItemDataRole.UserRole)).suffix.lower()[1:] in IMAGE_EXTENSIONS
            for item in selected))

    def stitch_selected_images(self):
        paths = [Path(item.data(0, Qt.ItemDataRole.UserRole)) for item in self.selected_items()]
        if len(paths) != 2:
            return
        try:
            output = stitch_images(*paths)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "無法拼接圖片", str(error))
            return
        item = self.add_file_item(output)
        self.record_created_item(output)
        self.new_files.add(output)
        self.update_tree_colors()
        self.update_file_actions()
        parent = item.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        self.files.setCurrentItem(item)
        self.files.scrollToItem(item)
        self.files_changed.emit()

    def validate_operation_path(self, path, folder):
        if (self.tree_root is None or path == self.tree_root or not path.is_relative_to(self.tree_root)
                or path.is_symlink() or path.is_junction() or path.resolve(strict=True) != path
                or (not path.is_dir() if folder else not path.is_file())):
            raise OSError("路徑已變更或不在選擇的資料夾內。")

    def rename_item(self, source, name, folder, *, reveal=True, retry_lock=False):
        released_watches = False
        try:
            if (not name or name in {".", ".."} or (not folder and name.casefold() == source.suffix.casefold())
                    or name.endswith((".", " ")) or Path(name).name != name):
                raise OSError("請輸入有效的名稱。")
            suffix = Path(name).suffix
            if not folder and (not suffix or name == source.stem):
                name += source.suffix
            target = source.with_name(name)
            if target.name == source.name:
                return
            self.validate_operation_path(source, folder)
            if target != source:
                safe_target(self.tree_root, target.relative_to(self.tree_root))
            if not folder and target.suffix.casefold() != source.suffix.casefold():
                answer = QMessageBox.question(
                    self, "變更副檔名",
                    f"要把「{source.name}」改成「{target.name}」嗎？\n\n"
                    "改名只會變更副檔名，檔案格式和內容維持原樣。部分程式可能無法開啟。",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                if answer != QMessageBox.StandardButton.Yes:
                    return
            self.release_preview_for([(source, folder)])
            if folder:
                released_watches = self.release_folder_watches(source)
            if target == source:
                source.rename(target)
            elif folder:
                if os.name == "nt":
                    source.rename(target)
                elif not QDir().rename(str(source), str(target)):
                    if os.path.lexists(target):
                        raise FileExistsError(target.name)
                    raise OSError(f"無法重新命名資料夾：{source}")
            else:
                file = QFile(str(source))
                if not file.rename(str(target)):
                    if os.path.lexists(target):
                        raise FileExistsError(target.name)
                    raise OSError(file.errorString())
        except FileExistsError:
            if released_watches:
                self.refresh_file_tree()
            QMessageBox.warning(self, "檔名衝突", f"這個資料夾已有名為「{target.name}」的檔案或資料夾，請換個名字。")
            return
        except (OSError, RuntimeError, ValueError) as error:
            locked = folder and getattr(error, "winerror", None) in (5, 32, 33)
            if retry_lock and locked:
                raise
            if released_watches:
                self.refresh_file_tree()
            message = f"{source}\n\n{error}"
            if locked:
                message += "\n\n請確認沒有其他程式開啟此資料夾內的檔案，且你有權限變更名稱。"
            QMessageBox.warning(self, "無法改名", message)
            return
        self.relocate_color_marks(source, target)
        self.update_item_spelling(source, target)
        record = undo_record(source, target)
        if record is not None:
            self.undo_recorded.emit([record])
        self.mark_renamed_item(source, target)
        if reveal:
            self.reveal_paths = (target,)
        self.files_changed.emit()
        self.refresh_file_tree()

    def update_item_spelling(self, source, target):
        if source != target or source.parts == target.parts:
            return
        for items in (self.folder_items, self.file_items):
            paths = {}
            for path, item in items.items():
                if path.is_relative_to(source):
                    path = target / path.relative_to(source)
                    item.setText(0, path.name)
                    self.set_local_item_path(item, path)
                paths[path] = item
            items.clear()
            items.update(paths)

    def relocate_color_marks(self, source, target):
        self.rename_origins.update(take_relocated_origins(self.rename_origins, source, target))
        self.move_origins.update(take_relocated_origins(self.move_origins, source, target))
        for attribute in (*FILE_COLOR_MARKS, "comparison_missing", "comparison_folders"):
            marks = getattr(self, attribute)
            affected = {path for path in marks if path.is_relative_to(source)}
            marks.difference_update(affected)
            marks.update(target / path.relative_to(source) for path in affected)

    def mark_renamed_item(self, source, target):
        original = self.rename_origins.pop(target, source.name)
        if target.name != original:
            self.rename_origins[target] = original

    def mark_moved_item(self, source, target):
        original = self.move_origins.pop(target, source.parent)
        if target.parent != original:
            self.move_origins[target] = original

    def release_folder_watches(self, folder):
        affected = [path for path in self.folder_watcher.directories() if Path(path).is_relative_to(folder)]
        if affected:
            if os.name == "nt":
                self.reset_folder_watcher()
            else:
                self.folder_watcher.removePaths(affected)
        return bool(affected)

    def release_preview_for(self, paths):
        self.preview_release_requested.emit(paths)
        current = self.files.currentItem()
        selected = current.data(0, Qt.ItemDataRole.UserRole) if current else None
        if selected and any(Path(selected) == path or (folder and Path(selected).is_relative_to(path))
                            for path, folder in paths):
            return current
        return None

    def move_selected_items(self):
        paths = operation_paths(self.selected_items())
        if not paths:
            return
        first, _ = paths[0]
        choice = QFileDialog.getExistingDirectory(self, "選擇要移到的資料夾", str(first.parent))
        if not choice:
            return
        try:
            destination = Path(choice).resolve(strict=True)
        except (OSError, RuntimeError) as error:
            QMessageBox.warning(self, "無法開啟目的地", str(error))
            return
        self.move_items(paths, destination)

    def move_items(self, paths, destination, *, reveal=False):
        current = self.release_preview_for(paths)
        failures = []
        undo = []
        moved = []
        released_watches = False
        for source, folder in paths:
            target = destination / source.name
            if target == source:
                continue
            try:
                self.validate_operation_path(source, folder)
                if folder:
                    if destination.is_relative_to(source):
                        raise OSError("不能移到資料夾本身或它的子資料夾。")
                    released_watches |= self.release_folder_watches(source)
                    if not QDir().rename(str(source), str(target)):
                        raise OSError("無法移動資料夾，請檢查目的地是否同名或位於其他磁碟。")
                else:
                    file = QFile(str(source))
                    if not file.rename(str(target)):
                        raise OSError(file.errorString())
            except (OSError, RuntimeError) as error:
                failures.append(f"{source.name}：{error}")
                continue
            self.relocate_color_marks(source, target)
            self.mark_moved_item(source, target)
            moved.append(target)
            record = undo_record(source, target)
            if record is not None:
                undo.append(record)
        self.undo_recorded.emit(undo)
        if moved:
            if reveal:
                self.reveal_paths = tuple(moved)
            self.files_changed.emit()
            self.refresh_file_tree()
        elif released_watches:
            self.refresh_file_tree()
        if (current is not None and self.files.currentItem() is current
                and Path(current.data(0, Qt.ItemDataRole.UserRole)).is_file()):
            self.preview_requested.emit(current)
        if failures:
            warning = QMessageBox(QMessageBox.Icon.Warning, "部分項目無法移動",
                                  f"有 {len(failures)} 個項目無法移動。", parent=self)
            warning.setDetailedText("\n".join(failures))
            warning.exec()
            warning.deleteLater()

    def delete_selected_items(self):
        paths = operation_paths(self.selected_items())
        if not paths:
            return
        message = (f"確定要永久刪除「{paths[0][0].name}」嗎？" if len(paths) == 1
                   else f"確定要永久刪除所選的 {len(paths)} 個項目嗎？")
        if any(folder for _, folder in paths):
            message += "\n資料夾內的所有檔案和子資料夾也會一起刪除。"
        confirmation = QMessageBox(
            QMessageBox.Icon.Warning, "確認刪除？", message,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel, self)
        confirmation.setTextFormat(Qt.TextFormat.PlainText)
        confirmation.setDetailedText("\n".join(str(path) for path, _ in paths))
        confirmation.button(QMessageBox.StandardButton.Yes).setText("刪除")
        confirmation.button(QMessageBox.StandardButton.Cancel).setText("取消")
        confirmation.setDefaultButton(QMessageBox.StandardButton.Cancel)
        result = confirmation.exec()
        confirmation.deleteLater()
        if result != QMessageBox.StandardButton.Yes.value:
            return
        current_item = self.release_preview_for(paths)
        failures = []
        for path, folder in paths:
            try:
                self.validate_operation_path(path, folder)
                if folder:
                    shutil.rmtree(path)
                else:
                    path.unlink()
            except (OSError, RuntimeError) as error:
                failures.append(f"{path.name}：{error}")
        if len(failures) < len(paths):
            self.undo_history_invalidated.emit()
        self.files_changed.emit()
        self.refresh_file_tree()
        if (current_item is not None and self.files.currentItem() is current_item
                and Path(current_item.data(0, Qt.ItemDataRole.UserRole)).is_file()):
            self.preview_requested.emit(current_item)
        if failures:
            error_box = QMessageBox(QMessageBox.Icon.Warning, "無法刪除項目",
                                    f"有 {len(failures)} 個項目無法刪除。", parent=self)
            error_box.setDetailedText("\n".join(failures))
            error_box.exec()
            error_box.deleteLater()
