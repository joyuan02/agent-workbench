"""Validate document locations before they become authorization boundaries."""

import re

from workbench.errors import DomainError


def valid_locator(locator):
    if not isinstance(locator, dict):
        return False
    for key in ("page", "slide", "row", "column", "line"):
        value = locator.get(key)
        if value is not None and (type(value) is not int or value < 1):
            return False
    for key in ("pages", "slides"):
        value = locator.get(key)
        if value is not None and (
            not isinstance(value, list) or any(type(item) is not int or item < 1 for item in value)
        ):
            return False
    for key in ("sheet", "cell", "range", "cell_range", "member", "zip_member"):
        value = locator.get(key)
        if value is not None and (not isinstance(value, str) or len(value) > 500):
            return False
    return True


def validate_document(document):
    pages = document.get("page_count")
    if pages is not None and (type(pages) is not int or pages < 0 or pages > 1000000):
        raise DomainError("attachment_integrity", "附件页数结构无效", 409)
    segments, assets = document.get("segments"), document.get("assets", [])
    if (
        not isinstance(segments, list)
        or len(segments) > 200000
        or not isinstance(assets, list)
        or len(assets) > 2000
    ):
        raise DomainError("attachment_integrity", "附件派生节点结构无效", 409)
    seen = set()
    for segment in segments:
        if (
            not isinstance(segment, dict)
            or not isinstance(segment.get("id"), str)
            or not segment["id"]
            or segment["id"] in seen
            or not isinstance(segment.get("kind"), str)
            or not isinstance(segment.get("text"), str)
            or not valid_locator(segment.get("locator"))
        ):
            raise DomainError("attachment_integrity", "附件段落或定位结构无效", 409)
        if not isinstance(segment.get("asset_ids", []), list) or any(
            not isinstance(item, str) for item in segment.get("asset_ids", [])
        ):
            raise DomainError("attachment_integrity", "附件资源引用无效", 409)
        seen.add(segment["id"])
    identities = set()
    for asset in assets:
        if not isinstance(asset, dict) or not valid_locator(asset.get("locator", {})):
            raise DomainError("attachment_integrity", "附件图像定位无效", 409)
        identity = asset.get("asset_id", asset.get("id"))
        if (
            not isinstance(identity, str)
            or identity in identities
            or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", identity)
        ):
            raise DomainError("attachment_integrity", "附件资源标识无效", 409)
        identities.add(identity)
    if (
        not isinstance(document.get("coverage", {}), dict)
        or not isinstance(document.get("parser", {}), dict)
        or not isinstance(document.get("warnings", []), list)
    ):
        raise DomainError("attachment_integrity", "附件解析状态结构无效", 409)
    for warning in document.get("warnings", []):
        if (
            not isinstance(warning, dict)
            or not isinstance(warning.get("code"), str)
            or not isinstance(warning.get("message"), str)
        ):
            raise DomainError("attachment_integrity", "附件警告结构无效", 409)
