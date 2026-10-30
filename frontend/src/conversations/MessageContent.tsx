import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { citationLabel, type Citation } from "../attachments/ReadingEvidence";
type MentionTarget = { id: string; name: string };
type MdNode = {
  type: string;
  value?: string;
  url?: string;
  children?: MdNode[];
};
export function MessageContent({
  content,
  targets,
  onMention,
  citations = [],
  onCitation,
}: {
  content: string;
  targets: MentionTarget[];
  onMention: (id: string) => void;
  citations?: Citation[];
  onCitation?: (citation: Citation) => void;
}) {
  const names = [...targets]
    .filter((t) => t.name)
    .sort((a, b) => b.name.length - a.name.length);
  const mentions = () => (tree: MdNode) => {
    const visit = (node: MdNode) => {
      if (
        ["link", "code", "inlineCode", "html"].includes(node.type) ||
        !node.children
      )
        return;
      node.children = node.children.flatMap((child) => {
        if (child.type !== "text" || !child.value) {
          visit(child);
          return [child];
        }
        const text = child.value,
          parts: MdNode[] = [];
        let from = 0,
          cursor = 0;
        while (cursor < text.length) {
          if (
            text[cursor] !== "@" ||
            (cursor > 0 && /[A-Za-z0-9_@]/.test(text[cursor - 1]))
          ) {
            cursor++;
            continue;
          }
          const t = names.find(
            (t) =>
              text.startsWith("@" + t.name, cursor) &&
              !/[\p{L}\p{N}_]/u.test(text[cursor + t.name.length + 1] ?? ""),
          );
          if (!t) {
            cursor++;
            continue;
          }
          if (cursor > from)
            parts.push({ type: "text", value: text.slice(from, cursor) });
          parts.push({
            type: "link",
            url: "#agent-" + t.id,
            children: [{ type: "text", value: "@" + t.name }],
          });
          cursor += t.name.length + 1;
          from = cursor;
        }
        if (from < text.length)
          parts.push({ type: "text", value: text.slice(from) });
        return parts.length ? parts : [child];
      });
    };
    visit(tree);
  };
  return (
    <div className="markdown">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, mentions]}
        components={{
          a: ({ children, href, ...props }) =>
            href?.startsWith("#attachment/") ? (
              (() => {
                const citation = citations.find((c) => c.href === href);
                return citation && onCitation ? (
                  <button
                    className="attachment-citation-link"
                    type="button"
                    onClick={() => onCitation(citation)}
                    title="打开固定版本的引用原文"
                  >
                    {citationLabel(citation)}
                  </button>
                ) : (
                  <span
                    className="citation-unverified"
                    title="此引用缺少可定位的记录"
                  >
                    {children}（位置未核验）
                  </span>
                );
              })()
            ) : href?.startsWith("#agent-") ? (
              <button
                className="mention-reference"
                title="仅提及；点击可明确转交意见，不会自动唤醒"
                onClick={() => onMention(href.slice(7))}
              >
                {children}
              </button>
            ) : (
              <a {...props} href={href} target="_blank" rel="noreferrer">
                {children}
              </a>
            ),
          img: ({ alt }) => <span>[图片：{alt || "外部图片未自动加载"}]</span>,
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}
