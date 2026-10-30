export type MarkdownFormat =
  "heading" | "bold" | "italic" | "list" | "ordered" | "quote" | "code";
export type TextEdit = { value: string; start: number; end: number };

function wrap(
  value: string,
  start: number,
  end: number,
  prefix: string,
  suffix: string,
  placeholder: string,
): TextEdit {
  const selected = value.slice(start, end);
  if (
    start >= prefix.length &&
    value.slice(start - prefix.length, start) === prefix &&
    value.slice(end, end + suffix.length) === suffix
  ) {
    return {
      value:
        value.slice(0, start - prefix.length) +
        selected +
        value.slice(end + suffix.length),
      start: start - prefix.length,
      end: end - prefix.length,
    };
  }
  const text = selected || placeholder;
  return {
    value: value.slice(0, start) + prefix + text + suffix + value.slice(end),
    start: start + prefix.length,
    end: start + prefix.length + text.length,
  };
}

export function formatMarkdown(
  value: string,
  start: number,
  end: number,
  format: MarkdownFormat,
): TextEdit {
  if (format === "bold") return wrap(value, start, end, "**", "**", "粗体文字");
  if (format === "italic") return wrap(value, start, end, "*", "*", "斜体文字");
  if (format === "code") {
    const tick = String.fromCharCode(96);
    const multiline = value.slice(start, end).includes("\n");
    return wrap(
      value,
      start,
      end,
      multiline ? tick.repeat(3) + "\n" : tick,
      multiline ? "\n" + tick.repeat(3) : tick,
      "代码",
    );
  }
  const lineStart = start === 0 ? 0 : value.lastIndexOf("\n", start - 1) + 1;
  const selectedEnd = end > start && value[end - 1] === "\n" ? end - 1 : end;
  const nextBreak = value.indexOf("\n", selectedEnd);
  const lineEnd = nextBreak < 0 ? value.length : nextBreak;
  const lines = value.slice(lineStart, lineEnd).split("\n");
  const marker =
    format === "heading"
      ? /^## /
      : format === "quote"
        ? /^> /
        : format === "ordered"
          ? /^\d+\. /
          : /^- /;
  const remove = lines.every((line) => marker.test(line));
  const replacement = lines
    .map((line, index) => {
      const prefix =
        format === "heading"
          ? "## "
          : format === "quote"
            ? "> "
            : format === "ordered"
              ? String(index + 1) + ". "
              : "- ";
      return remove ? line.replace(marker, "") : prefix + line;
    })
    .join("\n");
  return {
    value: value.slice(0, lineStart) + replacement + value.slice(lineEnd),
    start: lineStart,
    end: lineStart + replacement.length,
  };
}
