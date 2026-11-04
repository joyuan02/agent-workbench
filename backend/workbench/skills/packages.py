"""Bounded, side-effect-free parsing shared by every Skill import source."""

import hashlib
import io
import json
import re
import stat
import unicodedata
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import PurePosixPath

import yaml

from workbench.errors import DomainError

MAX_UPLOAD_BYTES = 22 * 1024 * 1024
MAX_TOTAL_BYTES = 20 * 1024 * 1024
MAX_FILE_BYTES = 4 * 1024 * 1024
MAX_FILES = 512
MAX_ARCHIVE_ENTRIES = 16384
MAX_SKILLS = 30
MAX_CONTENT_CHARS = 100000
TEXT_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".toml", ".xml"}
IDENTITY_TEXT_SUFFIXES = TEXT_SUFFIXES | {
    ".py",
    ".sh",
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".ps1",
    ".bat",
    ".cmd",
    ".ini",
    ".cfg",
}
IGNORED_PARTS = {".git", ".svn", "node_modules", "__pycache__", ".venv", "__MACOSX"}


class MetadataLoader(yaml.SafeLoader):
    """Keep dates portable and reject duplicate or non-string metadata keys."""

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise ValueError("Duplicate or non-string metadata key")
            result[key] = self.construct_object(value_node, deep=deep)
        return result


MetadataLoader.add_constructor("tag:yaml.org,2002:timestamp", MetadataLoader.construct_scalar)


@dataclass(frozen=True)
class Package:
    name: str
    description: str
    content: str
    metadata: dict
    files: dict[str, bytes]
    source: dict
    package_hash: str


def invalid(message: str) -> DomainError:
    return DomainError("skill_import", message)


def safe_path(value: str) -> str:
    value = unicodedata.normalize("NFC", value)
    parts = value.split("/")
    if (
        not value
        or len(value) > 500
        or "\\" in value
        or value.startswith("/")
        or any(p in {"", ".", ".."} or p.endswith((" ", ".")) for p in parts)
        or any(ord(c) < 32 or c in ':<>"|?*' for c in value)
    ):
        raise invalid("包内存在不安全或无效的文件路径")
    return value


def ignored(value: str) -> bool:
    return any(p in IGNORED_PARTS or p.startswith("._") for p in value.split("/"))


def checked_files(entries: list[tuple[str, bytes]]) -> dict[str, bytes]:
    if len(entries) > MAX_FILES:
        raise invalid(f"一次最多导入 {MAX_FILES} 个文件")
    result: dict[str, bytes] = {}
    seen: set[str] = set()
    total = 0
    for raw_path, data in entries:
        name = safe_path(raw_path)
        if ignored(name):
            continue
        key = name.casefold()
        if key in seen:
            raise invalid(f"包内存在重复文件路径：{name}")
        seen.add(key)
        total += len(data)
        if len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise invalid("单文件不得超过 4 MiB，文件总大小不得超过 20 MiB")
        result[name] = data
    if not result:
        raise invalid("没有可导入的文件")
    return result


def read_archive(
    data: bytes, *, prefix: str | None = None, single_file: bool = False
) -> dict[str, bytes]:
    """Read an upload, or only a selected path within a bounded repository archive."""
    if prefix is not None:
        prefix = safe_path(prefix)
    if len(data) > MAX_UPLOAD_BYTES:
        raise invalid("压缩包不得超过 22 MiB")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = archive.infolist()
            if len(entries) > (MAX_FILES * 2 if prefix is None else MAX_ARCHIVE_ENTRIES):
                raise invalid("压缩包包含过多条目")
            files = []
            total = 0
            for entry in entries:
                name = safe_path(entry.orig_filename.rstrip("/"))
                if prefix is not None:
                    if single_file:
                        if name != prefix or entry.is_dir():
                            continue
                        name = name.rsplit("/", 1)[-1]
                    else:
                        if not name.startswith(prefix + "/"):
                            continue
                        name = name[len(prefix) + 1 :]
                mode = entry.external_attr >> 16
                kind = stat.S_IFMT(mode)
                if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                    raise invalid("压缩包不能包含符号链接或特殊文件")
                if entry.flag_bits & 1:
                    raise invalid("不支持加密压缩包")
                if entry.is_dir() or ignored(name):
                    continue
                if len(files) >= MAX_FILES:
                    raise invalid(f"一次最多导入 {MAX_FILES} 个文件")
                total += entry.file_size
                if entry.file_size > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
                    raise invalid("解压后单文件不得超过 4 MiB，总大小不得超过 20 MiB")
                with archive.open(entry) as stream:
                    content = stream.read(MAX_FILE_BYTES + 1)
                if len(content) != entry.file_size:
                    raise invalid("压缩包中的文件大小不一致")
                files.append((name, content))
            return checked_files(files)
    except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, zlib.error) as exc:
        raise invalid("无法读取压缩包；.skill 文件也必须是 ZIP 格式") from exc


def decode_text(data: bytes) -> str | None:
    try:
        value = data.decode("utf-8-sig")
        return value if "\x00" not in value else None
    except UnicodeDecodeError:
        return None


def identity_bytes(path: str, data: bytes) -> bytes:
    """Compare common UTF-8 text across OS line endings; preserve every stored byte."""
    if (
        PurePosixPath(path).suffix.lower() in IDENTITY_TEXT_SUFFIXES
        and decode_text(data) is not None
    ):
        return data.replace(b"\r\n", b"\n")
    return data


def equivalent_package_hash(files: dict[str, bytes]) -> str:
    digest = hashlib.sha256()
    for path, data in sorted(files.items()):
        digest.update(
            path.encode("utf-8") + b"\x00" + hashlib.sha256(identity_bytes(path, data)).digest()
        )
    return digest.hexdigest()


def parse_document(data: bytes, fallback: str) -> tuple[str, str, str, dict]:
    text = decode_text(data)
    if text is None:
        raise invalid("Skill 正文必须是 UTF-8 编码的文本")
    text = text.replace("\r\n", "\n")
    metadata: dict = {}
    content = text
    if text.startswith("---\n"):
        match = re.search(r"(?m)^---[ \t]*$", text[4:])
        if match is None:
            raise invalid("SKILL.md 的 YAML 元数据缺少结束分隔线")
        frontmatter = text[4 : 4 + match.start()]
        if len(frontmatter) > 16000:
            raise invalid("Skill 元数据过长")
        try:
            # Reject anchors/aliases before constructing YAML to keep resource use bounded.
            if any(
                isinstance(t, (yaml.tokens.AnchorToken, yaml.tokens.AliasToken))
                for t in yaml.scan(frontmatter)
            ):
                raise invalid("Skill 元数据不支持 YAML 锚点与别名")
            metadata = yaml.load(frontmatter, Loader=MetadataLoader)
            if metadata is None:
                metadata = {}
            if not isinstance(metadata, dict):
                raise invalid("Skill 元数据必须是键值对象")
            metadata = json.loads(json.dumps(metadata, ensure_ascii=False, allow_nan=False))
        except (yaml.YAMLError, ValueError, TypeError, RecursionError) as exc:
            raise invalid("无法解析 Skill 的 YAML 元数据，请检查格式") from exc
        content = text[4 + match.end() :].lstrip("\n")
    heading = re.search(r"(?m)^#\s+(.+)$", content)
    name = (
        metadata["name"]
        if "name" in metadata
        else (heading.group(1).strip() if heading else fallback)
    )
    description = metadata.get("description", "")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 100:
        raise invalid("Skill 名称必须为 1–100 个字符")
    if not isinstance(description, str) or len(description) > 2000:
        raise invalid("Skill 用途必须为不超过 2000 个字符的文本")
    if not content.strip() or len(content) > MAX_CONTENT_CHARS:
        raise invalid("Skill 正文不能为空，且不得超过 100,000 个字符")
    return name.strip(), description, content, metadata


def packages_from_files(files: dict[str, bytes], source: dict) -> list[Package]:
    entries = [p for p in files if PurePosixPath(p).name.casefold() == "skill.md"]
    if not entries:
        if (
            (source.get("kind") == "markdown" or source.get("single_file"))
            and len(files) == 1
            and PurePosixPath(next(iter(files))).suffix.lower() == ".md"
        ):
            entries = list(files)
        else:
            raise invalid("未找到 SKILL.md；文件夹或压缩包中需要包含该文件")
    if len(entries) > MAX_SKILLS:
        raise invalid(f"一次最多导入 {MAX_SKILLS} 个 Skill，请选择更具体的目录")
    roots = {entry: str(PurePosixPath(entry).parent) for entry in entries}
    packages = []
    for entry in sorted(entries):
        parent = roots[entry]
        prefix = "" if parent == "." else parent + "/"
        bundle = {}
        for name, value in files.items():
            if not name.startswith(prefix):
                continue
            # A nested Skill owns its files; its parent must not inherit them.
            if any(
                other != entry and name.startswith(root + "/")
                for other, root in roots.items()
                if root != "." and root.startswith(prefix)
            ):
                continue
            bundle[name[len(prefix) :]] = value
        name, description, content, metadata = parse_document(
            files[entry], PurePosixPath(parent).name or PurePosixPath(entry).stem
        )
        digest = hashlib.sha256()
        for file_path, value in sorted(bundle.items()):
            digest.update(file_path.encode("utf-8") + b"\x00" + hashlib.sha256(value).digest())
        packages.append(
            Package(
                name,
                description,
                content,
                metadata,
                bundle,
                {**source, "entrypoint": entry},
                digest.hexdigest(),
            )
        )
    return packages
