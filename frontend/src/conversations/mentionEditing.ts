import type { Mention } from "./types";

// Retain references around an edit; remove only references whose text was edited.
export function reconcileMentions(
  before: string,
  after: string,
  mentions: Mention[],
): Mention[] {
  let left = 0;
  while (
    left < before.length &&
    left < after.length &&
    before[left] === after[left]
  )
    left++;
  let right = before.length,
    nextRight = after.length;
  while (
    right > left &&
    nextRight > left &&
    before[right - 1] === after[nextRight - 1]
  ) {
    right--;
    nextRight--;
  }
  const delta = after.length - before.length;
  return mentions.flatMap((m) => {
    const next =
      m.end <= left
        ? m
        : m.start >= right
          ? { ...m, start: m.start + delta, end: m.end + delta }
          : null;
    return next && after.slice(next.start, next.end) === next.text
      ? [next]
      : [];
  });
}

export function mentionQuery(value: string, caret: number) {
  const before = value.slice(0, caret);
  if ((before.match(/^\s*(?:```|~~~)/gm)?.length ?? 0) % 2) return null;
  const line = before.slice(before.lastIndexOf("\n") + 1);
  if (/^\s*>/.test(line) || (line.match(/`/g)?.length ?? 0) % 2) return null;
  const match = before.match(/@([^@\s，,。；;：:()（）]*)$/u);
  if (!match) return null;
  const start = caret - match[0].length;
  if (start && /[A-Za-z0-9_.+\-\\]/.test(value[start - 1])) return null;
  return { start, end: caret, query: match[1] };
}
