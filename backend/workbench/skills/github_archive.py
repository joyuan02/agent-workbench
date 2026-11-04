"""Inspect GitHub's git-archive metadata without extracting or executing its files."""

import io
import re
import zipfile

from workbench.errors import DomainError
from workbench.skills.packages import MAX_ARCHIVE_ENTRIES, invalid, safe_path


def archive_identity(data: bytes, ref: str) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            sha = archive.comment.decode("ascii")
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                raise ValueError("missing commit")
            if re.fullmatch(r"[0-9a-fA-F]{40}", ref) and ref.lower() != sha:
                raise ValueError("commit mismatch")
            entries = archive.infolist()
            if not entries or len(entries) > MAX_ARCHIVE_ENTRIES:
                raise invalid("GitHub 归档目录过大，请下载目标 Skill 后使用文件夹导入")
            roots = {safe_path(e.orig_filename.rstrip("/")).split("/")[0] for e in entries}
            if len(roots) != 1:
                raise ValueError("multiple archive roots")
            root = roots.pop()
            if any(not e.is_dir() and "/" not in e.orig_filename for e in entries):
                raise ValueError("missing archive root")
            # git-archive omits submodule contents. Never silently import an incomplete
            # package when this transport cannot inspect gitlinks as the tree API does.
            if any(e.filename == root + "/.gitmodules" and e.file_size for e in entries):
                raise invalid("仓库包含子模块配置，归档通道无法完整核验，请使用文件夹导入")
            return root, sha
    except (zipfile.BadZipFile, UnicodeDecodeError, ValueError) as exc:
        raise DomainError(
            "github_response", "GitHub 归档缺少有效的提交标识或目录结构", 502
        ) from exc
