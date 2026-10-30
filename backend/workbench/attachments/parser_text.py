"""Lossless text decoding with explicit encoding provenance."""

from .parsers import MAX_TEXT, ParserError

ENCODINGS = {"utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "gb18030", "cp1252"}


def parse_text(ctx):
    ctx.result["format"] = (
        "markdown" if ctx.filename.lower().endswith((".md", ".markdown")) else "text"
    )
    data = ctx.path.read_bytes()
    if len(data) > MAX_TEXT:
        raise ParserError("text_limit", "文本文件超过5 MiB解析限制。")
    explicit = ctx.options.get("encoding")
    if explicit and explicit not in ENCODINGS:
        raise ParserError("encoding_unsupported", "不支持指定的文本编码。")
    if explicit:
        candidates = [explicit]
    elif data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates = ["utf-16"]
    elif data.startswith(b"\xef\xbb\xbf"):
        candidates = ["utf-8-sig"]
    else:
        candidates = ["utf-8", "gb18030"]
    text, encoding = None, None
    for candidate in candidates:
        try:
            text, encoding = data.decode(candidate, errors="strict"), candidate
            break
        except UnicodeError:
            continue
    if text is None or "\x00" in text:
        raise ParserError("text_encoding", "文件不是可识别文本；请明确编码或上传正确原件。")
    if encoding == "gb18030" and not explicit:
        ctx.warn("encoding_inferred", "UTF-8解码失败，已按GB18030读取；请核对文字。", partial=False)
    lines = text.splitlines(keepends=True)
    if not lines:
        lines = [""]
    for start in range(0, len(lines), 200):
        chunk = "".join(lines[start : start + 200])
        ctx.segment(
            "text",
            chunk,
            {"line_start": start + 1, "line_end": min(start + 200, len(lines))},
            {"encoding": encoding},
        )
    ctx.result["coverage"].update(text="complete", images="not_applicable", encoding=encoding)
