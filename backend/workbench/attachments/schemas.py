"""Explicit attachment versions and bounded selectors, never arbitrary paths."""

from typing import Literal

from pydantic import Field, field_validator

from workbench.common import StrictModel


class AttachmentSelector(StrictModel):
    segment_ids: list[str] | None = Field(default=None, max_length=200)
    pages: list[int] | None = Field(default=None, max_length=200)
    slides: list[int] | None = Field(default=None, max_length=200)
    sheet: str | None = Field(default=None, max_length=200)
    cell_range: str | None = Field(default=None, max_length=100)
    zip_members: list[str] | None = Field(default=None, max_length=100)

    @field_validator("pages", "slides")
    @classmethod
    def positive_locations(cls, value):
        if value is not None and any(type(number) is not int or number < 1 for number in value):
            raise ValueError("页码和幻灯片编号从1开始")
        return list(dict.fromkeys(value)) if value is not None else None

    @field_validator("segment_ids", "zip_members")
    @classmethod
    def finite_strings(cls, value):
        if value is not None and any(not item or len(item) > 500 for item in value):
            raise ValueError("范围标识不能为空或过长")
        return list(dict.fromkeys(value)) if value is not None else None


class AttachmentRef(StrictModel):
    attachment_id: str = Field(min_length=36, max_length=36)
    version_id: str = Field(min_length=36, max_length=36)
    representation_id: str | None = Field(default=None, min_length=36, max_length=36)
    selector: AttachmentSelector = Field(default_factory=AttachmentSelector)
    include_images: bool = False


class ParseOptions(StrictModel):
    zip_members: list[str] | None = Field(default=None, max_length=100)
    ocr: bool = True
    render: bool = True
    office_preview: bool = False
    encoding: (
        Literal["utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "gb18030", "cp1252"]
        | None
    ) = None


class AttachmentJobAction(StrictModel):
    action: Literal["retry", "cancel"]
    expected_revision: int = Field(ge=1)
    options: ParseOptions | None = None


class AttachmentRemoval(StrictModel):
    expected_revision: int = Field(ge=1)
    action: Literal["delete", "hide"]


class AttachmentSearch(StrictModel):
    query: str = Field(min_length=1, max_length=500)
    attachment_refs: list[AttachmentRef] = Field(min_length=1, max_length=20)
    limit: int = Field(default=10, ge=1, le=20)


class AttachmentSearchRead(StrictModel):
    attachment_ref: AttachmentRef
    selector: AttachmentSelector
    cursor: str | None = Field(default=None, max_length=2000)
