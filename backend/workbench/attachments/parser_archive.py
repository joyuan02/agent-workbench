"""ZIP inventory before explicit member selection; no arbitrary extraction."""

import hashlib
import stat
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

from .parsers import ParserError


def validate_container(path, *, office=False):
    limit_count = 5000 if office else 500
    limit_total = 128 * 1024 * 1024 if office else 100 * 1024 * 1024
    try:
        with zipfile.ZipFile(path) as archive:
            infos = archive.infolist()
            if len(infos) > limit_count:
                raise ParserError("archive_members", "压缩容器成员数量超过限制。")
            names, total = set(), 0
            for info in infos:
                name = info.filename
                pure = PurePosixPath(name)
                if (
                    not name
                    or "\\" in name
                    or pure.is_absolute()
                    or ".." in pure.parts
                    or ":" in name
                    or "\x00" in name
                    or len(pure.parts) > 12
                    or len(name) > 500
                ):
                    raise ParserError("archive_path", "压缩容器含越界或不安全路径。")
                canonical = str(pure).rstrip("/").casefold()
                if canonical in names:
                    raise ParserError("archive_duplicate", "压缩容器含重复或大小写冲突的成员名。")
                names.add(canonical)
                mode = info.external_attr >> 16
                if stat.S_ISLNK(mode) or (
                    mode and stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR)
                ):
                    raise ParserError("archive_special_file", "压缩容器不允许符号链接或特殊文件。")
                if info.flag_bits & 1:
                    raise ParserError("archive_encrypted", "加密压缩容器暂不可解析。")
                total += info.file_size
                if total > limit_total or info.file_size > 32 * 1024 * 1024:
                    raise ParserError("archive_expansion", "压缩容器展开大小超过限制。")
                if (
                    info.file_size > 1024 * 1024
                    and info.file_size / max(1, info.compress_size) > 200
                ):
                    raise ParserError("archive_ratio", "压缩比异常，拒绝展开。")
            return infos
    except (zipfile.BadZipFile, OSError) as exc:
        raise ParserError("archive_invalid", "不是有效的ZIP/Office容器。") from exc


def parse_zip(ctx):
    ctx.result["format"] = "zip"
    infos = validate_container(ctx.path)
    members = [info for info in infos if not info.is_dir()]
    for info in members:
        ctx.segment(
            "archive_entry",
            "",
            {"member": info.filename, "zip_member": info.filename},
            {"size": info.file_size, "compressed_size": info.compress_size},
        )
    selected = ctx.options.get("zip_members")
    if not selected:
        ctx.result.update(status="needs_selection", complete=False)
        ctx.result["coverage"].update(
            text="not_processed", images="not_processed", scope="archive_inventory"
        )
        ctx.warn(
            "archive_selection_required",
            "已读取压缩包目录；请选择需要解析的成员，不会执行包内文件。",
            partial=False,
        )
        return
    if (
        not isinstance(selected, list)
        or len(selected) > 30
        or any(not isinstance(name, str) for name in selected)
    ):
        raise ParserError("archive_selection", "成员选择无效或超过30个。")
    available = {info.filename: info for info in members}
    if not set(selected).issubset(available):
        raise ParserError("archive_selection", "所选成员不存在。")
    from .parsers import parse_file

    with (
        zipfile.ZipFile(ctx.path) as archive,
        tempfile.TemporaryDirectory(prefix="mac-members-", dir=ctx.asset_dir.parent) as temporary,
    ):
        for index, name in enumerate(dict.fromkeys(selected)):
            if Path(name).suffix.lower() == ".zip":
                ctx.warn(
                    "nested_archive_not_expanded",
                    "嵌套ZIP不自动递归展开。",
                    {"member": name, "zip_member": name},
                )
                continue
            data = archive.read(available[name])
            if len(data) != available[name].file_size:
                raise ParserError("archive_size_mismatch", "成员实际大小与目录记录不符。")
            target = Path(temporary) / (str(index) + Path(name).suffix)
            target.write_bytes(data)
            result = parse_file(
                target,
                Path(name).name,
                {**ctx.options, "zip_members": [], "_asset_dir": ctx.asset_dir},
            )
            for segment in result["segments"]:
                locator = {**segment["locator"], "member": name, "zip_member": name}
                node = ctx.segment(
                    segment["kind"],
                    segment["text"],
                    locator,
                    segment.get("metadata"),
                    segment.get("asset_ids"),
                )
                # Asset IDs are reconciled below when two members have the same bitmap.
                node["metadata"] = {
                    **node.get("metadata", {}),
                    "member_sha256": hashlib.sha256(data).hexdigest(),
                }
            for asset in result["assets"]:
                source = ctx.asset_dir / Path(asset["path"]).name
                locator = {**asset["locator"], "member": name, "zip_member": name}
                old = asset["asset_id"]
                new = ctx.asset(source.read_bytes(), asset["mime"], source.suffix, locator)
                for segment in ctx.result["segments"]:
                    if segment["locator"].get("member") == name and old in segment.get(
                        "asset_ids", []
                    ):
                        segment["asset_ids"] = [
                            new if identity == old else identity
                            for identity in segment["asset_ids"]
                        ]
            for warning in result["warnings"]:
                ctx.warn(
                    warning["code"],
                    warning["message"],
                    {**warning.get("locator", {}), "member": name},
                    partial=False,
                )
            if result.get("error"):
                ctx.warn(result["error"]["code"], result["error"]["message"], {"member": name})
            if result["status"] not in {"ready"}:
                ctx.warn(
                    "archive_member_partial",
                    "所选成员未完整解析。",
                    {"member": name, "status": result["status"]},
                )
    ctx.result["coverage"].update(
        text="selected_members",
        images="selected_members",
        scope="explicit_archive_members",
        selected_members=list(dict.fromkeys(selected)),
    )
