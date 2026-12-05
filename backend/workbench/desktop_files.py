"""User-selected, read-only folder scopes. Attachment snapshots live in the normal store."""

import base64
import hashlib
import hmac
import json
import os
import stat
from contextlib import ExitStack, contextmanager
from pathlib import Path, PurePosixPath

from sqlalchemy import Boolean, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from workbench.attachments import service
from workbench.attachments.store import MAX_IMAGE_BYTES, MAX_UPLOAD_BYTES
from workbench.db import Base
from workbench.errors import DomainError

MAX_FILES = 500
MAX_SCANNED = 4000
MAX_DEPTH = 12
MAX_RELATIVE_LENGTH = 400
MAX_BATCH_BYTES = 100 * 1024 * 1024
REPARSE_POINT = 0x400


class DesktopFolder(Base):
    __tablename__ = "desktop_folders"
    __table_args__ = (
        UniqueConstraint("project_id", "path", name="uq_desktop_folder_project_path"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    project_id: Mapped[str] = mapped_column(String(36), ForeignKey("projects.id"))
    path: Mapped[str] = mapped_column(Text)
    root_identity: Mapped[str] = mapped_column(String(80))
    include_subdirectories: Mapped[bool] = mapped_column(Boolean)


class DesktopFileBinding(Base):
    __tablename__ = "attachment_desktop_file_bindings"

    folder_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("desktop_folders.id", ondelete="CASCADE"), primary_key=True
    )
    conversation_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("conversations.id"), primary_key=True
    )
    path_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    attachment_id: Mapped[str] = mapped_column(String(36), ForeignKey("attachments.id"))


def is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & REPARSE_POINT
    )


def _identity(info):
    return f"{info.st_dev}:{info.st_ino}"


def _signature(info):
    return [_identity(info), info.st_size, info.st_mtime_ns]


def _pin_windows(stack, path, *, file=False):
    """Pin the path without delete sharing and verify the actual handle's location."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    library = ctypes.WinDLL("kernel32", use_last_error=True)
    open_handle = library.CreateFileW
    open_handle.argtypes = (
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    )
    open_handle.restype = wintypes.HANDLE
    final_path = library.GetFinalPathNameByHandleW
    final_path.argtypes = wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD
    final_path.restype = wintypes.DWORD
    close_handle = library.CloseHandle
    close_handle.argtypes = (wintypes.HANDLE,)
    close_handle.restype = wintypes.BOOL
    flags = 0x00200000 | 0x02000000  # OPEN_REPARSE_POINT | BACKUP_SEMANTICS
    access = 0x80000000 if file else 0x80  # GENERIC_READ or FILE_READ_ATTRIBUTES
    handle = open_handle(str(path), access, 1 if file else 3, None, 3, flags, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buffer = ctypes.create_unicode_buffer(32768)
        length = final_path(handle, buffer, len(buffer), 0)
        resolved = buffer.value.removeprefix("\\\\?\\")
        if not 0 < length < len(buffer) or Path(resolved) != path:
            raise OSError("Opened path changed")
        if file:
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            stack.callback(os.close, descriptor)
            handle = None  # The descriptor now owns the Windows handle.
            return descriptor
        stack.callback(close_handle, handle)
        handle = None
        return None
    finally:
        if handle is not None:
            close_handle(handle)


@contextmanager
def _pin_scope(root, folders):
    """Keep directory access anchored to the granted root throughout the read."""
    with ExitStack() as stack:
        path = root
        parent_fd = None
        if os.name == "nt":
            # Pin each ancestor so it cannot be substituted by a junction during the read.
            for part in reversed(root.parents[:-1]):
                _pin_windows(stack, part)
                _directory(part)
            _pin_windows(stack, root)
        else:
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            parent_fd = os.open(root.anchor, flags)
            stack.callback(os.close, parent_fd)
            for part in root.parts[1:]:
                parent_fd = os.open(part, flags, dir_fd=parent_fd)
                stack.callback(os.close, parent_fd)
            if _identity(os.fstat(parent_fd)) != _identity(_directory(root)):
                raise OSError("Opened root changed")
        for name in folders:
            path = path / name
            if os.name == "nt":
                _pin_windows(stack, path)
            else:
                parent_fd = os.open(name, flags, dir_fd=parent_fd)
                stack.callback(os.close, parent_fd)
            _directory(path)
        yield path, parent_fd


def _directory(path):
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or is_link(info):
        raise OSError("Unsafe directory")
    return info


def _validate_root(path):
    if (
        not path.is_absolute()
        or path == Path(path.anchor)
        or path.drive.startswith("\\\\")
        or any(part in {".", ".."} or ":" in part for part in path.parts[1:])
    ):
        raise OSError("Invalid local folder")
    for parent in reversed(path.parents[:-1]):
        _directory(parent)
    _directory(path)
    if path.resolve(strict=True) != path:
        raise OSError("Invalid local folder")


def prepare_root(path, profile):
    try:
        root = Path(path)
        _validate_root(root)
        profile = profile.resolve()
        if root.is_relative_to(profile) or profile.is_relative_to(root):
            raise OSError("Private application profile")
        root = root.resolve(strict=True)
        return root, _identity(_directory(root))
    except (OSError, ValueError, RuntimeError):
        raise DomainError(
            "desktop_folder_invalid", "请选择一个可读取的本机项目文件夹", 400
        ) from None


def describe(folder):
    return {
        "id": folder.id,
        "project_id": folder.project_id,
        "name": Path(folder.path).name,
        "include_subdirectories": folder.include_subdirectories,
    }


def _relative_directory(folder):
    root = Path(folder.path)
    _validate_root(root)
    if _identity(_directory(root)) != folder.root_identity:
        raise OSError("Authorized folder changed")
    return root


def _allowed_size(name):
    _, mime = service.filename_info(name)
    return MAX_IMAGE_BYTES if mime.startswith("image/") else MAX_UPLOAD_BYTES


def _issue_entry(folder, relative, file_info, secret):
    grant_key = [folder.id, folder.root_identity, folder.include_subdirectories]
    data = json.dumps([grant_key, relative, _signature(file_info)], ensure_ascii=False).encode()
    value = base64.urlsafe_b64encode(data).decode()
    return value + "." + hmac.new(secret, value.encode(), hashlib.sha256).hexdigest()


def read_entry(folder, token, secret):
    try:
        value, signature = token.split(".", 1)
        expected = hmac.new(secret, value.encode("ascii"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, signature):
            raise ValueError
        grant_key, relative, metadata = json.loads(base64.urlsafe_b64decode(value))
        path = PurePosixPath(relative)
        if (
            grant_key != [folder.id, folder.root_identity, folder.include_subdirectories]
            or path.is_absolute()
            or not path.parts
            or path.as_posix() != relative
            or len(relative) > MAX_RELATIVE_LENGTH
            or len(path.parts) > MAX_DEPTH + 1
            or any(part.startswith(".") or "\\" in part or ":" in part for part in path.parts)
            or len(path.parts) > 1
            and not folder.include_subdirectories
        ):
            raise ValueError
        return path, metadata
    except (ValueError, TypeError, UnicodeError):
        raise DomainError("desktop_file_selection", "文件选择已失效，请刷新文件列表", 409) from None


def list_files(folder, secret):
    files = []
    truncated = False
    scanned = 0
    try:
        root = _relative_directory(folder)
        pending = [(PurePosixPath(), 0)]
        while pending and not truncated:
            relative, depth = pending.pop()
            try:
                with _pin_scope(root, relative.parts) as (directory, descriptor):
                    if _identity(_directory(root)) != folder.root_identity:
                        raise OSError("Authorized folder changed")
                    scan_path = directory if os.name == "nt" else descriptor
                    with os.scandir(scan_path) as entries:
                        for entry in entries:
                            scanned += 1
                            if scanned > MAX_SCANNED or len(files) >= MAX_FILES:
                                truncated = True
                                break
                            if entry.name.startswith("."):
                                continue
                            name = relative / entry.name
                            if len(name.as_posix()) > MAX_RELATIVE_LENGTH:
                                continue
                            try:
                                # On Windows, DirEntry.stat omits link counts and file identity.
                                info = (
                                    (directory / entry.name).lstat()
                                    if os.name == "nt"
                                    else entry.stat(follow_symlinks=False)
                                )
                                if is_link(info):
                                    continue
                                if stat.S_ISDIR(info.st_mode) and folder.include_subdirectories:
                                    if depth < MAX_DEPTH:
                                        pending.append((name, depth + 1))
                                    continue
                                if (
                                    not stat.S_ISREG(info.st_mode)
                                    or info.st_nlink != 1
                                    or not (0 < info.st_size <= _allowed_size(entry.name))
                                ):
                                    continue
                            except (OSError, DomainError):
                                continue
                            path = name.as_posix()
                            files.append(
                                {
                                    "id": _issue_entry(folder, path, info, secret),
                                    "name": entry.name,
                                    "relative_path": path,
                                    "size": info.st_size,
                                    "modified_at": info.st_mtime,
                                }
                            )
            except OSError:
                if depth == 0:
                    raise
        return {
            "files": sorted(files, key=lambda entry: entry["relative_path"].casefold()),
            "truncated": truncated,
        }
    except (OSError, ValueError, RuntimeError):
        raise DomainError("desktop_folder_unavailable", "文件夹无法读取，请重新授权", 409) from None


@contextmanager
def open_selected(folder, relative, metadata):
    try:
        root = _relative_directory(folder)
        with _pin_scope(root, relative.parts[:-1]) as (directory, parent_fd), ExitStack() as stack:
            if _identity(_directory(root)) != folder.root_identity:
                raise OSError("Authorized folder changed")
            path = directory / relative.name
            before = path.lstat()
            if (
                is_link(before)
                or not stat.S_ISREG(before.st_mode)
                or before.st_nlink != 1
                or _signature(before) != metadata
            ):
                raise OSError("File changed")
            if os.name == "nt":
                descriptor = _pin_windows(stack, path, file=True)
            else:
                descriptor = os.open(
                    relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd
                )
                stack.callback(os.close, descriptor)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or _signature(info) != metadata:
                raise OSError("Opened file changed")
            with os.fdopen(descriptor, "rb", closefd=False) as handle:
                yield handle, _allowed_size(relative.name)
                if _signature(os.fstat(handle.fileno())) != metadata:
                    raise OSError("File changed during read")
    except (OSError, ValueError, RuntimeError):
        raise DomainError(
            "desktop_file_changed", "文件已变化或无法读取，请刷新后重试", 409
        ) from None
