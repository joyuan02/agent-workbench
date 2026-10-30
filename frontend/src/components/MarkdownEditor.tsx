import {
  forwardRef,
  useEffect,
  useLayoutEffect,
  useImperativeHandle,
  useRef,
  useState,
  type TextareaHTMLAttributes,
} from "react";
import {
  Bold,
  Code2,
  Heading2,
  Italic,
  List,
  ListOrdered,
  Quote,
} from "lucide-react";
import { Markdown } from "./ui";
import { formatMarkdown, type MarkdownFormat } from "./markdownEditing";

type Props = Omit<
  TextareaHTMLAttributes<HTMLTextAreaElement>,
  "value" | "onChange" | "defaultValue" | "children"
> & {
  value: string;
  onChange: (value: string) => void;
  compact?: boolean;
};
const actions = [
  { key: "heading", label: "标题", icon: Heading2 },
  { key: "bold", label: "加粗", icon: Bold },
  { key: "italic", label: "斜体", icon: Italic },
  { key: "list", label: "无序列表", icon: List },
  { key: "ordered", label: "有序列表", icon: ListOrdered },
  { key: "quote", label: "引用", icon: Quote },
  { key: "code", label: "代码", icon: Code2 },
] as const;

export const MarkdownEditor = forwardRef<HTMLTextAreaElement, Props>(
  function MarkdownEditor(
    {
      value,
      onChange,
      compact = false,
      className,
      disabled,
      readOnly,
      maxLength,
      onKeyDown,
      onInvalid,
      ...props
    },
    ref,
  ) {
    const input = useRef<HTMLTextAreaElement>(null);
    const [preview, setPreview] = useState(false);
    const pendingSelection = useRef<{
      value: string;
      start: number;
      end: number;
    } | null>(null);
    useLayoutEffect(() => {
      const selection = pendingSelection.current;
      if (!selection || selection.value !== value || !input.current) return;
      input.current.focus();
      input.current.setSelectionRange(selection.start, selection.end);
      pendingSelection.current = null;
    }, [value]);
    useImperativeHandle(ref, () => input.current!, []);
    useEffect(() => {
      if (compact && !value) setPreview(false);
    }, [compact, value]);
    const format = (key: MarkdownFormat) => {
      const element = input.current;
      if (!element || disabled || readOnly) return;
      const result = formatMarkdown(
        value,
        element.selectionStart,
        element.selectionEnd,
        key,
      );
      if (maxLength !== undefined && result.value.length > maxLength) return;
      pendingSelection.current = result;
      onChange(result.value);
    };
    return (
      <div
        className={"markdown-editor" + (compact ? " compact" : "")}
        data-testid="markdown-editor"
      >
        <div className="markdown-editor-toolbar">
          <div
            className="markdown-editor-formats"
            role="toolbar"
            aria-label="Markdown 格式"
          >
            {actions
              .filter(
                (action) =>
                  !compact || ["bold", "list", "code"].includes(action.key),
              )
              .map((action) => (
                <button
                  type="button"
                  key={action.key}
                  title={action.label}
                  aria-label={action.label}
                  disabled={
                    preview ||
                    disabled ||
                    readOnly ||
                    (maxLength !== undefined && value.length >= maxLength)
                  }
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => format(action.key)}
                >
                  <action.icon size={15} />
                </button>
              ))}
          </div>
          <div
            className="markdown-editor-modes"
            role="group"
            aria-label="Markdown 视图"
          >
            <button
              type="button"
              aria-pressed={!preview}
              onClick={() => setPreview(false)}
            >
              编辑
            </button>
            <button
              type="button"
              aria-pressed={preview}
              onClick={() => setPreview(true)}
            >
              预览
            </button>
          </div>
        </div>
        <textarea
          {...props}
          ref={input}
          className={className}
          hidden={preview}
          value={value}
          disabled={disabled}
          readOnly={readOnly}
          maxLength={maxLength}
          onChange={(event) => onChange(event.target.value)}
          onKeyDown={(event) => {
            if (
              !event.nativeEvent.isComposing &&
              (event.ctrlKey || event.metaKey) &&
              !event.altKey &&
              ["b", "i"].includes(event.key.toLowerCase())
            ) {
              event.preventDefault();
              format(event.key.toLowerCase() === "b" ? "bold" : "italic");
              return;
            }
            onKeyDown?.(event);
          }}
          onInvalid={(event) => {
            if (preview) event.preventDefault();
            const element = event.currentTarget;
            setPreview(false);
            requestAnimationFrame(() => element.focus());
            onInvalid?.(event);
          }}
        />
        {preview && (
          <div
            className="markdown-editor-preview"
            role="region"
            aria-label="Markdown 预览"
            tabIndex={0}
            style={{ minHeight: String((props.rows ?? 5) * 1.8) + "em" }}
          >
            {value.trim() ? (
              <Markdown content={value} />
            ) : (
              <p className="markdown-editor-empty">暂无内容</p>
            )}
          </div>
        )}
      </div>
    );
  },
);
