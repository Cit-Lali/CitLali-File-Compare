"""Apply a one-way mirror while retaining files displaced from the destination."""

import os
import shutil
from pathlib import Path
from stat import FILE_ATTRIBUTE_READONLY, S_IWRITE
from tempfile import NamedTemporaryFile
from uuid import uuid4

from PySide6.QtCore import QFile


def require_separate_folders(parent, child):
    if parent.is_relative_to(child) or child.is_relative_to(parent):
        raise OSError("A 和 B 必須是互不包含的資料夾。")
    for root in (parent, child):
        if not root.is_dir() or root.resolve(strict=True) != root:
            raise OSError(f"資料夾路徑已變更：{root}")


def matched_paths(rows, links):
    unchanged = {path for path, action, match in rows if action == "same" and path.parts == match.parts}
    reuse = {target: source for source, target in links.items()}
    reuse.update({path: match for path, action, match in rows if action == "same" and path.parts != match.parts})
    return unchanged, reuse


def unused_child_files(rows, links, child_files):
    unchanged, reuse = matched_paths(rows, links)
    return child_files - unchanged - set(reuse.values())


def backup_empty_folders(inventories):
    (parent_dirs, _), (child_dirs, child_files) = inventories
    nonempty = {path.parent for path in child_dirs | child_files}
    return (child_dirs - nonempty) - parent_dirs


def numbered_imports(extras, inventory):
    folders, files = inventory
    occupied = set(files)
    directories = set(folders)
    suggestions = {}
    redirected = {}
    for source in sorted(extras):
        target = Path()
        original = Path()
        for part in source.parts[:-1]:
            original /= part
            candidate = redirected.get(original, target / part)
            if candidate in occupied:
                number = 1
                while candidate.with_name(f"{part}({number})") in occupied | directories:
                    number += 1
                candidate = candidate.with_name(f"{part}({number})")
                redirected[original] = candidate
            target = candidate
            directories.add(target)
        target /= source.name
        original_target = target
        number = 1
        while target in occupied or target in directories:
            target = original_target.with_name(f"{original_target.stem}({number}){original_target.suffix}")
            number += 1
        suggestions[source] = target
        occupied.add(target)
    return suggestions


def checked_file(root, relative):
    path = root / relative
    if not path.is_file() or path.resolve(strict=True) != path or path.is_symlink():
        raise OSError(f"檔案路徑已變更：{path}")
    return path


def safe_target(root, relative):
    if relative.anchor or not relative.parts or ".." in relative.parts:
        raise OSError(f"請輸入 A 內的相對路徑：{relative}")
    if relative.is_reserved() or any(part.endswith((".", " ")) or
                                    any(ord(char) < 32 or char in '<>:"|?*' for char in part)
                                    for part in relative.parts):
        raise OSError(f"檔名含有 Windows 無法使用的字元：{relative}")
    path = root / relative
    if not path.resolve().is_relative_to(root) or path.resolve() != path:
        raise OSError(f"目的路徑已重新導向：{path}")
    if os.path.lexists(path):
        raise FileExistsError(f"目的路徑已存在：{path}")
    return path


def rename_file(source, target):
    file = QFile(str(source))
    if not file.rename(str(target)):
        raise OSError(f"{source} → {target}：{file.errorString()}")


def make_parents(path, created):
    missing = []
    for directory in (path, *path.parents):
        if directory.is_dir():
            break
        missing.append(directory)
    for directory in reversed(missing):
        directory.mkdir()
        created.append(directory)


def remove_empty_update_directory(path):
    info = path.stat()
    readonly_mode = None
    if os.name == "nt" and info.st_file_attributes & FILE_ATTRIBUTE_READONLY:
        readonly_mode = info.st_mode
        path.chmod(readonly_mode | S_IWRITE)
    try:
        path.rmdir()
    except OSError:
        if readonly_mode is not None:
            path.chmod(readonly_mode)
        raise
    return readonly_mode


def import_backup(root, backup, selections, folders, advance):
    added, created = [], []
    try:
        targets = set()
        for source, relative in selections.items():
            if source in folders:
                path = backup / source
                if not path.is_dir() or path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
                    raise OSError(f"備份資料夾已變更：{path}")
            else:
                checked_file(backup, source)
            safe_target(root, relative)
            if any(relative.is_relative_to(target) or target.is_relative_to(relative) for target in targets):
                raise OSError(f"加入 A 的目的路徑互相衝突：{relative}")
            targets.add(relative)
        for source, relative in selections.items():
            target = safe_target(root, relative)
            if source in folders:
                make_parents(target, created)
                advance()
                continue
            make_parents(target.parent, created)
            temporary = None
            try:
                with NamedTemporaryFile(dir=target.parent, prefix=".filecompare-", delete=False) as stream:
                    temporary = Path(stream.name)
                    with checked_file(backup, source).open("rb") as input_stream:
                        shutil.copyfileobj(input_stream, stream)
                rename_file(temporary, target)
                added.append(target)
                advance()
            finally:
                if temporary is not None:
                    temporary.unlink(missing_ok=True)
    except OSError as error:
        try:
            undo_import(added, created)
        except OSError as rollback_error:
            raise OSError(f"{error}\n無法完整撤回已加入 A 的項目：{rollback_error}") from error
        raise
    return added, created


def undo_import(added, created):
    for path in reversed(added):
        path.unlink()
    for directory in reversed(created):
        directory.rmdir()


def restore_backup(roots, backup, files, folders, inventory, verify, report):
    destinations = numbered_imports(files | folders, inventory)
    imports = []
    total = len(roots) * len(destinations)
    processed = 0

    def advance():
        nonlocal processed
        processed += 1
        report(processed, total)

    report(0, total)
    try:
        for root in roots:
            imports.append(import_backup(root, backup, destinations, folders, advance))
        verify(destinations)
        signatures = {path: import_signature(path) for added, created in imports for path in (*added, *created)}
        return destinations, imports, signatures
    except OSError as error:
        try:
            for added, created in reversed(imports):
                undo_import(added, created)
        except OSError as rollback_error:
            raise OSError(f"{error}\n無法完整撤回加回的檔案：{rollback_error}") from error
        raise


def import_signature(path):
    if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
        raise OSError(f"加回的項目已重新導向：{path}")
    stat = path.stat()
    identity = (stat.st_dev, stat.st_ino, stat.st_mode)
    return identity if path.is_dir() else (*identity, stat.st_size, stat.st_mtime_ns)


def withdraw_imports(backup, imports, signatures, finalize):
    for path, expected in signatures.items():
        if import_signature(path) != expected:
            raise OSError(f"加回後已變更：{path}")
    for _, created in imports:
        for directory in created:
            if any(entry not in signatures for entry in directory.iterdir()):
                raise OSError(f"加回的資料夾已有其他項目：{directory}")
    work = backup.parent / f".withdraw-{uuid4().hex}"
    work.mkdir()
    staged, removed_dirs = [], []
    try:
        for added, _ in imports:
            for path in added:
                destination = work / str(len(staged))
                rename_file(path, destination)
                staged.append((path, destination))
        for _, created in reversed(imports):
            for path in reversed(created):
                path.rmdir()
                removed_dirs.append(path)
        result = finalize()
    except OSError as error:
        try:
            for path in reversed(removed_dirs):
                path.mkdir()
            for path, destination in reversed(staged):
                rename_file(destination, path)
        except OSError as rollback_error:
            raise OSError(f"{error}\n無法完整恢復加回的資料，暫存位置：{work}：{rollback_error}") from error
        shutil.rmtree(work)
        raise
    shutil.rmtree(work)
    return result


def mirror_child(parent, child, rows, links, inventories, verify, report=None):
    require_separate_folders(parent, child)
    (parent_dirs, parent_files), (child_dirs, child_files) = inventories
    unchanged, reuse = matched_paths(rows, links)
    extra = child_files - unchanged - set(reuse.values())
    empty_backup = backup_empty_folders(inventories)
    archive, verified = replace_child_tree(
        parent, child, parent, inventories, unchanged, reuse, extra, empty_backup, verify, report
    )
    return archive, verified, (inventories, unchanged, reuse, archive)


def rollback_child(parent, child, journal, verify):
    inventories, unchanged, reuse, archive = journal
    inverse = {source: target for target, source in reuse.items()}
    _, verified = replace_child_tree(
        parent, child, archive, inventories[::-1], unchanged, inverse, set(), set(), verify
    )
    return verified


def replace_child_tree(parent, child, copy_root, inventories, unchanged, reuse, extra, empty_backup, verify, report=None):
    (parent_dirs, parent_files), (child_dirs, child_files) = inventories
    child_spelling = {path.parts for path in child_dirs}
    parent_spelling = {path.parts for path in parent_dirs}
    removed = sorted((path for path in child_dirs if path.parts not in parent_spelling),
                     key=lambda path: len(path.parts), reverse=True)
    new_dirs = sorted((path for path in parent_dirs if path.parts not in child_spelling),
                      key=lambda path: len(path.parts))
    copies = parent_files - unchanged - reuse.keys()
    staged_sources = child_files - unchanged
    publications = parent_files - unchanged
    total = sum(map(len, (empty_backup, copies, staged_sources, removed, new_dirs, publications)))
    processed = 0

    def advance():
        nonlocal processed
        processed += 1
        if report is not None:
            report(processed, total)

    if report is not None:
        report(0, total)
    if not total:
        return None, verify()

    archive_name = f"{child.name or 'B'}_備份_{uuid4().hex[:12]}"
    last_error = None
    for base in dict.fromkeys((child.parent, parent.parent)):
        if base.is_relative_to(child) or base.is_relative_to(parent):
            continue
        work = base / archive_name
        try:
            work.mkdir()
        except OSError as error:
            last_error = error
        else:
            break
    else:
        raise OSError("找不到位於 A 和 B 之外且可寫入的備份資料夾。") from last_error
    archive = work / "B 原始檔案"
    holding = work / "搬移中的檔案"
    prepared = work / "待複製"
    stored, published, created, removed_dirs = {}, [], [], []
    operation = "建立備份資料夾"
    try:
        for relative in empty_backup:
            (archive / relative).mkdir(parents=True, exist_ok=True)
            advance()
        operation = "準備要複製的檔案"
        for relative in copies:
            staged = prepared / relative
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(checked_file(copy_root, relative), staged)
            advance()
        operation = "搬移 B 的原始檔案"
        for relative in sorted(staged_sources):
            source = checked_file(child, relative)
            stored_path = (archive if relative in extra else holding) / relative
            stored_path.parent.mkdir(parents=True, exist_ok=True)
            rename_file(source, stored_path)
            stored[relative] = stored_path
            advance()
        operation = "移除 B 的舊資料夾"
        for relative in removed:
            path = child / relative
            if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
                raise OSError(f"資料夾路徑已變更：{path}")
            readonly_mode = remove_empty_update_directory(path)
            removed_dirs.append((path, readonly_mode))
            advance()
        operation = "建立 B 的新資料夾"
        for relative in new_dirs:
            path = safe_target(child, relative)
            make_parents(path, created)
            advance()
        operation = "將檔案放到 B 的目的路徑"
        for relative in sorted(publications):
            target = safe_target(child, relative)
            source = stored[reuse[relative]] if relative in reuse else prepared / relative
            rename_file(source, target)
            published.append((target, source if relative in reuse else None))
            advance()
        operation = "驗證更新結果"
        verified = verify()
    except OSError as error:
        try:
            for target, source in reversed(published):
                if source is None:
                    target.unlink()
                else:
                    rename_file(target, source)
            for directory in reversed(created):
                directory.rmdir()
            for directory, _ in reversed(removed_dirs):
                directory.mkdir()
            for relative, stored_path in stored.items():
                rename_file(stored_path, child / relative)
            for directory, readonly_mode in removed_dirs:
                if readonly_mode is not None:
                    directory.chmod(readonly_mode)
        except OSError as rollback_error:
            raise OSError(f"{operation}失敗：{error}\nB 的原始資料仍可從 {work} 查找：{rollback_error}") from error
        shutil.rmtree(work)
        raise OSError(f"{operation}失敗：{error}") from error
    if extra or empty_backup:
        for temporary in (holding, prepared):
            if temporary.exists():
                shutil.rmtree(temporary)
        return archive, verified
    shutil.rmtree(work)
    return None, verified
